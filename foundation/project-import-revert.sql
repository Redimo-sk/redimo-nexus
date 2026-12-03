-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
-- Installation defines an opt-in owner operation; it never deletes existing rows.
USE nexus;
DELIMITER //
CREATE OR REPLACE PROCEDURE owner_revert_project_import(IN run_in BIGINT UNSIGNED,IN digest_in CHAR(64))
SQL SECURITY DEFINER
proc: BEGIN
 DECLARE owner_ref, project_ref BIGINT UNSIGNED;
 DECLARE projects JSON DEFAULT JSON_ARRAY();
 DECLARE finished, saved BOOL DEFAULT FALSE;
 DECLARE err INT;
 DECLARE run_state VARCHAR(8);
 DECLARE run_sha CHAR(64) CHARACTER SET ascii COLLATE ascii_bin;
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
     ROLLBACK TO SAVEPOINT project_import_revert_own;
     RELEASE SAVEPOINT project_import_revert_own;
   END IF;
   IF err=1451 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict'; END IF;
   RESIGNAL;
 END;
 IF run_in IS NULL OR digest_in IS NULL OR digest_in NOT REGEXP BINARY '^[a-f0-9]{64}$' THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 -- The locking read opens the transaction when autocommit=0 and this CALL is the first statement.
 SELECT id INTO owner_ref FROM person WHERE person_key='foundation-owner' AND is_active=1 FOR UPDATE;
 IF @@in_transaction<>1 OR owner_ref IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request'; END IF;
 SELECT state,input_sha256 INTO run_state,run_sha FROM owner_project_import_run WHERE id=run_in FOR UPDATE;
 IF run_state IS NULL OR run_sha<>digest_in THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict'; END IF;
 IF run_state='reverted' THEN LEAVE proc; END IF;
 SET finished=FALSE;
 -- Reserve this savepoint name for this operation. Application work preceding the call survives.
 SAVEPOINT project_import_revert_own;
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
 UPDATE owner_project_import_run SET state='reverted',reverted_at=UTC_TIMESTAMP(6),reverted_by=SESSION_USER() WHERE id=run_in;
 RELEASE SAVEPOINT project_import_revert_own;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.owner_revert_project_import TO nexus_owner_console;
