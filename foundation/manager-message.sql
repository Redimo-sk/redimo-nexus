-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
USE nexus;
-- Provision policy and attestations only from an independently trusted, locally
-- authorized publisher. The console cannot insert either; installation grants no publisher.
CREATE TABLE IF NOT EXISTS manager_export_policy (
 project_id BIGINT UNSIGNED PRIMARY KEY REFERENCES project(id),
 revision VARCHAR(96) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 valid_until DATETIME(6) NOT NULL
) ENGINE=InnoDB;
CREATE ROLE IF NOT EXISTS nexus_manager_export_reporter;
CREATE TABLE IF NOT EXISTS manager_export_reporter_scope (
 project_id BIGINT UNSIGNED NOT NULL REFERENCES project(id),
 connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES readiness_connection(connection_id),
 db_login VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 PRIMARY KEY(project_id,connection_id,db_login)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS manager_export_review (
 message_id BIGINT UNSIGNED PRIMARY KEY REFERENCES owner_message(id),
 project_id BIGINT UNSIGNED NOT NULL REFERENCES project(id),
 connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES readiness_connection(connection_id),
 db_login VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 policy_revision VARCHAR(96) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 source_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 export_text TEXT NOT NULL CHECK(CHAR_LENGTH(TRIM(export_text)) BETWEEN 1 AND 12000),
 export_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 valid_until DATETIME(6) NOT NULL
) ENGINE=InnoDB;
DELIMITER //
CREATE OR REPLACE PROCEDURE manager_review_text_export(IN mid BIGINT UNSIGNED,IN proj BIGINT UNSIGNED,IN cid CHAR(36),
 IN rev VARCHAR(96),IN source_digest CHAR(64),IN safe_text TEXT,IN until_at DATETIME(6))
SQL SECURITY DEFINER
BEGIN
 DECLARE reporter VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin;
 SET reporter=SUBSTRING_INDEX(USER(),'@',1);
 IF BINARY USER()<>BINARY CONCAT(reporter,'@localhost') OR until_at<=UTC_TIMESTAMP(6)
    OR source_digest NOT REGEXP BINARY '^[0-9a-f]{64}$' OR CHAR_LENGTH(TRIM(safe_text)) NOT BETWEEN 1 AND 12000
    OR NOT EXISTS(SELECT 1 FROM manager_export_reporter_scope s JOIN manager_export_policy p ON p.project_id=s.project_id
        WHERE s.project_id=proj AND s.connection_id=BINARY cid AND s.db_login=reporter AND p.revision=BINARY rev
        AND p.valid_until>=until_at)
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='export_reporter_out_of_scope'; END IF;
 INSERT INTO manager_export_review(message_id,project_id,connection_id,db_login,policy_revision,source_sha256,export_text,export_sha256,valid_until)
 VALUES(mid,proj,cid,reporter,rev,source_digest,safe_text,SHA2(safe_text,256),until_at);
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.manager_review_text_export TO nexus_manager_export_reporter;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_manager_export_candidate AS
 SELECT m.id AS message,m.thread_id AS thread,live.provider_key AS provider,live.access_mode AS mode,
 live.access_method AS method,live.connection_id,pr.id AS project,pol.revision AS policy_revision,
 rev.export_text AS preview,rev.export_sha256,rev.source_sha256,LEAST(pol.valid_until,rev.valid_until) AS deadline
 FROM owner_message m JOIN owner_manager_thread_live live ON live.thread_id=m.thread_id
 JOIN manager_export_review rev ON rev.message_id=m.id AND rev.connection_id=live.connection_id
 JOIN manager_export_reporter_scope issuer ON issuer.project_id=rev.project_id AND issuer.connection_id=rev.connection_id AND issuer.db_login=rev.db_login
 JOIN manager_export_policy pol ON pol.project_id=rev.project_id AND pol.revision=rev.policy_revision
 JOIN owner_thread t ON t.id=m.thread_id JOIN project pr ON pr.id=pol.project_id AND pr.owner_person_id=t.owner_id
 JOIN agent a ON a.agent_key=live.agent_key
 WHERE live.provider_key='codex' AND live.access_mode IN ('subscription','api')
 AND pr.is_active AND pr.status='active' AND pr.valid_from<=CURRENT_TIMESTAMP(6) AND (pr.valid_to IS NULL OR pr.valid_to>CURRENT_TIMESTAMP(6))
 AND EXISTS(SELECT 1 FROM project_member pm WHERE pm.project_id=pr.id AND pm.agent_id=a.id AND pm.member_role<>'observer' AND pm.is_active
            AND pm.valid_from<=CURRENT_TIMESTAMP(6) AND (pm.valid_to IS NULL OR pm.valid_to>CURRENT_TIMESTAMP(6)))
 AND pol.valid_until>UTC_TIMESTAMP(6) AND rev.valid_until>UTC_TIMESTAMP(6)
 AND rev.source_sha256=BINARY SHA2(m.body,256) AND rev.export_sha256=BINARY SHA2(rev.export_text,256)
 AND EXISTS(SELECT 1 FROM owner_console_message_recipients r WHERE r.message_id=m.id AND r.provider_key=live.provider_key)
 AND NOT EXISTS(SELECT 1 FROM owner_console_message_recipients r WHERE r.message_id=m.id AND r.provider_key<>live.provider_key)
 AND NOT EXISTS(SELECT 1 FROM owner_message_upload u WHERE u.message_id=m.id);
CREATE TABLE IF NOT EXISTS manager_message_effect (
 message_id BIGINT UNSIGNED PRIMARY KEY REFERENCES owner_message(id),
 approval CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 claimed_at DATETIME(6) NOT NULL DEFAULT UTC_TIMESTAMP(6),
 reply TEXT NULL CHECK(reply IS NULL OR CHAR_LENGTH(TRIM(reply)) BETWEEN 1 AND 12000)
) ENGINE=InnoDB;
GRANT SELECT ON nexus.owner_manager_export_candidate TO nexus_owner_console;
GRANT SELECT,INSERT(message_id,approval),UPDATE(reply) ON nexus.manager_message_effect TO nexus_owner_console;
