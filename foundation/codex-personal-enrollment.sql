-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
USE nexus;
-- Registration is local account metadata. It grants no membership, lease, dispatch or billing authority.
CREATE TABLE IF NOT EXISTS codex_personal_enrollment (
 owner_id BIGINT UNSIGNED NOT NULL REFERENCES person(id),
 unix_uid INT UNSIGNED NOT NULL CHECK(unix_uid BETWEEN 1000 AND 4294967294),
 request_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 generation CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL PRIMARY KEY,
 profile_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
 enrolled_at DATETIME(6) NOT NULL,
 withdrawn_at DATETIME(6) NULL,
 UNIQUE KEY codex_personal_request(owner_id,unix_uid,request_id)
) ENGINE=InnoDB;
DELIMITER //
CREATE OR REPLACE PROCEDURE owner_codex_profile(IN op VARCHAR(12), IN uid_arg BIGINT UNSIGNED, IN ref CHAR(36))
SQL SECURITY DEFINER
BEGIN
 DECLARE own BIGINT UNSIGNED;
 DECLARE scope_ref CHAR(36) CHARACTER SET ascii COLLATE ascii_bin;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 SELECT id INTO own FROM person WHERE person_key='foundation-owner' AND is_active=1 FOR UPDATE;
 IF own IS NULL OR uid_arg IS NULL OR uid_arg NOT BETWEEN 1000 AND 4294967294 THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='personal_scope_required';
 END IF;
 IF BINARY op='list' AND ref IS NULL THEN
   SELECT generation,profile_id,enrolled_at,withdrawn_at FROM codex_personal_enrollment
    WHERE owner_id=own AND unix_uid=uid_arg ORDER BY enrolled_at,generation;
 ELSE
   IF ref IS NULL OR BINARY ref NOT REGEXP '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' THEN
      SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_profile_reference';
   END IF;
   IF BINARY op='enroll' THEN
     SELECT generation INTO scope_ref FROM codex_personal_enrollment
       WHERE owner_id=own AND unix_uid=uid_arg AND request_id=ref;
     IF scope_ref IS NULL THEN
       SET scope_ref=UUID();
       INSERT INTO codex_personal_enrollment VALUES(own,uid_arg,ref,scope_ref,UUID(),UTC_TIMESTAMP(6),NULL);
     END IF;
   ELSEIF BINARY op IN ('withdraw','status') THEN
     SET scope_ref=ref;
     IF BINARY op='withdraw' THEN
       UPDATE codex_personal_enrollment SET withdrawn_at=COALESCE(withdrawn_at,UTC_TIMESTAMP(6))
        WHERE owner_id=own AND unix_uid=uid_arg AND generation=scope_ref;
     END IF;
   ELSE SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_profile_operation';
   END IF;
   SELECT generation,profile_id,enrolled_at,withdrawn_at FROM codex_personal_enrollment
    WHERE owner_id=own AND unix_uid=uid_arg AND generation=scope_ref;
 END IF;
 COMMIT;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.owner_codex_profile TO nexus_owner_console;

INSERT INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id) VALUES
 ('codex_personal_enrollment','','T3','while_active','local personal Codex registration','0062'),
 ('codex_personal_enrollment','owner_id','T3','while_active','local owner reference','0062'),
 ('codex_personal_enrollment','unix_uid','T3','while_active','local operating system identity','0062'),
 ('codex_personal_enrollment','request_id','T3','while_active','registration retry correlation','0062'),
 ('codex_personal_enrollment','generation','T3','while_active','immutable connection generation','0062'),
 ('codex_personal_enrollment','profile_id','T3','while_active','opaque personal profile reference','0062'),
 ('codex_personal_enrollment','enrolled_at','T3','while_active','registration timestamp','0062'),
 ('codex_personal_enrollment','withdrawn_at','T3','while_active','revocation timestamp','0062')
ON DUPLICATE KEY UPDATE table_name=VALUES(table_name);
