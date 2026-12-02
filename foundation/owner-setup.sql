-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Run after notifications.sql. Existing messages, attempts and replies are retained.
USE nexus;
CREATE TABLE IF NOT EXISTS owner_setup_decision (
    revision BIGINT UNSIGNED PRIMARY KEY,
    owner_id BIGINT UNSIGNED NOT NULL REFERENCES person(id),
    request_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
    step ENUM('managers','nodes','path','manager_count','manager_slot') NOT NULL,
    choice VARCHAR(10) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    decided_at DATETIME(6) NOT NULL DEFAULT UTC_TIMESTAMP(6)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS owner_setup_manager (
    decision_revision BIGINT UNSIGNED NOT NULL REFERENCES owner_setup_decision(revision),
    provider_id BIGINT UNSIGNED NOT NULL REFERENCES provider(id),
    position TINYINT UNSIGNED NOT NULL CHECK(position BETWEEN 1 AND 3),
    UNIQUE(decision_revision,position),
    PRIMARY KEY (decision_revision,provider_id)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS owner_setup_lock (
    singleton TINYINT PRIMARY KEY CHECK(singleton=1)
) ENGINE=InnoDB;
INSERT INTO owner_setup_lock VALUES(1) ON DUPLICATE KEY UPDATE singleton=singleton;
ALTER TABLE owner_setup_decision
    MODIFY step ENUM('managers','nodes','path','manager_count','manager_slot') NOT NULL,
    ADD COLUMN IF NOT EXISTS roster_start BIGINT UNSIGNED NULL REFERENCES owner_setup_decision(revision);
ALTER TABLE owner_thread ADD COLUMN IF NOT EXISTS detail VARCHAR(255) NULL;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_threads AS
    SELECT t.id,t.thread_key,t.title,p.project_key,p.display_name AS project_name,t.detail
    FROM owner_thread t JOIN person o ON o.id=t.owner_id
    LEFT JOIN project p ON p.id=t.project_id
    WHERE o.person_key='foundation-owner' AND o.is_active=1
      AND (t.project_id IS NULL OR (p.owner_person_id=o.id AND p.is_active=1));
UPDATE owner_thread t JOIN person o ON o.id=t.owner_id SET
    t.title='Koordinácia ekosystému',t.detail='Hlavné koordinačné vlákno CEO a manažérov L0+.'
WHERE t.thread_key='first' AND o.person_key='foundation-owner' AND EXISTS
    (SELECT 1 FROM owner_setup_decision d WHERE d.owner_id=o.id AND d.step='path');

-- A legacy whole-roster decision or the last slot of a counted draft activates the roster.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_setup_commits AS
    SELECT d.revision,COALESCE(d.roster_start,d.revision) AS start_revision,CAST(d.choice AS UNSIGNED) AS target
    FROM owner_setup_decision d LEFT JOIN owner_setup_decision c ON c.revision=d.roster_start
    WHERE d.step='managers' OR (d.step='manager_slot' AND c.step='manager_count' AND d.choice=c.choice);
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_setup_members AS
    SELECT COALESCE(d.roster_start,d.revision) AS start_revision,m.position,p.provider_key,m.provider_id
    FROM owner_setup_manager m JOIN owner_setup_decision d ON d.revision=m.decision_revision
    JOIN provider p ON p.id=m.provider_id;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_setup AS
    SELECT COALESCE((SELECT MAX(revision) FROM owner_setup_decision),0) AS revision,
        c.target AS managers_target,
        (SELECT JSON_ARRAYAGG(provider_key ORDER BY position) FROM owner_setup_members WHERE start_revision=c.start_revision) AS manager_providers,
        (SELECT CAST(choice AS UNSIGNED) FROM owner_setup_decision WHERE step='nodes' ORDER BY revision DESC LIMIT 1) AS nodes_target,
        (SELECT choice FROM owner_setup_decision WHERE step='path' ORDER BY revision DESC LIMIT 1) AS path,
        (SELECT verified_nodes FROM notification_topology_evidence ORDER BY source_revision DESC LIMIT 1) AS verified_nodes,
        d.revision AS draft_revision,CAST(d.choice AS UNSIGNED) AS draft_target,
        (SELECT JSON_ARRAYAGG(provider_key ORDER BY position) FROM owner_setup_members WHERE start_revision=d.revision) AS draft_providers
    FROM owner_setup_lock l LEFT JOIN owner_setup_commits c ON c.revision=(SELECT MAX(revision) FROM owner_setup_commits)
    LEFT JOIN owner_setup_decision d ON d.revision=(SELECT MAX(revision) FROM owner_setup_decision WHERE step='manager_count')
        AND d.revision>COALESCE(c.revision,0) WHERE l.singleton=1;
DELIMITER //
CREATE OR REPLACE PROCEDURE owner_change_setup_roster(IN rid CHAR(36), IN expected BIGINT UNSIGNED,
                      IN action_step VARCHAR(16), IN new_choice VARCHAR(12), IN roster TEXT)
SQL SECURITY DEFINER
BEGIN
    DECLARE locked TINYINT;
    DECLARE who,prior,saved,draft_id BIGINT UNSIGNED;
    DECLARE draft_size INT;
    DECLARE original_step,original_choice VARCHAR(16);
    DECLARE managers,nodes,n,i INT DEFAULT 0;
    DECLARE slot VARCHAR(128);
    DECLARE current_roster TEXT;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
    START TRANSACTION;
    SELECT singleton INTO locked FROM owner_setup_lock WHERE singleton=1 FOR UPDATE;
    SELECT id INTO who FROM person WHERE person_key='foundation-owner' AND is_active=1;
    IF locked IS NULL OR who IS NULL OR expected IS NULL OR rid IS NULL OR BINARY rid NOT REGEXP '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
       OR action_step IS NULL OR new_choice IS NULL OR NOT (
        (BINARY action_step IN ('managers','nodes','manager_count','manager_slot') AND BINARY new_choice IN ('1','2','3')) OR
        (BINARY action_step='path' AND BINARY new_choice IN ('new','migration'))) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
    END IF;
    IF roster IS NOT NULL THEN
        IF action_step NOT IN ('managers','manager_slot') OR JSON_VALID(roster)<>1 THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
        END IF;
        SET n=JSON_LENGTH(roster);
        IF JSON_TYPE(roster)<>'ARRAY' OR n<>IF(action_step='manager_slot',1,CAST(new_choice AS UNSIGNED)) THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
        END IF;
    END IF;
    IF action_step='manager_slot' AND roster IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request'; END IF;
    SELECT revision,step,choice INTO saved,original_step,original_choice FROM owner_setup_decision WHERE request_id=rid;
    IF saved IS NOT NULL THEN
        IF expected<>saved-1 OR BINARY action_step<>original_step OR BINARY new_choice<>original_choice
           OR n<>(SELECT COUNT(*) FROM owner_setup_manager WHERE decision_revision=saved)
           OR EXISTS(SELECT 1 FROM owner_setup_manager m JOIN provider p ON p.id=m.provider_id
                     WHERE m.decision_revision=saved AND BINARY p.provider_key<>BINARY JSON_UNQUOTE(JSON_EXTRACT(roster,CONCAT('$[',IF(action_step='manager_slot',0,m.position-1),']')))) THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
        END IF;
    ELSE
        SELECT revision,managers_target,nodes_target,manager_providers,draft_revision,draft_target
        INTO prior,managers,nodes,current_roster,draft_id,draft_size FROM owner_console_setup;
        IF action_step='managers' AND roster IS NULL AND current_roster IS NOT NULL THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
        END IF;
        IF expected<>prior THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict'; END IF;
        IF (managers IS NULL AND action_step NOT IN ('managers','manager_count','manager_slot'))
           OR (action_step='path' AND nodes IS NULL) THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='setup_step_required';
        END IF;
        IF roster IS NOT NULL THEN
            WHILE i<n DO
                IF JSON_TYPE(JSON_EXTRACT(roster,CONCAT('$[',i,']')))<>'STRING' THEN
                    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
                END IF;
                SET slot=JSON_UNQUOTE(JSON_EXTRACT(roster,CONCAT('$[',i,']')));
                IF NOT EXISTS (SELECT 1 FROM owner_console_l0_catalog WHERE BINARY provider_key=BINARY slot) THEN
                    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
                END IF;
                SET i=i+1;
            END WHILE;
            IF n<>(SELECT COUNT(*) FROM owner_console_l0_catalog c
                  WHERE JSON_CONTAINS(roster,JSON_QUOTE(c.provider_key))) THEN
                SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
            END IF;
        END IF;
        IF action_step='manager_slot' AND (draft_id IS NULL OR CAST(new_choice AS UNSIGNED)>draft_size
            OR CAST(new_choice AS UNSIGNED)<>1+(SELECT COUNT(*) FROM owner_setup_members WHERE start_revision=draft_id)
            OR EXISTS (SELECT 1 FROM owner_setup_members WHERE start_revision=draft_id AND BINARY provider_key=BINARY slot)) THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
        END IF;
        SET saved=prior+1;
        INSERT INTO owner_setup_decision(revision,owner_id,request_id,step,choice,roster_start)
            VALUES(saved,who,rid,action_step,new_choice,IF(action_step='manager_slot',draft_id,NULL));
        IF roster IS NOT NULL THEN
            INSERT INTO owner_setup_manager(decision_revision,provider_id,position)
                SELECT saved,p.id,IF(action_step='manager_slot',CAST(new_choice AS UNSIGNED),j.ord) FROM JSON_TABLE(roster,'$[*]' COLUMNS(
                    ord FOR ORDINALITY, slot_key VARCHAR(40) PATH '$')) j
                JOIN owner_console_l0_catalog c ON BINARY c.provider_key=BINARY j.slot_key
                JOIN provider p ON p.provider_key=c.provider_key;
            IF ROW_COUNT()<>n THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request'; END IF;
        END IF;
        IF action_step='path' THEN
            UPDATE owner_thread SET title='Koordinácia ekosystému',detail='Hlavné koordinačné vlákno CEO a manažérov L0+.'
            WHERE thread_key='first' AND owner_id=who;
        END IF;
    END IF;
    COMMIT;
    SELECT saved AS saved_revision;
END//
CREATE OR REPLACE PROCEDURE owner_change_setup(IN rid CHAR(36), IN expected BIGINT UNSIGNED,
                      IN action_step VARCHAR(16), IN new_choice VARCHAR(12))
SQL SECURITY DEFINER
BEGIN
    CALL owner_change_setup_roster(rid,expected,action_step,new_choice,NULL);
END//
CREATE OR REPLACE PROCEDURE owner_require_migration()
SQL SECURITY DEFINER
BEGIN
    DECLARE locked TINYINT;
    DECLARE selected_path VARCHAR(10);
    SELECT singleton INTO locked FROM owner_setup_lock WHERE singleton=1 FOR UPDATE;
    SELECT choice INTO selected_path FROM owner_setup_decision WHERE step='path' ORDER BY revision DESC LIMIT 1 LOCK IN SHARE MODE;
    IF locked IS NULL OR NOT (selected_path <=> 'migration') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='setup_migration_required';
    END IF;
END//
CREATE OR REPLACE TRIGGER enforce_setup_migration BEFORE INSERT ON owner_migration_attempt FOR EACH ROW
BEGIN
    DECLARE roster_revision BIGINT UNSIGNED;
    CALL owner_require_migration();
    SELECT start_revision INTO roster_revision FROM owner_setup_commits WHERE TRUE
        ORDER BY revision DESC LIMIT 1 LOCK IN SHARE MODE;
    IF EXISTS (SELECT 1 FROM owner_setup_members WHERE start_revision=roster_revision)
       AND NOT EXISTS (SELECT 1 FROM owner_setup_members WHERE start_revision=roster_revision
                       AND provider_id=NEW.provider_id) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='provider_not_selected';
    END IF;
END//
DELIMITER ;
GRANT SELECT ON nexus.owner_console_setup TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_change_setup_roster TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_change_setup TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_require_migration TO nexus_owner_console;
