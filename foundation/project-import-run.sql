-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
-- Gives every accepted project import an identity, so a revert names one run, not only its content hash.
-- Installation only adds; existing import rows get one accepted run per hash.
-- VARCHAR, not CHAR: MariaDB refuses a CHAR column inside a conditional generated column.
USE nexus;
CREATE TABLE IF NOT EXISTS owner_project_import_run (
 id BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
 input_sha256 VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 state ENUM('accepted','reverted') NOT NULL DEFAULT 'accepted',
 accepted_at DATETIME(6) NOT NULL DEFAULT UTC_TIMESTAMP(6),
 accepted_by VARCHAR(160) NOT NULL,
 reverted_at DATETIME(6) NULL,
 reverted_by VARCHAR(160) NULL,
 active_sha VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin AS (IF(state='accepted',input_sha256,NULL)) PERSISTENT,
 UNIQUE KEY owner_project_import_run_active (active_sha),
 KEY owner_project_import_run_sha (input_sha256),
 CONSTRAINT owner_project_import_run_sha_ok CHECK (input_sha256 REGEXP '^[a-f0-9]{64}$'),
 CONSTRAINT owner_project_import_run_state_ok CHECK ((state='reverted')=(reverted_at IS NOT NULL AND reverted_by IS NOT NULL))
) ENGINE=InnoDB;

-- What the import wrote, per project of the run, recorded when the run is accepted. A revert compares the current
-- project with it under row locks and refuses the whole run if anything differs (see project-import-revert.sql).
-- other_sha covers every other column the import sets or defaults; the expression is repeated in the revert unit.
-- Runs without these rows (legacy-import backfill, runs accepted before this table) cannot be compared and are not
-- reverted. The rows go with their project (ON DELETE CASCADE), so a reverted run keeps no names here.
CREATE TABLE IF NOT EXISTS owner_project_import_item (
 run_id BIGINT UNSIGNED NOT NULL REFERENCES owner_project_import_run(id),
 project_id BIGINT UNSIGNED NOT NULL REFERENCES project(id) ON DELETE CASCADE,
 source_id VARCHAR(48) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 name VARCHAR(180) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
 thread_title VARCHAR(160) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
 parent_project_id BIGINT UNSIGNED NULL,
 other_sha VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 PRIMARY KEY (run_id,project_id),
 UNIQUE KEY owner_project_import_item_project (project_id)
) ENGINE=InnoDB;

INSERT INTO owner_project_import_run(input_sha256,accepted_by)
SELECT DISTINCT o.accepted_digest,'legacy-import' FROM owner_imported_project o
WHERE NOT EXISTS (SELECT 1 FROM owner_project_import_run r WHERE r.active_sha=o.accepted_digest);

CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_project_import_runs AS
SELECT id AS run_id,input_sha256 AS sha256,state,accepted_at,reverted_at FROM owner_project_import_run;

DELIMITER //
CREATE OR REPLACE PROCEDURE owner_accept_project_import_run(IN digest_in CHAR(64))
SQL SECURITY DEFINER
BEGIN
 DECLARE run_ref BIGINT UNSIGNED;
 IF @@in_transaction<>1 OR digest_in IS NULL OR digest_in NOT REGEXP BINARY '^[a-f0-9]{64}$' THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 IF NOT EXISTS (SELECT 1 FROM owner_imported_project WHERE accepted_digest=digest_in) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
 END IF;
 INSERT INTO owner_project_import_run(input_sha256,accepted_by)
 SELECT digest_in,SESSION_USER() FROM DUAL
 WHERE NOT EXISTS (SELECT 1 FROM owner_project_import_run WHERE active_sha=digest_in);
 IF ROW_COUNT()=1 THEN
   SET run_ref=LAST_INSERT_ID();
   INSERT INTO owner_project_import_item(run_id,project_id,source_id,name,thread_title,parent_project_id,other_sha)
   SELECT run_ref,p.id,o.source_id,p.display_name,t.title,o.parent_project_id,
          SHA2(JSON_ARRAY(p.project_key,p.org_unit_id,p.lead_role_id,p.production_touching,p.repo_ref,
               p.checklist_project_ref,p.status,p.source,p.source_ref,p.owner_person_id,p.is_active,p.valid_from,
               p.valid_to,p.created_by,p.created_at,t.thread_key,t.owner_id),256)
   FROM owner_imported_project o JOIN project p ON p.id=o.project_id JOIN owner_thread t ON t.project_id=p.id
   WHERE o.accepted_digest=digest_in;
   IF ROW_COUNT()<>(SELECT COUNT(*) FROM owner_imported_project WHERE accepted_digest=digest_in) THEN
     SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
   END IF;
 END IF;
END//
DELIMITER ;
GRANT SELECT ON nexus.owner_console_project_import_runs TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_accept_project_import_run TO nexus_owner_console;

-- Data class of the new tables (schema-register.sql): technical columns are T1 (internal), names and original ids
-- T2 (confidential). The unit id is read from the register row that nexus_migrate.py writes before it runs this
-- file, so the text does not depend on the number.
INSERT INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id)
SELECT c.table_name,c.column_name,c.class,c.retention_profile,c.purpose,m.unit_id
FROM (
 SELECT 'owner_project_import_run' AS table_name,'' AS column_name,'T1' AS class,'project-register' AS retention_profile,
        'Accepted and reverted project import runs of the owner console' AS purpose
 UNION ALL SELECT 'owner_project_import_run','id','T1','project-register','Run identity named by a revert request'
 UNION ALL SELECT 'owner_project_import_run','input_sha256','T1','project-register','SHA-256 of the normalised import document'
 UNION ALL SELECT 'owner_project_import_run','state','T1','project-register','Accepted or reverted'
 UNION ALL SELECT 'owner_project_import_run','accepted_at','T1','project-register','Time the run was accepted'
 UNION ALL SELECT 'owner_project_import_run','accepted_by','T1','project-register','Local database account of the console service, or legacy-import'
 UNION ALL SELECT 'owner_project_import_run','reverted_at','T1','project-register','Time the run was reverted'
 UNION ALL SELECT 'owner_project_import_run','reverted_by','T1','project-register','Local database account of the console service'
 UNION ALL SELECT 'owner_project_import_run','active_sha','T1','project-register','Generated: one accepted run per hash'
 UNION ALL SELECT 'owner_project_import_item','','T2','project-register','State each imported project had when its run was accepted'
 UNION ALL SELECT 'owner_project_import_item','run_id','T1','project-register','Run that imported the project'
 UNION ALL SELECT 'owner_project_import_item','project_id','T1','project-register','Imported project'
 UNION ALL SELECT 'owner_project_import_item','source_id','T2','project-register','Original id from the import file'
 UNION ALL SELECT 'owner_project_import_item','name','T2','project-register','Project name the import wrote'
 UNION ALL SELECT 'owner_project_import_item','thread_title','T2','project-register','Thread title the import wrote'
 UNION ALL SELECT 'owner_project_import_item','parent_project_id','T1','project-register','Parent project the import wrote'
 UNION ALL SELECT 'owner_project_import_item','other_sha','T1','project-register','SHA-256 of the other project and thread columns the import set'
) c JOIN schema_migration m ON m.file_name='project-import-run.sql'
ON DUPLICATE KEY UPDATE class=VALUES(class),retention_profile=VALUES(retention_profile),purpose=VALUES(purpose);
