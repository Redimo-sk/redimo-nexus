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
CREATE TABLE IF NOT EXISTS owner_setup_lock (
    singleton TINYINT PRIMARY KEY CHECK(singleton=1)
) ENGINE=InnoDB;
INSERT INTO owner_setup_lock VALUES(1) ON DUPLICATE KEY UPDATE singleton=singleton;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_setup AS
    SELECT COALESCE(MAX(revision),0) AS revision,
        (SELECT CAST(choice AS UNSIGNED) FROM owner_setup_decision WHERE step='managers' ORDER BY revision DESC LIMIT 1) AS managers_target,
        (SELECT CAST(choice AS UNSIGNED) FROM owner_setup_decision WHERE step='nodes' ORDER BY revision DESC LIMIT 1) AS nodes_target,
        (SELECT choice FROM owner_setup_decision WHERE step='path' ORDER BY revision DESC LIMIT 1) AS path,
        (SELECT verified_nodes FROM notification_topology_evidence ORDER BY source_revision DESC LIMIT 1) AS verified_nodes
    FROM owner_setup_decision;
DELIMITER //
CREATE OR REPLACE PROCEDURE owner_change_setup(IN rid CHAR(36), IN expected BIGINT UNSIGNED,
                      IN action_step VARCHAR(12), IN new_choice VARCHAR(12))
SQL SECURITY DEFINER
BEGIN
    DECLARE locked TINYINT;
    DECLARE who,prior,saved BIGINT UNSIGNED;
    DECLARE original_step,original_choice VARCHAR(12);
    DECLARE managers,nodes INT;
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
    SELECT revision,step,choice INTO saved,original_step,original_choice FROM owner_setup_decision WHERE request_id=rid;
    IF saved IS NOT NULL THEN
        IF expected<>saved-1 OR BINARY action_step<>original_step OR BINARY new_choice<>original_choice THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
        END IF;
    ELSE
        SELECT revision,managers_target,nodes_target INTO prior,managers,nodes FROM owner_console_setup;
        IF expected<>prior THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict'; END IF;
        IF (managers IS NULL AND action_step<>'managers')
           OR (action_step='path' AND nodes IS NULL) THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='setup_step_required';
        END IF;
        SET saved=prior+1;
        INSERT INTO owner_setup_decision(revision,owner_id,request_id,step,choice)
            VALUES(saved,who,rid,action_step,new_choice);
    END IF;
    COMMIT;
    SELECT saved AS saved_revision;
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
    CALL owner_require_migration();
END//
DELIMITER ;
GRANT SELECT ON nexus.owner_console_setup TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_change_setup TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_require_migration TO nexus_owner_console;
