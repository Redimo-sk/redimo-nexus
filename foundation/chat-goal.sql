-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Additive, replayable upgrade after owner-chat.sql, migration-task.sql and provider-mode.sql.
USE nexus;
CREATE TABLE IF NOT EXISTS owner_goal_revision (
    thread_id INT UNSIGNED NOT NULL REFERENCES owner_thread(id),
    revision BIGINT UNSIGNED NOT NULL,
    request_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
    owner_id BIGINT UNSIGNED NOT NULL REFERENCES person(id),
    goal_text VARCHAR(240),
    linked_request_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin REFERENCES owner_migration_attempt(request_id),
    set_at DATETIME(6) NOT NULL DEFAULT UTC_TIMESTAMP(6),
    PRIMARY KEY (thread_id,revision)
) ENGINE=InnoDB;

-- Earlier releases recorded submission time only. Never invent completion dates.
ALTER TABLE owner_migration_attempt ADD COLUMN IF NOT EXISTS answered_at DATETIME(6) NULL;
DELIMITER //
CREATE OR REPLACE TRIGGER stamp_goal_answer_insert BEFORE INSERT ON owner_migration_attempt FOR EACH ROW
BEGIN
    SET NEW.answered_at=IF(NEW.status='answered',UTC_TIMESTAMP(6),NULL);
END//
CREATE OR REPLACE TRIGGER stamp_goal_answer_update BEFORE UPDATE ON owner_migration_attempt FOR EACH ROW
BEGIN
    IF OLD.status<>'answered' AND NEW.status='answered' THEN SET NEW.answered_at=UTC_TIMESTAMP(6);
    ELSE SET NEW.answered_at=OLD.answered_at; END IF;
END//
CREATE OR REPLACE PROCEDURE owner_change_first_goal(IN rid CHAR(36),IN expected BIGINT UNSIGNED,
                                                    IN wording TEXT,IN link_id CHAR(36))
SQL SECURITY DEFINER
BEGIN
    DECLARE dest INT UNSIGNED;
    DECLARE who,prior,saved BIGINT UNSIGNED;
    DECLARE original TEXT;
    DECLARE original_link CHAR(36);
    DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
    START TRANSACTION;
    SELECT t.id,t.owner_id INTO dest,who FROM owner_thread t JOIN owner_console_threads s ON s.id=t.id
        WHERE s.thread_key='first' FOR UPDATE;
    IF dest IS NULL OR rid IS NULL OR BINARY rid NOT REGEXP '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
       OR expected IS NULL OR (wording IS NULL AND link_id IS NOT NULL)
       OR (wording IS NOT NULL AND (CHAR_LENGTH(TRIM(wording)) NOT BETWEEN 1 AND 240 OR wording REGEXP '[[:cntrl:]]')) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
    END IF;
    SELECT revision,goal_text,linked_request_id INTO saved,original,original_link
        FROM owner_goal_revision WHERE request_id=rid AND thread_id=dest;
    IF saved IS NOT NULL THEN
        IF expected<>saved-1 OR NOT (BINARY original <=> BINARY wording) OR NOT (BINARY original_link <=> BINARY link_id) THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
        END IF;
    ELSE
        SELECT COALESCE(MAX(revision),0) INTO prior FROM owner_goal_revision WHERE thread_id=dest;
        IF expected<>prior THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict'; END IF;
        IF link_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM owner_migration_attempt WHERE request_id=link_id AND thread_id=dest
        ) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='unknown_goal_work'; END IF;
        SET saved=prior+1;
        INSERT INTO owner_goal_revision(thread_id,revision,request_id,owner_id,goal_text,linked_request_id)
            VALUES(dest,saved,rid,who,wording,link_id);
    END IF;
    COMMIT;
    SELECT saved AS saved_revision;
END//
DELIMITER ;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_goal_history AS
    SELECT r.revision,r.goal_text,r.linked_request_id,r.set_at,r.owner_id AS actor_id,p.display_name AS actor
    FROM owner_goal_revision r JOIN owner_console_threads t ON t.id=r.thread_id
    JOIN person p ON p.id=r.owner_id WHERE t.thread_key='first';
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_goal_work AS
    SELECT a.request_id,a.attempt_no,p.provider_key AS provider,a.access_mode AS mode,a.status,a.run_id,
           a.submitted_at,a.answered_at,t.owner_id AS actor_id,o.display_name AS actor
    FROM owner_migration_attempt a JOIN owner_console_threads s ON s.id=a.thread_id
    JOIN owner_thread t ON t.id=s.id JOIN person o ON o.id=t.owner_id
    JOIN provider p ON p.id=a.provider_id WHERE s.thread_key='first';
GRANT SELECT ON nexus.owner_console_goal_history TO nexus_owner_console;
GRANT SELECT ON nexus.owner_console_goal_work TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_change_first_goal TO nexus_owner_console;
