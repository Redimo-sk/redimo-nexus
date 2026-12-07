-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- The installer binds one standalone system thread to the installation's own project, once.
-- The bound triple (thread, project, owner) is never changed or removed. Every later change opens a new
-- generation with a new scope epoch in one transaction. owner_canonical_project_thread is the only
-- authoritative read; it carries the permanent generation ID. No role receives a grant here.
-- Unit 0060 installs that view empty with the same five typed columns; this unit owns its source and replaces
-- the view as its last DDL step, after the storage, its guards and the writers exist.
USE nexus;
CREATE TABLE IF NOT EXISTS owner_canonical_project_thread_binding (
 owner_id BIGINT UNSIGNED PRIMARY KEY REFERENCES person(id),
 thread_id INT UNSIGNED NOT NULL UNIQUE REFERENCES owner_thread(id),
 project_id BIGINT UNSIGNED NOT NULL UNIQUE REFERENCES project(id),
 created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS owner_canonical_project_thread_generation (
 generation BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
 owner_id BIGINT UNSIGNED NOT NULL REFERENCES owner_canonical_project_thread_binding(owner_id),
 scope_epoch CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
 lead_provider_id BIGINT UNSIGNED NOT NULL REFERENCES provider(id),
 opened_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
 closed_at DATETIME(6) NULL,
 open_owner BIGINT UNSIGNED AS (IF(closed_at IS NULL,owner_id,NULL)) PERSISTENT,
 UNIQUE KEY one_open_generation (open_owner)
) ENGINE=InnoDB;
DELIMITER //
CREATE OR REPLACE TRIGGER owner_canonical_binding_new BEFORE INSERT ON owner_canonical_project_thread_binding FOR EACH ROW
BEGIN
 IF NOT EXISTS (SELECT 1 FROM owner_thread t JOIN project p ON p.id=NEW.project_id AND p.owner_person_id=t.owner_id
                WHERE t.id=NEW.thread_id AND t.owner_id=NEW.owner_id AND t.project_id IS NULL AND t.thread_key<>'first')
    OR EXISTS (SELECT 1 FROM manager_thread_epoch e WHERE e.thread_id=NEW.thread_id) THEN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_canonical_binding';
 END IF;
END//
CREATE OR REPLACE TRIGGER owner_canonical_binding_fixed BEFORE UPDATE ON owner_canonical_project_thread_binding FOR EACH ROW
BEGIN
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='immutable_binding';
END//
CREATE OR REPLACE TRIGGER owner_canonical_binding_kept BEFORE DELETE ON owner_canonical_project_thread_binding FOR EACH ROW
BEGIN
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='immutable_binding';
END//
CREATE OR REPLACE TRIGGER owner_canonical_generation_new BEFORE INSERT ON owner_canonical_project_thread_generation FOR EACH ROW
BEGIN
 IF NEW.closed_at IS NOT NULL THEN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='immutable_generation';
 END IF;
END//
-- The only permitted update closes an open generation; nothing else about it ever changes.
CREATE OR REPLACE TRIGGER owner_canonical_generation_close BEFORE UPDATE ON owner_canonical_project_thread_generation FOR EACH ROW
BEGIN
 IF OLD.closed_at IS NOT NULL OR NEW.closed_at IS NULL OR NEW.generation<>OLD.generation OR NEW.owner_id<>OLD.owner_id
    OR NEW.scope_epoch<>OLD.scope_epoch OR NEW.lead_provider_id<>OLD.lead_provider_id OR NEW.opened_at<>OLD.opened_at THEN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='immutable_generation';
 END IF;
END//
CREATE OR REPLACE TRIGGER owner_canonical_generation_kept BEFORE DELETE ON owner_canonical_project_thread_generation FOR EACH ROW
BEGIN
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='immutable_generation';
END//
-- Installer only. A repeated call with the same thread and project changes nothing; any other pair is refused.
CREATE OR REPLACE PROCEDURE owner_canonical_project_thread_bind(IN thread_in INT UNSIGNED, IN project_in BIGINT UNSIGNED, IN lead_key VARCHAR(40))
SQL SECURITY DEFINER
BEGIN
 DECLARE owner_ref BIGINT UNSIGNED;
 DECLARE lead_ref BIGINT UNSIGNED;
 DECLARE bound_thread INT UNSIGNED;
 DECLARE bound_project BIGINT UNSIGNED;
 DECLARE epoch_new CHAR(36) CHARACTER SET ascii COLLATE ascii_bin;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 SELECT id INTO owner_ref FROM person WHERE person_key='foundation-owner' AND is_active=1 FOR UPDATE;
 SELECT id INTO lead_ref FROM provider WHERE provider_key=lead_key AND is_active=1;
 IF owner_ref IS NULL OR lead_ref IS NULL OR thread_in IS NULL OR project_in IS NULL THEN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 SELECT thread_id,project_id INTO bound_thread,bound_project
 FROM owner_canonical_project_thread_binding WHERE owner_id=owner_ref FOR UPDATE;
 IF bound_thread IS NULL THEN
  INSERT INTO owner_canonical_project_thread_binding(owner_id,thread_id,project_id) VALUES(owner_ref,thread_in,project_in);
  SET epoch_new=UUID();
  INSERT INTO owner_canonical_project_thread_generation(owner_id,scope_epoch,lead_provider_id) VALUES(owner_ref,epoch_new,lead_ref);
  UPDATE manager_pair_scope SET scope_epoch=epoch_new WHERE thread_id=thread_in AND project_id=project_in;
 ELSEIF bound_thread<>thread_in OR bound_project<>project_in THEN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='binding_conflict';
 END IF;
 COMMIT;
END//
-- Every change is a new generation: the open one is closed, a new one opens with a new scope epoch, and an
-- existing export scope of the same thread and project follows it. Targets captured under the old epoch stop matching.
CREATE OR REPLACE PROCEDURE owner_canonical_project_thread_rotate(IN expected_generation BIGINT UNSIGNED, IN lead_key VARCHAR(40))
SQL SECURITY DEFINER
BEGIN
 DECLARE owner_ref BIGINT UNSIGNED;
 DECLARE thread_ref INT UNSIGNED;
 DECLARE project_ref BIGINT UNSIGNED;
 DECLARE open_ref BIGINT UNSIGNED;
 DECLARE lead_ref BIGINT UNSIGNED;
 DECLARE epoch_new CHAR(36) CHARACTER SET ascii COLLATE ascii_bin;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 SELECT b.owner_id,b.thread_id,b.project_id INTO owner_ref,thread_ref,project_ref
 FROM owner_canonical_project_thread_binding b JOIN person o ON o.id=b.owner_id
 WHERE o.person_key='foundation-owner' AND o.is_active=1 FOR UPDATE;
 SELECT generation,lead_provider_id INTO open_ref,lead_ref FROM owner_canonical_project_thread_generation
 WHERE owner_id=owner_ref AND closed_at IS NULL FOR UPDATE;
 IF owner_ref IS NULL OR open_ref IS NULL OR expected_generation IS NULL OR open_ref<>expected_generation THEN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='generation_conflict';
 END IF;
 IF lead_key IS NOT NULL THEN
  SET lead_ref=(SELECT id FROM provider WHERE provider_key=lead_key AND is_active=1);
  IF lead_ref IS NULL THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
  END IF;
 END IF;
 SET epoch_new=UUID();
 UPDATE owner_canonical_project_thread_generation SET closed_at=CURRENT_TIMESTAMP(6) WHERE generation=open_ref;
 INSERT INTO owner_canonical_project_thread_generation(owner_id,scope_epoch,lead_provider_id) VALUES(owner_ref,epoch_new,lead_ref);
 UPDATE manager_pair_scope SET scope_epoch=epoch_new WHERE thread_id=thread_ref AND project_id=project_ref;
 COMMIT;
END//
DELIMITER ;
CREATE OR REPLACE ALGORITHM=TEMPTABLE SQL SECURITY DEFINER VIEW owner_canonical_project_thread AS
 SELECT b.thread_id,b.project_id,b.owner_id,g.generation,g.scope_epoch
 FROM owner_canonical_project_thread_binding b
 JOIN owner_canonical_project_thread_generation g ON g.owner_id=b.owner_id AND g.closed_at IS NULL;
-- Local owner content: the binding names the owner; classify both tables as a whole.
INSERT INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id)
SELECT d.tab,d.col,'T3','while_active',d.purpose,'0061'
FROM (SELECT 'owner_canonical_project_thread_binding' AS tab,'' AS col,'installer binding of the system thread to the installation project' AS purpose
      UNION ALL SELECT 'owner_canonical_project_thread_binding','owner_id','owner identity'
      UNION ALL SELECT 'owner_canonical_project_thread_generation','','generations of the installer binding'
      UNION ALL SELECT 'owner_canonical_project_thread_generation','owner_id','owner identity') d
WHERE NOT EXISTS (SELECT 1 FROM data_class a WHERE a.table_name=d.tab AND a.column_name=d.col);
