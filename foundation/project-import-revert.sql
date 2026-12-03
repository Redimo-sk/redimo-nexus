-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
-- Installation defines an opt-in owner operation; it never deletes existing rows.
USE nexus;
DELIMITER //
CREATE OR REPLACE PROCEDURE owner_revert_project_import(IN digest_in CHAR(64))
SQL SECURITY DEFINER
BEGIN
 DECLARE owner_ref, project_ref BIGINT UNSIGNED;
 DECLARE projects JSON DEFAULT JSON_ARRAY();
 DECLARE finished, saved BOOL DEFAULT FALSE;
 DECLARE err INT;
 DECLARE imported CURSOR FOR
   SELECT p.id FROM owner_imported_project o JOIN project p ON p.id=o.project_id
   JOIN owner_thread t ON t.project_id=p.id AND t.owner_id=owner_ref
     AND t.thread_key=CONCAT('import-',o.source_id)
   WHERE o.accepted_digest=digest_in AND p.owner_person_id=owner_ref AND p.source='owner-import'
     AND p.project_key=CONCAT('import-',o.source_id) FOR UPDATE;
 DECLARE CONTINUE HANDLER FOR NOT FOUND SET finished=TRUE;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION
 BEGIN
   GET DIAGNOSTICS CONDITION 1 err=MYSQL_ERRNO;
   IF saved AND @@in_transaction THEN
     ROLLBACK TO SAVEPOINT nexus_k5_revert_own;
     RELEASE SAVEPOINT nexus_k5_revert_own;
   END IF;
   IF err=1451 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict'; END IF;
   RESIGNAL;
 END;
 IF @@in_transaction<>1 OR digest_in IS NULL OR digest_in NOT REGEXP BINARY '^[a-f0-9]{64}$' THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 SELECT id INTO owner_ref FROM person WHERE person_key='foundation-owner' AND is_active=1 FOR UPDATE;
 IF owner_ref IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request'; END IF;
 -- Reserve this savepoint name for this operation. Application work preceding the call survives.
 SAVEPOINT nexus_k5_revert_own;
 SET saved=TRUE;
 OPEN imported;
 collect_ids: LOOP
   FETCH imported INTO project_ref;
   IF finished THEN LEAVE collect_ids; END IF;
   IF JSON_LENGTH(projects)>=100 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict'; END IF;
   SET projects=JSON_ARRAY_APPEND(projects,'$',project_ref);
 END LOOP;
 CLOSE imported;
 IF JSON_LENGTH(projects)<>(SELECT COUNT(*) FROM owner_imported_project WHERE accepted_digest=digest_in) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
 END IF;
 DELETE t FROM owner_thread t JOIN JSON_TABLE(projects,'$[*]' COLUMNS(id BIGINT UNSIGNED PATH '$')) ids
   ON ids.id=t.project_id WHERE t.owner_id=owner_ref;
 DELETE FROM owner_imported_project WHERE accepted_digest=digest_in;
 DELETE p FROM project p JOIN JSON_TABLE(projects,'$[*]' COLUMNS(id BIGINT UNSIGNED PATH '$')) ids ON ids.id=p.id;
 RELEASE SAVEPOINT nexus_k5_revert_own;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.owner_revert_project_import TO nexus_owner_console;
