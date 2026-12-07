-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Unit 0064 source input. Only the existing owner console gets narrowly scoped offer, commit and history privileges.
-- No Unix/DB login, worker grant, message permit or session registration is provisioned.
USE nexus;

CREATE TABLE IF NOT EXISTS bridge_work_session (
 session_id UUID PRIMARY KEY,
 login_name VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES task_agent_binding(login_name),
 agent_id BIGINT UNSIGNED NOT NULL REFERENCES agent(id),
 connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES readiness_connection(connection_id),
 generation BIGINT UNSIGNED NOT NULL,
 project_id BIGINT UNSIGNED NOT NULL REFERENCES project(id),
 thread_id INT UNSIGNED NOT NULL REFERENCES owner_thread(id),
 -- NULL only for an ordinary project thread. The installer binding uses a separate generation.
 canonical_generation BIGINT UNSIGNED NULL,
 canonical_scope_epoch CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL,
 valid_until DATETIME(6) NOT NULL,
 ended_at DATETIME(6) NULL,
 active_marker TINYINT AS (IF(ended_at IS NULL,1,NULL)) PERSISTENT,
 last_position BIGINT UNSIGNED NOT NULL DEFAULT 0,
 UNIQUE(connection_id,active_marker),
 CHECK ((canonical_generation IS NULL) = (canonical_scope_epoch IS NULL))
) ENGINE=InnoDB;

-- Only an authenticated local registrar populates this volatile channel map. A server
-- restart clears it. Retire registrations before handing a replacement worker its scope.
CREATE TABLE IF NOT EXISTS bridge_live_peer (
 session_id UUID PRIMARY KEY,
 peer_connection_id BIGINT UNSIGNED NOT NULL UNIQUE,
 peer_incarnation UUID NOT NULL UNIQUE
) ENGINE=MEMORY;

-- Only the trusted manual-message approval writer can add a row. Its recorded decision
-- binds the full original text digest, exact connection/session (through the grant), and task attempt.
CREATE TABLE IF NOT EXISTS bridge_manual_delivery (
 session_id UUID NOT NULL REFERENCES bridge_work_session(session_id),
 position_id BIGINT UNSIGNED NOT NULL DEFAULT 0,
 message_id BIGINT UNSIGNED NOT NULL REFERENCES owner_message(id),
 task_id BIGINT UNSIGNED NOT NULL REFERENCES task(id),
 attempt_no INT UNSIGNED NOT NULL,
 lease_epoch BIGINT UNSIGNED NOT NULL,
 export_text TEXT CHARACTER SET utf8mb4 NOT NULL CHECK(CHAR_LENGTH(TRIM(export_text)) BETWEEN 1 AND 12000),
 export_sha CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL CHECK(export_sha REGEXP BINARY '^[0-9a-f]{64}$'),
 owner_decision CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL,
 source_sha CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL CHECK (source_sha REGEXP BINARY '^[0-9a-f]{64}$'),
 approval_ref VARCHAR(120) NOT NULL CHECK (CHAR_LENGTH(TRIM(approval_ref))>0),
 valid_until DATETIME(6) NOT NULL,
 revoked_at DATETIME(6) NULL,
 offered_at DATETIME(6) NULL,
 acknowledged_at DATETIME(6) NULL,
 answered_at DATETIME(6) NULL,
 answer TEXT CHARACTER SET utf8mb4 NULL,
 PRIMARY KEY(session_id,position_id), UNIQUE(session_id,message_id), UNIQUE(session_id,task_id)
) ENGINE=InnoDB;

-- Registrar contract. The integration owner appends the reviewed registrar definition after this file.
-- No enrolled authority is assumed. The default admits zero sessions.
DELIMITER //
CREATE OR REPLACE FUNCTION bridge_local_grant_live(sid UUID,cid CHAR(36),th INT UNSIGNED,proj BIGINT UNSIGNED)
RETURNS BOOL DETERMINISTIC NO SQL RETURN FALSE//
CREATE OR REPLACE FUNCTION bridge_local_holder(sid UUID,cid CHAR(36),th INT UNSIGNED,proj BIGINT UNSIGNED)
RETURNS VARCHAR(80) CHARACTER SET ascii DETERMINISTIC NO SQL RETURN NULL//
DELIMITER ;

-- Capture provenance only on the fresh recipient insert of a personal request. No backfill on replay.
CREATE TABLE IF NOT EXISTS bridge_owner_input (
 message_id BIGINT UNSIGNED NOT NULL REFERENCES owner_message(id),
 provider_id BIGINT UNSIGNED NOT NULL REFERENCES provider(id),
 connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES readiness_connection(connection_id),
 source_sha CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 PRIMARY KEY(message_id,provider_id), UNIQUE(message_id,connection_id)
) ENGINE=InnoDB;
DELIMITER //
CREATE OR REPLACE TRIGGER bridge_capture_owner_input AFTER INSERT ON owner_message_recipient FOR EACH ROW
 FOLLOWS codex_single_capture
BEGIN
 IF @p4_direct_request IS NOT NULL AND @nexus_origin='console' THEN
   INSERT INTO bridge_owner_input(message_id,provider_id,connection_id,source_sha)
   SELECT m.id,NEW.provider_id,b.connection_id,SHA2(m.body,256) FROM owner_message m
   JOIN owner_thread th ON th.id=m.thread_id JOIN manager_pair_target b ON b.message_id=m.id AND b.provider_id=NEW.provider_id
   JOIN provider p ON p.id=NEW.provider_id AND p.provider_key='codex'
   JOIN risk_console_binding rb ON rb.owner_id=th.owner_id AND BINARY rb.principal=BINARY @nexus_actor
   JOIN risk_console_latest terms ON BINARY terms.principal=BINARY rb.principal AND terms.accepted=1
   WHERE m.id=NEW.message_id AND m.draft_provider_id IS NULL AND BINARY m.request_id=BINARY @p4_direct_request
   AND b.source_sha256=BINARY SHA2(m.body,256);
 END IF;
END//
DELIMITER ;

-- This initial product route covers Codex accounts with an existing reviewed export.
-- The other providers keep their existing contracts. No decision or permit is inferred from message text.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW bridge_reviewed_offer AS
 SELECT c.thread,c.message,c.provider,c.connection_id,c.project,c.policy_revision,c.source_sha256,
 c.export_sha256,c.preview,g.session_id,t.id AS task_id,t.attempt_no,t.lease_epoch,
 LEAST(c.deadline,g.valid_until,t.lease_expires_at) AS deadline,
 SHA2(JSON_ARRAY('manual-reviewed-v1',c.thread,c.message,c.connection_id,c.project,c.policy_revision,
 c.source_sha256,c.export_sha256,c.consent_digest,c.consent_revision,g.session_id,g.generation,
 g.canonical_generation,g.canonical_scope_epoch,t.id,t.attempt_no,t.lease_epoch,
 CAST(c.deadline AS CHAR),CAST(g.valid_until AS CHAR),CAST(t.lease_expires_at AS CHAR)),256) AS route_digest
 FROM owner_manager_pair_candidate c JOIN bridge_owner_input provenance ON provenance.message_id=c.message
  AND provenance.connection_id=c.connection_id AND provenance.source_sha=BINARY c.source_sha256
 JOIN bridge_work_session g ON g.connection_id=c.connection_id
  AND g.project_id=c.project AND g.thread_id=c.thread AND g.ended_at IS NULL AND g.valid_until>task_now()
 JOIN readiness_connection rc ON rc.connection_id=g.connection_id AND rc.agent_id=g.agent_id AND rc.generation=g.generation
 JOIN task t ON t.project_id=c.project AND t.thread_id=c.thread AND t.message_id=c.message AND t.assigned_agent_id=g.agent_id
 JOIN provider p ON p.id=t.recipient_provider_id AND p.provider_key=c.provider
 JOIN reviewed_codex_pair_setting enabled ON enabled.singleton=1 AND enabled.enabled=1
 JOIN owner_thread th ON th.id=c.thread
 LEFT JOIN owner_canonical_project_thread can ON can.thread_id=g.thread_id AND can.project_id=g.project_id AND can.owner_id=th.owner_id
 JOIN bridge_live_peer peer ON peer.session_id=g.session_id
 WHERE bridge_local_grant_live(g.session_id,g.connection_id,g.thread_id,g.project_id)
 AND IS_USED_LOCK(CONCAT('nexus.bridge.',CAST(peer.peer_incarnation AS CHAR)))=peer.peer_connection_id
 AND ((th.project_id=g.project_id AND g.canonical_generation IS NULL)
   OR (th.project_id IS NULL AND can.generation=g.canonical_generation AND can.scope_epoch=BINARY g.canonical_scope_epoch))
 AND t.created_by_agent_id IS NULL AND t.origin='owner' AND t.state IN ('claimed','in_progress')
 AND t.lease_login=BINARY CONCAT(g.login_name,'@localhost') AND t.lease_session=BINARY CAST(g.session_id AS CHAR)
 AND t.lease_expires_at>task_now() AND c.provider='codex' AND c.mode='subscription'
 AND c.method=BINARY 'chatgpt_device' AND c.export_sha256=BINARY SHA2(c.preview,256);

CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_bridge_history AS
 SELECT m.thread_id AS thread,m.id AS message,p.provider_key AS provider,g.connection_id,d.task_id,
 d.owner_decision AS digest,CASE WHEN d.answered_at IS NOT NULL THEN 'answered'
 WHEN d.acknowledged_at IS NOT NULL THEN 'bridge_received' ELSE 'bridge_queued' END AS state,d.answer AS reply
 FROM owner_console_messages m JOIN bridge_manual_delivery d ON d.message_id=m.id AND d.owner_decision IS NOT NULL
 JOIN bridge_work_session g ON g.session_id=d.session_id AND g.thread_id=m.thread_id
 JOIN manager_pair_target target ON target.message_id=m.id AND target.connection_id=g.connection_id
 JOIN provider p ON p.id=target.provider_id;
GRANT SELECT ON nexus.owner_bridge_history TO nexus_owner_console;
DELIMITER //
CREATE OR REPLACE PROCEDURE owner_bridge_offer(IN thr INT UNSIGNED,IN mid BIGINT UNSIGNED,IN cid CHAR(36))
SQL SECURITY DEFINER READS SQL DATA
BEGIN
 SELECT v.task_id,v.route_digest FROM bridge_reviewed_offer v
 WHERE v.thread=thr AND v.message=mid AND v.connection_id=BINARY cid;
END//
-- Called in the SAME owner transaction that inserts manager_pair_effect. No COMMIT here.
CREATE OR REPLACE PROCEDURE owner_bridge_commit(IN thr INT UNSIGNED,IN mid BIGINT UNSIGNED,IN cid CHAR(36),
 IN shown_route CHAR(64),IN base_decision CHAR(64),IN shown_decision CHAR(64))
SQL SECURITY DEFINER MODIFIES SQL DATA
BEGIN
 DECLARE sid UUID;
 DECLARE t_id,epoch BIGINT UNSIGNED;
 DECLARE n_attempt INT UNSIGNED;
 DECLARE sha_src,sha_safe CHAR(64) CHARACTER SET ascii;
 DECLARE safe_text TEXT CHARACTER SET utf8mb4;
 DECLARE deadline_value DATETIME(6);
 SELECT v.session_id,v.task_id,v.attempt_no,v.lease_epoch,v.source_sha256,v.preview,v.export_sha256,v.deadline
 INTO sid,t_id,n_attempt,epoch,sha_src,safe_text,sha_safe,deadline_value FROM bridge_reviewed_offer v JOIN manager_pair_effect effect
    ON effect.message_id=v.message AND effect.connection_id=v.connection_id AND effect.approval=BINARY shown_decision
 WHERE v.thread=thr AND v.message=mid AND v.connection_id=BINARY cid AND v.route_digest=BINARY shown_route
 AND shown_decision=BINARY SHA2(CONCAT('bridge-review-v1:',base_decision,':',shown_route),256) FOR UPDATE;
 IF sid IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='manual_bridge_changed'; END IF;
 INSERT INTO bridge_manual_delivery(session_id,message_id,task_id,attempt_no,lease_epoch,source_sha,export_text,
    export_sha,approval_ref,owner_decision,valid_until)
 VALUES(sid,mid,t_id,n_attempt,epoch,sha_src,safe_text,sha_safe,shown_route,shown_decision,deadline_value);
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.owner_bridge_offer TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_bridge_commit TO nexus_owner_console;

DELIMITER //
CREATE OR REPLACE TRIGGER bridge_session_identity BEFORE UPDATE ON bridge_work_session FOR EACH ROW
BEGIN
 IF NOT ((OLD.session_id,OLD.login_name,OLD.agent_id,OLD.connection_id,OLD.generation,OLD.project_id,OLD.thread_id,OLD.valid_until)
     = (NEW.session_id,NEW.login_name,NEW.agent_id,NEW.connection_id,NEW.generation,NEW.project_id,NEW.thread_id,NEW.valid_until))
    OR NOT (OLD.canonical_generation <=> NEW.canonical_generation)
    OR NOT (OLD.canonical_scope_epoch <=> NEW.canonical_scope_epoch)
    OR (OLD.ended_at IS NOT NULL AND NOT (NEW.ended_at<=>OLD.ended_at))
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bridge_session_immutable'; END IF;
END//

CREATE OR REPLACE TRIGGER bridge_delivery_identity BEFORE UPDATE ON bridge_manual_delivery FOR EACH ROW
BEGIN
 IF NOT ((OLD.session_id,OLD.position_id,OLD.message_id,OLD.task_id,OLD.attempt_no,OLD.lease_epoch,OLD.source_sha,OLD.approval_ref,OLD.valid_until)
     = (NEW.session_id,NEW.position_id,NEW.message_id,NEW.task_id,NEW.attempt_no,NEW.lease_epoch,NEW.source_sha,NEW.approval_ref,NEW.valid_until))
    OR NOT (OLD.owner_decision <=> NEW.owner_decision)
    OR NOT (BINARY OLD.export_text <=> BINARY NEW.export_text) OR NOT (BINARY OLD.export_sha <=> BINARY NEW.export_sha)
    OR (OLD.revoked_at IS NOT NULL AND NOT (NEW.revoked_at<=>OLD.revoked_at))
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bridge_approval_immutable'; END IF;
END//

-- InnoDB holds the route row lock until the approval writer commits. Allocating a cursor
-- by message_id, or by global AUTO_INCREMENT before commit, can skip a late approval.
CREATE OR REPLACE TRIGGER bridge_order_delivery BEFORE INSERT ON bridge_manual_delivery FOR EACH ROW
BEGIN
 UPDATE bridge_work_session SET last_position=last_position+1
 WHERE session_id=NEW.session_id AND ended_at IS NULL AND valid_until>task_now();
 IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bridge_unavailable'; END IF;
 SET NEW.position_id=(SELECT last_position FROM bridge_work_session WHERE session_id=NEW.session_id);
END//

-- Internal routines have no EXECUTE grant for the bridge. All callers hold the same
-- session row until commit, including the final ACK/reply comparison and write.
CREATE OR REPLACE PROCEDURE bridge_require_session(IN sid UUID, IN cid CHAR(36) CHARACTER SET ascii)
SQL SECURITY DEFINER
BEGIN
 DECLARE found_session UUID;
 DECLARE expected_generation,locked_generation,expected_owner,expected_project BIGINT UNSIGNED;
 DECLARE expected_thread INT UNSIGNED;
 DECLARE expected_epoch CHAR(36) CHARACTER SET ascii COLLATE ascii_bin;
 SELECT g.session_id,g.canonical_generation,g.canonical_scope_epoch,th.owner_id,pr.id,th.id
 INTO found_session,expected_generation,expected_epoch,expected_owner,expected_project,expected_thread
 FROM bridge_work_session g
 JOIN bridge_live_peer peer ON peer.session_id=g.session_id
   AND peer.peer_connection_id=CONNECTION_ID()
   AND IS_USED_LOCK(CONCAT('nexus.bridge.',CAST(peer.peer_incarnation AS CHAR)))=CONNECTION_ID()
 JOIN task_agent_binding b ON b.login_name=g.login_name AND b.agent_id=g.agent_id
 JOIN readiness_selected sel ON sel.agent_id=g.agent_id AND sel.connection_id=g.connection_id
 JOIN readiness_connection c ON c.connection_id=sel.connection_id AND c.agent_id=g.agent_id AND c.generation=g.generation
 JOIN agent a ON a.id=g.agent_id AND a.seat_id=c.seat_id AND a.is_active AND a.status='active'
 JOIN seat s ON s.id=c.seat_id AND s.is_active AND s.status='active'
 JOIN project pr ON pr.id=g.project_id AND pr.is_active AND pr.status='active'
 JOIN project_member pm ON pm.project_id=pr.id AND pm.agent_id=g.agent_id AND pm.is_active AND pm.member_role<>'observer'
 JOIN owner_thread th ON th.id=g.thread_id AND th.owner_id=pr.owner_person_id
   AND ((th.project_id=pr.id AND g.canonical_generation IS NULL)
        OR (th.project_id IS NULL AND g.canonical_generation IS NOT NULL))
 JOIN task_agent_scope ts ON ts.thread_id=th.id AND ts.agent_id=g.agent_id
 WHERE bridge_local_grant_live(g.session_id,g.connection_id,g.thread_id,g.project_id)
 AND g.session_id=sid AND g.connection_id=BINARY cid AND g.login_name=BINARY bridge_local_holder(g.session_id,g.connection_id,g.thread_id,g.project_id)
 AND g.ended_at IS NULL AND g.valid_until>task_now()
 AND b.valid_from<=task_now() AND (b.valid_to IS NULL OR b.valid_to>task_now())
 AND a.valid_from<=CURRENT_TIMESTAMP(3) AND (a.valid_to IS NULL OR a.valid_to>CURRENT_TIMESTAMP(3))
 AND s.valid_from<=CURRENT_TIMESTAMP(3) AND (s.valid_to IS NULL OR s.valid_to>CURRENT_TIMESTAMP(3))
 AND pr.valid_from<=CURRENT_TIMESTAMP(3) AND (pr.valid_to IS NULL OR pr.valid_to>CURRENT_TIMESTAMP(3))
 AND pm.valid_from<=CURRENT_TIMESTAMP(3) AND (pm.valid_to IS NULL OR pm.valid_to>CURRENT_TIMESTAMP(3))
 AND (pm.source<>'owner-manager-assignment' OR BINARY pm.source_ref=BINARY cid)
 LIMIT 1 FOR UPDATE;
 IF found_session IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bridge_unavailable'; END IF;
 IF expected_generation IS NOT NULL THEN
   -- Serialize the receipt with the 0061 rotation. The materialized view alone cannot lock the generation.
   SELECT generation INTO locked_generation FROM owner_canonical_project_thread_generation
   WHERE generation=expected_generation AND owner_id=expected_owner AND closed_at IS NULL FOR UPDATE;
   IF locked_generation IS NULL OR NOT EXISTS(
      SELECT 1 FROM owner_canonical_project_thread live WHERE live.owner_id=expected_owner
        AND live.project_id=expected_project AND live.thread_id=expected_thread
        AND live.generation=expected_generation AND live.scope_epoch=BINARY expected_epoch)
   THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bridge_unavailable'; END IF;
 END IF;
END//

CREATE OR REPLACE PROCEDURE bridge_require_message(IN sid UUID, IN mid BIGINT UNSIGNED,
 OUT seqno BIGINT UNSIGNED, OUT body_text TEXT CHARACTER SET utf8mb4)
SQL SECURITY DEFINER
BEGIN
 SELECT d.position_id,d.export_text INTO seqno,body_text FROM bridge_manual_delivery d
 JOIN bridge_work_session g ON g.session_id=d.session_id
 JOIN task t ON t.id=d.task_id AND t.project_id=g.project_id AND t.thread_id=g.thread_id
   AND t.message_id=d.message_id AND t.assigned_agent_id=g.agent_id AND t.origin='owner'
   AND t.created_by_agent_id IS NULL AND t.lease_epoch=d.lease_epoch AND t.attempt_no=d.attempt_no
   AND t.state IN ('claimed','in_progress') AND t.lease_login=BINARY CONCAT(g.login_name,'@localhost')
   AND t.lease_session=BINARY CAST(sid AS CHAR) AND t.lease_expires_at>task_now()
 JOIN owner_message m ON m.id=t.message_id AND m.thread_id=g.thread_id AND m.draft_provider_id IS NULL
 JOIN owner_message_recipient rec ON rec.message_id=m.id AND rec.provider_id=t.recipient_provider_id
 JOIN readiness_connection c ON c.connection_id=g.connection_id
 JOIN seat s ON s.id=c.seat_id AND s.provider_id=rec.provider_id
 WHERE d.session_id=sid AND d.message_id=mid AND d.revoked_at IS NULL AND d.valid_until>task_now()
 AND d.source_sha=BINARY SHA2(m.body,256) AND d.export_sha=BINARY SHA2(d.export_text,256)
 AND (d.owner_decision IS NULL OR EXISTS (SELECT 1 FROM bridge_reviewed_offer v WHERE v.session_id=d.session_id
    AND v.task_id=d.task_id AND v.message=d.message_id AND v.route_digest=BINARY d.approval_ref AND v.export_sha256=BINARY d.export_sha))
 AND NOT EXISTS(SELECT 1 FROM owner_message_upload u WHERE u.message_id=m.id FOR UPDATE)
 FOR UPDATE;
 IF seqno IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bridge_unavailable'; END IF;
END//

CREATE OR REPLACE PROCEDURE bridge_read(IN sid UUID, IN cid CHAR(36) CHARACTER SET ascii, IN after_pos BIGINT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE mid,seqno,high BIGINT UNSIGNED;
 DECLARE material TEXT CHARACTER SET utf8mb4;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 SET SESSION timestamp=DEFAULT; SET SESSION time_zone=DEFAULT;
 START TRANSACTION;
 CALL bridge_require_session(sid,cid);
 SELECT last_position INTO high FROM bridge_work_session WHERE session_id=sid;
 IF after_pos IS NULL OR after_pos>high OR (after_pos>0 AND NOT EXISTS(
    SELECT 1 FROM bridge_manual_delivery WHERE session_id=sid AND position_id=after_pos AND offered_at IS NOT NULL))
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bridge_cursor_invalid'; END IF;
 SELECT message_id INTO mid FROM bridge_manual_delivery
 WHERE session_id=sid AND position_id>after_pos AND revoked_at IS NULL AND valid_until>task_now()
 ORDER BY position_id LIMIT 1 FOR UPDATE;
 IF mid IS NOT NULL THEN
   CALL bridge_require_message(sid,mid,seqno,material);
   UPDATE bridge_manual_delivery SET offered_at=COALESCE(offered_at,task_now()) WHERE session_id=sid AND position_id=seqno;
 END IF;
 COMMIT;
 SELECT mid AS message_id,seqno AS position_id,material AS text WHERE mid IS NOT NULL;
END//

CREATE OR REPLACE PROCEDURE bridge_record_response(IN sid UUID,IN cid CHAR(36) CHARACTER SET ascii,
 IN mid BIGINT UNSIGNED,IN is_reply BOOL,IN reply_text TEXT CHARACTER SET utf8mb4)
SQL SECURITY DEFINER
BEGIN
 DECLARE seqno BIGINT UNSIGNED;
 DECLARE material,prior_answer TEXT CHARACTER SET utf8mb4;
 DECLARE seen,ack,answered DATETIME(6);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 SET SESSION timestamp=DEFAULT; SET SESSION time_zone=DEFAULT;
 START TRANSACTION;
 CALL bridge_require_session(sid,cid);
 CALL bridge_require_message(sid,mid,seqno,material);
 SELECT offered_at,acknowledged_at,answered_at,answer INTO seen,ack,answered,prior_answer
 FROM bridge_manual_delivery WHERE session_id=sid AND position_id=seqno FOR UPDATE;
 IF seen IS NULL OR (is_reply AND (ack IS NULL OR reply_text IS NULL OR CHAR_LENGTH(reply_text)>12000 OR CHAR_LENGTH(TRIM(reply_text))=0))
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bridge_unavailable'; END IF;
 IF is_reply THEN
   IF answered IS NULL THEN
     SET answered=task_now();
     UPDATE bridge_manual_delivery SET answer=reply_text,answered_at=answered WHERE session_id=sid AND position_id=seqno;
   ELSEIF NOT (BINARY prior_answer<=>BINARY reply_text) THEN
     SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bridge_reply_conflict';
   END IF;
 ELSEIF ack IS NULL THEN
   SET ack=task_now();
   UPDATE bridge_manual_delivery SET acknowledged_at=ack WHERE session_id=sid AND position_id=seqno;
 END IF;
 COMMIT;
 SELECT mid AS message_id,IF(is_reply,'answered','received') AS state,IF(is_reply,answered,ack) AS recorded_at;
END//

CREATE OR REPLACE PROCEDURE bridge_ack(IN mid BIGINT UNSIGNED, IN cid CHAR(36) CHARACTER SET ascii, IN sid UUID)
SQL SECURITY DEFINER CALL bridge_record_response(sid,cid,mid,FALSE,NULL)//
CREATE OR REPLACE PROCEDURE bridge_reply(IN mid BIGINT UNSIGNED, IN cid CHAR(36) CHARACTER SET ascii, IN sid UUID,
 IN reply_text TEXT CHARACTER SET utf8mb4)
SQL SECURITY DEFINER CALL bridge_record_response(sid,cid,mid,TRUE,reply_text)//
DELIMITER ;

-- Unit 0064: local registrar of the addressed-message worker (reviewed 5848d28a).
-- Private 0064 integration fragment. No account or grant is issued by this file.
USE nexus;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW bridge_claude_launch AS
SELECT DISTINCT l.lease_uuid AS sid,l.login_name,l.agent_id,l.connection_id,l.generation,
       p.id AS project_id,p.owner_person_id AS owner_id,t.id AS thread_id,
       v.generation AS canonical_generation,v.scope_epoch AS canonical_scope_epoch,
       LEAST(n.valid_until,COALESCE(l.seen_at,l.attached_at)+INTERVAL 8 HOUR) AS end_by,
       CONCAT('nbr.',LEFT(SHA2(CONCAT_WS('/',l.lease_uuid,p.owner_person_id,p.id,t.id,l.connection_id,
                     l.generation,l.epoch,n.account_pin,IFNULL(v.generation,0),IFNULL(v.scope_epoch,'')),256),60)) AS issuer_lock
FROM mcp_launch_lease l
JOIN mcp_terminal_account n ON n.connection_id=l.connection_id AND n.login_name=l.login_name
JOIN mcp_terminal_confirmed_project x ON x.connection_id=l.connection_id AND x.epoch=l.epoch AND x.manager_thread=l.thread_id
JOIN readiness_connection c ON c.connection_id=l.connection_id AND c.generation=l.generation
  AND c.seat_id=l.seat_id AND c.agent_id=l.agent_id
JOIN task_agent_binding b ON b.agent_id=l.agent_id AND b.login_name=l.login_name
JOIN project p ON p.id=x.project_id AND p.status='active' AND p.is_active
JOIN risk_console_binding own ON own.owner_id=p.owner_person_id
JOIN project_member m ON m.project_id=p.id AND m.agent_id=l.agent_id AND m.owner_person_id=p.owner_person_id
  AND m.source='owner-manager-assignment' AND m.created_by='owner-console' AND BINARY m.source_ref=BINARY c.connection_id
  AND m.member_role<>'observer' AND m.is_active
JOIN task_agent_scope sc ON sc.agent_id=l.agent_id
JOIN owner_thread t ON t.id=sc.thread_id AND t.owner_id=p.owner_person_id
LEFT JOIN owner_canonical_project_thread v ON t.project_id IS NULL AND v.thread_id=t.id AND v.project_id=p.id AND v.owner_id=p.owner_person_id
WHERE l.state='active' AND l.attached_at IS NOT NULL AND COALESCE(l.seen_at,l.attached_at) BETWEEN task_now()-INTERVAL 8 HOUR AND task_now()
  AND n.account_pin IS NOT NULL AND n.valid_until>task_now() AND l.ended_at IS NULL
  AND b.valid_from<=task_now() AND (b.valid_to IS NULL OR b.valid_to>task_now())
  AND m.valid_from<=SYSDATE(3) AND (m.valid_to IS NULL OR m.valid_to>SYSDATE(3))
  AND (t.project_id=p.id OR v.generation IS NOT NULL)
  AND mcp_lease_live(l.agent_id,l.connection_id,l.thread_id,l.epoch)
  AND NOT EXISTS(SELECT 1 FROM mcp_terminal_suspension z WHERE z.connection_id=l.connection_id)
  AND EXISTS(SELECT 1 FROM risk_console_latest WHERE accepted=1);

DELIMITER //
-- The private issuer keeps the DB connection open. Its closure invalidates every tool call even if
-- explicit retirement failed. Another Unix login acquiring the same lock cannot resurrect a grant.
-- Only directly provisioned bridge logins with precisely three procedure privileges qualify.
-- A return to a formerly nominated identity or project cannot revive the old receiver.
CREATE OR REPLACE TRIGGER bridge_account_retire AFTER UPDATE ON mcp_terminal_account FOR EACH ROW
BEGIN
 IF NOT (BINARY OLD.account_pin <=> BINARY NEW.account_pin) OR BINARY OLD.login_name<>BINARY NEW.login_name
    OR BINARY OLD.connection_id<>BINARY NEW.connection_id THEN
  UPDATE bridge_work_session SET ended_at=task_now() WHERE connection_id=OLD.connection_id AND ended_at IS NULL;
 ELSEIF NEW.valid_until<OLD.valid_until THEN
  UPDATE bridge_work_session SET ended_at=task_now()
   WHERE connection_id=OLD.connection_id AND ended_at IS NULL AND valid_until>NEW.valid_until;
 END IF;
END//
CREATE OR REPLACE TRIGGER bridge_account_removed AFTER DELETE ON mcp_terminal_account FOR EACH ROW
UPDATE bridge_work_session SET ended_at=task_now() WHERE connection_id=OLD.connection_id AND ended_at IS NULL//
CREATE OR REPLACE TRIGGER bridge_project_unconfirmed AFTER DELETE ON mcp_terminal_confirmed_project FOR EACH ROW
UPDATE bridge_work_session SET ended_at=task_now()
 WHERE connection_id=OLD.connection_id AND project_id=OLD.project_id AND ended_at IS NULL//

CREATE OR REPLACE FUNCTION bridge_minimal_principal(worker VARCHAR(80))
RETURNS BOOL NOT DETERMINISTIC READS SQL DATA SQL SECURITY DEFINER
RETURN EXISTS(SELECT 1 FROM mysql.global_priv u WHERE u.Host='localhost' AND BINARY u.User=BINARY worker
 AND JSON_VALUE(u.Priv,'$.plugin')='unix_socket' AND JSON_QUERY(u.Priv,'$.auth_or') IS NULL
 AND BINARY COALESCE(JSON_VALUE(u.Priv,'$.authentication_string'),'') IN (BINARY '',BINARY worker)
 AND COALESCE(JSON_VALUE(u.Priv,'$.account_locked'),0)=0 AND COALESCE(JSON_VALUE(u.Priv,'$.access'),0)=0)
 AND (SELECT COUNT(*) FROM mysql.global_priv WHERE BINARY User=BINARY worker)=1
 AND NOT EXISTS(SELECT 1 FROM mysql.db WHERE BINARY User=BINARY worker)
 AND NOT EXISTS(SELECT 1 FROM mysql.tables_priv WHERE BINARY User=BINARY worker)
 AND NOT EXISTS(SELECT 1 FROM mysql.columns_priv WHERE BINARY User=BINARY worker)
 AND NOT EXISTS(SELECT 1 FROM mysql.roles_mapping WHERE BINARY User=BINARY worker)
 AND NOT EXISTS(SELECT 1 FROM mysql.proxies_priv WHERE BINARY User=BINARY worker)
 AND (SELECT COUNT(*) FROM mysql.procs_priv WHERE BINARY User=BINARY worker)=IF(worker='nexus-bridge-registrar',1,3)
 AND (SELECT COUNT(*) FROM mysql.procs_priv WHERE BINARY User=BINARY worker AND Host='localhost'
      AND Db='nexus' AND Routine_type='PROCEDURE' AND Proc_priv='Execute'
      AND IF(worker='nexus-bridge-registrar',Routine_name='bridge_register_local',
             Routine_name IN ('bridge_read','bridge_ack','bridge_reply')))=IF(worker='nexus-bridge-registrar',1,3)//

CREATE OR REPLACE FUNCTION bridge_local_grant_live(sid_ UUID,cid_ CHAR(36),th_ INT UNSIGNED,proj_ BIGINT UNSIGNED)
RETURNS BOOL NOT DETERMINISTIC READS SQL DATA SQL SECURITY DEFINER
RETURN EXISTS(SELECT 1 FROM bridge_claude_launch a JOIN bridge_work_session g ON g.session_id=sid_ AND g.connection_id=a.connection_id AND g.generation=a.generation
 AND g.agent_id=a.agent_id AND BINARY g.login_name=BINARY a.login_name AND g.project_id=a.project_id AND g.thread_id=a.thread_id
 AND (g.canonical_generation<=>a.canonical_generation) AND (g.canonical_scope_epoch<=>a.canonical_scope_epoch)
 AND g.ended_at IS NULL AND g.valid_until>task_now() JOIN information_schema.PROCESSLIST ip
 ON ip.ID=IS_USED_LOCK(a.issuer_lock) AND BINARY ip.USER='nexus-bridge-registrar' AND ip.HOST='localhost' AND bridge_minimal_principal('nexus-bridge-registrar')
 JOIN bridge_live_peer bp ON bp.session_id=sid_
 AND IS_USED_LOCK(CONCAT('nexus.bridge.',CAST(bp.peer_incarnation AS CHAR)))=bp.peer_connection_id
 WHERE BINARY a.sid=BINARY CAST(sid_ AS CHAR) AND BINARY a.connection_id=BINARY cid_ AND a.thread_id=th_ AND a.project_id=proj_
 -- During a SQL SECURITY DEFINER call MariaDB's PROCESSLIST can show the definer on this
 -- very connection. USER() still identifies its original unix_socket client. For every other
 -- connection require the independent worker process-list row as before.
 AND ((bp.peer_connection_id=CONNECTION_ID() AND BINARY mcp_socket_login()=BINARY CONCAT('nxbridge-',a.agent_id)) OR
      EXISTS(SELECT 1 FROM information_schema.PROCESSLIST workerp WHERE workerp.ID=bp.peer_connection_id AND BINARY workerp.USER=BINARY CONCAT('nxbridge-',a.agent_id) AND workerp.HOST='localhost'))
 AND bridge_minimal_principal(CONCAT('nxbridge-',a.agent_id)))//

CREATE OR REPLACE FUNCTION bridge_local_holder(sid_ UUID,cid_ CHAR(36),th_ INT UNSIGNED,proj_ BIGINT UNSIGNED)
RETURNS VARCHAR(80) CHARACTER SET ascii NOT DETERMINISTIC READS SQL DATA SQL SECURITY DEFINER
RETURN (SELECT a.login_name FROM bridge_claude_launch a JOIN bridge_work_session g ON g.session_id=sid_ AND g.connection_id=a.connection_id AND g.generation=a.generation
 AND g.agent_id=a.agent_id AND BINARY g.login_name=BINARY a.login_name AND g.project_id=a.project_id AND g.thread_id=a.thread_id
 AND (g.canonical_generation<=>a.canonical_generation) AND (g.canonical_scope_epoch<=>a.canonical_scope_epoch)
 AND g.ended_at IS NULL AND g.valid_until>task_now() JOIN information_schema.PROCESSLIST ip
 ON ip.ID=IS_USED_LOCK(a.issuer_lock) AND BINARY ip.USER='nexus-bridge-registrar' AND ip.HOST='localhost' AND bridge_minimal_principal('nexus-bridge-registrar')
 JOIN bridge_live_peer bp ON bp.session_id=sid_ AND bp.peer_connection_id=CONNECTION_ID()
 AND IS_USED_LOCK(CONCAT('nexus.bridge.',CAST(bp.peer_incarnation AS CHAR)))=bp.peer_connection_id
 WHERE BINARY a.sid=BINARY CAST(sid_ AS CHAR) AND BINARY a.connection_id=BINARY cid_ AND a.thread_id=th_ AND a.project_id=proj_
 AND BINARY mcp_socket_login()=BINARY CONCAT('nxbridge-',a.agent_id)
 AND bridge_minimal_principal(CONCAT('nxbridge-',a.agent_id)))//

CREATE OR REPLACE PROCEDURE bridge_register_local(
 IN s UUID,IN c CHAR(36),IN gen BIGINT UNSIGNED,IN own BIGINT UNSIGNED,IN proj BIGINT UNSIGNED,IN th INT UNSIGNED,
 IN holder VARCHAR(80),IN worker VARCHAR(80),IN peer BIGINT UNSIGNED,IN inc UUID)
SQL SECURITY DEFINER
routine: BEGIN
 DECLARE a BIGINT UNSIGNED; DECLARE cg BIGINT UNSIGNED; DECLARE ce CHAR(36);
 DECLARE until_ DATETIME(6); DECLARE key_ VARCHAR(64); DECLARE taken BOOL DEFAULT FALSE;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; IF taken THEN DO RELEASE_LOCK(key_); END IF; RESIGNAL; END;
 SET SESSION timestamp=DEFAULT; SET SESSION time_zone=DEFAULT;
 IF NOT (BINARY mcp_socket_login()<=>BINARY 'nexus-bridge-registrar') OR worker IS NULL
 OR NOT bridge_minimal_principal('nexus-bridge-registrar') OR holder IS NULL OR BINARY holder=BINARY worker OR holder IN ('root','nexus-bridge-registrar') OR worker IN ('root','nexus-bridge-registrar') OR peer IS NULL OR inc IS NULL
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bridge_unavailable'; END IF;
 START TRANSACTION;
 SELECT src.agent_id,src.canonical_generation,src.canonical_scope_epoch,LEAST(src.end_by,task_now()+INTERVAL 5 MINUTE),src.issuer_lock
 INTO a,cg,ce,until_,key_ FROM bridge_claude_launch src
 JOIN information_schema.PROCESSLIST wp ON wp.ID=peer AND BINARY wp.USER=BINARY worker AND wp.HOST='localhost'
 JOIN mysql.global_priv u ON u.Host='localhost' AND BINARY u.User=BINARY worker
 WHERE BINARY src.sid=BINARY CAST(s AS CHAR) AND BINARY src.connection_id=BINARY c AND src.owner_id=own
 AND src.thread_id=th AND src.project_id=proj AND src.generation=gen AND BINARY src.login_name=BINARY holder
 AND BINARY worker=BINARY CONCAT('nxbridge-',src.agent_id) AND bridge_minimal_principal(worker)
 AND JSON_VALUE(u.Priv,'$.plugin')='unix_socket' AND JSON_QUERY(u.Priv,'$.auth_or') IS NULL
 AND BINARY COALESCE(JSON_VALUE(u.Priv,'$.authentication_string'),'') IN (BINARY '',BINARY worker)
 AND COALESCE(JSON_VALUE(u.Priv,'$.account_locked'),0)=0
 AND IS_USED_LOCK(CONCAT('nexus.bridge.',CAST(inc AS CHAR)))=wp.ID FOR UPDATE;
 IF a IS NULL OR IS_USED_LOCK(key_) IS NOT NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bridge_unavailable'; END IF;
 SET taken=GET_LOCK(key_,0);
 IF NOT (taken<=>1) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bridge_unavailable'; END IF;
 -- A fresh authorized launch may retire only this connection's former closed, expired,
 -- disconnected or superseded grant. Session UUIDs are never reused, including after a DB restart.
 UPDATE bridge_work_session g SET ended_at=task_now()
 WHERE g.connection_id=BINARY c AND g.session_id<>s AND g.ended_at IS NULL
 AND (g.valid_until<=task_now() OR NOT EXISTS(SELECT 1 FROM bridge_claude_launch oldsrc JOIN information_schema.PROCESSLIST oldp
    ON oldp.ID=IS_USED_LOCK(oldsrc.issuer_lock) AND BINARY oldp.USER='nexus-bridge-registrar' AND oldp.HOST='localhost'
    WHERE oldsrc.sid=BINARY CAST(g.session_id AS CHAR) AND oldsrc.thread_id=g.thread_id AND oldsrc.project_id=g.project_id)
 OR NOT EXISTS(SELECT 1 FROM bridge_live_peer lp WHERE lp.session_id=g.session_id
    AND IS_USED_LOCK(CONCAT('nexus.bridge.',CAST(lp.peer_incarnation AS CHAR)))=lp.peer_connection_id));
 INSERT INTO bridge_work_session(session_id,login_name,agent_id,connection_id,generation,project_id,thread_id,canonical_generation,canonical_scope_epoch,valid_until)
 VALUES(s,holder,a,c,gen,proj,th,cg,ce,until_);
 INSERT INTO bridge_live_peer VALUES(s,peer,inc);
 COMMIT;
END//
DELIMITER ;

-- Unit 0064: data classification of the bridge tables.
INSERT INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id)
SELECT d.tab,d.col,'T3','while_active',d.purpose,'0064'
FROM (SELECT 'bridge_work_session' AS tab,'' AS col,'local authenticated session assignment' AS purpose
      UNION ALL SELECT 'bridge_work_session','login_name','local worker identity'
      UNION ALL SELECT 'bridge_owner_input','','personal request origin and original recipient connection'
      UNION ALL SELECT 'bridge_live_peer','','volatile authenticated session channel'
      UNION ALL SELECT 'bridge_manual_delivery','','manually addressed owner communication and receipts'
      UNION ALL SELECT 'bridge_manual_delivery','source_sha','digest of owner content'
      UNION ALL SELECT 'bridge_manual_delivery','export_text','independently reviewed export text'
      UNION ALL SELECT 'bridge_manual_delivery','answer','scoped reply content') d
WHERE NOT EXISTS (SELECT 1 FROM data_class a WHERE a.table_name=d.tab AND a.column_name=d.col);
