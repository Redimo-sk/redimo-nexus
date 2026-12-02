-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
USE nexus;
CREATE TABLE IF NOT EXISTS owner_imported_project (
 source_id VARCHAR(48) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
 project_id BIGINT UNSIGNED NOT NULL UNIQUE REFERENCES project(id),
 parent_project_id BIGINT UNSIGNED REFERENCES project(id),
 accepted_digest CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 accepted_at DATETIME(6) NOT NULL DEFAULT UTC_TIMESTAMP(6)
) ENGINE=InnoDB;

CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_project_import AS
SELECT t.id AS thread_id,o.source_id,p.display_name AS name,po.source_id AS parent,
       o.accepted_digest AS digest,pt.id AS parent_thread
FROM owner_console_threads t JOIN owner_thread x ON x.id=t.id
JOIN project p ON p.id=x.project_id
LEFT JOIN owner_imported_project o ON o.project_id=p.id
LEFT JOIN owner_imported_project po ON po.project_id=o.parent_project_id
LEFT JOIN owner_console_threads pt ON pt.project_key=(SELECT project_key FROM project WHERE id=o.parent_project_id);

DROP PROCEDURE IF EXISTS owner_lock_project_import;
DELIMITER //
CREATE PROCEDURE owner_lock_project_import()
SQL SECURITY DEFINER
BEGIN
 DECLARE owner_ref BIGINT UNSIGNED;
 SELECT id INTO owner_ref FROM person WHERE person_key='foundation-owner' AND is_active=1 FOR UPDATE;
 IF owner_ref IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request'; END IF;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.owner_lock_project_import TO nexus_owner_console;
DROP PROCEDURE IF EXISTS owner_import_project_row;
DELIMITER //
CREATE PROCEDURE owner_import_project_row(IN sid VARCHAR(48),IN pname VARCHAR(160),IN parent_sid VARCHAR(48),IN digest_in CHAR(64))
SQL SECURITY DEFINER
BEGIN
 DECLARE owner_ref, parent_ref, project_ref BIGINT UNSIGNED;
 SELECT id INTO owner_ref FROM person WHERE person_key='foundation-owner' AND is_active=1 FOR UPDATE;
 IF owner_ref IS NULL OR sid IS NULL OR sid NOT REGEXP BINARY '^[a-z][a-z0-9-]{0,47}$'
    OR digest_in IS NULL OR digest_in NOT REGEXP BINARY '^[a-f0-9]{64}$'
    OR pname IS NULL OR CHAR_LENGTH(TRIM(pname))=0 THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 IF parent_sid IS NOT NULL THEN
   SELECT m.project_id INTO parent_ref FROM owner_imported_project m JOIN project p ON p.id=m.project_id
   WHERE m.source_id=parent_sid AND m.accepted_digest=digest_in AND p.owner_person_id=owner_ref AND p.is_active=1;
   IF parent_ref IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict'; END IF;
 END IF;
 IF EXISTS(SELECT 1 FROM owner_console_project_import WHERE source_id=sid OR (name=pname AND parent <=> parent_sid)) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
 END IF;
 INSERT INTO project(project_key,display_name,status,owner_person_id,source,created_by)
 VALUES(CONCAT('import-',sid),pname,'active',owner_ref,'owner-import','owner-console');
 SET project_ref=LAST_INSERT_ID();
 INSERT INTO owner_thread(thread_key,owner_id,project_id,title) VALUES(CONCAT('import-',sid),owner_ref,project_ref,pname);
 INSERT INTO owner_imported_project(source_id,project_id,parent_project_id,accepted_digest)
 VALUES(sid,project_ref,parent_ref,digest_in);
END//
DELIMITER ;
GRANT SELECT ON nexus.owner_console_project_import TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_import_project_row TO nexus_owner_console;
