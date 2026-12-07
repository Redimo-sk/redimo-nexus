-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Disabled until independently provisioned. Empty on installation. No worker or publisher login is granted.
USE nexus;
CREATE TABLE IF NOT EXISTS ceo_text_authority (
 id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY CHECK(id REGEXP '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'),
 project BIGINT UNSIGNED NOT NULL REFERENCES project(id),
 connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES readiness_connection(connection_id),
 issuer VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 policy_revision VARCHAR(96) CHARACTER SET ascii COLLATE ascii_bin NOT NULL CHECK(CHAR_LENGTH(TRIM(policy_revision))>0),
 policy_sha CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL CHECK(policy_sha REGEXP '^[0-9a-f]{64}$'),
 starts DATETIME(6) NOT NULL, expires DATETIME(6) NOT NULL, revoked_at DATETIME(6),
 CHECK(starts<expires), KEY scope(project,connection_id)
) ENGINE=InnoDB;
DELIMITER //
CREATE OR REPLACE TRIGGER ceo_text_authority_revoke BEFORE UPDATE ON ceo_text_authority FOR EACH ROW
BEGIN
 IF OLD.revoked_at IS NOT NULL OR NEW.revoked_at IS NULL OR NOT (
 BINARY OLD.id=BINARY NEW.id AND OLD.project=NEW.project AND BINARY OLD.connection_id=BINARY NEW.connection_id
 AND BINARY OLD.issuer=BINARY NEW.issuer AND BINARY OLD.policy_revision=BINARY NEW.policy_revision
 AND BINARY OLD.policy_sha=BINARY NEW.policy_sha AND OLD.starts=NEW.starts AND OLD.expires=NEW.expires)
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='immutable_authority'; END IF;
END//
DELIMITER ;
CREATE TABLE IF NOT EXISTS ceo_text_assessment (
 task_id BIGINT UNSIGNED PRIMARY KEY REFERENCES task(id),
 authority_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES ceo_text_authority(id),
 message_id BIGINT UNSIGNED NOT NULL REFERENCES owner_message(id),
 thread_id INT UNSIGNED NOT NULL REFERENCES owner_thread(id),
 generation BIGINT UNSIGNED NOT NULL, attempt_no INT UNSIGNED NOT NULL, scope_epoch CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 source_sha CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 safe_text TEXT CHARACTER SET utf8mb4, safe_sha CHAR(64) CHARACTER SET ascii COLLATE ascii_bin,
 origin_class ENUM('ceo_own','mixed','client','third_party','unknown') NOT NULL,
 context_class ENUM('owner_manager_chat','unknown') NOT NULL,
 decision ENUM('allow','withheld') NOT NULL,
 measured DATETIME(6) NOT NULL, expires DATETIME(6) NOT NULL,
 approved CHAR(64) CHARACTER SET ascii COLLATE ascii_bin, collected_at DATETIME(6),
 CHECK((safe_text IS NULL)=(safe_sha IS NULL)), CHECK(measured<expires)
) ENGINE=InnoDB;

CREATE OR REPLACE SQL SECURITY DEFINER VIEW ceo_text_scope AS
 SELECT t.id AS task_id,m.id AS message_id,first_thread.id AS thread_id,scope.project_id AS project,
     b.connection_id,c.generation,b.scope_epoch,t.attempt_no,t.assigned_agent_id AS agent,
     l.lease_uuid,m.submitted_at,SHA2(m.body,256) AS source_sha,
     auth.id AS authority_id,auth.issuer,auth.policy_revision,auth.policy_sha,auth.starts,
     LEAST(auth.expires,scope.valid_until,b.scope_deadline,pol.valid_until) AS deadline
 FROM owner_thread first_thread JOIN owner_console_threads visible ON visible.id=first_thread.id
 JOIN owner_message m ON m.thread_id=first_thread.id
 JOIN manager_pair_target b ON b.message_id=m.id
 JOIN provider prov ON prov.id=b.provider_id AND prov.provider_key='claude'
 JOIN owner_message_recipient rec ON rec.message_id=m.id AND rec.provider_id=prov.id
 JOIN manager_pair_scope scope ON scope.thread_id=m.thread_id AND scope.scope_epoch=b.scope_epoch AND scope.project_id=b.project_id
 JOIN manager_export_policy pol ON pol.project_id=scope.project_id AND pol.revision=scope.policy_revision AND pol.revision=b.policy_revision
 JOIN project pr ON pr.id=pol.project_id AND pr.owner_person_id=first_thread.owner_id AND pr.is_active AND pr.status='active'
 JOIN task t ON t.message_id=m.id AND t.thread_id=m.thread_id AND t.recipient_provider_id=prov.id
 JOIN task_agent_scope ts ON ts.agent_id=t.assigned_agent_id AND ts.thread_id=m.thread_id
 JOIN readiness_connection c ON c.connection_id=b.connection_id AND c.agent_id=t.assigned_agent_id
     AND c.access_mode='subscription' AND c.access_method='claude_manager_terminal'
 JOIN owner_first_terminal_address address ON address.thread_id=m.thread_id AND address.connection_id=c.connection_id
 JOIN manager_first_pickup_lease l ON l.thread=m.thread_id AND l.project=scope.project_id
     AND l.connection_id=c.connection_id AND l.agent_id=c.agent_id AND l.manager_thread=b.manager_thread
 JOIN mcp_terminal_confirmed_project confirmed ON confirmed.connection_id=c.connection_id AND confirmed.project_id=scope.project_id
     AND confirmed.manager_thread=b.manager_thread
 JOIN owner_readiness_scope live ON live.connection_id=c.connection_id AND live.thread_id=m.thread_id AND live.agent_id=c.agent_id
     AND live.identity_ok=1 AND live.authenticated=1 AND live.local_manager=1
     AND live.measured_at BETWEEN UTC_TIMESTAMP(3)-INTERVAL live.fresh_seconds SECOND AND UTC_TIMESTAMP(3)
     AND live.received_at BETWEEN UTC_TIMESTAMP(3)-INTERVAL live.fresh_seconds SECOND AND UTC_TIMESTAMP(3)
 JOIN team_pilot_setting pilot ON pilot.mode='claude' AND pilot.enabled=1
 JOIN ceo_text_authority auth ON auth.project=scope.project_id AND auth.connection_id=c.connection_id AND auth.policy_revision=pol.revision
 JOIN manager_export_reporter_scope publisher ON publisher.project_id=auth.project AND publisher.connection_id=c.connection_id
     AND BINARY publisher.db_login=BINARY auth.issuer
 WHERE first_thread.thread_key='first' AND first_thread.project_id IS NULL AND m.draft_provider_id IS NULL
 AND t.state IN ('assigned','notified','claimed','in_progress') AND task_recipient_allows(t.id,c.agent_id)
 AND pr.valid_from<=CURRENT_TIMESTAMP(6) AND (pr.valid_to IS NULL OR pr.valid_to>CURRENT_TIMESTAMP(6))
 AND b.source_sha256=BINARY SHA2(m.body,256)
 AND b.source_sha256<>'0fede21970b822506b9a72aecf000abd7141dfbb903f7e60c2bdccdd370122fa'
 AND NOT EXISTS(SELECT 1 FROM owner_message_upload u WHERE u.message_id=m.id)
 AND (SELECT COUNT(*) FROM owner_message_recipient all_rec WHERE all_rec.message_id=m.id) BETWEEN 1 AND 3
 AND auth.revoked_at IS NULL AND auth.starts<=UTC_TIMESTAMP(6)
 AND LEAST(auth.expires,scope.valid_until,b.scope_deadline,pol.valid_until)>UTC_TIMESTAMP(6)
 AND NOT EXISTS (SELECT 1 FROM ceo_text_authority a WHERE a.project=auth.project AND a.connection_id=c.connection_id
     AND a.id<>auth.id AND a.revoked_at IS NULL AND a.starts<=UTC_TIMESTAMP(6) AND a.expires>UTC_TIMESTAMP(6))
 AND NOT EXISTS(SELECT 1 FROM task_agent_binding w WHERE BINARY w.login_name=BINARY auth.issuer AND w.valid_from<=TIMESTAMPADD(MICROSECOND,CAST(UNIX_TIMESTAMP(SYSDATE(6))*1000000 AS SIGNED),'1970-01-01 00:00:00')
     AND (w.valid_to IS NULL OR w.valid_to>TIMESTAMPADD(MICROSECOND,CAST(UNIX_TIMESTAMP(SYSDATE(6))*1000000 AS SIGNED),'1970-01-01 00:00:00')))
 AND NOT EXISTS(SELECT 1 FROM risk_console_binding actor WHERE BINARY SUBSTRING_INDEX(actor.principal,':',-1)=BINARY auth.issuer);

CREATE TABLE IF NOT EXISTS ceo_text_reader (
 task_id BIGINT UNSIGNED PRIMARY KEY REFERENCES ceo_text_assessment(task_id),
 lease_uuid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 agent_id BIGINT UNSIGNED NOT NULL REFERENCES agent(id),
 approval CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 receipt_sha CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL, received_at DATETIME(6),
 reply TEXT CHARACTER SET utf8mb4, answered_at DATETIME(6),
 CHECK ((reply IS NULL)=(answered_at IS NULL))
) ENGINE=InnoDB;

CREATE OR REPLACE SQL SECURITY DEFINER VIEW ceo_text_authorized AS
 SELECT s.task_id,s.message_id AS message,s.thread_id AS thread,s.project,s.connection_id,s.policy_revision,
 s.agent,s.lease_uuid,a.collected_at,a.safe_text AS preview,a.safe_sha,a.approved,consent.digest AS terms,
 SHA2(JSON_ARRAY('ceo-own-v1',s.task_id,s.message_id,s.thread_id,s.project,s.connection_id,s.generation,s.attempt_no,
 s.lease_uuid,s.scope_epoch,s.authority_id,s.issuer,s.policy_revision,s.policy_sha,a.source_sha,a.safe_sha,
 a.measured,a.expires,consent.seq,consent.digest),256) AS approval
 FROM ceo_text_scope s JOIN ceo_text_assessment a ON a.task_id=s.task_id AND a.authority_id=s.authority_id
 AND a.message_id=s.message_id AND a.thread_id=s.thread_id AND a.generation=s.generation AND a.attempt_no=s.attempt_no
 AND a.scope_epoch=s.scope_epoch AND a.source_sha=BINARY s.source_sha
 JOIN risk_console_latest consent ON consent.accepted=1
 WHERE a.origin_class='ceo_own' AND a.context_class='owner_manager_chat' AND a.decision='allow'
 AND a.safe_text IS NOT NULL AND BINARY SHA2(a.safe_text,256)=a.safe_sha
 AND a.expires<=s.deadline AND a.expires>UTC_TIMESTAMP(6);
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_ceo_text_offer AS
 SELECT * FROM ceo_text_authorized WHERE collected_at IS NULL;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_ceo_text_status AS
 SELECT task_id,message,thread,connection_id,terms,IF(approved=BINARY approval,'ceo_approved','ceo_review') AS state
 FROM owner_ceo_text_offer
 UNION ALL SELECT a.task_id,m.id,m.thread_id,auth.connection_id,NULL,'ceo_picked_up' FROM ceo_text_assessment a
 JOIN ceo_text_authority auth ON auth.id=a.authority_id JOIN owner_console_messages m ON m.id=a.message_id
 WHERE a.collected_at IS NOT NULL;
DELIMITER //
CREATE OR REPLACE PROCEDURE owner_read_ceo_offer(IN tid BIGINT UNSIGNED,IN cid CHAR(36),IN term_digest CHAR(64))
SQL SECURITY DEFINER READS SQL DATA
BEGIN
 SELECT task_id,thread,message,connection_id,project,policy_revision,preview,approval
 FROM owner_ceo_text_offer WHERE task_id=tid AND connection_id=BINARY cid AND terms=BINARY term_digest;
END//
CREATE OR REPLACE PROCEDURE owner_read_ceo_status(IN thr INT UNSIGNED, IN mid BIGINT UNSIGNED, IN term_digest CHAR(64))
SQL SECURITY DEFINER READS SQL DATA
BEGIN
 SELECT s.task_id,s.connection_id,CASE WHEN r.reply IS NOT NULL THEN 'answered' WHEN s.state='ceo_picked_up' AND r.received_at IS NULL THEN 'ceo_issued' ELSE s.state END AS state,r.reply
 FROM owner_ceo_text_status s LEFT JOIN ceo_text_reader r ON r.task_id=s.task_id AND s.state='ceo_picked_up'
 WHERE s.thread=thr AND s.message=mid AND (s.terms=BINARY term_digest OR s.state='ceo_picked_up') ORDER BY s.task_id;
END//
CREATE OR REPLACE PROCEDURE dlp_assess_ceo_text(IN authority CHAR(36),IN revision_id VARCHAR(96),IN policy_hash CHAR(64),
 IN project_id BIGINT UNSIGNED,IN cid CHAR(36),IN version_id BIGINT UNSIGNED,IN tid BIGINT UNSIGNED,
 IN expected_attempt INT UNSIGNED,IN expected_scope CHAR(36),IN mid BIGINT UNSIGNED,IN thr INT UNSIGNED,IN source_hash CHAR(64),IN origin_class VARCHAR(80),
 IN context_class VARCHAR(80),IN verdict VARCHAR(32),IN output_text TEXT CHARACTER SET utf8mb4,IN output_hash CHAR(64),
 IN measured_at DATETIME(6),IN expires_at DATETIME(6))
SQL SECURITY DEFINER
BEGIN
 DECLARE attempt INT UNSIGNED; DECLARE epoch_id CHAR(36); DECLARE accept_text BOOLEAN;
 DECLARE previous DATETIME(6); DECLARE used_at DATETIME(6);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 SET SESSION time_zone=DEFAULT; SET SESSION timestamp=DEFAULT;
 START TRANSACTION;
 CALL team_pilot_require('claude');
 SELECT s.attempt_no,s.scope_epoch INTO attempt,epoch_id FROM ceo_text_scope s
 WHERE s.task_id=tid AND s.message_id=mid AND s.thread_id=thr AND s.authority_id=BINARY authority
 AND s.attempt_no=expected_attempt AND s.scope_epoch=BINARY expected_scope
 AND s.project=project_id AND s.connection_id=BINARY cid AND s.generation=version_id AND s.source_sha=BINARY source_hash
 AND s.issuer=BINARY mcp_socket_login() AND s.policy_revision=BINARY revision_id AND s.policy_sha=BINARY policy_hash
 AND measured_at BETWEEN GREATEST(s.starts,s.submitted_at,task_now()-INTERVAL 5 MINUTE) AND task_now()
 AND expires_at>UTC_TIMESTAMP(6) AND expires_at<=LEAST(s.deadline,measured_at+INTERVAL 15 MINUTE) FOR UPDATE;
 IF attempt IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='assessment_unavailable'; END IF;
 SET accept_text=(BINARY origin_class<=>BINARY 'ceo_own') AND (BINARY context_class<=>BINARY 'owner_manager_chat')
    AND (BINARY verdict<=>BINARY 'allow') AND output_text IS NOT NULL AND CHAR_LENGTH(TRIM(output_text))>0 AND CHAR_LENGTH(output_text)<=12000
    AND (BINARY output_hash<=>BINARY SHA2(output_text,256));
 SELECT measured,collected_at INTO previous,used_at FROM ceo_text_assessment WHERE task_id=tid FOR UPDATE;
 IF used_at IS NOT NULL OR previous>=measured_at THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='assessment_conflict'; END IF;
 INSERT INTO ceo_text_assessment VALUES
   (tid,authority,mid,thr,version_id,attempt,epoch_id,source_hash,IF(accept_text,output_text,NULL),
    IF(accept_text,output_hash,NULL),
    IF(BINARY origin_class IN ('ceo_own','mixed','client','third_party'),origin_class,'unknown'),
    IF(BINARY context_class='owner_manager_chat',context_class,'unknown'),IF(accept_text,'allow','withheld'),
    measured_at,expires_at,NULL,NULL)
 ON DUPLICATE KEY UPDATE authority_id=VALUES(authority_id),message_id=VALUES(message_id),thread_id=VALUES(thread_id),
 generation=VALUES(generation),attempt_no=VALUES(attempt_no),scope_epoch=VALUES(scope_epoch),source_sha=VALUES(source_sha),
 origin_class=VALUES(origin_class),context_class=VALUES(context_class),decision=VALUES(decision),
 safe_text=VALUES(safe_text),safe_sha=VALUES(safe_sha),measured=VALUES(measured),expires=VALUES(expires),approved=NULL;
 COMMIT;
 SELECT IF(accept_text,'eligible','withheld') AS state;
END//
CREATE OR REPLACE PROCEDURE owner_approve_ceo_text(IN tid BIGINT UNSIGNED,IN cid CHAR(36),IN shown CHAR(64),IN digest CHAR(64))
SQL SECURITY DEFINER
BEGIN
 DECLARE found BIGINT UNSIGNED; DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 SET SESSION time_zone=DEFAULT; SET SESSION timestamp=DEFAULT; START TRANSACTION;
 CALL team_pilot_require('claude');
 SELECT task_id INTO found FROM owner_ceo_text_offer WHERE task_id=tid AND connection_id=BINARY cid AND approval=BINARY shown
 AND terms=BINARY digest FOR UPDATE;
 IF found IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='ceo_offer_changed'; END IF;
 UPDATE ceo_text_assessment SET approved=shown WHERE task_id=found;
 COMMIT;
END//
CREATE OR REPLACE PROCEDURE agent_pickup_ceo_text(IN lease_id CHAR(36),IN tid BIGINT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED; DECLARE trust CHAR(2); DECLARE locked CHAR(36); DECLARE material TEXT CHARACTER SET utf8mb4; DECLARE receipt CHAR(64);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 SET SESSION time_zone=DEFAULT; SET SESSION timestamp=DEFAULT; START TRANSACTION;
 CALL team_pilot_require('claude');
 SELECT lease_uuid INTO locked FROM mcp_launch_lease WHERE lease_uuid=BINARY lease_id FOR UPDATE;
 CALL mcp_lease_check(lease_id,me,trust);
 SELECT o.preview INTO material FROM owner_ceo_text_offer o JOIN ceo_text_scope s ON s.task_id=o.task_id
 WHERE o.task_id=tid AND o.approved=BINARY o.approval AND s.lease_uuid=BINARY locked AND s.agent=me FOR UPDATE;
 IF material IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='ceo_pickup_unavailable'; END IF;
 SET receipt=HEX(RANDOM_BYTES(32));
 INSERT INTO ceo_text_reader(task_id,lease_uuid,agent_id,approval,receipt_sha)
 SELECT task_id,lease_uuid,agent,approval,SHA2(receipt,256) FROM owner_ceo_text_offer
 WHERE task_id=tid AND lease_uuid=BINARY locked AND agent=me AND approved=BINARY approval;
 IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='ceo_pickup_unavailable'; END IF;
 UPDATE ceo_text_assessment SET collected_at=UTC_TIMESTAMP(6) WHERE task_id=tid AND collected_at IS NULL;
 IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='ceo_pickup_unavailable'; END IF;
 COMMIT;
 SELECT tid AS task_id,material AS safe_text,SHA2(material,256) AS safe_sha256,receipt AS receipt;
END//
CREATE OR REPLACE PROCEDURE agent_reply_ceo(IN lease_id CHAR(36),IN tid BIGINT UNSIGNED,IN receipt VARCHAR(128),IN answer TEXT CHARACTER SET utf8mb4)
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED; DECLARE trust CHAR(2); DECLARE locked CHAR(36);
 DECLARE eligible BIGINT UNSIGNED; DECLARE prior TEXT CHARACTER SET utf8mb4;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 SET SESSION time_zone=DEFAULT; SET SESSION timestamp=DEFAULT; START TRANSACTION;
 CALL team_pilot_require('claude');
 SELECT lease_uuid INTO locked FROM mcp_launch_lease WHERE lease_uuid=BINARY lease_id FOR UPDATE;
 CALL mcp_lease_check(lease_id,me,trust);
 SELECT r.task_id,r.reply INTO eligible,prior FROM ceo_text_reader r
 JOIN ceo_text_authorized a ON a.task_id=r.task_id AND a.collected_at IS NOT NULL AND a.agent=r.agent_id
 AND a.lease_uuid=r.lease_uuid AND a.approval=BINARY r.approval AND a.approved=BINARY r.approval
 WHERE r.task_id=tid AND r.lease_uuid=BINARY locked AND r.agent_id=me AND CHAR_LENGTH(receipt)=64 AND r.receipt_sha=BINARY SHA2(receipt,256) FOR UPDATE;
 IF eligible IS NULL OR (answer IS NOT NULL AND (CHAR_LENGTH(answer) NOT BETWEEN 1 AND 4000 OR answer NOT REGEXP '[^[:space:]]'))
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='reply_unavailable'; END IF;
 UPDATE ceo_text_reader SET received_at=COALESCE(received_at,UTC_TIMESTAMP(6)) WHERE task_id=eligible;
 IF answer IS NOT NULL THEN
   IF prior IS NULL THEN UPDATE ceo_text_reader SET reply=answer,answered_at=UTC_TIMESTAMP(6) WHERE task_id=eligible;
   ELSEIF BINARY prior<>BINARY answer THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='reply_conflict'; END IF;
 END IF;
 COMMIT;
 SELECT tid AS task_id,IF(answer IS NULL,'received','answered') AS state;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.owner_approve_ceo_text TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_read_ceo_offer TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_read_ceo_status TO nexus_owner_console;
