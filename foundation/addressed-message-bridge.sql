-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Unnumbered candidate. No accounts, grants, message permits or session registrations are created.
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
 WHERE g.session_id=sid AND g.connection_id=BINARY cid AND g.login_name=BINARY mcp_socket_login()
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
 SELECT d.position_id,m.body INTO seqno,body_text FROM bridge_manual_delivery d
 JOIN bridge_work_session g ON g.session_id=d.session_id
 JOIN task t ON t.id=d.task_id AND t.project_id=g.project_id AND t.thread_id=g.thread_id
   AND t.message_id=d.message_id AND t.assigned_agent_id=g.agent_id AND t.origin='owner'
   AND t.created_by_agent_id IS NULL AND t.lease_epoch=d.lease_epoch AND t.attempt_no=d.attempt_no
   AND t.state IN ('claimed','in_progress') AND t.lease_login=BINARY USER()
   AND t.lease_session=BINARY CAST(sid AS CHAR) AND t.lease_expires_at>task_now()
 JOIN owner_message m ON m.id=t.message_id AND m.thread_id=g.thread_id AND m.draft_provider_id IS NULL
 JOIN owner_message_recipient rec ON rec.message_id=m.id AND rec.provider_id=t.recipient_provider_id
 JOIN readiness_connection c ON c.connection_id=g.connection_id
 JOIN seat s ON s.id=c.seat_id AND s.provider_id=rec.provider_id
 WHERE d.session_id=sid AND d.message_id=mid AND d.revoked_at IS NULL AND d.valid_until>task_now()
 AND d.source_sha=BINARY SHA2(m.body,256)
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

-- Unit 0064: data classification of the bridge tables.
INSERT INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id)
SELECT d.tab,d.col,'T3','while_active',d.purpose,'0064'
FROM (SELECT 'bridge_work_session' AS tab,'' AS col,'local authenticated session assignment' AS purpose
      UNION ALL SELECT 'bridge_work_session','login_name','local worker identity'
      UNION ALL SELECT 'bridge_live_peer','','volatile authenticated session channel'
      UNION ALL SELECT 'bridge_manual_delivery','','manually addressed owner communication and receipts'
      UNION ALL SELECT 'bridge_manual_delivery','source_sha','digest of owner content'
      UNION ALL SELECT 'bridge_manual_delivery','answer','scoped reply content') d
WHERE NOT EXISTS (SELECT 1 FROM data_class a WHERE a.table_name=d.tab AND a.column_name=d.col);
