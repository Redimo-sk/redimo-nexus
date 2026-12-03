-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Unassigned review unit, opt-in. No scope or reporter is installed. No backfill.
USE nexus;
CREATE TABLE IF NOT EXISTS manager_pair_scope (
 thread_id INT UNSIGNED PRIMARY KEY REFERENCES owner_thread(id),
 scope_epoch CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL DEFAULT (UUID()),
 project_id BIGINT UNSIGNED NOT NULL REFERENCES project(id),
 policy_revision VARCHAR(96) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 valid_until DATETIME(6) NOT NULL
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS manager_pair_target (
 message_id BIGINT UNSIGNED NOT NULL REFERENCES owner_message(id),
 provider_id BIGINT UNSIGNED NOT NULL REFERENCES provider(id),
 connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES readiness_connection(connection_id),
 manager_thread INT UNSIGNED NOT NULL REFERENCES manager_thread_epoch(thread_id),
 project_id BIGINT UNSIGNED NOT NULL REFERENCES project(id),
 policy_revision VARCHAR(96) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 source_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 scope_deadline DATETIME(6) NOT NULL,
 scope_epoch CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 PRIMARY KEY(message_id,connection_id), UNIQUE(message_id,provider_id)
) ENGINE=InnoDB;
DELIMITER //
CREATE OR REPLACE TRIGGER manager_pair_bind_recipient AFTER INSERT ON owner_message_recipient FOR EACH ROW
BEGIN
 INSERT INTO manager_pair_target
 SELECT m.id,NEW.provider_id,l.connection_id,l.thread_id,s.project_id,s.policy_revision,SHA2(m.body,256),s.valid_until,s.scope_epoch
 FROM owner_message m JOIN owner_thread t ON t.id=m.thread_id
 JOIN manager_pair_scope s ON s.thread_id=t.id AND s.valid_until>UTC_TIMESTAMP(6)
 JOIN manager_export_policy pol ON pol.project_id=s.project_id AND pol.revision=s.policy_revision AND pol.valid_until>UTC_TIMESTAMP(6)
 JOIN provider prov ON prov.id=NEW.provider_id
 JOIN owner_console_thread_members member ON member.thread_id=t.id AND member.provider_key=prov.provider_key
 JOIN owner_manager_thread_live l ON l.provider_key=member.provider_key
 JOIN project pr ON pr.id=s.project_id AND pr.owner_person_id=t.owner_id
 JOIN agent a ON a.agent_key=l.agent_key
 WHERE ((t.thread_key='first' AND t.project_id IS NULL) OR
      (t.project_id=s.project_id AND prov.provider_key IN ('claude','grok')
       AND SHA2(m.body,256)='0fede21970b822506b9a72aecf000abd7141dfbb903f7e60c2bdccdd370122fa')) AND (SELECT COUNT(*) FROM owner_manager_thread_live same_provider WHERE same_provider.provider_key=prov.provider_key)=1
 AND m.id=NEW.message_id AND pr.is_active AND pr.status='active' AND pr.valid_from<=CURRENT_TIMESTAMP(6)
 AND (pr.valid_to IS NULL OR pr.valid_to>CURRENT_TIMESTAMP(6))
 AND EXISTS (SELECT 1 FROM project_member pm WHERE pm.project_id=pr.id AND pm.agent_id=a.id AND pm.is_active
  AND pm.member_role<>'observer' AND pm.valid_from<=CURRENT_TIMESTAMP(6) AND (pm.valid_to IS NULL OR pm.valid_to>CURRENT_TIMESTAMP(6)));
END//
DELIMITER ;
CREATE TABLE IF NOT EXISTS manager_pair_review (
 message_id BIGINT UNSIGNED NOT NULL,
 connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 db_login VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 export_text TEXT NOT NULL CHECK(CHAR_LENGTH(TRIM(export_text)) BETWEEN 1 AND 12000),
 export_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 valid_until DATETIME(6) NOT NULL,
 PRIMARY KEY(message_id,connection_id),
 FOREIGN KEY(message_id,connection_id) REFERENCES manager_pair_target(message_id,connection_id)
) ENGINE=InnoDB;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW manager_pair_eligible AS
 SELECT m.id AS message,m.thread_id AS thread,l.provider_key AS provider,l.access_mode AS mode,l.access_method AS method,
 b.connection_id,b.manager_thread,b.project_id AS project,b.policy_revision,b.source_sha256,
 LEAST(s.valid_until,b.scope_deadline,p.valid_until) AS deadline
 FROM owner_message m JOIN owner_thread t ON t.id=m.thread_id
 JOIN owner_console_threads visible ON visible.id=t.id
 JOIN manager_pair_target b ON b.message_id=m.id AND b.source_sha256=BINARY SHA2(m.body,256)
 JOIN manager_pair_scope s ON s.thread_id=t.id AND s.scope_epoch=b.scope_epoch AND s.project_id=b.project_id AND s.policy_revision=b.policy_revision
 JOIN manager_export_policy p ON p.project_id=b.project_id AND p.revision=b.policy_revision
 JOIN owner_manager_thread_live l ON l.thread_id=b.manager_thread AND l.connection_id=b.connection_id
 JOIN owner_console_thread_members member ON member.thread_id=t.id AND member.provider_key=l.provider_key
 JOIN owner_message_recipient rec ON rec.message_id=m.id AND rec.provider_id=b.provider_id
 JOIN provider prov ON prov.id=b.provider_id AND prov.provider_key=l.provider_key
 JOIN project pr ON pr.id=b.project_id AND pr.owner_person_id=t.owner_id
 JOIN agent a ON a.agent_key=l.agent_key
 WHERE ((t.thread_key='first' AND t.project_id IS NULL) OR
      (t.project_id=s.project_id AND prov.provider_key IN ('claude','grok')
       AND SHA2(m.body,256)='0fede21970b822506b9a72aecf000abd7141dfbb903f7e60c2bdccdd370122fa')) AND m.draft_provider_id IS NULL AND (SELECT COUNT(*) FROM owner_message_recipient WHERE message_id=m.id) BETWEEN 2 AND 3
 AND NOT EXISTS(SELECT 1 FROM owner_message_upload u WHERE u.message_id=m.id)
 AND LEAST(s.valid_until,b.scope_deadline,p.valid_until)>UTC_TIMESTAMP(6)
 AND pr.is_active AND pr.status='active' AND pr.valid_from<=CURRENT_TIMESTAMP(6) AND (pr.valid_to IS NULL OR pr.valid_to>CURRENT_TIMESTAMP(6))
 AND EXISTS(SELECT 1 FROM project_member pm WHERE pm.project_id=pr.id AND pm.agent_id=a.id AND pm.member_role<>'observer'
 AND pm.is_active AND pm.valid_from<=CURRENT_TIMESTAMP(6) AND (pm.valid_to IS NULL OR pm.valid_to>CURRENT_TIMESTAMP(6)));
DELIMITER //
CREATE OR REPLACE PROCEDURE manager_review_pair_export(IN mid BIGINT UNSIGNED,IN cid CHAR(36),IN proj BIGINT UNSIGNED,
 IN rev VARCHAR(96),IN source_digest CHAR(64),IN safe_text TEXT,IN until_at DATETIME(6))
SQL SECURITY DEFINER
BEGIN
 DECLARE reporter VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin;
 SET reporter=SUBSTRING_INDEX(USER(),'@',1);
 INSERT INTO manager_pair_review
 SELECT e.message,e.connection_id,reporter,safe_text,SHA2(safe_text,256),until_at
 FROM manager_pair_eligible e JOIN manager_export_reporter_scope r ON r.connection_id=e.connection_id AND r.project_id=e.project
 WHERE BINARY USER()=BINARY CONCAT(reporter,'@localhost') AND r.db_login=reporter AND e.message=mid AND e.connection_id=BINARY cid
 AND e.project=proj AND e.policy_revision=BINARY rev AND e.source_sha256=BINARY source_digest
 AND until_at>UTC_TIMESTAMP(6) AND e.deadline>=until_at AND CHAR_LENGTH(TRIM(safe_text)) BETWEEN 1 AND 12000;
 IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='export_reporter_out_of_scope'; END IF;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.manager_review_pair_export TO nexus_manager_export_reporter;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_manager_pair_candidate AS
 SELECT e.thread,e.message,e.provider,e.mode,e.method,e.connection_id,e.manager_thread,e.project,e.policy_revision,
 (SELECT GROUP_CONCAT(p.provider_key ORDER BY p.provider_key SEPARATOR ',') FROM owner_message_recipient rec
  JOIN provider p ON p.id=rec.provider_id WHERE rec.message_id=e.message) AS recipients,
 e.source_sha256,r.export_text AS preview,r.export_sha256,LEAST(e.deadline,r.valid_until) AS deadline,
 consent.seq AS consent_revision,consent.digest AS consent_digest
 FROM manager_pair_eligible e JOIN manager_pair_review r ON r.message_id=e.message AND r.connection_id=e.connection_id
 JOIN manager_export_reporter_scope issuer ON issuer.project_id=e.project AND issuer.connection_id=e.connection_id AND issuer.db_login=r.db_login
 JOIN risk_console_latest consent ON consent.accepted=1
 WHERE r.valid_until>UTC_TIMESTAMP(6) AND r.export_sha256=BINARY SHA2(r.export_text,256)
 AND e.provider='codex' AND e.mode IN ('subscription','api');
CREATE TABLE IF NOT EXISTS manager_pair_effect (
 message_id BIGINT UNSIGNED NOT NULL,
 connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 approval CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 claimed_at DATETIME(6) NOT NULL DEFAULT UTC_TIMESTAMP(6),
 reply TEXT NULL CHECK(reply IS NULL OR CHAR_LENGTH(TRIM(reply)) BETWEEN 1 AND 12000),
 PRIMARY KEY(message_id,connection_id),
 FOREIGN KEY(message_id,connection_id) REFERENCES manager_pair_review(message_id,connection_id)
) ENGINE=InnoDB;
GRANT SELECT ON nexus.owner_manager_pair_candidate TO nexus_owner_console;
GRANT SELECT,INSERT(message_id,connection_id,approval),UPDATE(reply) ON nexus.manager_pair_effect TO nexus_owner_console;

-- The owner gets one metadata row per Codex account, including historical effects.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_pair_dispatch_status AS
 SELECT m.thread_id AS thread,x.message_id AS message,x.connection_id,CAST(NULL AS UNSIGNED) AS assignment_id,
        IF(x.reply IS NULL,'uncertain','sent') AS state
 FROM manager_pair_effect x JOIN manager_pair_target b
   ON b.message_id=x.message_id AND b.connection_id=x.connection_id
 JOIN provider p ON p.id=b.provider_id AND p.provider_key='codex'
 JOIN owner_console_messages m ON m.id=x.message_id
 UNION ALL
 SELECT c.thread,c.message,c.connection_id,NULL,'review'
 FROM owner_manager_pair_candidate c WHERE c.provider='codex' AND c.export_sha256<>'0fede21970b822506b9a72aecf000abd7141dfbb903f7e60c2bdccdd370122fa'
 AND NOT EXISTS (SELECT 1 FROM manager_pair_effect x
   WHERE x.message_id=c.message AND x.connection_id=c.connection_id);
GRANT SELECT ON nexus.owner_pair_dispatch_status TO nexus_owner_console;
