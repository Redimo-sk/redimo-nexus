-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
-- Additive unit after project-import.sql: the owner undoes one unused import run.
USE nexus;
DROP PROCEDURE IF EXISTS owner_revert_project_import;
DELIMITER //
CREATE PROCEDURE owner_revert_project_import(IN digest_in CHAR(64))
SQL SECURITY DEFINER
BEGIN
 -- Removes one import run only. A thread or project referenced elsewhere
 -- (messages, goals, tasks, members) keeps the whole run in place.
 DECLARE owner_ref BIGINT UNSIGNED;
 DECLARE EXIT HANDLER FOR 1451 BEGIN
   DROP TEMPORARY TABLE IF EXISTS owner_revert_project_ids;
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
 END;
 SELECT id INTO owner_ref FROM person WHERE person_key='foundation-owner' AND is_active=1 FOR UPDATE;
 -- The three deletes are atomic only inside the caller's transaction.
 IF @@in_transaction<>1 OR owner_ref IS NULL OR digest_in IS NULL OR digest_in NOT REGEXP BINARY '^[a-f0-9]{64}$' THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 DROP TEMPORARY TABLE IF EXISTS owner_revert_project_ids;
 CREATE TEMPORARY TABLE owner_revert_project_ids (id BIGINT UNSIGNED PRIMARY KEY, source_id VARCHAR(48) CHARACTER SET ascii COLLATE ascii_bin NOT NULL);
 INSERT INTO owner_revert_project_ids SELECT p.id,o.source_id FROM owner_imported_project o JOIN project p ON p.id=o.project_id
 WHERE o.accepted_digest=digest_in AND p.owner_person_id=owner_ref AND p.source='owner-import'
   AND p.project_key=CONCAT('import-',o.source_id);
 IF (SELECT COUNT(*) FROM owner_revert_project_ids)<>(SELECT COUNT(*) FROM owner_imported_project WHERE accepted_digest=digest_in) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
 END IF;
 DELETE t FROM owner_thread t JOIN owner_revert_project_ids r ON r.id=t.project_id;
 DELETE FROM owner_imported_project WHERE accepted_digest=digest_in;
 DELETE p FROM project p JOIN owner_revert_project_ids r ON r.id=p.id;
 DROP TEMPORARY TABLE owner_revert_project_ids;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.owner_revert_project_import TO nexus_owner_console;
