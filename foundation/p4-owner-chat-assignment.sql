-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Unit 0057 candidate. A content policy and an explicitly enrolled worker are required.
USE nexus;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW p4_chat_assignment_scope AS
 SELECT t.id AS task_id,m.id AS message_id,first_thread.id AS thread_id,
        c.connection_id,c.generation,t.attempt_no,first_thread.owner_id,c.agent_id,acct.login_name,acct.account_pin,current_thread.epoch
 FROM owner_thread first_thread JOIN owner_console_threads visible ON visible.id=first_thread.id
 JOIN owner_message m ON m.thread_id=first_thread.id AND m.draft_provider_id IS NULL
 JOIN task t ON t.thread_id=m.thread_id AND t.message_id=m.id
 JOIN provider p ON p.id=t.recipient_provider_id AND p.provider_key='claude' AND p.is_active
 JOIN owner_message_recipient rec ON rec.message_id=m.id AND rec.provider_id=p.id
 JOIN owner_console_thread_members member ON member.thread_id=first_thread.id AND member.provider_key=p.provider_key
 JOIN task_agent_scope scoped ON scoped.agent_id=t.assigned_agent_id AND scoped.thread_id=first_thread.id
 JOIN owner_manager_identity ident ON ident.provider_id=p.id AND ident.agent_id=t.assigned_agent_id
 JOIN readiness_personal_slot slot ON slot.provider_id=p.id AND slot.agent_id=t.assigned_agent_id
 JOIN readiness_selected sel ON sel.agent_id=t.assigned_agent_id
 JOIN readiness_connection c ON c.connection_id=sel.connection_id AND c.agent_id=t.assigned_agent_id AND c.app_id=slot.app_id
 JOIN readiness_personal_seat seat ON seat.provider_id=p.id AND seat.seat_id=c.seat_id
    AND seat.access_mode=c.access_mode AND seat.access_method=c.access_method
 JOIN mcp_terminal_account acct ON acct.connection_id=c.connection_id
 JOIN owner_manager_thread_live current_thread ON current_thread.connection_id=c.connection_id AND current_thread.provider_key=p.provider_key
 JOIN owner_thread personal ON personal.id=current_thread.thread_id AND personal.owner_id=first_thread.owner_id
 JOIN owner_readiness_scope live ON live.connection_id=c.connection_id AND live.agent_id=t.assigned_agent_id AND live.thread_id=first_thread.id
 WHERE first_thread.thread_key='first' AND first_thread.project_id IS NULL
   AND t.origin='owner' AND t.project_id IS NULL AND t.created_by_agent_id IS NULL
   AND t.state IN ('assigned','notified','claimed','in_progress') AND task_recipient_allows(t.id,t.assigned_agent_id)
   AND c.access_mode='subscription' AND BINARY c.access_method='claude_manager_terminal'
   AND acct.account_pin IS NOT NULL
   AND acct.valid_until>task_now() AND NOT EXISTS(SELECT 1 FROM mcp_terminal_suspension z WHERE z.connection_id=c.connection_id)
   AND live.local_manager=1 AND live.authenticated=1 AND live.identity_ok=1
   AND live.measured_at BETWEEN UTC_TIMESTAMP(3)-INTERVAL live.fresh_seconds SECOND AND UTC_TIMESTAMP(3)
   AND live.received_at BETWEEN UTC_TIMESTAMP(3)-INTERVAL live.fresh_seconds SECOND AND UTC_TIMESTAMP(3)
   AND NOT EXISTS(SELECT 1 FROM owner_message_upload u WHERE u.message_id=m.id)
   AND EXISTS(SELECT 1 FROM risk_console_binding rb JOIN risk_console_latest rl ON BINARY rl.principal=BINARY rb.principal WHERE rb.owner_id=first_thread.owner_id AND rl.accepted=1)
   AND NOT EXISTS(SELECT 1 FROM owner_message_recipient recv JOIN provider rp ON rp.id=recv.provider_id
       WHERE recv.message_id=m.id AND (rp.provider_key NOT IN ('codex','grok','claude') OR NOT EXISTS(
           SELECT 1 FROM owner_console_thread_members allowed WHERE allowed.thread_id=m.thread_id AND allowed.provider_key=rp.provider_key)));
DELIMITER //
CREATE OR REPLACE PROCEDURE mcp_owner_chat_assignment(
 IN tid BIGINT UNSIGNED,IN thr INT UNSIGNED,IN mid BIGINT UNSIGNED,
 IN cid CHAR(36),IN gen BIGINT UNSIGNED,IN attempt INT UNSIGNED,IN observed_pin CHAR(64))
SQL SECURITY DEFINER READS SQL DATA
BEGIN
 DECLARE actor BIGINT UNSIGNED;
 DECLARE trust_level CHAR(2);
 SET SESSION time_zone=DEFAULT; SET SESSION timestamp=DEFAULT;
 CALL task_agent_identity(actor,trust_level);
 SELECT task_id,message_id,thread_id,connection_id,generation,attempt_no FROM p4_chat_assignment_scope s
 WHERE s.task_id=tid AND s.message_id=mid AND s.thread_id=thr AND s.connection_id=BINARY cid AND s.generation=gen AND s.attempt_no=attempt
   AND s.agent_id=actor AND s.login_name=BINARY mcp_socket_login() AND observed_pin REGEXP BINARY '^[0-9a-f]{64}$'
   AND s.account_pin=BINARY SHA2(CONCAT(s.connection_id,':',observed_pin),256);
END//
DELIMITER ;
-- Only a newly inserted explicitly addressed message can acquire an intake record.
-- This records origin at the authenticated HTTP boundary. It is not a content classification.
CREATE TABLE IF NOT EXISTS p4_owner_chat_intake (
 message_id BIGINT UNSIGNED PRIMARY KEY REFERENCES owner_message(id),
 thread_id INT UNSIGNED NOT NULL REFERENCES owner_thread(id),
 owner_id BIGINT UNSIGNED NOT NULL REFERENCES person(id),
 provider_id BIGINT UNSIGNED NOT NULL REFERENCES provider(id),
 agent_id BIGINT UNSIGNED NOT NULL REFERENCES agent(id),
 connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES readiness_connection(connection_id),
 generation BIGINT UNSIGNED NOT NULL,
 source_sha CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 notice_version VARCHAR(32) CHARACTER SET ascii NOT NULL,
 consent_seq BIGINT UNSIGNED NOT NULL REFERENCES risk_owner_decision(seq),
 recorded_at DATETIME(6) NOT NULL DEFAULT UTC_TIMESTAMP(6)
) ENGINE=InnoDB;
DELIMITER //
CREATE OR REPLACE TRIGGER p4_capture_owner_chat AFTER INSERT ON owner_message_recipient FOR EACH ROW
BEGIN
 IF @p4_direct_request IS NOT NULL AND @nexus_origin='console' THEN
   INSERT INTO p4_owner_chat_intake(message_id,thread_id,owner_id,provider_id,agent_id,connection_id,generation,source_sha,notice_version,consent_seq)
   SELECT m.id,t.id,t.owner_id,p.id,c.agent_id,c.connection_id,c.generation,SHA2(m.body,256),'owner-chat-v1',terms.seq
   FROM owner_message m JOIN owner_thread t ON t.id=m.thread_id AND t.thread_key='first' AND t.project_id IS NULL
   JOIN risk_console_binding b ON b.owner_id=t.owner_id AND BINARY b.principal=BINARY @nexus_actor
   JOIN risk_console_latest terms ON BINARY terms.principal=BINARY b.principal AND terms.accepted=1
   JOIN provider p ON p.id=NEW.provider_id AND p.provider_key='claude'
   JOIN owner_console_thread_members member ON member.thread_id=t.id AND member.provider_key=p.provider_key
   JOIN owner_manager_thread_live live ON live.provider_key=p.provider_key
   JOIN readiness_connection c ON c.connection_id=live.connection_id AND c.access_mode='subscription'
      AND BINARY c.access_method='claude_manager_terminal'
   JOIN owner_thread personal ON personal.id=live.thread_id AND personal.owner_id=t.owner_id
   WHERE m.id=NEW.message_id AND m.draft_provider_id IS NULL AND BINARY m.request_id=BINARY @p4_direct_request
     AND (SELECT COUNT(*) FROM owner_manager_thread_live same WHERE same.provider_key='claude')=1;
 END IF;
END//
DELIMITER ;
-- A channel for one enrolled personal CLI only. No project task-book operations are granted.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW p4_chat_member AS
 SELECT f.id AS thread_id,f.owner_id,p.id AS provider_id,c.agent_id,c.connection_id,c.generation,x.epoch,
        acct.login_name,acct.account_pin,acct.valid_until
 FROM owner_thread f JOIN owner_console_threads first_visible ON first_visible.id=f.id
 JOIN owner_console_thread_members m ON m.thread_id=f.id AND m.provider_key='claude'
 JOIN provider p ON p.provider_key=m.provider_key AND p.is_active
 JOIN owner_manager_identity ident ON ident.provider_id=p.id
 JOIN readiness_selected sel ON sel.agent_id=ident.agent_id
 JOIN readiness_connection c ON c.connection_id=sel.connection_id AND c.agent_id=ident.agent_id
 JOIN owner_manager_thread_live x ON x.connection_id=c.connection_id AND x.provider_key='claude'
 JOIN owner_thread pers ON pers.id=x.thread_id AND pers.owner_id=f.owner_id
 JOIN mcp_terminal_account acct ON acct.connection_id=c.connection_id AND acct.account_pin IS NOT NULL
 JOIN task_agent_binding osb ON osb.agent_id=c.agent_id AND osb.login_name=acct.login_name
 JOIN task_agent_scope scoped ON scoped.agent_id=c.agent_id AND scoped.thread_id=f.id
 JOIN owner_readiness_scope live ON live.connection_id=c.connection_id AND live.agent_id=c.agent_id AND live.thread_id=f.id
 WHERE f.project_id IS NULL AND f.thread_key='first' AND c.access_mode='subscription' AND BINARY c.access_method='claude_manager_terminal'
 AND acct.valid_until>task_now() AND osb.valid_from<=task_now() AND (osb.valid_to IS NULL OR osb.valid_to>task_now())
 AND live.local_manager=1 AND live.authenticated=1 AND live.identity_ok=1
 AND live.measured_at BETWEEN UTC_TIMESTAMP(3)-INTERVAL live.fresh_seconds SECOND AND UTC_TIMESTAMP(3)
 AND live.received_at BETWEEN UTC_TIMESTAMP(3)-INTERVAL live.fresh_seconds SECOND AND UTC_TIMESTAMP(3)
 AND EXISTS(SELECT 1 FROM risk_console_binding rb JOIN risk_console_latest rl ON BINARY rl.principal=BINARY rb.principal WHERE rb.owner_id=f.owner_id AND rl.accepted=1)
 AND NOT EXISTS(SELECT 1 FROM mcp_terminal_suspension z WHERE z.connection_id=c.connection_id);

CREATE TABLE IF NOT EXISTS p4_chat_session (
 connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY REFERENCES readiness_connection(connection_id),
 lease_sha CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
 thread_id INT UNSIGNED NOT NULL REFERENCES owner_thread(id),generation BIGINT UNSIGNED NOT NULL,epoch INT UNSIGNED NOT NULL,
 agent_id BIGINT UNSIGNED NOT NULL REFERENCES agent(id),login_name VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 account_pin CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 expires DATETIME(6) NOT NULL,attached_at DATETIME(6)
) ENGINE=InnoDB;
DELIMITER //
CREATE OR REPLACE PROCEDURE mcp_owner_chat_open(IN lease CHAR(36),IN observed_pin CHAR(64),IN expected_cid CHAR(36))
SQL SECURITY DEFINER MODIFIES SQL DATA
open_it: BEGIN
 DECLARE cid CHAR(36); DECLARE actor BIGINT UNSIGNED; DECLARE trust_level CHAR(2);
 DECLARE thr,ep INT UNSIGNED; DECLARE gen BIGINT UNSIGNED; DECLARE ending DATETIME(6);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 SET SESSION timestamp=DEFAULT; SET SESSION time_zone=DEFAULT;
 CALL task_agent_identity(actor,trust_level);
 IF NOT task_valid_uuid(lease) OR observed_pin IS NULL OR observed_pin NOT REGEXP BINARY '^[0-9a-f]{64}$' THEN LEAVE open_it; END IF;
 START TRANSACTION;
 SELECT connection_id,thread_id,generation,epoch,LEAST(valid_until,task_now()+INTERVAL 8 HOUR) INTO cid,thr,gen,ep,ending
 FROM p4_chat_member WHERE agent_id=actor AND login_name=BINARY mcp_socket_login()
   AND (expected_cid IS NULL OR connection_id=BINARY expected_cid)
   AND account_pin=BINARY SHA2(CONCAT(connection_id,':',observed_pin),256) FOR UPDATE;
 IF cid IS NULL THEN ROLLBACK; LEAVE open_it; END IF;
 DELETE FROM p4_chat_session WHERE connection_id=cid;
 INSERT INTO p4_chat_session VALUES(cid,SHA2(lease,256),thr,gen,ep,actor,mcp_socket_login(),SHA2(CONCAT(cid,':',observed_pin),256),ending,NULL);
 COMMIT;
 SELECT 2 AS protocol,thr AS thread_id,cid AS generation,ep AS epoch;
END//
DELIMITER ;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW p4_chat_live AS
 SELECT l.lease_sha,l.connection_id,l.generation,l.thread_id,l.epoch,l.agent_id,l.login_name,l.attached_at,m.account_pin,m.owner_id
 FROM p4_chat_session l JOIN p4_chat_member m ON m.connection_id=l.connection_id AND m.generation=l.generation
 AND m.thread_id=l.thread_id AND m.epoch=l.epoch AND m.agent_id=l.agent_id AND m.login_name=l.login_name AND m.account_pin=l.account_pin WHERE l.expires>task_now();

DELIMITER //
CREATE OR REPLACE PROCEDURE mcp_owner_chat_attach(IN lease CHAR(36),IN thr INT UNSIGNED,IN cid CHAR(36),IN ep INT UNSIGNED,IN observed_pin CHAR(64))
SQL SECURITY DEFINER MODIFIES SQL DATA
BEGIN
 DECLARE actor BIGINT UNSIGNED; DECLARE trust_level CHAR(2); DECLARE k CHAR(64);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 SET SESSION timestamp=DEFAULT; SET SESSION time_zone=DEFAULT; START TRANSACTION;
 CALL task_agent_identity(actor,trust_level);
 SELECT lease_sha INTO k FROM p4_chat_live WHERE lease_sha=BINARY SHA2(lease,256) AND login_name=BINARY mcp_socket_login() AND agent_id=actor
   AND thread_id=thr AND connection_id=BINARY cid AND epoch=ep AND observed_pin REGEXP BINARY '^[0-9a-f]{64}$'
   AND account_pin=BINARY SHA2(CONCAT(connection_id,':',observed_pin),256) FOR UPDATE;
 IF k IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_revoked'; END IF;
 UPDATE p4_chat_session SET attached_at=COALESCE(attached_at,task_now()) WHERE lease_sha=k;
 COMMIT;
 SELECT thr AS thread_id,cid AS generation,ep AS epoch;
END//
CREATE OR REPLACE PROCEDURE mcp_owner_chat_close(IN lease CHAR(36))
SQL SECURITY DEFINER MODIFIES SQL DATA
BEGIN
 UPDATE p4_chat_session SET expires=UTC_TIMESTAMP(6),attached_at=NULL
 WHERE lease_sha=BINARY SHA2(lease,256) AND login_name=BINARY mcp_socket_login();
END//
CREATE OR REPLACE PROCEDURE owner_p4_terminal_address(IN thr INT UNSIGNED)
SQL SECURITY DEFINER READS SQL DATA
BEGIN
 SELECT MIN(connection_id) AS connection_id FROM p4_chat_live
 WHERE thread_id=thr AND attached_at IS NOT NULL HAVING COUNT(*)=1;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.owner_p4_terminal_address TO nexus_owner_console;
-- Release integration point for the effective content boundary. Empty until reviewed.
-- The writer or the browser cannot select this verdict or supply an export body.
-- This placeholder exposes no rows or new publisher authority. The architecture owner
-- integrates the accepted server-side content policy here; no classification is inferred.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW p4_chat_content_permit AS
 SELECT i.message_id,i.source_sha,m.body AS export_text,i.source_sha AS export_sha
 FROM p4_owner_chat_intake i JOIN owner_message m ON m.id=i.message_id WHERE FALSE;
CREATE TABLE IF NOT EXISTS p4_chat_receipt (
 task_id BIGINT UNSIGNED PRIMARY KEY REFERENCES task(id),message_id BIGINT UNSIGNED NOT NULL REFERENCES p4_owner_chat_intake(message_id),
 lease_sha CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,receipt_sha CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 attempt_no INT UNSIGNED NOT NULL,export_sha CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 issued_at DATETIME(6) NOT NULL,received_at DATETIME(6),answered_at DATETIME(6),reply TEXT CHARACTER SET utf8mb4,
 UNIQUE(message_id),CHECK((reply IS NULL)=(answered_at IS NULL))
) ENGINE=InnoDB;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW p4_chat_work AS
 SELECT s.task_id,s.message_id,s.thread_id,s.connection_id,s.attempt_no,s.agent_id,s.account_pin,l.login_name,l.lease_sha,
        allowed.export_text,allowed.export_sha
 FROM p4_chat_assignment_scope s JOIN p4_owner_chat_intake i ON i.message_id=s.message_id AND i.thread_id=s.thread_id
   AND i.owner_id=s.owner_id AND i.agent_id=s.agent_id AND i.connection_id=s.connection_id AND i.generation=s.generation
 JOIN owner_message m ON m.id=i.message_id AND i.source_sha=BINARY SHA2(m.body,256)
 JOIN risk_console_latest terms ON terms.seq=i.consent_seq AND terms.accepted=1
 JOIN p4_chat_live l ON l.connection_id=s.connection_id AND l.agent_id=s.agent_id AND l.thread_id=s.thread_id
   AND l.generation=s.generation AND l.epoch=s.epoch AND l.login_name=s.login_name AND l.attached_at IS NOT NULL
 JOIN p4_chat_content_permit allowed ON allowed.message_id=i.message_id AND allowed.source_sha=i.source_sha
   AND allowed.export_sha=BINARY SHA2(allowed.export_text,256)
 WHERE NOT EXISTS(SELECT 1 FROM task ambiguous WHERE ambiguous.message_id=s.message_id AND ambiguous.recipient_provider_id=i.provider_id
   AND ambiguous.assigned_agent_id=s.agent_id AND ambiguous.id<>s.task_id AND ambiguous.state IN ('assigned','notified','claimed','in_progress'));
DELIMITER //
CREATE OR REPLACE PROCEDURE mcp_owner_chat_next(IN lease CHAR(36),IN pin CHAR(64))
SQL SECURITY DEFINER READS SQL DATA
BEGIN
 DECLARE actor BIGINT UNSIGNED; DECLARE level_name CHAR(2);
 SET SESSION timestamp=DEFAULT; SET SESSION time_zone=DEFAULT; CALL task_agent_identity(actor,level_name);
 SELECT w.task_id,w.message_id,w.thread_id FROM p4_chat_work w LEFT JOIN p4_chat_receipt r ON r.message_id=w.message_id
 WHERE r.message_id IS NULL AND w.lease_sha=BINARY SHA2(lease,256) AND w.login_name=BINARY mcp_socket_login() AND w.agent_id=actor
 AND pin REGEXP BINARY '^[0-9a-f]{64}$' AND w.account_pin=BINARY SHA2(CONCAT(w.connection_id,':',pin),256)
 ORDER BY w.task_id LIMIT 1;
END//
CREATE OR REPLACE PROCEDURE mcp_owner_chat_pickup(IN lease CHAR(36),IN pin CHAR(64),IN tid BIGINT UNSIGNED)
SQL SECURITY DEFINER MODIFIES SQL DATA
BEGIN
 DECLARE actor,mid BIGINT UNSIGNED; DECLARE level_name CHAR(2); DECLARE attempt INT UNSIGNED;
 DECLARE material TEXT CHARACTER SET utf8mb4; DECLARE proof,output_hash CHAR(64);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 SET SESSION timestamp=DEFAULT; SET SESSION time_zone=DEFAULT; START TRANSACTION; CALL task_agent_identity(actor,level_name);
 SELECT message_id,attempt_no,export_text,export_sha INTO mid,attempt,material,output_hash FROM p4_chat_work
 WHERE task_id=tid AND lease_sha=BINARY SHA2(lease,256) AND login_name=BINARY mcp_socket_login() AND agent_id=actor
 AND pin REGEXP BINARY '^[0-9a-f]{64}$' AND account_pin=BINARY SHA2(CONCAT(connection_id,':',pin),256) FOR UPDATE;
 IF material IS NULL OR EXISTS(SELECT 1 FROM p4_chat_receipt WHERE message_id=mid)
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='pickup_unavailable'; END IF;
 SET proof=HEX(RANDOM_BYTES(32));
 INSERT INTO p4_chat_receipt(task_id,message_id,lease_sha,receipt_sha,attempt_no,export_sha,issued_at)
 VALUES(tid,mid,SHA2(lease,256),SHA2(proof,256),attempt,output_hash,task_now());
 COMMIT;
 SELECT tid AS task_id,material AS safe_text,output_hash AS safe_sha256,proof AS receipt;
END//
CREATE OR REPLACE PROCEDURE mcp_owner_chat_reply(IN lease CHAR(36),IN pin CHAR(64),IN tid BIGINT UNSIGNED,IN proof VARCHAR(128),IN answer TEXT CHARACTER SET utf8mb4)
SQL SECURITY DEFINER MODIFIES SQL DATA
BEGIN
 DECLARE actor,mid BIGINT UNSIGNED; DECLARE level_name CHAR(2); DECLARE prior TEXT CHARACTER SET utf8mb4;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 SET SESSION timestamp=DEFAULT; SET SESSION time_zone=DEFAULT; START TRANSACTION; CALL task_agent_identity(actor,level_name);
 SELECT r.message_id,r.reply INTO mid,prior FROM p4_chat_receipt r JOIN p4_chat_work w ON w.task_id=r.task_id AND w.message_id=r.message_id
 AND w.attempt_no=r.attempt_no AND w.export_sha=r.export_sha AND w.lease_sha=r.lease_sha
 WHERE r.task_id=tid AND r.receipt_sha=BINARY SHA2(proof,256) AND CHAR_LENGTH(proof)=64 AND w.lease_sha=BINARY SHA2(lease,256)
 AND w.login_name=BINARY mcp_socket_login() AND w.agent_id=actor
 AND pin REGEXP BINARY '^[0-9a-f]{64}$' AND w.account_pin=BINARY SHA2(CONCAT(w.connection_id,':',pin),256) FOR UPDATE;
 IF mid IS NULL OR (answer IS NOT NULL AND (CHAR_LENGTH(answer) NOT BETWEEN 1 AND 4000 OR answer NOT REGEXP '[^[:space:]]'))
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='reply_unavailable'; END IF;
 IF answer IS NOT NULL AND prior IS NOT NULL AND BINARY prior<>BINARY answer THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='reply_conflict'; END IF;
 UPDATE p4_chat_receipt SET received_at=COALESCE(received_at,task_now()),
    answered_at=IF(answer IS NULL,answered_at,COALESCE(answered_at,task_now())),reply=COALESCE(reply,answer) WHERE task_id=tid;
 COMMIT;
 SELECT tid AS task_id,IF(answer IS NULL,'received','answered') AS state;
END//
CREATE OR REPLACE PROCEDURE owner_p4_chat_history(IN thr INT UNSIGNED,IN mid BIGINT UNSIGNED)
SQL SECURITY DEFINER READS SQL DATA
BEGIN
 SELECT r.task_id,i.connection_id,CASE WHEN r.reply IS NOT NULL THEN 'answered' WHEN r.received_at IS NOT NULL THEN 'ceo_picked_up' ELSE 'ceo_issued' END AS state,r.reply
 FROM owner_console_messages visible JOIN p4_owner_chat_intake i ON i.message_id=visible.id AND i.thread_id=visible.thread_id
 JOIN p4_chat_receipt r ON r.message_id=i.message_id WHERE visible.thread_id=thr AND visible.id=mid;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.owner_p4_chat_history TO nexus_owner_console;
