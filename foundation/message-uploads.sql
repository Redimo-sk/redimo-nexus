-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Re-runnable, additive storage. Existing message bodies and IDs remain in place.
USE nexus;
ALTER TABLE owner_message ADD COLUMN IF NOT EXISTS draft_provider_id BIGINT UNSIGNED
    NULL REFERENCES provider(id);
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_messages AS
    SELECT m.id,m.thread_id,m.body,m.submitted_at,p.provider_key AS draft_for
    FROM owner_message m JOIN owner_console_threads t ON t.id=m.thread_id
    LEFT JOIN provider p ON p.id=m.draft_provider_id;
CREATE TABLE IF NOT EXISTS owner_message_recipient (
    message_id BIGINT UNSIGNED NOT NULL REFERENCES owner_message(id),
    provider_id BIGINT UNSIGNED NOT NULL REFERENCES provider(id),
    PRIMARY KEY (message_id,provider_id)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS owner_message_upload (
    id BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
    message_id BIGINT UNSIGNED NOT NULL REFERENCES owner_message(id),
    position TINYINT UNSIGNED NOT NULL CHECK(position<3),
    name VARCHAR(180) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
    content MEDIUMBLOB NOT NULL CHECK(OCTET_LENGTH(content) BETWEEN 1 AND 1048576),
    body_omitted BOOLEAN NOT NULL DEFAULT FALSE CHECK(NOT body_omitted OR position=0),
    UNIQUE(message_id,position)
) ENGINE=InnoDB;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_uploads AS
    SELECT u.id,u.message_id,u.position,u.name,OCTET_LENGTH(u.content) AS size,u.body_omitted
    FROM owner_message_upload u JOIN owner_console_messages m ON m.id=u.message_id;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_download AS
    SELECT u.id,u.name,u.content FROM owner_message_upload u JOIN owner_console_messages m ON m.id=u.message_id;

DELIMITER //
CREATE OR REPLACE PROCEDURE owner_store_message(IN dest INT UNSIGNED,IN rid CHAR(36),IN content TEXT,IN files MEDIUMTEXT,
                                               IN draft_slot VARCHAR(16),IN targets TEXT,IN online_slots TEXT,OUT stored_id BIGINT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
    DECLARE who,mid,recipient,previous_recipient BIGINT UNSIGNED;
    DECLARE target,previous_thread INT UNSIGNED;
    DECLARE project_scope BIGINT UNSIGNED;
    DECLARE k,locked,valid_count INT DEFAULT 0;
    DECLARE slot_name VARCHAR(40);
    DECLARE previous_body TEXT;
    DECLARE i,n,total INT UNSIGNED DEFAULT 0;
    DECLARE entry JSON;
    DECLARE file_name TEXT;
    DECLARE encoded MEDIUMTEXT;
    DECLARE bytes MEDIUMBLOB;
    DECLARE existed,omitted BOOLEAN DEFAULT FALSE;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
    START TRANSACTION;
    -- Serialize request IDs across all of this owner's threads, including a
    -- same-ID race specifying two different destinations.
    IF JSON_VALID(targets)<>1 OR targets IS NULL OR JSON_TYPE(targets)<>'ARRAY' OR JSON_LENGTH(targets)>3
       OR JSON_VALID(online_slots)<>1 OR online_slots IS NULL OR JSON_TYPE(online_slots)<>'ARRAY' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
    END IF;
    IF JSON_LENGTH(targets)>0 THEN
        SELECT singleton INTO locked FROM owner_setup_lock WHERE singleton=1 FOR UPDATE;
    END IF;
    SELECT id INTO who FROM person WHERE person_key='foundation-owner' AND is_active=1 FOR UPDATE;
    SELECT id INTO target FROM owner_console_threads WHERE id=dest FOR UPDATE;
    IF who IS NULL OR target IS NULL OR rid IS NULL OR BINARY rid NOT REGEXP '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
       OR content IS NULL OR CHAR_LENGTH(content)>12000 OR files IS NULL OR JSON_VALID(files)<>1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
    END IF;
    IF draft_slot IS NOT NULL THEN
        IF NOT EXISTS (SELECT 1 FROM owner_console_l0_catalog WHERE BINARY provider_key=BINARY draft_slot) OR NOT EXISTS (
            SELECT 1 FROM owner_console_threads WHERE id=dest AND thread_key='first'
        ) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request'; END IF;
        SELECT id INTO recipient FROM provider WHERE provider_key=draft_slot;
        IF recipient IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request'; END IF;
    END IF;
    SET n=JSON_LENGTH(files);
    IF JSON_TYPE(files)<>'ARRAY' OR n>3 OR (CHAR_LENGTH(TRIM(content))=0 AND (n=0 OR CHAR_LENGTH(content)>0)) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
    END IF;
    SELECT id,thread_id,body,draft_provider_id INTO mid,previous_thread,previous_body,previous_recipient FROM owner_message WHERE request_id=rid FOR UPDATE;
    SET existed=mid IS NOT NULL;
    IF existed THEN
        SELECT COALESCE(MAX(body_omitted),0) INTO omitted FROM owner_message_upload WHERE message_id=mid;
        IF JSON_LENGTH(targets)<>(SELECT COUNT(*) FROM owner_message_recipient WHERE message_id=mid) OR NOT (previous_recipient <=> recipient) OR previous_thread<>dest OR BINARY IF(omitted,'',previous_body)<>BINARY content
           OR n<>(SELECT COUNT(*) FROM owner_message_upload WHERE message_id=mid) THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
        END IF;
    ELSE
        -- U+FFFC represents the embedded object in the original nonempty text column.
        INSERT INTO owner_message(thread_id,request_id,body,draft_provider_id)
            VALUES(dest,rid,IF(content='',CONVERT(0xEFBFBC USING utf8mb4),content),recipient);
        SET mid=LAST_INSERT_ID();
    END IF;
    WHILE k<JSON_LENGTH(targets) DO
        IF JSON_TYPE(JSON_EXTRACT(targets,CONCAT('$[',k,']')))<>'STRING' THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
        END IF;
        SET slot_name=JSON_UNQUOTE(JSON_EXTRACT(targets,CONCAT('$[',k,']')));
        IF NOT (BINARY slot_name REGEXP '^[a-z][a-z0-9_]{0,15}$') THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
        END IF;
        IF k>0 AND
          (BINARY slot_name=BINARY JSON_UNQUOTE(JSON_EXTRACT(targets,'$[0]')) OR
           (k=2 AND BINARY slot_name=BINARY JSON_UNQUOTE(JSON_EXTRACT(targets,'$[1]')))) THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
        END IF;
        IF existed THEN
            IF NOT EXISTS (SELECT 1 FROM owner_message_recipient r JOIN provider p ON p.id=r.provider_id
                           WHERE r.message_id=mid AND BINARY p.provider_key=BINARY slot_name) THEN
                SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
            END IF;
        ELSE
            SELECT project_id INTO project_scope FROM owner_thread WHERE id=dest LOCK IN SHARE MODE;
            IF project_scope IS NOT NULL THEN
                -- Lock the actual membership, identity and seat until this receipt commits.
                SELECT COUNT(*) INTO valid_count FROM owner_project_manager_members pm
                  JOIN provider p ON p.id=pm.provider_id AND BINARY p.provider_key=BINARY slot_name
                  WHERE pm.thread_id=dest LOCK IN SHARE MODE;
                IF valid_count=0 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='recipient_unavailable'; END IF;
            END IF;
            SELECT COUNT(*) INTO valid_count FROM owner_console_thread_members
              WHERE thread_id=dest AND BINARY provider_key=BINARY slot_name LOCK IN SHARE MODE;
            IF valid_count<>1 OR JSON_CONTAINS(online_slots,JSON_QUOTE(slot_name))<>1 THEN
                SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='recipient_unavailable';
            END IF;
            INSERT INTO owner_message_recipient(message_id,provider_id)
            SELECT mid,p.id FROM provider p WHERE BINARY p.provider_key=BINARY slot_name;
        END IF;
        SET k=k+1;
    END WHILE;
    WHILE i<n DO
        SET entry=JSON_EXTRACT(files,CONCAT('$[',i,']'));
        IF JSON_TYPE(entry)<>'OBJECT' OR JSON_LENGTH(entry)<>2 OR
           IFNULL(JSON_TYPE(JSON_EXTRACT(entry,'$.name')),'')<>'STRING' OR
           IFNULL(JSON_TYPE(JSON_EXTRACT(entry,'$.data')),'')<>'STRING' THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
        END IF;
        SET file_name=JSON_UNQUOTE(JSON_EXTRACT(entry,'$.name')), encoded=JSON_UNQUOTE(JSON_EXTRACT(entry,'$.data'));
        IF CHAR_LENGTH(file_name) NOT BETWEEN 1 AND 180 OR OCTET_LENGTH(file_name)>240 OR
           BINARY file_name<>BINARY TRIM(file_name) OR RIGHT(file_name,1)='.' OR
           file_name REGEXP '[[:cntrl:]<>:"/|?*]' OR LOCATE(CHAR(92),file_name)>0 OR
           file_name REGEXP '^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])([.]|$)' OR
           OCTET_LENGTH(encoded)>4*CEIL((1048576-total)/3) THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
        END IF;
        SET bytes=FROM_BASE64(encoded);
        IF bytes IS NULL OR OCTET_LENGTH(bytes)=0 OR BINARY REPLACE(TO_BASE64(bytes),CHAR(10),'')<>BINARY encoded THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
        END IF;
        SET total=total+OCTET_LENGTH(bytes);
        IF total>1048576 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request'; END IF;
        IF existed THEN
            IF NOT EXISTS(SELECT 1 FROM owner_message_upload u WHERE u.message_id=mid AND u.position=i
                          AND BINARY u.name=BINARY file_name AND BINARY u.content=BINARY bytes) THEN
                SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
            END IF;
        ELSE
            INSERT INTO owner_message_upload(message_id,position,name,content,body_omitted)
                VALUES(mid,i,file_name,bytes,i=0 AND content='');
        END IF;
        SET i=i+1;
    END WHILE;
    SET stored_id=mid;
    COMMIT;
END//
CREATE OR REPLACE PROCEDURE owner_post_files(IN dest INT UNSIGNED,IN rid CHAR(36),IN content TEXT,IN files MEDIUMTEXT)
SQL SECURITY DEFINER
BEGIN
    DECLARE mid BIGINT UNSIGNED;
    CALL owner_store_message(dest,rid,content,files,NULL,'[]','[]',mid);
END//
CREATE OR REPLACE PROCEDURE owner_save_local_agent_draft(IN dest INT UNSIGNED,IN rid CHAR(36),IN content TEXT,
                                                        IN files MEDIUMTEXT,IN draft_slot VARCHAR(16))
SQL SECURITY DEFINER
BEGIN
    DECLARE mid BIGINT UNSIGNED;
    IF draft_slot IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request'; END IF;
    CALL owner_store_message(dest,rid,content,files,draft_slot,'[]','[]',mid);
    SELECT mid AS message_id;
END//
CREATE OR REPLACE PROCEDURE owner_post_addressed(IN dest INT UNSIGNED,IN rid CHAR(36),IN content TEXT,IN files MEDIUMTEXT,
                                               IN targets TEXT,IN online_slots TEXT)
SQL SECURITY DEFINER
BEGIN
    DECLARE mid BIGINT UNSIGNED;
    CALL owner_store_message(dest,rid,content,files,NULL,targets,online_slots,mid);
    SELECT mid AS message_id;
END//
CREATE OR REPLACE PROCEDURE owner_post(IN dest INT UNSIGNED,IN rid CHAR(36),IN content TEXT)
SQL SECURITY DEFINER
BEGIN
    CALL owner_post_files(dest,rid,content,'[]');
END//
DELIMITER ;
GRANT SELECT ON nexus.owner_console_uploads TO nexus_owner_console;
GRANT SELECT ON nexus.owner_console_download TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_save_local_agent_draft TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_post_files TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_post TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_post_addressed TO nexus_owner_console;
