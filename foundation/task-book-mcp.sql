-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Task book procedures for the local MCP server "nexus" (foundation/nexus_mcp.py).
-- An expand unit of schema-migrations.json after task-book.sql and l0-decisions.sql. Safe to
-- apply again. It adds two tables, one view and definer routines; it changes no table, view or
-- routine of an earlier unit.
--
-- Launch scope. The personal Claude launcher of a manager calls mcp_claude_launch_scope(lease)
-- under the manager's own OS login over the local Unix socket. The procedure resolves exactly one
-- explicitly selected Claude seat (readiness_selected), its live generation (the connection UUID
-- of readiness_connection) and the current epoch of the manager's live thread
-- (owner_manager_thread_live), and binds the lease to them. The lease UUID is a correlation value,
-- never a credential: every check also requires the same login and its binding. The MCP server
-- attaches to the lease with the three expectations it was started with (mcp_lease_attach), and
-- every routine a tool calls checks the lease again (mcp_lease_check): active, same login and
-- agent, generation still selected and live, epoch still current, project membership still valid.
-- A new launch of the same agent supersedes its older lease (session_superseded). The launch
-- gives no decision or voting right; L0 rights stay with l0_decision_voter.
--
-- Content rule for managers: a task created from an owner chat message (task.message_id IS NOT
-- NULL) carries a title derived from the message body. These routines never read
-- owner_message.body and return the title and description of a task only when
-- mcp_text_visible() holds: no chat message, and not text written by an agent of another model
-- family (M8). Every such read is the expression IF(mcp_text_visible(t.id,me),t.<column>,NULL).
-- No routine of this unit and not its view reads owner_message: a manager learns of work only
-- from task, review and proposal events. A task from the chat exists only after the owner has
-- explicitly approved its delivery.
USE nexus;

-- Liveness of a manager session (next_event and, at most every 30 s, any tool call). One row per agent.
CREATE TABLE IF NOT EXISTS task_agent_presence (
 agent_id BIGINT UNSIGNED PRIMARY KEY REFERENCES agent(id),
 login_name VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 session_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 seen_at DATETIME(6) NOT NULL,
 waiting_until DATETIME(6) NULL
) ENGINE=InnoDB;

-- One launch of a Claude manager session. connection_id is the generation UUID of the selected
-- seat; generation is its number in readiness_connection. issued: written by the launcher and not
-- yet attached by a server (it expires after 120 s); active: attached; superseded: a newer launch
-- of the same agent replaced it; revoked: its scope ended; expired: never attached in time, or no
-- tool call for 8 hours.
CREATE TABLE IF NOT EXISTS mcp_launch_lease (
 lease_uuid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
 login_name VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 agent_id BIGINT UNSIGNED NOT NULL REFERENCES agent(id),
 seat_id BIGINT UNSIGNED NOT NULL,
 connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES readiness_connection(connection_id),
 generation BIGINT UNSIGNED NOT NULL,
 thread_id INT UNSIGNED NOT NULL REFERENCES owner_thread(id),
 epoch INT UNSIGNED NOT NULL,
 state ENUM('issued','active','superseded','revoked','expired') CHARACTER SET ascii NOT NULL,
 issued_at DATETIME(6) NOT NULL,
 attach_by DATETIME(6) NOT NULL,
 attached_at DATETIME(6) NULL,
 seen_at DATETIME(6) NULL,
 ended_at DATETIME(6) NULL,
 end_reason VARCHAR(32) CHARACTER SET ascii NULL,
 superseded_by CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL,
 KEY ix_mcp_lease_agent (agent_id,state),
 KEY ix_mcp_lease_orphan (state,attach_by),
 CONSTRAINT ck_mcp_lease_uuid CHECK (lease_uuid REGEXP '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'),
 CONSTRAINT ck_mcp_lease_login CHECK (login_name REGEXP '^[a-zA-Z0-9_-]{1,80}$'),
 CONSTRAINT ck_mcp_lease_numbers CHECK (thread_id>0 AND epoch>0 AND generation>0)
) ENGINE=InnoDB;

-- Two high-water marks for a cheap wait: each is one index lookup. No content, no thread.
-- Read only through mcp_wait_head, which checks the lease first.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW mcp_event_head AS
 SELECT (SELECT COALESCE(MAX(id),0) FROM task_event) AS task_head,
        (SELECT COALESCE(MAX(TIMESTAMPDIFF(MICROSECOND,'1970-01-01 00:00:00',created_at)),0)
           FROM l0_proposal_version) AS proposal_head;

DELIMITER //
-- The caller's OS login: a local account that authenticates only through unix_socket, else NULL.
-- Inside a definer routine CURRENT_USER() names the definer; USER() names the connected client.
CREATE OR REPLACE FUNCTION mcp_socket_login() RETURNS VARCHAR(80) CHARACTER SET ascii
NOT DETERMINISTIC READS SQL DATA SQL SECURITY DEFINER
BEGIN
 DECLARE login VARCHAR(80) CHARACTER SET ascii;
 IF SUBSTRING_INDEX(USER(),'@',-1)<>'localhost' THEN RETURN NULL; END IF;
 SET login=SUBSTRING_INDEX(USER(),'@',1);
 IF login NOT REGEXP '^[a-zA-Z0-9_-]{1,80}$' OR NOT EXISTS (SELECT 1 FROM mysql.global_priv g
     WHERE BINARY g.User=BINARY login AND g.Host='localhost' AND JSON_VALUE(g.Priv,'$.plugin')='unix_socket'
       AND JSON_QUERY(g.Priv,'$.auth_or') IS NULL) THEN
   RETURN NULL;
 END IF;
 RETURN login;
END//

-- The caller's bound agent; a missing, expired or inactive binding is not_bound.
CREATE OR REPLACE PROCEDURE mcp_identity(OUT me BIGINT UNSIGNED,OUT trust CHAR(2))
SQL SECURITY DEFINER
BEGIN
 DECLARE EXIT HANDLER FOR SQLSTATE '45000' SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='not_bound';
 CALL task_agent_identity(me,trust);
END//

-- M7: an active, valid project membership that follows the agent's live generation, and an active
-- selected seat. A membership from the owner's manager choice counts only for the connection it
-- was made for (project-manager-membership.sql); the seat must be the agent's own active seat.
CREATE OR REPLACE FUNCTION mcp_member_live(aid BIGINT UNSIGNED,proj BIGINT UNSIGNED) RETURNS BOOL
NOT DETERMINISTIC READS SQL DATA SQL SECURITY DEFINER
BEGIN
 DECLARE cid CHAR(36) CHARACTER SET ascii;
 SET cid=(SELECT sel.connection_id FROM readiness_selected sel
   JOIN readiness_connection c ON c.connection_id=sel.connection_id AND c.agent_id=sel.agent_id
   JOIN agent a ON a.id=sel.agent_id AND a.seat_id=c.seat_id AND a.is_active=1 AND a.status='active'
   JOIN seat s ON s.id=c.seat_id AND s.is_active=1 AND s.status='active'
   WHERE sel.agent_id=aid);
 RETURN cid IS NOT NULL AND EXISTS (SELECT 1 FROM project p JOIN project_member m ON m.project_id=p.id
   WHERE p.id=proj AND p.status='active' AND p.is_active=1 AND m.agent_id=aid AND m.is_active=1
     AND m.valid_from<=CURRENT_TIMESTAMP(3) AND (m.valid_to IS NULL OR m.valid_to>CURRENT_TIMESTAMP(3))
     AND (m.source<>'owner-manager-assignment' OR BINARY m.source_ref=BINARY cid));
END//

-- The thread is in the agent's scope (task_agent_scope) and belongs to a project of which the agent
-- is a live member. A thread without a project is in no MCP scope.
CREATE OR REPLACE FUNCTION mcp_thread_live(aid BIGINT UNSIGNED,thr INT UNSIGNED) RETURNS BOOL
NOT DETERMINISTIC READS SQL DATA SQL SECURITY DEFINER
RETURN EXISTS (SELECT 1 FROM task_agent_scope s JOIN owner_thread t ON t.id=s.thread_id
  WHERE s.agent_id=aid AND s.thread_id=thr AND t.project_id IS NOT NULL AND mcp_member_live(aid,t.project_id))//

-- The lease target is still current: the generation is the agent's selected connection, it has
-- exactly one live manager thread of provider claude with this thread and epoch, the agent is the
-- linked Claude manager identity, and it has at least one live thread scope.
CREATE OR REPLACE FUNCTION mcp_lease_live(aid BIGINT UNSIGNED,cid CHAR(36),thr INT UNSIGNED,ep INT UNSIGNED) RETURNS BOOL
NOT DETERMINISTIC READS SQL DATA SQL SECURITY DEFINER
RETURN EXISTS (SELECT 1 FROM readiness_selected sel WHERE sel.agent_id=aid AND BINARY sel.connection_id=BINARY cid)
 AND EXISTS (SELECT 1 FROM owner_manager_identity m JOIN provider p ON p.id=m.provider_id AND p.provider_key='claude'
   JOIN readiness_personal_slot ps ON ps.provider_id=p.id AND ps.agent_id=m.agent_id WHERE m.agent_id=aid)
 AND (SELECT COUNT(*) FROM owner_manager_thread_live live JOIN agent a ON a.agent_key=live.agent_key
   WHERE a.id=aid AND live.provider_key='claude')=1
 AND EXISTS (SELECT 1 FROM owner_manager_thread_live live JOIN agent a ON a.agent_key=live.agent_key
   WHERE a.id=aid AND live.provider_key='claude' AND live.thread_id=thr AND live.epoch=ep
     AND BINARY live.connection_id=BINARY cid)
 AND EXISTS (SELECT 1 FROM task_agent_scope s WHERE s.agent_id=aid AND mcp_thread_live(aid,s.thread_id))//

-- M8: the text of a task reaches a manager only when it is not from a chat message and was not
-- written by an agent of another model family. Until the owner sends such text through the
-- approved path, it stays a local draft of the author.
CREATE OR REPLACE FUNCTION mcp_text_visible(tid BIGINT UNSIGNED,aid BIGINT UNSIGNED) RETURNS BOOL
NOT DETERMINISTIC READS SQL DATA SQL SECURITY DEFINER
RETURN EXISTS (SELECT 1 FROM task t WHERE t.id=tid AND t.message_id IS NULL AND (t.created_by_agent_id IS NULL
  OR t.created_by_agent_id=aid OR (task_agent_family(t.created_by_agent_id)<>'other'
      AND task_agent_family(t.created_by_agent_id)=task_agent_family(aid))))//

-- The launcher's request: one row (protocol 1, thread, generation UUID, epoch) or no row at all.
-- No match, an ambiguity, an invalid lease value or any failure returns no row.
CREATE OR REPLACE PROCEDURE mcp_claude_launch_scope(IN lease CHAR(36))
SQL SECURITY DEFINER
launch: BEGIN
 DECLARE login VARCHAR(80) CHARACTER SET ascii;
 DECLARE me,seat_ref,gen,locked BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 DECLARE cid CHAR(36) CHARACTER SET ascii;
 DECLARE thr,ep INT UNSIGNED;
 DECLARE live_rows INT UNSIGNED DEFAULT 0;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION ROLLBACK;
 IF lease IS NULL OR NOT task_valid_uuid(lease) THEN LEAVE launch; END IF;
 SET login=mcp_socket_login();
 IF login IS NULL THEN LEAVE launch; END IF;
 CALL task_agent_identity(me,trust);
 START TRANSACTION;
 -- One launch of an agent at a time; the selected seat row is the lock.
 SELECT agent_id INTO locked FROM readiness_selected WHERE agent_id=me FOR UPDATE;
 SELECT c.connection_id,c.generation,c.seat_id INTO cid,gen,seat_ref FROM readiness_selected sel
   JOIN readiness_connection c ON c.connection_id=sel.connection_id AND c.agent_id=sel.agent_id WHERE sel.agent_id=me;
 SELECT COUNT(*),MIN(live.thread_id),MIN(live.epoch) INTO live_rows,thr,ep FROM owner_manager_thread_live live
   JOIN agent a ON a.agent_key=live.agent_key WHERE a.id=me AND live.provider_key='claude';
 IF locked IS NULL OR cid IS NULL OR live_rows<>1 OR NOT mcp_lease_live(me,cid,thr,ep)
    OR EXISTS (SELECT 1 FROM mcp_launch_lease WHERE lease_uuid=lease) THEN
   ROLLBACK;
   LEAVE launch;
 END IF;
 UPDATE mcp_launch_lease SET state='expired',ended_at=task_now(),end_reason='not_attached'
   WHERE state='issued' AND attach_by<task_now();
 UPDATE mcp_launch_lease SET state='superseded',ended_at=task_now(),end_reason='new_launch',superseded_by=lease
   WHERE agent_id=me AND state IN ('issued','active');
 INSERT INTO mcp_launch_lease(lease_uuid,login_name,agent_id,seat_id,connection_id,generation,thread_id,epoch,state,
   issued_at,attach_by) VALUES(lease,login,me,seat_ref,cid,gen,thr,ep,'issued',task_now(),task_now()+INTERVAL 120 SECOND);
 COMMIT;
 SELECT 1 AS protocol,thr AS thread_id,cid AS generation,ep AS epoch;
END//

-- Every routine a tool calls starts here. Codes: not_bound (no binding), session_superseded (a newer
-- launch of the agent), scope_revoked (unknown lease, other login, never attached, expired, or its
-- generation, epoch, seat or membership is no longer current). A revoked or expired lease stays so.
CREATE OR REPLACE PROCEDURE mcp_lease_check(IN lease CHAR(36),OUT me BIGINT UNSIGNED,OUT trust CHAR(2))
SQL SECURITY DEFINER
BEGIN
 DECLARE l_login VARCHAR(80) CHARACTER SET ascii;
 DECLARE l_agent BIGINT UNSIGNED;
 DECLARE l_cid CHAR(36) CHARACTER SET ascii;
 DECLARE l_thread,l_epoch INT UNSIGNED;
 DECLARE l_state VARCHAR(16);
 DECLARE l_seen DATETIME(6);
 CALL mcp_identity(me,trust);
 IF lease IS NULL OR NOT task_valid_uuid(lease) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_revoked'; END IF;
 SELECT login_name,agent_id,connection_id,thread_id,epoch,state,COALESCE(seen_at,attached_at,issued_at)
   INTO l_login,l_agent,l_cid,l_thread,l_epoch,l_state,l_seen FROM mcp_launch_lease WHERE lease_uuid=lease;
 IF l_state IS NULL OR NOT (BINARY l_login<=>BINARY mcp_socket_login()) OR NOT (l_agent<=>me) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_revoked';
 END IF;
 IF l_state='superseded' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='session_superseded'; END IF;
 IF l_state<>'active' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_revoked'; END IF;
 IF l_seen<task_now()-INTERVAL 8 HOUR THEN
   UPDATE mcp_launch_lease SET state='expired',ended_at=task_now(),end_reason='idle' WHERE lease_uuid=lease AND state='active';
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_revoked';
 END IF;
 IF NOT mcp_lease_live(me,l_cid,l_thread,l_epoch) THEN
   UPDATE mcp_launch_lease SET state='revoked',ended_at=task_now(),end_reason='scope_changed' WHERE lease_uuid=lease AND state='active';
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_revoked';
 END IF;
END//

-- The server's start: the three expectations it was launched with must equal the lease exactly
-- (scope_mismatch otherwise, the lease is unchanged). An issued lease becomes active; the same
-- session may attach again (a restarted server process of the same application session).
CREATE OR REPLACE PROCEDURE mcp_lease_attach(IN lease CHAR(36),IN thr INT UNSIGNED,IN gen CHAR(36),IN ep INT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 DECLARE l_login VARCHAR(80) CHARACTER SET ascii;
 DECLARE l_agent BIGINT UNSIGNED;
 DECLARE l_cid CHAR(36) CHARACTER SET ascii;
 DECLARE l_thread,l_epoch INT UNSIGNED;
 DECLARE l_state VARCHAR(16);
 DECLARE l_by DATETIME(6);
 CALL mcp_identity(me,trust);
 IF lease IS NULL OR NOT task_valid_uuid(lease) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_revoked'; END IF;
 SELECT login_name,agent_id,connection_id,thread_id,epoch,state,attach_by
   INTO l_login,l_agent,l_cid,l_thread,l_epoch,l_state,l_by FROM mcp_launch_lease WHERE lease_uuid=lease;
 IF l_state IS NULL OR NOT (BINARY l_login<=>BINARY mcp_socket_login()) OR NOT (l_agent<=>me) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_revoked';
 END IF;
 IF l_state='superseded' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='session_superseded'; END IF;
 IF l_state NOT IN ('issued','active') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_revoked'; END IF;
 IF NOT (thr<=>l_thread) OR NOT (BINARY gen<=>BINARY l_cid) OR NOT (ep<=>l_epoch) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_mismatch';
 END IF;
 IF l_state='issued' AND l_by<task_now() THEN
   UPDATE mcp_launch_lease SET state='expired',ended_at=task_now(),end_reason='not_attached' WHERE lease_uuid=lease AND state='issued';
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_revoked';
 END IF;
 UPDATE mcp_launch_lease SET state='active',attached_at=COALESCE(attached_at,task_now()),seen_at=task_now()
   WHERE lease_uuid=lease AND state IN ('issued','active');
 IF ROW_COUNT()=0 THEN
   IF (SELECT state FROM mcp_launch_lease WHERE lease_uuid=lease)='superseded' THEN
     SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='session_superseded';
   END IF;
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_revoked';
 END IF;
 CALL mcp_lease_check(lease,me,trust);
 SELECT 1 AS protocol,l_thread AS thread_id,l_cid AS generation,l_epoch AS epoch;
END//

-- The task is in a live thread scope of the caller (M7); otherwise scope_unavailable.
CREATE OR REPLACE PROCEDURE mcp_task_scope(IN tid BIGINT UNSIGNED,IN me BIGINT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 IF NOT EXISTS (SELECT 1 FROM task t WHERE t.id=tid AND mcp_thread_live(me,t.thread_id)) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable';
 END IF;
END//

-- The wait loop of next_event: the lease first, then the two high-water marks.
CREATE OR REPLACE PROCEDURE mcp_wait_head(IN lease CHAR(36))
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 CALL mcp_lease_check(lease,me,trust);
 SELECT task_head,proposal_head FROM mcp_event_head;
END//

-- Work and review the caller may take now. Same selection as agent_task_inbox (task-book.sql),
-- limited to live thread scopes.
CREATE OR REPLACE PROCEDURE mcp_task_inbox(IN lease CHAR(36))
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 CALL mcp_lease_check(lease,me,trust);
 SELECT t.id AS task_id,t.thread_id,IF(mcp_text_visible(t.id,me),t.title,NULL) AS title,t.state,t.priority,t.row_version,
   t.lease_epoch,t.lease_expires_at,t.due_at,IF(t.state='in_review','reviewer','worker') AS role,
   IF(mcp_text_visible(t.id,me),'available','awaiting_approved_export') AS content_state
 FROM task t JOIN task_agent_scope s ON s.thread_id=t.thread_id AND s.agent_id=me
 WHERE mcp_thread_live(me,t.thread_id)
   AND ((t.assigned_agent_id=me AND t.state IN ('assigned','notified','claimed','in_progress') AND task_recipient_allows(t.id,me))
    OR (t.state='in_review' AND (t.reviewer_agent_id=me OR (t.reviewer_agent_id IS NULL AND NOT (t.assigned_agent_id<=>me)))
        AND task_recipient_visible(t.id,me)))
 ORDER BY t.priority,t.id LIMIT 200;
END//

-- One task; the same access rule as agent_task_read (task-book.sql), without any chat content.
CREATE OR REPLACE PROCEDURE mcp_task_read(IN lease CHAR(36),IN tid BIGINT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 CALL mcp_lease_check(lease,me,trust);
 IF NOT EXISTS (SELECT 1 FROM task t JOIN task_agent_scope s ON s.thread_id=t.thread_id AND s.agent_id=me
     WHERE t.id=tid AND mcp_thread_live(me,t.thread_id)
       AND (t.assigned_agent_id=me OR t.reviewer_agent_id=me OR t.state='in_review'))
    OR NOT IF((SELECT assigned_agent_id FROM task WHERE id=tid)<=>me,task_recipient_allows(tid,me),task_recipient_visible(tid,me)) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable';
 END IF;
 SELECT t.id AS task_id,t.thread_id,IF(mcp_text_visible(t.id,me),t.title,NULL) AS title,
   IF(mcp_text_visible(t.id,me),t.description,NULL) AS description,t.state,t.priority,t.row_version,t.lease_epoch,
   t.lease_expires_at,t.review_required,t.has_side_effects,t.evidence_ref,t.due_at,
   IF(t.assigned_agent_id<=>me,'worker','reviewer') AS role,
   IF(mcp_text_visible(t.id,me),'available','awaiting_approved_export') AS content_state
 FROM task t WHERE t.id=tid;
END//

-- The next event for the caller after a cursor, or kind 'none'. Order: work or review, then an
-- L0 proposal version to vote on. Returns numbers only; nexus_mcp.py reads a task through
-- mcp_task_read.
CREATE OR REPLACE PROCEDURE mcp_next_event(IN lease CHAR(36),IN t_after BIGINT UNSIGNED,
 IN l_us BIGINT UNSIGNED,IN l_pid BIGINT UNSIGNED,IN l_ver INT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE me,eid,tid,pid,thread_ref BIGINT UNSIGNED;
 DECLARE l_aid,l_prov BIGINT UNSIGNED;
 DECLARE l_fam VARCHAR(16);
 DECLARE trust CHAR(2);
 DECLARE etype VARCHAR(32);
 DECLARE us BIGINT UNSIGNED;
 DECLARE ver INT UNSIGNED;
 DECLARE fp CHAR(64);
 CALL mcp_lease_check(lease,me,trust);
 SET t_after=COALESCE(t_after,0), l_us=COALESCE(l_us,0), l_pid=COALESCE(l_pid,0), l_ver=COALESCE(l_ver,0);
 -- Only the latest hand-over event of a task, and only while the task still waits for the caller.
 SELECT e.id,e.task_id,e.event_type,t.thread_id INTO eid,tid,etype,thread_ref
 FROM task_event e JOIN task t ON t.id=e.task_id JOIN task_agent_scope s ON s.thread_id=t.thread_id AND s.agent_id=me
 WHERE e.id>t_after AND e.event_type IN ('assigned','returned','review_requested')
   AND e.id=(SELECT MAX(x.id) FROM task_event x WHERE x.task_id=e.task_id AND x.event_type IN ('assigned','returned','review_requested'))
   AND mcp_thread_live(me,t.thread_id)
   AND ((e.event_type<>'review_requested' AND t.assigned_agent_id=me AND t.state IN ('assigned','notified')
         AND task_recipient_allows(t.id,me))
     OR (e.event_type='review_requested' AND t.state='in_review'
         AND (t.reviewer_agent_id=me OR (t.reviewer_agent_id IS NULL AND NOT (t.assigned_agent_id<=>me)))
         AND task_recipient_visible(t.id,me)))
 ORDER BY e.id LIMIT 1;
 IF eid IS NOT NULL THEN
   SELECT IF(etype='review_requested','review','task') AS kind,tid AS ref_id,thread_ref AS thread_id,
     NULL AS version_no,NULL AS fingerprint,eid AS c_task,l_us AS c_l0_us,l_pid AS c_l0_pid,l_ver AS c_l0_ver;
 ELSE
   -- An L0 voter that is not bound to the roster sees no proposal events.
   BEGIN
     DECLARE CONTINUE HANDLER FOR SQLSTATE '45000' SET l_aid=NULL;
     CALL l0_caller(l_aid,l_prov,l_fam);
   END;
   IF l_aid IS NOT NULL THEN
     SELECT v.proposal_id,v.version_no,v.fingerprint,TIMESTAMPDIFF(MICROSECOND,'1970-01-01 00:00:00',v.created_at)
       INTO pid,ver,fp,us
     FROM l0_proposal p JOIN l0_proposal_version v ON v.proposal_id=p.id AND v.version_no=p.current_version
     JOIN l0_proposal_elector el ON el.proposal_id=p.id AND el.provider_id=l_prov AND el.agent_id=l_aid
     WHERE p.kind<>'owner_personal' AND (p.state='open' OR (p.state='escalated' AND p.kind='data_loss_restore'))
       AND NOT EXISTS (SELECT 1 FROM l0_vote w WHERE w.proposal_id=p.id AND w.version_no=p.current_version
                       AND w.voter_provider_id=l_prov)
       AND (TIMESTAMPDIFF(MICROSECOND,'1970-01-01 00:00:00',v.created_at),v.proposal_id,v.version_no)>(l_us,l_pid,l_ver)
     ORDER BY TIMESTAMPDIFF(MICROSECOND,'1970-01-01 00:00:00',v.created_at),v.proposal_id,v.version_no LIMIT 1;
   END IF;
   IF pid IS NOT NULL THEN
     SELECT 'proposal' AS kind,pid AS ref_id,NULL AS thread_id,ver AS version_no,fp AS fingerprint,
       t_after AS c_task,us AS c_l0_us,pid AS c_l0_pid,ver AS c_l0_ver;
   ELSE
     SELECT 'none' AS kind,NULL AS ref_id,NULL AS thread_id,NULL AS version_no,NULL AS fingerprint,
       t_after AS c_task,l_us AS c_l0_us,l_pid AS c_l0_pid,l_ver AS c_l0_ver;
   END IF;
 END IF;
END//

-- A manager session is alive: at the start of a wait, every 30 s during it, and at most every 30 s
-- on any other tool call (wait_seconds 0). The session is the launch lease.
CREATE OR REPLACE PROCEDURE mcp_presence_beat(IN lease CHAR(36),IN wait_seconds INT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 IF wait_seconds IS NULL OR wait_seconds>600 THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 CALL mcp_lease_check(lease,me,trust);
 UPDATE mcp_launch_lease SET seen_at=task_now() WHERE lease_uuid=lease AND state='active';
 INSERT INTO task_agent_presence(agent_id,login_name,session_id,seen_at,waiting_until)
 VALUES(me,SUBSTRING_INDEX(USER(),'@',1),lease,task_now(),IF(wait_seconds=0,NULL,task_now()+INTERVAL wait_seconds SECOND))
 ON DUPLICATE KEY UPDATE login_name=VALUES(login_name),session_id=VALUES(session_id),seen_at=VALUES(seen_at),
   waiting_until=VALUES(waiting_until);
 SELECT seen_at,waiting_until FROM task_agent_presence WHERE agent_id=me;
END//

-- Task tools. Each checks the lease and the live thread scope, then calls the task book procedure
-- of task-book.sql with the lease as the session of the task lease.
CREATE OR REPLACE PROCEDURE mcp_task_claim(IN lease CHAR(36),IN tid BIGINT UNSIGNED,IN expected BIGINT UNSIGNED,
 IN rkey VARCHAR(160))
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 CALL mcp_lease_check(lease,me,trust);
 CALL mcp_task_scope(tid,me);
 CALL agent_task_claim(tid,expected,lease,rkey);
END//

CREATE OR REPLACE PROCEDURE mcp_task_heartbeat(IN lease CHAR(36),IN tid BIGINT UNSIGNED,IN expected BIGINT UNSIGNED,
 IN epoch BIGINT UNSIGNED,IN rkey VARCHAR(160),IN progress TINYINT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 CALL mcp_lease_check(lease,me,trust);
 CALL mcp_task_scope(tid,me);
 CALL agent_task_heartbeat(tid,expected,epoch,lease,rkey,progress);
END//

CREATE OR REPLACE PROCEDURE mcp_task_submit(IN lease CHAR(36),IN tid BIGINT UNSIGNED,IN expected BIGINT UNSIGNED,
 IN epoch BIGINT UNSIGNED,IN rkey VARCHAR(160),IN evidence VARCHAR(255))
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 CALL mcp_lease_check(lease,me,trust);
 CALL mcp_task_scope(tid,me);
 CALL agent_task_submit(tid,expected,epoch,lease,rkey,evidence);
END//

CREATE OR REPLACE PROCEDURE mcp_task_release(IN lease CHAR(36),IN tid BIGINT UNSIGNED,IN expected BIGINT UNSIGNED,
 IN epoch BIGINT UNSIGNED,IN rkey VARCHAR(160),IN reason VARCHAR(16),IN reset_at DATETIME(6))
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 CALL mcp_lease_check(lease,me,trust);
 CALL mcp_task_scope(tid,me);
 CALL agent_task_release(tid,expected,epoch,lease,rkey,reason,reset_at);
END//

CREATE OR REPLACE PROCEDURE mcp_task_ask_human(IN lease CHAR(36),IN tid BIGINT UNSIGNED,IN expected BIGINT UNSIGNED,
 IN epoch BIGINT UNSIGNED,IN rkey VARCHAR(160))
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 CALL mcp_lease_check(lease,me,trust);
 CALL mcp_task_scope(tid,me);
 CALL agent_task_ask_human(tid,expected,epoch,lease,rkey);
END//

CREATE OR REPLACE PROCEDURE mcp_task_review(IN lease CHAR(36),IN tid BIGINT UNSIGNED,IN expected BIGINT UNSIGNED,
 IN rkey VARCHAR(160),IN verdict VARCHAR(16))
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 CALL mcp_lease_check(lease,me,trust);
 CALL mcp_task_scope(tid,me);
 CALL agent_task_review(tid,expected,rkey,verdict);
END//

-- create: only in a live thread scope; an assignee must be a live member of that project (M7) and of
-- the caller's model family (M8: owner_approval_required). Text for another family stays a local
-- draft until the owner sends it through the approved path.
CREATE OR REPLACE PROCEDURE mcp_task_create(IN lease CHAR(36),IN rkey VARCHAR(160),IN scope_id INT UNSIGNED,
 IN head_in VARCHAR(200),IN text_in TEXT,IN trust_needed CHAR(2),IN assignee VARCHAR(120),IN review BOOL,IN effects BOOL,
 IN after_task BIGINT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE me,aid BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 CALL mcp_lease_check(lease,me,trust);
 IF scope_id IS NULL OR NOT mcp_thread_live(me,scope_id) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable'; END IF;
 IF assignee IS NOT NULL THEN
   SET aid=(SELECT id FROM agent WHERE BINARY agent_key=BINARY assignee);
   IF aid IS NULL OR (aid<>me AND NOT mcp_thread_live(aid,scope_id)) THEN
     SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable';
   END IF;
   IF aid<>me AND (task_agent_family(aid)='other' OR task_agent_family(aid)<>task_agent_family(me)) THEN
     SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='owner_approval_required';
   END IF;
 END IF;
 CALL agent_task_create(rkey,scope_id,head_in,text_in,trust_needed,assignee,review,effects,after_task);
END//

-- Manager: assign a ready task of a live thread scope to a live member of its project (M7). Text
-- written by an agent goes only to an agent of the same model family (M8).
CREATE OR REPLACE PROCEDURE mcp_manager_assign(IN lease CHAR(36),IN tid BIGINT UNSIGNED,IN expected BIGINT UNSIGNED,
 IN rkey VARCHAR(150),IN assignee VARCHAR(120))
SQL SECURITY DEFINER
proc: BEGIN
 DECLARE me,aid,author BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 DECLARE hit BOOL;
 DECLARE thr INT UNSIGNED;
 DECLARE mkey VARCHAR(160);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 CALL mcp_lease_check(lease,me,trust);
 START TRANSACTION;
 IF NOT task_valid_key(rkey) OR assignee IS NULL OR tid IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request'; END IF;
 SET mkey=CONCAT('manager:',rkey);
 IF NOT EXISTS (SELECT 1 FROM owner_manager_identity WHERE agent_id=me) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='not_a_manager';
 END IF;
 CALL task_agent_lock(tid,me,FALSE);
 CALL mcp_task_scope(tid,me);
 CALL task_replay(mkey,'assign',tid,USER(),hit);
 IF hit THEN COMMIT; CALL task_result(mkey); LEAVE proc; END IF;
 CALL task_check_version(tid,expected);
 IF (SELECT state FROM task WHERE id=tid)<>'ready' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_transition'; END IF;
 SET aid=(SELECT id FROM agent WHERE BINARY agent_key=BINARY assignee);
 SELECT thread_id,IF(message_id IS NULL,created_by_agent_id,NULL) INTO thr,author FROM task WHERE id=tid;
 IF aid IS NULL OR NOT mcp_thread_live(aid,thr) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable'; END IF;
 IF author IS NOT NULL AND aid<>author AND (task_agent_family(aid)='other' OR task_agent_family(aid)<>task_agent_family(author)) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='owner_approval_required';
 END IF;
 CALL task_assign_to(tid,aid,mkey,USER());
 CALL task_record_request(mkey,'assign',tid,USER());
 COMMIT;
 CALL task_result(mkey);
END//

-- Agents of the ecosystem the caller may hand work to: active, D1-D3, bound, and live members on
-- the thread (or on any live thread of the caller). Reads only; no content. availability is the
-- selected readiness report only while it is fresh (fresh_seconds) and authenticated, otherwise
-- 'stale', 'unauthenticated' or 'unknown'. free requires a fresh 'ready' and no active task: an
-- agent without a report is never free (no assumed readiness).
CREATE OR REPLACE PROCEDURE mcp_agents_available(IN lease CHAR(36),IN scope_id INT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 CALL mcp_lease_check(lease,me,trust);
 IF scope_id IS NOT NULL AND NOT mcp_thread_live(me,scope_id) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable';
 END IF;
 SELECT x.agent_key,x.display_name,x.model_family,x.trust_level,x.availability,x.active_tasks,
   (x.availability='ready' AND x.active_tasks=0) AS free,x.self
 FROM (SELECT a.agent_key,a.display_name,task_agent_family(a.id) AS model_family,a.trust_level_code AS trust_level,
   COALESCE((SELECT IF(r.measured_at<UTC_TIMESTAMP(3)-INTERVAL c.fresh_seconds SECOND,'stale',
       IF(r.authenticated=1,r.availability,'unauthenticated'))
     FROM readiness_selected sel JOIN readiness_connection c ON c.connection_id=sel.connection_id
     JOIN readiness_report r ON r.connection_id=sel.connection_id WHERE sel.agent_id=a.id),'unknown') AS availability,
   (SELECT COUNT(*) FROM task w WHERE w.assigned_agent_id=a.id AND w.state IN ('claimed','in_progress')) AS active_tasks,
   (a.id=me) AS self
  FROM agent a
  WHERE a.is_active=1 AND a.status='active' AND a.trust_level_code IN ('D1','D2','D3')
   AND EXISTS (SELECT 1 FROM task_agent_binding b WHERE b.agent_id=a.id AND b.valid_from<=task_now()
               AND (b.valid_to IS NULL OR b.valid_to>task_now()))
   AND EXISTS (SELECT 1 FROM task_agent_scope s WHERE s.agent_id=a.id AND mcp_thread_live(a.id,s.thread_id)
               AND (s.thread_id=scope_id OR (scope_id IS NULL AND mcp_thread_live(me,s.thread_id))))) x
 ORDER BY x.self,x.agent_key LIMIT 200;
END//

-- L0+ tools: the lease first, then the L0 procedures of l0-decisions.sql. Their own voter roster
-- decides who may propose, read and vote; the launch lease adds no right.
CREATE OR REPLACE PROCEDURE mcp_l0_propose(IN lease CHAR(36),IN request_key VARCHAR(64),
 IN content MEDIUMTEXT CHARACTER SET utf8mb4,IN deadline_seconds INT)
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 CALL mcp_lease_check(lease,me,trust);
 CALL l0_propose(request_key,content,deadline_seconds);
END//

CREATE OR REPLACE PROCEDURE mcp_l0_vote(IN lease CHAR(36),IN pid BIGINT UNSIGNED,IN ver INT UNSIGNED,IN fp CHAR(64),
 IN choice_key VARCHAR(8),IN why VARCHAR(500) CHARACTER SET utf8mb4)
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 CALL mcp_lease_check(lease,me,trust);
 CALL l0_vote(pid,ver,fp,choice_key,why);
END//

CREATE OR REPLACE PROCEDURE mcp_proposal_read(IN lease CHAR(36),IN pid BIGINT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 CALL mcp_lease_check(lease,me,trust);
 SELECT * FROM l0_manager_proposals WHERE proposal_id=pid;
END//

-- Core: liveness of manager sessions, for stuck detection.
CREATE OR REPLACE PROCEDURE task_core_agent_presence()
SQL SECURITY DEFINER
SELECT a.agent_key,p.login_name,p.session_id,p.seen_at,p.waiting_until,
  (p.seen_at<task_now()-INTERVAL 120 SECOND) AS stale
FROM task_agent_presence p JOIN agent a ON a.id=p.agent_id ORDER BY a.agent_key//
DELIMITER ;

GRANT EXECUTE ON PROCEDURE nexus.task_core_agent_presence TO nexus_task_core;
-- Manager procedures are granted per identity only (nexus_mcp.manager_grant_statements); no role carries them.
