-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Run after notifications.sql. Existing messages, attempts and replies are retained.
USE nexus;
CREATE TABLE IF NOT EXISTS owner_setup_decision (
    revision BIGINT UNSIGNED PRIMARY KEY,
    owner_id BIGINT UNSIGNED NOT NULL REFERENCES person(id),
    request_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
    step ENUM('managers','nodes','path') NOT NULL,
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
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_setup AS
    SELECT COALESCE(MAX(revision),0) AS revision,
        (SELECT CAST(choice AS UNSIGNED) FROM owner_setup_decision WHERE step='managers' ORDER BY revision DESC LIMIT 1) AS managers_target,
        (SELECT JSON_ARRAYAGG(p.provider_key ORDER BY m.position) FROM owner_setup_manager m
         JOIN provider p ON p.id=m.provider_id WHERE m.decision_revision=(
            SELECT MAX(revision) FROM owner_setup_decision WHERE step='managers')) AS manager_providers,
        (SELECT CAST(choice AS UNSIGNED) FROM owner_setup_decision WHERE step='nodes' ORDER BY revision DESC LIMIT 1) AS nodes_target,
        (SELECT choice FROM owner_setup_decision WHERE step='path' ORDER BY revision DESC LIMIT 1) AS path,
        (SELECT verified_nodes FROM notification_topology_evidence ORDER BY source_revision DESC LIMIT 1) AS verified_nodes
    FROM owner_setup_decision;
DELIMITER //
CREATE OR REPLACE PROCEDURE owner_change_setup_roster(IN rid CHAR(36), IN expected BIGINT UNSIGNED,
                      IN action_step VARCHAR(12), IN new_choice VARCHAR(12), IN roster TEXT)
SQL SECURITY DEFINER
BEGIN
    DECLARE locked TINYINT;
    DECLARE who,prior,saved BIGINT UNSIGNED;
    DECLARE original_step,original_choice VARCHAR(12);
    DECLARE managers,nodes,n,i INT DEFAULT 0;
    DECLARE slot VARCHAR(128);
    DECLARE current_roster TEXT;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
    START TRANSACTION;
    SELECT singleton INTO locked FROM owner_setup_lock WHERE singleton=1 FOR UPDATE;
    SELECT id INTO who FROM person WHERE person_key='foundation-owner' AND is_active=1;
    IF locked IS NULL OR who IS NULL OR expected IS NULL OR rid IS NULL OR BINARY rid NOT REGEXP '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
       OR action_step IS NULL OR new_choice IS NULL OR NOT (
        (BINARY action_step IN ('managers','nodes') AND BINARY new_choice IN ('1','2','3')) OR
        (BINARY action_step='path' AND BINARY new_choice IN ('new','migration'))) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
    END IF;
    IF roster IS NOT NULL THEN
        IF action_step<>'managers' OR JSON_VALID(roster)<>1 THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
        END IF;
        SET n=JSON_LENGTH(roster);
        IF JSON_TYPE(roster)<>'ARRAY' OR n<>CAST(new_choice AS UNSIGNED) THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
        END IF;
    END IF;
    SELECT revision,step,choice INTO saved,original_step,original_choice FROM owner_setup_decision WHERE request_id=rid;
    IF saved IS NOT NULL THEN
        IF expected<>saved-1 OR BINARY action_step<>original_step OR BINARY new_choice<>original_choice
           OR n<>(SELECT COUNT(*) FROM owner_setup_manager WHERE decision_revision=saved)
           OR EXISTS(SELECT 1 FROM owner_setup_manager m JOIN provider p ON p.id=m.provider_id
                     WHERE m.decision_revision=saved AND NOT JSON_CONTAINS(roster,JSON_QUOTE(p.provider_key))) THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
        END IF;
    ELSE
        SELECT revision,managers_target,nodes_target,manager_providers INTO prior,managers,nodes,current_roster FROM owner_console_setup;
        IF action_step='managers' AND roster IS NULL AND current_roster IS NOT NULL THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
        END IF;
        IF expected<>prior THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict'; END IF;
        IF (managers IS NULL AND action_step<>'managers')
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
        SET saved=prior+1;
        INSERT INTO owner_setup_decision(revision,owner_id,request_id,step,choice)
            VALUES(saved,who,rid,action_step,new_choice);
        IF roster IS NOT NULL THEN
            INSERT INTO owner_setup_manager(decision_revision,provider_id,position)
                SELECT saved,p.id,j.ord FROM JSON_TABLE(roster,'$[*]' COLUMNS(
                    ord FOR ORDINALITY, slot_key VARCHAR(40) PATH '$')) j
                JOIN owner_console_l0_catalog c ON BINARY c.provider_key=BINARY j.slot_key
                JOIN provider p ON p.provider_key=c.provider_key;
            IF ROW_COUNT()<>n THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request'; END IF;
        END IF;
    END IF;
    COMMIT;
    SELECT saved AS saved_revision;
END//
CREATE OR REPLACE PROCEDURE owner_change_setup(IN rid CHAR(36), IN expected BIGINT UNSIGNED,
                      IN action_step VARCHAR(12), IN new_choice VARCHAR(12))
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
    SELECT revision INTO roster_revision FROM owner_setup_decision WHERE step='managers'
        ORDER BY revision DESC LIMIT 1 LOCK IN SHARE MODE;
    IF EXISTS (SELECT 1 FROM owner_setup_manager WHERE decision_revision=roster_revision)
       AND NOT EXISTS (SELECT 1 FROM owner_setup_manager WHERE decision_revision=roster_revision
                       AND provider_id=NEW.provider_id) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='provider_not_selected';
    END IF;
END//
DELIMITER ;
GRANT SELECT ON nexus.owner_console_setup TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_change_setup_roster TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_change_setup TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_require_migration TO nexus_owner_console;
