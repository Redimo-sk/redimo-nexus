-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
USE nexus;
CREATE TABLE IF NOT EXISTS owner_coordination_thread (
    owner_id BIGINT UNSIGNED PRIMARY KEY REFERENCES person(id),
    thread_id INT UNSIGNED NOT NULL UNIQUE REFERENCES owner_thread(id)
) ENGINE=InnoDB;

CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_checklist_scopes AS
 SELECT t.id AS thread_id,s.project_key,IF(b.thread_id IS NULL,0,1) AS system_scope
 FROM owner_console_threads s JOIN owner_thread t ON t.id=s.id
 LEFT JOIN owner_coordination_thread b ON b.owner_id=t.owner_id AND b.thread_id=t.id;
GRANT SELECT ON nexus.owner_console_checklist_scopes TO nexus_owner_console;

CREATE TABLE IF NOT EXISTS owner_checklist (
    id BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
    owner_id BIGINT UNSIGNED NOT NULL REFERENCES person(id),
    thread_id INT UNSIGNED NULL REFERENCES owner_thread(id),
    project_id BIGINT UNSIGNED NULL REFERENCES project(id),
    list_key VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    title VARCHAR(255) NOT NULL,
    CHECK ((thread_id IS NULL) <> (project_id IS NULL)),
    UNIQUE (owner_id,thread_id,list_key),
    UNIQUE (owner_id,project_id,list_key)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS owner_checklist_item (
    checklist_id BIGINT UNSIGNED NOT NULL REFERENCES owner_checklist(id),
    item_key VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    position INT UNSIGNED NOT NULL,
    title VARCHAR(255) NOT NULL,
    state ENUM('pending','in_progress','done','blocked','skipped') NOT NULL,
    PRIMARY KEY (checklist_id,item_key),
    UNIQUE(checklist_id,position)
) ENGINE=InnoDB;

CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_checklists AS
 SELECT t.id AS thread_id, IF(c.project_id IS NULL,'thread','project') AS scope,
        c.list_key,c.title AS list_title,i.item_key,i.title AS item_title,i.position,i.state
 FROM owner_console_threads s JOIN owner_thread t ON t.id=s.id
 JOIN owner_checklist c ON c.owner_id=t.owner_id AND
      (c.thread_id=t.id OR (c.project_id=t.project_id AND c.thread_id IS NULL))
 LEFT JOIN owner_checklist_item i ON i.checklist_id=c.id;
GRANT SELECT ON nexus.owner_console_checklists TO nexus_owner_console;

-- Local owner content. Treat labels and imported keys as potentially personal.
INSERT INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id) VALUES
 ('owner_coordination_thread','','T3','while_active','owner coordination thread binding','0056'),
 ('owner_coordination_thread','owner_id','T3','while_active','owner identity','0056'),
 ('owner_checklist','','T3','while_active','scoped local checklist','0056'),
 ('owner_checklist','owner_id','T3','while_active','owner identity','0056'),
 ('owner_checklist','title','T3','while_active','owner supplied checklist title','0056'),
 ('owner_checklist','list_key','T3','while_active','owner supplied checklist identifier','0056'),
 ('owner_checklist_item','','T3','while_active','scoped local checklist items','0056'),
 ('owner_checklist_item','title','T3','while_active','owner supplied item title','0056'),
 ('owner_checklist_item','item_key','T3','while_active','owner supplied item identifier','0056')
ON DUPLICATE KEY UPDATE table_name=VALUES(table_name);
