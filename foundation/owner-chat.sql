-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Local single-owner installation. Apply once after foundation-mariadb.sql.
USE nexus;
CREATE TABLE owner_thread (
    id INT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
    thread_key VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
    owner_id BIGINT UNSIGNED NOT NULL REFERENCES person(id),
    project_id BIGINT UNSIGNED UNIQUE REFERENCES project(id),
    title VARCHAR(160) NOT NULL
) ENGINE=InnoDB;
CREATE TABLE owner_message (
    id BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
    thread_id INT UNSIGNED NOT NULL REFERENCES owner_thread(id),
    request_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
    body TEXT NOT NULL CHECK (CHAR_LENGTH(TRIM(body)) BETWEEN 1 AND 12000),
    submitted_at DATETIME(6) NOT NULL DEFAULT UTC_TIMESTAMP(6)
) ENGINE=InnoDB;

START TRANSACTION;
INSERT INTO person (person_key,display_name,kind,source,created_by)
VALUES ('foundation-owner','CEO','owner','foundation','installer');
INSERT INTO owner_thread (thread_key,owner_id,title)
SELECT 'first',id,'Prvý rozhovor' FROM person WHERE person_key='foundation-owner';
COMMIT;

CREATE SQL SECURITY DEFINER VIEW owner_console_threads AS
SELECT t.id,t.thread_key,t.title,p.project_key,p.display_name AS project_name
FROM owner_thread t JOIN person o ON o.id=t.owner_id
LEFT JOIN project p ON p.id=t.project_id
WHERE o.person_key='foundation-owner' AND o.is_active=1
AND (t.project_id IS NULL OR (p.owner_person_id=o.id AND p.is_active=1));

CREATE SQL SECURITY DEFINER VIEW owner_console_messages AS
SELECT m.id,m.thread_id,m.body,m.submitted_at
FROM owner_message m JOIN owner_console_threads t ON t.id=m.thread_id;

DELIMITER //
CREATE PROCEDURE owner_post(IN dest INT UNSIGNED, IN rid CHAR(36), IN content TEXT)
SQL SECURITY DEFINER
BEGIN
    DECLARE found_thread INT UNSIGNED;
    DECLARE old_thread INT UNSIGNED;
    DECLARE old_body TEXT;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
    START TRANSACTION;
    SELECT t.id INTO found_thread FROM owner_console_threads t WHERE t.id=dest FOR UPDATE;
    IF found_thread IS NULL OR rid IS NULL OR rid NOT REGEXP '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
       OR content IS NULL OR CHAR_LENGTH(TRIM(content)) NOT BETWEEN 1 AND 12000 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
    END IF;
    INSERT INTO owner_message(thread_id,request_id,body) VALUES(dest,rid,content)
    ON DUPLICATE KEY UPDATE request_id=request_id;
    SELECT thread_id,body INTO old_thread,old_body FROM owner_message WHERE request_id=rid;
    IF old_thread<>dest OR BINARY old_body<>BINARY content THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
    END IF;
    COMMIT;
END//
CREATE PROCEDURE owner_create_project(IN rid CHAR(36), IN title_in VARCHAR(160))
SQL SECURITY DEFINER
BEGIN
    DECLARE owner_ref BIGINT UNSIGNED;
    DECLARE project_ref BIGINT UNSIGNED;
    DECLARE existing_name VARCHAR(180);
    DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
    START TRANSACTION;
    SELECT id INTO owner_ref FROM person WHERE person_key='foundation-owner' AND is_active=1 FOR UPDATE;
    IF owner_ref IS NULL OR title_in IS NULL OR CHAR_LENGTH(TRIM(title_in))=0 OR rid IS NULL
       OR rid NOT REGEXP '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
    END IF;
    SELECT id,display_name INTO project_ref,existing_name FROM project WHERE project_key=CONCAT('owner-',rid);
    IF project_ref IS NULL THEN
        INSERT INTO project(project_key,display_name,status,owner_person_id,source,created_by)
        VALUES(CONCAT('owner-',rid),title_in,'active',owner_ref,'foundation','owner-console');
        INSERT INTO owner_thread(thread_key,owner_id,project_id,title)
        VALUES(rid,owner_ref,LAST_INSERT_ID(),title_in);
    ELSEIF BINARY existing_name<>BINARY title_in THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
    END IF;
    COMMIT;
END//
DELIMITER ;
CREATE ROLE nexus_owner_console;
GRANT SELECT ON nexus.owner_console_threads TO nexus_owner_console;
GRANT SELECT ON nexus.owner_console_messages TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_post TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_create_project TO nexus_owner_console;
