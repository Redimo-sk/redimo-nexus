-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Bots the owner connects in the console (/bot-connect), on top of the K7 bot scope (0076).
-- Only the owner bound to this installation's console may create a bot. A console bot gets the role bot-zakladny:
-- messages and its own connection, no tasks and no project of its own. It sees only the bot conversation messages
-- the owner addresses to it (0076 rules). Connection addresses and texts never reach the database.
USE nexus;

CREATE TABLE IF NOT EXISTS k7_bot_console_identity (
    identity_id CHAR(20) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY REFERENCES k7_bot_identity(id),
    request_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
    request_hash CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    owner_uid INT UNSIGNED NOT NULL,
    bot_type ENUM('grok-bot','mcp') NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT UTC_TIMESTAMP(6)
) ENGINE=InnoDB;

INSERT IGNORE INTO provider(provider_key,display_name,source,created_by)
VALUES ('mcp-bot','MCP bots','bot-connect-console','migration-bot-connect');

INSERT IGNORE INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id) VALUES
 ('k7_bot_console_identity','','T1','while_active','console bot creation: ids, type, owner uid and time','0082');

-- The console reads which bots exist and the level of the bot conversation. Connection state comes from the gateway.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_bot_directory AS
SELECT i.id AS identity_id,i.agent_key AS name,
       COALESCE(c.bot_type,IF(p.provider_key='grokbot','grok-bot','mcp')) AS bot_type,
       s.level_id,s.level_name,(c.identity_id IS NOT NULL) AS from_console
FROM k7_bot_active_scope s CROSS JOIN k7_bot_identity i
JOIN bot b ON b.id=i.bot_id AND b.status='active' AND b.is_active
JOIN provider p ON p.id=b.provider_id
LEFT JOIN k7_bot_console_identity c ON c.identity_id=i.id;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_bot_scope AS
SELECT level_id,level_name FROM k7_bot_active_scope;

DELIMITER //
-- Authority for a request the gateway accepted from the console service with the owner uid the console verified.
-- Same result sets as k7_bot_authority. Allowed only for the uid of the owner bound to this console.
CREATE OR REPLACE PROCEDURE k7_bot_console_authority(IN caller_uid BIGINT)
SQL SECURITY DEFINER
BEGIN
    SELECT s.level_id,s.level_name,
           (caller_uid IS NOT NULL AND caller_uid>=0 AND EXISTS(
               SELECT 1 FROM risk_console_binding b
               WHERE BINARY LEFT(b.principal,CHAR_LENGTH(CONCAT('unix:',caller_uid,':')))=BINARY CONCAT('unix:',caller_uid,':'))) AS allowed
    FROM k7_bot_active_scope s;
    SELECT i.id AS agent_id,i.agent_key,m.operations FROM k7_bot_identity i
    LEFT JOIN k7_bot_members m ON m.agent_id=i.id;
END//

CREATE OR REPLACE PROCEDURE owner_create_bot(IN caller_uid BIGINT,IN rid CHAR(36),IN name_in VARCHAR(64),
                                             IN type_in VARCHAR(16),IN level_in VARCHAR(40))
SQL SECURITY DEFINER
BEGIN
    DECLARE scope_thread INT UNSIGNED;
    DECLARE scope_level CHAR(20);
    DECLARE scope_name VARCHAR(40);
    DECLARE owner_ref,prov,bot_ref BIGINT UNSIGNED;
    DECLARE aid CHAR(20);
    DECLARE aname VARCHAR(64);
    DECLARE want,have CHAR(64);
    DECLARE replay BOOLEAN DEFAULT FALSE;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
    START TRANSACTION;
    -- The scope row serializes creation with admission, bot writes and revocation (0076).
    SELECT thread_id INTO scope_thread FROM k7_bot_scope WHERE singleton=1 FOR UPDATE;
    SELECT level_id,level_name INTO scope_level,scope_name FROM k7_bot_active_scope WHERE thread_id=scope_thread;
    SELECT b.owner_id INTO owner_ref FROM risk_console_binding b
    WHERE caller_uid IS NOT NULL AND caller_uid>=0
      AND BINARY LEFT(b.principal,CHAR_LENGTH(CONCAT('unix:',caller_uid,':')))=BINARY CONCAT('unix:',caller_uid,':')
    LIMIT 1;
    IF owner_ref IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='nepovolene_uid'; END IF;
    IF scope_level IS NULL OR level_in IS NULL OR BINARY level_in<>BINARY scope_level THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='neznama_uroven';
    END IF;
    IF rid IS NULL OR BINARY rid NOT REGEXP '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='zle_telo';
    END IF;
    IF name_in IS NULL OR BINARY name_in NOT REGEXP '^[a-z0-9][a-z0-9-]{1,63}$' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='zle_meno';
    END IF;
    IF type_in IS NULL OR BINARY type_in NOT IN (BINARY 'grok-bot',BINARY 'mcp') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='zly_typ';
    END IF;
    SET want=SHA2(CONCAT_WS('|',caller_uid,name_in,type_in,level_in),256);
    SELECT identity_id,request_hash INTO aid,have FROM k7_bot_console_identity WHERE request_id=rid FOR UPDATE;
    IF aid IS NOT NULL THEN
        IF BINARY have<>BINARY want THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict'; END IF;
        SET replay=TRUE;
    ELSE
        IF EXISTS (SELECT 1 FROM k7_bot_identity WHERE agent_key=name_in) THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='meno_obsadene';
        END IF;
        INSERT IGNORE INTO k7_bot_role VALUES ('bot-zakladny',
            JSON_ARRAY('spravy.citat','spravy.pisat','spravy.potvrdit','pripojenie.connect','pripojenie.renew'));
        -- A changed role is never widened silently: console bots need exactly these operations.
        IF NOT EXISTS (SELECT 1 FROM k7_bot_role WHERE role_key='bot-zakladny' AND JSON_LENGTH(operations)=5
                       AND JSON_CONTAINS(operations,'["spravy.citat","spravy.pisat","spravy.potvrdit","pripojenie.connect","pripojenie.renew"]')=1) THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='rola_zmenena';
        END IF;
        SELECT id INTO prov FROM provider WHERE provider_key=IF(type_in='grok-bot','grokbot','mcp-bot') AND is_active=1;
        IF prov IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='zly_typ'; END IF;
        SET aid=CONCAT('idt_',LOWER(HEX(RANDOM_BYTES(8))));
        INSERT INTO bot(bot_key,display_name,provider_id,bot_kind,controlled_by,status,owner_person_id,source,created_by)
        VALUES(CONCAT('konzola-',aid),name_in,prov,IF(type_in='grok-bot','grok_bot','other'),'owner_only','active',
               owner_ref,'bot-connect-console','owner-console');
        SET bot_ref=LAST_INSERT_ID();
        INSERT INTO k7_bot_identity(id,bot_id,agent_key,role_key) VALUES(aid,bot_ref,name_in,'bot-zakladny');
        INSERT INTO k7_bot_console_identity(identity_id,request_id,request_hash,owner_uid,bot_type)
        VALUES(aid,rid,want,caller_uid,type_in);
    END IF;
    SELECT agent_key INTO aname FROM k7_bot_identity WHERE id=aid;
    COMMIT;
    SELECT aid AS identity_id,aname AS agent_key,scope_level AS level_id,scope_name AS level_name,replay AS replayed;
END//
DELIMITER ;

GRANT EXECUTE ON PROCEDURE nexus.k7_bot_console_authority TO 'redimo-nexus-brana'@'localhost';
GRANT EXECUTE ON PROCEDURE nexus.owner_create_bot TO 'redimo-nexus-brana'@'localhost';
GRANT SELECT ON nexus.owner_console_bot_directory TO nexus_owner_console;
GRANT SELECT ON nexus.owner_console_bot_scope TO nexus_owner_console;
