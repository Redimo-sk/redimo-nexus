-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Task book procedures for the local MCP server "nexus" (foundation/nexus_mcp.py).
-- An expand unit of schema-migrations.json after task-book.sql and l0-decisions.sql. Safe to
-- apply again. It adds one table, one view and definer procedures; it changes no table, view or
-- procedure of an earlier unit.
--
-- Content rule for managers: a task created from an owner chat message (task.message_id IS NOT
-- NULL) carries a title derived from the message body. Until an approved export path exists,
-- these procedures never read owner_message.body, and they return the title and description of
-- a task only when task.message_id IS NULL. Every such read is the expression
-- IF(t.message_id IS NULL,t.<column>,NULL). The installer grants a manager login these procedures
-- instead of agent_task_inbox and agent_task_read (nexus_mcp.manager_grant_statements).
USE nexus;

-- Liveness of a manager session that waits for work (next_event). One row per agent.
CREATE TABLE IF NOT EXISTS task_agent_presence (
 agent_id BIGINT UNSIGNED PRIMARY KEY REFERENCES agent(id),
 login_name VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 session_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 seen_at DATETIME(6) NOT NULL,
 waiting_until DATETIME(6) NULL
) ENGINE=InnoDB;

-- Three high-water marks for a cheap wait: each is one index lookup. No content, no thread.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW mcp_event_head AS
 SELECT (SELECT COALESCE(MAX(id),0) FROM task_event) AS task_head,
        (SELECT COALESCE(MAX(id),0) FROM owner_message) AS message_head,
        (SELECT COALESCE(MAX(TIMESTAMPDIFF(MICROSECOND,'1970-01-01 00:00:00',created_at)),0)
           FROM l0_proposal_version) AS proposal_head;

DELIMITER //
-- The caller's bound agent; a missing, expired or inactive binding is not_bound.
CREATE OR REPLACE PROCEDURE mcp_identity(OUT me BIGINT UNSIGNED,OUT trust CHAR(2))
SQL SECURITY DEFINER
BEGIN
 DECLARE EXIT HANDLER FOR SQLSTATE '45000' SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='not_bound';
 CALL task_agent_identity(me,trust);
END//

-- Work and review the caller may take now. Same selection as agent_task_inbox (task-book.sql).
CREATE OR REPLACE PROCEDURE mcp_task_inbox()
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 CALL mcp_identity(me,trust);
 SELECT t.id AS task_id,t.thread_id,IF(t.message_id IS NULL,t.title,NULL) AS title,t.state,t.priority,t.row_version,
   t.lease_epoch,t.lease_expires_at,t.due_at,IF(t.state='in_review','reviewer','worker') AS role,
   IF(t.message_id IS NULL,'available','awaiting_approved_export') AS content_state
 FROM task t JOIN task_agent_scope s ON s.thread_id=t.thread_id AND s.agent_id=me
 WHERE ((t.assigned_agent_id=me AND t.state IN ('assigned','notified','claimed','in_progress') AND task_recipient_allows(t.id,me))
    OR (t.state='in_review' AND (t.reviewer_agent_id=me OR (t.reviewer_agent_id IS NULL AND NOT (t.assigned_agent_id<=>me)))
        AND task_recipient_visible(t.id,me)))
 ORDER BY t.priority,t.id LIMIT 200;
END//

-- One task; the same access rule as agent_task_read (task-book.sql), without the message body.
CREATE OR REPLACE PROCEDURE mcp_task_read(IN tid BIGINT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 CALL mcp_identity(me,trust);
 IF NOT EXISTS (SELECT 1 FROM task t JOIN task_agent_scope s ON s.thread_id=t.thread_id AND s.agent_id=me
     WHERE t.id=tid AND (t.assigned_agent_id=me OR t.reviewer_agent_id=me OR t.state='in_review'))
    OR NOT IF((SELECT assigned_agent_id FROM task WHERE id=tid)<=>me,task_recipient_allows(tid,me),task_recipient_visible(tid,me)) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable';
 END IF;
 SELECT t.id AS task_id,t.thread_id,IF(t.message_id IS NULL,t.title,NULL) AS title,
   IF(t.message_id IS NULL,t.description,NULL) AS description,t.state,t.priority,t.row_version,t.lease_epoch,
   t.lease_expires_at,t.review_required,t.has_side_effects,t.evidence_ref,t.due_at,
   IF(t.assigned_agent_id<=>me,'worker','reviewer') AS role,
   IF(t.message_id IS NULL,'available','awaiting_approved_export') AS content_state
 FROM task t WHERE t.id=tid;
END//

-- The next event for the caller after a cursor, or kind 'none'. Order: work or review, then an
-- L0 proposal version to vote on, then an owner message in the caller's threads. Returns numbers
-- only; nexus_mcp.py reads a task through mcp_task_read.
CREATE OR REPLACE PROCEDURE mcp_next_event(IN t_after BIGINT UNSIGNED,IN m_after BIGINT UNSIGNED,
 IN l_us BIGINT UNSIGNED,IN l_pid BIGINT UNSIGNED,IN l_ver INT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE me,prov,eid,tid,pid,mid,thread_ref BIGINT UNSIGNED;
 DECLARE l_aid,l_prov BIGINT UNSIGNED;
 DECLARE l_fam VARCHAR(16);
 DECLARE trust CHAR(2);
 DECLARE etype VARCHAR(32);
 DECLARE us BIGINT UNSIGNED;
 DECLARE ver INT UNSIGNED;
 DECLARE fp CHAR(64);
 CALL mcp_identity(me,trust);
 SET t_after=COALESCE(t_after,0), m_after=COALESCE(m_after,0), l_us=COALESCE(l_us,0), l_pid=COALESCE(l_pid,0),
     l_ver=COALESCE(l_ver,0), prov=task_agent_provider(me);
 -- Only the latest hand-over event of a task, and only while the task still waits for the caller.
 SELECT e.id,e.task_id,e.event_type,t.thread_id INTO eid,tid,etype,thread_ref
 FROM task_event e JOIN task t ON t.id=e.task_id JOIN task_agent_scope s ON s.thread_id=t.thread_id AND s.agent_id=me
 WHERE e.id>t_after AND e.event_type IN ('assigned','returned','review_requested')
   AND e.id=(SELECT MAX(x.id) FROM task_event x WHERE x.task_id=e.task_id AND x.event_type IN ('assigned','returned','review_requested'))
   AND ((e.event_type<>'review_requested' AND t.assigned_agent_id=me AND t.state IN ('assigned','notified')
         AND task_recipient_allows(t.id,me))
     OR (e.event_type='review_requested' AND t.state='in_review'
         AND (t.reviewer_agent_id=me OR (t.reviewer_agent_id IS NULL AND NOT (t.assigned_agent_id<=>me)))
         AND task_recipient_visible(t.id,me)))
 ORDER BY e.id LIMIT 1;
 IF eid IS NOT NULL THEN
   SELECT IF(etype='review_requested','review','task') AS kind,tid AS ref_id,thread_ref AS thread_id,
     NULL AS version_no,NULL AS fingerprint,eid AS c_task,m_after AS c_message,l_us AS c_l0_us,l_pid AS c_l0_pid,l_ver AS c_l0_ver;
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
       t_after AS c_task,m_after AS c_message,us AS c_l0_us,pid AS c_l0_pid,ver AS c_l0_ver;
   ELSE
     -- Message identifiers only: a message without named recipients, or one that names the caller's provider.
     SELECT m.id,m.thread_id INTO mid,thread_ref FROM owner_message m
       JOIN task_agent_scope s ON s.thread_id=m.thread_id AND s.agent_id=me
     WHERE m.id>m_after AND (NOT task_message_addressed(m.id) OR task_message_names(m.id,prov))
     ORDER BY m.id LIMIT 1;
     IF mid IS NOT NULL THEN
       SELECT 'message' AS kind,mid AS ref_id,thread_ref AS thread_id,NULL AS version_no,NULL AS fingerprint,
         t_after AS c_task,mid AS c_message,l_us AS c_l0_us,l_pid AS c_l0_pid,l_ver AS c_l0_ver;
     ELSE
       SELECT 'none' AS kind,NULL AS ref_id,NULL AS thread_id,NULL AS version_no,NULL AS fingerprint,
         t_after AS c_task,m_after AS c_message,l_us AS c_l0_us,l_pid AS c_l0_pid,l_ver AS c_l0_ver;
     END IF;
   END IF;
 END IF;
END//

-- A waiting manager session is alive. Written at the start of a wait and every 30 s during it.
CREATE OR REPLACE PROCEDURE mcp_presence_beat(IN sid CHAR(36),IN wait_seconds INT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 IF NOT task_valid_uuid(sid) OR wait_seconds IS NULL OR wait_seconds>600 THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 CALL mcp_identity(me,trust);
 INSERT INTO task_agent_presence(agent_id,login_name,session_id,seen_at,waiting_until)
 VALUES(me,SUBSTRING_INDEX(USER(),'@',1),sid,task_now(),IF(wait_seconds=0,NULL,task_now()+INTERVAL wait_seconds SECOND))
 ON DUPLICATE KEY UPDATE login_name=VALUES(login_name),session_id=VALUES(session_id),seen_at=VALUES(seen_at),
   waiting_until=VALUES(waiting_until);
 SELECT seen_at,waiting_until FROM task_agent_presence WHERE agent_id=me;
END//

-- Manager: assign a ready task of the manager's threads to an agent of the ecosystem.
CREATE OR REPLACE PROCEDURE mcp_manager_assign(IN tid BIGINT UNSIGNED,IN expected BIGINT UNSIGNED,IN rkey VARCHAR(150),
 IN assignee VARCHAR(120))
SQL SECURITY DEFINER
proc: BEGIN
 DECLARE me,aid BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 DECLARE hit BOOL;
 DECLARE mkey VARCHAR(160);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 IF NOT task_valid_key(rkey) OR assignee IS NULL OR tid IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request'; END IF;
 SET mkey=CONCAT('manager:',rkey);
 CALL mcp_identity(me,trust);
 IF NOT EXISTS (SELECT 1 FROM owner_manager_identity WHERE agent_id=me) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='not_a_manager';
 END IF;
 CALL task_agent_lock(tid,me,FALSE);
 CALL task_replay(mkey,'assign',tid,USER(),hit);
 IF hit THEN COMMIT; CALL task_result(mkey); LEAVE proc; END IF;
 CALL task_check_version(tid,expected);
 IF (SELECT state FROM task WHERE id=tid)<>'ready' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_transition'; END IF;
 SET aid=(SELECT id FROM agent WHERE BINARY agent_key=BINARY assignee);
 IF aid IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable'; END IF;
 CALL task_assign_to(tid,aid,mkey,USER());
 CALL task_record_request(mkey,'assign',tid,USER());
 COMMIT;
 CALL task_result(mkey);
END//

-- Agents of the ecosystem the caller may hand work to: active, D1-D3, bound, and scoped on the
-- thread (or on any thread of the caller). Reads only; no content.
CREATE OR REPLACE PROCEDURE mcp_agents_available(IN scope_id INT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 CALL mcp_identity(me,trust);
 IF scope_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM task_agent_scope WHERE agent_id=me AND thread_id=scope_id) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable';
 END IF;
 SELECT x.agent_key,x.display_name,x.model_family,x.trust_level,x.availability,x.active_tasks,
   (x.availability IN ('ready','unknown') AND x.active_tasks=0) AS free,x.self
 FROM (SELECT a.agent_key,a.display_name,task_agent_family(a.id) AS model_family,a.trust_level_code AS trust_level,
   COALESCE((SELECT IF(r.measured_at>=UTC_TIMESTAMP(3)-INTERVAL c.fresh_seconds SECOND,r.availability,'stale')
     FROM readiness_selected sel JOIN readiness_connection c ON c.connection_id=sel.connection_id
     JOIN readiness_report r ON r.connection_id=sel.connection_id WHERE sel.agent_id=a.id),'unknown') AS availability,
   (SELECT COUNT(*) FROM task w WHERE w.assigned_agent_id=a.id AND w.state IN ('claimed','in_progress')) AS active_tasks,
   (a.id=me) AS self
  FROM agent a
  WHERE a.is_active=1 AND a.status='active' AND a.trust_level_code IN ('D1','D2','D3')
   AND EXISTS (SELECT 1 FROM task_agent_binding b WHERE b.agent_id=a.id AND b.valid_from<=task_now()
               AND (b.valid_to IS NULL OR b.valid_to>task_now()))
   AND EXISTS (SELECT 1 FROM task_agent_scope s WHERE s.agent_id=a.id AND (s.thread_id=scope_id
               OR (scope_id IS NULL AND s.thread_id IN (SELECT thread_id FROM task_agent_scope WHERE agent_id=me))))) x
 ORDER BY x.self,x.agent_key LIMIT 200;
END//

-- Core: liveness of waiting manager sessions, for stuck detection.
CREATE OR REPLACE PROCEDURE task_core_agent_presence()
SQL SECURITY DEFINER
SELECT a.agent_key,p.login_name,p.session_id,p.seen_at,p.waiting_until,
  (p.seen_at<task_now()-INTERVAL 120 SECOND) AS stale
FROM task_agent_presence p JOIN agent a ON a.id=p.agent_id ORDER BY a.agent_key//
DELIMITER ;

GRANT EXECUTE ON PROCEDURE nexus.task_core_agent_presence TO nexus_task_core;
-- Manager procedures are granted per identity only (nexus_mcp.manager_grant_statements); no role carries them.
