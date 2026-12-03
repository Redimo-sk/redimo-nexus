-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
-- Installation defines an opt-in owner operation; it never deletes existing rows.
-- A revert is all or nothing: if any project of the run differs from what the import wrote (owner_project_import_item),
-- nothing is deleted, the run stays accepted, and @owner_project_import_revert_conflict names what blocks it.
USE nexus;
DELIMITER //
CREATE OR REPLACE PROCEDURE owner_revert_project_import(IN run_in BIGINT UNSIGNED,IN digest_in CHAR(64))
SQL SECURITY DEFINER
proc: BEGIN
 DECLARE owner_ref, project_ref BIGINT UNSIGNED;
 DECLARE projects JSON DEFAULT JSON_ARRAY();
 DECLARE changed JSON DEFAULT JSON_ARRAY();
 DECLARE finished, saved BOOL DEFAULT FALSE;
 DECLARE err, recorded, imported_count, changed_count INT DEFAULT 0;
 DECLARE run_state VARCHAR(8);
 DECLARE run_sha CHAR(64) CHARACTER SET ascii COLLATE ascii_bin;
 DECLARE item_sid VARCHAR(48) CHARACTER SET ascii COLLATE ascii_bin;
 DECLARE item_name VARCHAR(180);
 DECLARE item_reasons VARCHAR(120);
 DECLARE imported CURSOR FOR
   SELECT p.id FROM owner_imported_project o JOIN project p ON p.id=o.project_id
   JOIN owner_thread t ON t.project_id=p.id AND t.owner_id=owner_ref
     AND t.thread_key=CONCAT('import-',o.source_id)
   WHERE o.accepted_digest=digest_in AND p.owner_person_id=owner_ref AND p.source='owner-import'
     AND p.project_key=CONCAT('import-',o.source_id) FOR UPDATE;
 -- Locking read: it sees the latest committed project, thread and import rows and keeps them until the end, so a
 -- rename committed after this transaction began is still seen and a later one waits for this revert.
 DECLARE compared CURSOR FOR
   SELECT s.source_id,COALESCE(p.display_name,s.name),CONCAT_WS(',',
     IF(p.id IS NULL OR o.project_id IS NULL OR t.id IS NULL,'missing',NULL),
     IF(BINARY p.display_name<>BINARY s.name OR BINARY t.title<>BINARY s.thread_title,'renamed',NULL),
     IF(o.project_id IS NOT NULL AND NOT (o.parent_project_id<=>s.parent_project_id),'moved',NULL),
     IF(p.id IS NOT NULL AND t.id IS NOT NULL AND CONVERT(SHA2(JSON_ARRAY(p.project_key,p.org_unit_id,p.lead_role_id,p.production_touching,p.repo_ref,
             p.checklist_project_ref,p.status,p.source,p.source_ref,p.owner_person_id,p.is_active,p.valid_from,
             p.valid_to,p.created_by,p.created_at,t.thread_key,t.owner_id),256) USING ascii)<>s.other_sha,'changed',NULL),
     IF(EXISTS(SELECT 1 FROM owner_imported_project c WHERE c.parent_project_id=s.project_id
               AND c.accepted_digest<>digest_in LOCK IN SHARE MODE),'new_subprojects',NULL),
     IF(EXISTS(SELECT 1 FROM owner_message m WHERE m.thread_id=t.id LOCK IN SHARE MODE),'new_messages',NULL))
   FROM owner_project_import_item s
   LEFT JOIN project p ON p.id=s.project_id
   LEFT JOIN owner_imported_project o ON o.project_id=s.project_id AND o.accepted_digest=digest_in
   LEFT JOIN owner_thread t ON t.project_id=s.project_id
   WHERE s.run_id=run_in ORDER BY s.project_id FOR UPDATE;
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
 SET @owner_project_import_revert_conflict=NULL;
 IF run_in IS NULL OR digest_in IS NULL OR digest_in NOT REGEXP BINARY '^[a-f0-9]{64}$' THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 -- The locking read opens the transaction when autocommit=0 and this CALL is the first statement.
 SELECT id INTO owner_ref FROM person WHERE person_key='foundation-owner' AND is_active=1 FOR UPDATE;
 IF @@in_transaction<>1 OR owner_ref IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request'; END IF;
 SELECT state,input_sha256 INTO run_state,run_sha FROM owner_project_import_run WHERE id=run_in FOR UPDATE;
 IF run_state IS NULL OR run_sha<>digest_in THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict'; END IF;
 IF run_state='reverted' THEN LEAVE proc; END IF;
 -- Without the recorded import state (legacy-import backfill, runs accepted before it existed) nothing can be compared.
 SELECT COUNT(*) INTO recorded FROM owner_project_import_item WHERE run_id=run_in LOCK IN SHARE MODE;
 SELECT COUNT(*) INTO imported_count FROM owner_imported_project WHERE accepted_digest=digest_in LOCK IN SHARE MODE;
 IF recorded=0 OR recorded<>imported_count THEN
   SET @owner_project_import_revert_conflict=JSON_OBJECT('reason','no_import_state','changed',0,'projects',JSON_ARRAY());
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
 END IF;
 SET finished=FALSE;
 OPEN compared;
 compare_rows: LOOP
   FETCH compared INTO item_sid,item_name,item_reasons;
   IF finished THEN LEAVE compare_rows; END IF;
   IF item_reasons<>'' THEN
     SET changed_count=changed_count+1;
     IF changed_count<=20 THEN
       SET changed=JSON_ARRAY_APPEND(changed,'$',JSON_OBJECT('id',item_sid,'name',item_name,'reasons',item_reasons));
     END IF;
   END IF;
 END LOOP;
 CLOSE compared;
 IF changed_count>0 THEN
   SET @owner_project_import_revert_conflict=JSON_OBJECT('reason','changed_after_import','changed',changed_count+0,
                                                         'projects',JSON_EXTRACT(changed,'$'));
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
 END IF;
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
 IF JSON_LENGTH(projects)<>imported_count THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
 END IF;
 -- A reference the comparison does not name (for example a project member) still stops the delete (1451).
 SET @owner_project_import_revert_conflict=JSON_OBJECT('reason','in_use','changed',0,'projects',JSON_ARRAY());
 DELETE t FROM owner_thread t JOIN JSON_TABLE(projects,'$[*]' COLUMNS(id BIGINT UNSIGNED PATH '$')) ids
   ON ids.id=t.project_id WHERE t.owner_id=owner_ref;
 DELETE FROM owner_imported_project WHERE accepted_digest=digest_in;
 DELETE FROM owner_project_import_item WHERE run_id=run_in;
 DELETE p FROM project p JOIN JSON_TABLE(projects,'$[*]' COLUMNS(id BIGINT UNSIGNED PATH '$')) ids ON ids.id=p.id;
 UPDATE owner_project_import_run SET state='reverted',reverted_at=UTC_TIMESTAMP(6),reverted_by=SESSION_USER() WHERE id=run_in;
 SET @owner_project_import_revert_conflict=NULL;
 RELEASE SAVEPOINT project_import_revert_own;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.owner_revert_project_import TO nexus_owner_console;
