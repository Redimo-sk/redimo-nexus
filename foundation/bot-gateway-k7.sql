-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
USE nexus;

CREATE TABLE IF NOT EXISTS k7_bot_scope (
    singleton TINYINT PRIMARY KEY CHECK (singleton=1),
    thread_id INT UNSIGNED NOT NULL UNIQUE REFERENCES owner_thread(id),
    level_id CHAR(20) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
    level_name VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin NOT NULL
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS k7_bot_principal (
    uid INT UNSIGNED PRIMARY KEY
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS k7_bot_role (
    role_key VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    operations JSON NOT NULL
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS k7_bot_identity (
    id CHAR(20) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    bot_id BIGINT UNSIGNED NOT NULL UNIQUE REFERENCES bot(id),
    agent_key VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
    role_key VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES k7_bot_role(role_key),
    connection_id CHAR(20) CHARACTER SET ascii COLLATE ascii_bin NULL UNIQUE,
    generation INT UNSIGNED NULL,
    last_seen DATETIME(6) NULL
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS k7_bot_revocation (
    connection_id CHAR(20) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    generation INT UNSIGNED NOT NULL
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS k7_bot_message (
    message_id BIGINT UNSIGNED PRIMARY KEY REFERENCES owner_message(id),
    public_id CHAR(40) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
    sender_id CHAR(20) CHARACTER SET ascii COLLATE ascii_bin NULL REFERENCES k7_bot_identity(id),
    sender_connection CHAR(20) CHARACTER SET ascii COLLATE ascii_bin NULL,
    sender_name VARCHAR(160) NULL,
    sender_provider VARCHAR(40) NULL,
    reply_to BIGINT UNSIGNED NULL REFERENCES k7_bot_message(message_id),
    payload JSON NOT NULL
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS owner_message_recipient_identity (
    message_id BIGINT UNSIGNED NOT NULL REFERENCES k7_bot_message(message_id),
    bot_identity_id CHAR(20) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES k7_bot_identity(id),
    connection_id CHAR(20) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    display_name VARCHAR(160) NOT NULL,
    provider VARCHAR(40) NOT NULL,
    received_at DATETIME(6) NULL,
    acknowledged_at DATETIME(6) NULL,
    reply_id BIGINT UNSIGNED NULL REFERENCES k7_bot_message(message_id),
    PRIMARY KEY (message_id,bot_identity_id),
    KEY k7_bot_inbox (bot_identity_id,connection_id,message_id)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS k7_bot_idempotency (
    bot_identity_id CHAR(20) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES k7_bot_identity(id),
    request_key VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    request_hash CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    message_id BIGINT UNSIGNED NOT NULL REFERENCES k7_bot_message(message_id),
    PRIMARY KEY (bot_identity_id,request_key)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS k7_bot_write_audit (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    at DATETIME(6) NOT NULL DEFAULT UTC_TIMESTAMP(6),
    operation_id VARCHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    bot_identity_id CHAR(20) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES k7_bot_identity(id),
    connection_id CHAR(20) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    generation INT UNSIGNED NOT NULL,
    event ENUM('sprava','potvrdenie') NOT NULL,
    message_id BIGINT UNSIGNED NOT NULL REFERENCES k7_bot_message(message_id),
    replayed BOOLEAN NOT NULL
) ENGINE=InnoDB;

INSERT IGNORE INTO provider(provider_key,display_name,source,created_by)
VALUES ('grokbot','Grok Bots','bot-gateway-k7','migration-0076');
INSERT IGNORE INTO bot(bot_key,display_name,provider_id,bot_kind,controlled_by,status,owner_person_id,source,created_by)
SELECT names.agent_key,names.display_name,p.id,'grok_bot','owner_only','active',o.id,'bot-gateway-k7','migration-0076'
FROM provider p JOIN person o ON o.person_key='foundation-owner'
CROSS JOIN (SELECT 'iris' AS agent_key,'Iris' AS display_name UNION ALL SELECT 'eunomia','Eunomia') names
WHERE p.provider_key='grokbot';
INSERT IGNORE INTO k7_bot_role VALUES ('skusobny-bot',
    JSON_ARRAY('spravy.citat','spravy.pisat','spravy.potvrdit','pripojenie.connect','pripojenie.renew'));
INSERT IGNORE INTO k7_bot_identity(id,bot_id,agent_key,role_key)
SELECT CASE b.bot_key WHEN 'iris' THEN 'idt_dfaea0324b1bf78b' ELSE 'idt_1817893e20c5617c' END,
       b.id,b.bot_key,'skusobny-bot'
FROM bot b JOIN provider p ON p.id=b.provider_id
WHERE b.source='bot-gateway-k7' AND b.bot_key IN ('iris','eunomia') AND p.provider_key='grokbot';
INSERT IGNORE INTO project(project_key,display_name,owner_person_id,status,source,created_by)
SELECT 'k7-skuska','K7 – skúška botov',id,'active','bot-gateway-k7','migration-0076'
FROM person WHERE person_key='foundation-owner';
INSERT IGNORE INTO owner_thread(thread_key,owner_id,project_id,title)
SELECT 'k7-skuska',owner_person_id,id,display_name FROM project
WHERE project_key='k7-skuska' AND source='bot-gateway-k7';
INSERT IGNORE INTO k7_bot_scope
SELECT 1,t.id,'lvl_983bf9bd82ec1dc5','K7-skuska' FROM owner_thread t
JOIN project p ON p.id=t.project_id AND p.owner_person_id=t.owner_id
WHERE t.thread_key='k7-skuska' AND p.project_key='k7-skuska' AND p.source='bot-gateway-k7';

INSERT IGNORE INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id) VALUES
 ('k7_bot_scope','','T1','while_active','K7 trial conversation scope','0076'),
 ('k7_bot_principal','','T3','while_active','approved local principal','0076'),
 ('k7_bot_role','','T1','while_active','K7 trial gateway operations','0076'),
 ('k7_bot_identity','','T1','while_active','K7 identity and connection metadata','0076'),
 ('k7_bot_revocation','','T1','while_active','revoked connection generations','0076'),
 ('k7_bot_message','','T3','while_active','K7 messages and origin','0076'),
 ('owner_message_recipient_identity','','T1','while_active','K7 recipient and delivery snapshots','0076'),
 ('k7_bot_idempotency','','T3','while_active','K7 idempotency records','0076'),
 ('k7_bot_write_audit','','T1','while_active','K7 gateway write audit','0076');

CREATE OR REPLACE SQL SECURITY DEFINER VIEW k7_bot_active_scope AS
SELECT s.thread_id,s.level_id,s.level_name,t.project_key,t.project_name
FROM k7_bot_scope s JOIN owner_console_threads t ON t.id=s.thread_id
WHERE t.thread_key='k7-skuska' AND BINARY t.project_key=BINARY 'k7-skuska';
CREATE OR REPLACE SQL SECURITY DEFINER VIEW k7_bot_members AS
SELECT s.thread_id,i.id AS agent_id,i.agent_key,b.display_name,p.provider_key AS provider,
       i.connection_id,i.generation,i.last_seen,r.role_key,r.operations,
       (i.connection_id IS NOT NULL AND COALESCE(v.generation,0)<i.generation
        AND JSON_CONTAINS(r.operations,JSON_QUOTE('spravy.citat'))=1) AS selectable
FROM k7_bot_active_scope s CROSS JOIN k7_bot_identity i
JOIN k7_bot_role r ON r.role_key=i.role_key
JOIN bot b ON b.id=i.bot_id AND b.status='active' AND b.is_active
JOIN provider p ON p.id=b.provider_id AND p.is_active
LEFT JOIN k7_bot_revocation v ON v.connection_id=i.connection_id
WHERE b.valid_from<=CURRENT_TIMESTAMP(3) AND (b.valid_to IS NULL OR b.valid_to>CURRENT_TIMESTAMP(3));

CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_bot_members AS
SELECT thread_id,agent_id,connection_id,provider,display_name,selectable FROM k7_bot_members;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_bot_receipts AS
SELECT m.id AS message_id,m.thread_id,r.bot_identity_id AS agent_id,r.connection_id,r.provider,r.display_name,
       CASE WHEN r.reply_id IS NOT NULL THEN 'answered' WHEN r.acknowledged_at IS NOT NULL THEN 'acknowledged'
            WHEN r.received_at IS NOT NULL THEN 'received' ELSE 'saved' END AS state,
       JSON_VALUE(a.payload,'$.text') AS reply
FROM owner_console_messages m JOIN owner_message_recipient_identity r ON r.message_id=m.id
LEFT JOIN k7_bot_message a ON a.message_id=r.reply_id;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_bot_messages AS
SELECT m.id,k.sender_id AS agent_id,k.sender_connection AS connection_id,k.sender_name AS display_name,
       k.sender_provider AS provider,k.reply_to AS reply_to_message_id,JSON_VALUE(k.payload,'$.text') AS body
FROM owner_console_messages m JOIN k7_bot_message k ON k.message_id=m.id
WHERE k.sender_id IS NOT NULL;

DELIMITER //
CREATE OR REPLACE PROCEDURE owner_post_bot_message(IN dest INT UNSIGNED,IN rid CHAR(36),IN content TEXT,IN targets JSON)
SQL SECURITY DEFINER
BEGIN
    DECLARE scope_thread INT UNSIGNED;
    DECLARE mid,owner_ref BIGINT UNSIGNED;
    DECLARE project_key_in VARCHAR(80);
    DECLARE saved_payload MEDIUMTEXT;
    DECLARE recipient_keys JSON;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
    START TRANSACTION;
    -- The same row serializes admission, bot writes and revocation.
    SELECT thread_id INTO scope_thread FROM k7_bot_scope WHERE singleton=1 FOR UPDATE;
    SELECT id INTO owner_ref FROM person WHERE person_key='foundation-owner' AND is_active=1 FOR UPDATE;
    SELECT project_key INTO project_key_in FROM k7_bot_active_scope WHERE thread_id=dest;
    IF owner_ref IS NULL OR scope_thread IS NULL OR dest<>scope_thread OR project_key_in IS NULL THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='recipient_unavailable';
    END IF;
    IF BINARY rid NOT REGEXP '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
       OR content IS NULL OR CHAR_LENGTH(TRIM(content)) NOT BETWEEN 1 AND 12000
       OR targets IS NULL OR JSON_VALID(targets)<>1 OR JSON_TYPE(targets)<>'ARRAY'
       OR JSON_LENGTH(targets) NOT BETWEEN 1 AND 3 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
    END IF;
    SELECT id INTO mid FROM owner_message WHERE request_id=rid FOR UPDATE;
    IF mid IS NOT NULL THEN
        SELECT payload INTO saved_payload FROM k7_bot_message WHERE message_id=mid AND sender_id IS NULL;
        IF saved_payload IS NULL OR NOT EXISTS (SELECT 1 FROM owner_message WHERE id=mid AND thread_id=dest AND BINARY body=BINARY content)
           OR (SELECT COUNT(*) FROM owner_message_recipient_identity WHERE message_id=mid)<>JSON_LENGTH(targets)
           OR (SELECT COUNT(*) FROM owner_message_recipient_identity r
               WHERE r.message_id=mid AND JSON_CONTAINS(targets,JSON_OBJECT('agent_id',r.bot_identity_id,'connection_id',r.connection_id)))<>JSON_LENGTH(targets) THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
        END IF;
    ELSE
        SELECT JSON_ARRAYAGG(i.agent_key ORDER BY i.agent_key) INTO recipient_keys
        FROM k7_bot_members i
        WHERE i.thread_id=dest AND i.selectable
          AND JSON_CONTAINS(targets,JSON_OBJECT('agent_id',i.agent_id,'connection_id',i.connection_id));
        IF recipient_keys IS NULL OR JSON_LENGTH(recipient_keys)<>JSON_LENGTH(targets) THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='recipient_unavailable';
        END IF;
        INSERT INTO owner_message(thread_id,request_id,body) VALUES(dest,rid,content);
        SET mid=LAST_INSERT_ID();
        INSERT INTO k7_bot_message(message_id,public_id,payload)
        VALUES(mid,CONCAT('msg_',rid),JSON_OBJECT('agentId','ceo','sessionId',NULL,'projectId',project_key_in,
            'threadId','k7-skuska','type','update','subject',NULL,'text',content,'replyToMessageId',NULL,
            'to',JSON_EXTRACT(recipient_keys,'$')));
        INSERT INTO owner_message_recipient_identity(message_id,bot_identity_id,connection_id,display_name,provider)
        SELECT mid,i.agent_id,i.connection_id,i.display_name,i.provider FROM k7_bot_members i
        WHERE i.thread_id=dest AND i.selectable
          AND JSON_CONTAINS(targets,JSON_OBJECT('agent_id',i.agent_id,'connection_id',i.connection_id));
        IF ROW_COUNT()<>JSON_LENGTH(targets) THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='recipient_unavailable';
        END IF;
    END IF;
    COMMIT;
    SELECT mid AS message_id;
END//

CREATE OR REPLACE PROCEDURE k7_bot_authority(IN caller_uid BIGINT)
SQL SECURITY DEFINER
BEGIN
    SELECT s.level_id,s.level_name,
           EXISTS(SELECT 1 FROM k7_bot_principal p WHERE p.uid=caller_uid) AS allowed
    FROM k7_bot_active_scope s;
    SELECT i.id AS agent_id,i.agent_key,m.operations FROM k7_bot_identity i
    LEFT JOIN k7_bot_members m ON m.agent_id=i.id;
END//

CREATE OR REPLACE PROCEDURE k7_bot_revoke(IN cid VARCHAR(20),IN gen INT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
    DECLARE locked INT UNSIGNED;
    SELECT thread_id INTO locked FROM k7_bot_scope WHERE singleton=1 FOR UPDATE;
    IF cid IS NULL OR BINARY cid NOT REGEXP '^con_[0-9a-f]{16}$' OR gen IS NULL THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='zle_pripojenie';
    END IF;
    INSERT INTO k7_bot_revocation VALUES(cid,gen)
        ON DUPLICATE KEY UPDATE generation=GREATEST(generation,VALUES(generation));
END//

-- Internal guard, with no grant. All bot procedures use it in the caller's transaction.
CREATE OR REPLACE PROCEDURE k7_bot_guard(IN ctx JSON,IN needed VARCHAR(40),OUT dest INT UNSIGNED,
                                         OUT project_key_out VARCHAR(80),OUT aid CHAR(20),OUT cid CHAR(20))
SQL SECURITY DEFINER
BEGIN
    DECLARE current_cid CHAR(20);
    DECLARE current_gen,gen INT UNSIGNED;
    DECLARE ops JSON;
    SELECT thread_id INTO dest FROM k7_bot_scope WHERE singleton=1 FOR UPDATE;
    SELECT project_key INTO project_key_out FROM k7_bot_active_scope
    WHERE thread_id=dest AND BINARY level_id=BINARY JSON_VALUE(ctx,'$.level_id')
      AND BINARY level_name=BINARY JSON_VALUE(ctx,'$.level');
    IF project_key_out IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='neznama_uroven'; END IF;
    SELECT agent_id,operations,connection_id,generation INTO aid,ops,current_cid,current_gen
    FROM k7_bot_members
    WHERE thread_id=dest AND BINARY agent_id=BINARY JSON_VALUE(ctx,'$.agent_id')
      AND BINARY agent_key=BINARY JSON_VALUE(ctx,'$.agent_key');
    IF aid IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='zla_identita'; END IF;
    SET cid=JSON_VALUE(ctx,'$.connection_id'),gen=JSON_VALUE(ctx,'$.generation');
    IF cid IS NULL OR BINARY cid NOT REGEXP '^con_[0-9a-f]{16}$' OR gen IS NULL OR gen=0
       OR COALESCE(JSON_VALUE(ctx,'$.operation_id'),'') NOT REGEXP '^(-|[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12})$' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='zle_pripojenie';
    END IF;
    IF EXISTS (SELECT 1 FROM k7_bot_revocation WHERE connection_id=cid AND generation>=gen) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='pripojenie_odvolane';
    END IF;
    IF current_cid IS NOT NULL AND NOT ((current_cid=cid AND current_gen=gen) OR
       EXISTS (SELECT 1 FROM k7_bot_revocation WHERE connection_id=current_cid AND generation>=current_gen)) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='zle_pripojenie';
    END IF;
    IF needed IS NOT NULL AND COALESCE(JSON_CONTAINS(ops,JSON_QUOTE(needed)),0)<>1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='nepovolena_operacia';
    END IF;
END//

CREATE OR REPLACE PROCEDURE k7_bot_context(IN ctx JSON,IN presence BOOLEAN)
SQL SECURITY DEFINER
BEGIN
    DECLARE dest INT UNSIGNED;
    DECLARE project_key_in VARCHAR(80);
    DECLARE aid,cid CHAR(20);
    CALL k7_bot_guard(ctx,NULL,dest,project_key_in,aid,cid);
    IF presence THEN
        UPDATE k7_bot_identity SET connection_id=cid,generation=JSON_VALUE(ctx,'$.generation'),last_seen=UTC_TIMESTAMP(6) WHERE id=aid;
    END IF;
    SELECT project_key_in AS project_key,operations FROM k7_bot_members WHERE agent_id=aid;
END//

CREATE OR REPLACE PROCEDURE k7_bot_read(IN ctx JSON,IN mode_in VARCHAR(10),IN args JSON)
SQL SECURITY DEFINER
BEGIN
    DECLARE dest INT UNSIGNED;
    DECLARE project_key_in VARCHAR(80);
    DECLARE aid,cid CHAR(20);
    DECLARE public_ref,cursor_id VARCHAR(40);
    DECLARE cursor_time DATETIME(6);
    DECLARE page_size INT UNSIGNED;
    CALL k7_bot_guard(ctx,'spravy.citat',dest,project_key_in,aid,cid);
    SET public_ref=JSON_VALUE(args,'$.id'),cursor_id=JSON_VALUE(args,'$.cursor_id'),
        cursor_time=JSON_VALUE(args,'$.cursor_time'),page_size=LEAST(COALESCE(JSON_VALUE(args,'$.limit'),1),201);
    IF mode_in='inbox' THEN
        SELECT m.public_id,m.payload,o.submitted_at
        FROM owner_message_recipient_identity r JOIN k7_bot_message m ON m.message_id=r.message_id
        JOIN owner_message o ON o.id=m.message_id AND o.thread_id=dest
        WHERE r.bot_identity_id=aid AND r.connection_id=cid
          AND (JSON_VALUE(args,'$.all')=1 OR r.acknowledged_at IS NULL)
          AND (cursor_time IS NULL OR (o.submitted_at,m.public_id)>(cursor_time,cursor_id))
        ORDER BY o.submitted_at,m.public_id LIMIT page_size;
    ELSEIF mode_in='message' THEN
        IF LENGTH(public_ref)=40 AND EXISTS (
            SELECT 1 FROM k7_bot_message m JOIN owner_message o ON o.id=m.message_id AND o.thread_id=dest
            LEFT JOIN owner_message_recipient_identity r ON r.message_id=m.message_id AND r.bot_identity_id=aid AND r.connection_id=cid
            WHERE m.public_id=public_ref AND NOT (m.sender_id<=>aid) AND r.bot_identity_id IS NULL
        ) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='nie_je_ucastnik'; END IF;
        SELECT m.public_id,m.payload,o.submitted_at
        FROM k7_bot_message m JOIN owner_message o ON o.id=m.message_id AND o.thread_id=dest
        LEFT JOIN owner_message_recipient_identity r ON r.message_id=m.message_id AND r.bot_identity_id=aid AND r.connection_id=cid
        WHERE (m.sender_id=aid OR r.bot_identity_id IS NOT NULL)
          AND (m.public_id=public_ref OR (LENGTH(public_ref)=12 AND LEFT(m.public_id,12)=public_ref))
        LIMIT 2;
    ELSEIF mode_in='thread' THEN
        IF BINARY project_key_in<>BINARY JSON_VALUE(args,'$.project')
           OR COALESCE(JSON_VALUE(args,'$.thread'),'')<>'k7-skuska' OR NOT EXISTS (
            SELECT 1 FROM k7_bot_message m JOIN owner_message o ON o.id=m.message_id AND o.thread_id=dest
            LEFT JOIN owner_message_recipient_identity r ON r.message_id=m.message_id AND r.bot_identity_id=aid AND r.connection_id=cid
            WHERE m.sender_id=aid OR r.bot_identity_id IS NOT NULL
        ) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='nenajdene'; END IF;
        SELECT m.public_id,m.payload,o.submitted_at
        FROM k7_bot_message m JOIN owner_message o ON o.id=m.message_id AND o.thread_id=dest
        WHERE cursor_time IS NULL OR (o.submitted_at,m.public_id)<(cursor_time,cursor_id)
        ORDER BY o.submitted_at DESC,m.public_id DESC LIMIT page_size;
    ELSEIF mode_in='state' THEN
        SELECT project_key_in AS project_key,s.project_name,i.agent_key,i.last_seen,i.role_key,i.selectable
        FROM k7_bot_active_scope s JOIN k7_bot_members i ON i.thread_id=s.thread_id ORDER BY i.agent_key;
    END IF;
END//

CREATE OR REPLACE PROCEDURE k7_bot_take(IN ctx JSON,IN ids JSON,IN ack BOOLEAN)
SQL SECURITY DEFINER
BEGIN
    DECLARE dest INT UNSIGNED;
    DECLARE project_key_in VARCHAR(80);
    DECLARE aid,cid CHAR(20);
    DECLARE mid BIGINT UNSIGNED;
    CALL k7_bot_guard(ctx,IF(ack,'spravy.potvrdit','spravy.citat'),dest,project_key_in,aid,cid);
    IF ack THEN
        SELECT r.message_id INTO mid FROM owner_message_recipient_identity r
        JOIN k7_bot_message m ON m.message_id=r.message_id JOIN owner_message o ON o.id=m.message_id AND o.thread_id=dest
        WHERE m.public_id=JSON_VALUE(ids,'$[0]') AND r.bot_identity_id=aid AND r.connection_id=cid;
        IF mid IS NULL THEN
            IF EXISTS (SELECT 1 FROM k7_bot_message WHERE public_id=JSON_VALUE(ids,'$[0]')) THEN
                SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='nie_je_prijemca';
            END IF;
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='neexistuje';
        END IF;
        UPDATE owner_message_recipient_identity
        SET acknowledged_at=COALESCE(acknowledged_at,UTC_TIMESTAMP(6)) WHERE message_id=mid AND bot_identity_id=aid;
        INSERT INTO k7_bot_write_audit(operation_id,bot_identity_id,connection_id,generation,event,message_id,replayed)
        VALUES(JSON_VALUE(ctx,'$.operation_id'),aid,cid,JSON_VALUE(ctx,'$.generation'),'potvrdenie',mid,FALSE);
    ELSE
        UPDATE owner_message_recipient_identity r JOIN k7_bot_message m ON m.message_id=r.message_id
        JOIN owner_message o ON o.id=m.message_id AND o.thread_id=dest
        SET r.received_at=UTC_TIMESTAMP(6) WHERE r.bot_identity_id=aid AND r.connection_id=cid AND r.received_at IS NULL
          AND JSON_CONTAINS(ids,JSON_QUOTE(m.public_id));
    END IF;
END//

CREATE OR REPLACE PROCEDURE k7_bot_write(IN ctx JSON,IN body_in MEDIUMTEXT,IN idem VARCHAR(80),IN new_id CHAR(36))
SQL SECURITY DEFINER
BEGIN
    DECLARE dest INT UNSIGNED;
    DECLARE project_key_in VARCHAR(80);
    DECLARE aid,cid CHAR(20);
    DECLARE mid,parent_id BIGINT UNSIGNED;
    DECLARE answer_to TEXT;
    DECLARE old_hash,new_hash CHAR(64);
    DECLARE result_id CHAR(40);
    DECLARE replayed BOOLEAN DEFAULT FALSE;
    CALL k7_bot_guard(ctx,'spravy.pisat',dest,project_key_in,aid,cid);
    IF body_in IS NULL OR OCTET_LENGTH(body_in)>1048576 OR JSON_VALID(body_in)<>1
       OR COALESCE(JSON_TYPE(JSON_EXTRACT(body_in,'$.text')),'')<>'STRING'
       OR JSON_TYPE(JSON_EXTRACT(body_in,'$.to'))<>'ARRAY' OR JSON_LENGTH(JSON_EXTRACT(body_in,'$.to'))=0
       OR COALESCE(BINARY JSON_VALUE(body_in,'$.agentId'),'')<>BINARY JSON_VALUE(ctx,'$.agent_key') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='zle_telo';
    END IF;
    SET new_hash=SHA2(body_in,256);
    IF idem IS NOT NULL THEN
        SELECT i.message_id,i.request_hash,m.public_id INTO mid,old_hash,result_id
        FROM k7_bot_idempotency i JOIN k7_bot_message m ON m.message_id=i.message_id
        WHERE i.bot_identity_id=aid AND i.request_key=idem;
        IF mid IS NOT NULL AND old_hash<>new_hash THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='konflikt_idempotencie';
        END IF;
        SET replayed=mid IS NOT NULL;
    END IF;
    IF NOT replayed THEN
        IF COALESCE(BINARY JSON_VALUE(body_in,'$.projectId'),'')<>BINARY project_key_in THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='mimo_urovne';
        END IF;
        IF EXISTS (
            SELECT 1 FROM JSON_TABLE(body_in,'$.to[*]' COLUMNS (target TEXT PATH '$')) j
            WHERE BINARY SUBSTRING_INDEX(j.target,':',1)<>BINARY 'ceo'
              AND NOT EXISTS (SELECT 1 FROM k7_bot_members i WHERE i.selectable
                              AND BINARY i.agent_key=BINARY SUBSTRING_INDEX(j.target,':',1))
        ) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='neznamy_adresat'; END IF;
        SET answer_to=JSON_VALUE(body_in,'$.replyToMessageId');
        IF answer_to IS NOT NULL THEN
            SELECT m.message_id INTO parent_id FROM k7_bot_message m
            JOIN owner_message o ON o.id=m.message_id AND o.thread_id=dest
            JOIN owner_message_recipient_identity r ON r.message_id=m.message_id
            WHERE m.public_id=answer_to AND r.bot_identity_id=aid AND r.connection_id=cid;
            IF parent_id IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='odpoved_na_cudziu_spravu'; END IF;
        END IF;
        IF COALESCE(BINARY JSON_VALUE(body_in,'$.threadId'),'')<>BINARY 'k7-skuska' THEN
            IF parent_id IS NOT NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='ine_vlakno'; END IF;
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='cudzie_vlakno';
        END IF;
        IF parent_id IS NULL AND NOT EXISTS (
            SELECT 1 FROM k7_bot_message m JOIN owner_message o ON o.id=m.message_id AND o.thread_id=dest
            LEFT JOIN owner_message_recipient_identity r ON r.message_id=m.message_id AND r.bot_identity_id=aid AND r.connection_id=cid
            WHERE m.sender_id=aid OR r.bot_identity_id IS NOT NULL
        ) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='cudzie_vlakno'; END IF;
        -- The owner row supplies the standard ordered console ID. The v6 body can exceed its TEXT column.
        INSERT INTO owner_message(thread_id,request_id,body) VALUES(dest,new_id,'Bot gateway');
        SET mid=LAST_INSERT_ID(),result_id=CONCAT('msg_',new_id);
        INSERT INTO k7_bot_message(message_id,public_id,sender_id,sender_connection,sender_name,sender_provider,reply_to,payload)
        SELECT mid,result_id,aid,cid,display_name,provider,parent_id,body_in FROM k7_bot_members WHERE agent_id=aid;
        IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='zla_identita'; END IF;
        INSERT INTO owner_message_recipient_identity(message_id,bot_identity_id,connection_id,display_name,provider)
        SELECT mid,i.agent_id,i.connection_id,i.display_name,i.provider FROM k7_bot_members i
        WHERE i.selectable AND EXISTS (SELECT 1 FROM JSON_TABLE(body_in,'$.to[*]' COLUMNS (target TEXT PATH '$')) j
                                       WHERE BINARY SUBSTRING_INDEX(j.target,':',1)=BINARY i.agent_key);
        IF parent_id IS NOT NULL THEN
            UPDATE owner_message_recipient_identity SET reply_id=COALESCE(reply_id,mid)
            WHERE message_id=parent_id AND bot_identity_id=aid;
        END IF;
        IF idem IS NOT NULL THEN INSERT INTO k7_bot_idempotency VALUES(aid,idem,new_hash,mid); END IF;
    END IF;
    INSERT INTO k7_bot_write_audit(operation_id,bot_identity_id,connection_id,generation,event,message_id,replayed)
    VALUES(JSON_VALUE(ctx,'$.operation_id'),aid,cid,JSON_VALUE(ctx,'$.generation'),'sprava',mid,replayed);
    SELECT result_id AS id,replayed AS replayed;
END//
DELIMITER ;

CREATE USER IF NOT EXISTS 'redimo-nexus-brana'@'localhost' IDENTIFIED VIA unix_socket;
DELIMITER //
BEGIN NOT ATOMIC
    IF NOT EXISTS (SELECT 1 FROM mysql.global_priv
                   WHERE User='redimo-nexus-brana' AND Host='localhost'
                     AND JSON_VALUE(Priv,'$.plugin')='unix_socket'
                     AND JSON_QUERY(Priv,'$.auth_or') IS NULL
                     AND COALESCE(JSON_VALUE(Priv,'$.authentication_string'),'')='') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k7_socket_account_required';
    END IF;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.k7_bot_authority TO 'redimo-nexus-brana'@'localhost';
GRANT EXECUTE ON PROCEDURE nexus.k7_bot_revoke TO 'redimo-nexus-brana'@'localhost';
GRANT EXECUTE ON PROCEDURE nexus.k7_bot_context TO 'redimo-nexus-brana'@'localhost';
GRANT EXECUTE ON PROCEDURE nexus.k7_bot_read TO 'redimo-nexus-brana'@'localhost';
GRANT EXECUTE ON PROCEDURE nexus.k7_bot_take TO 'redimo-nexus-brana'@'localhost';
GRANT EXECUTE ON PROCEDURE nexus.k7_bot_write TO 'redimo-nexus-brana'@'localhost';
GRANT EXECUTE ON PROCEDURE nexus.owner_post_bot_message TO nexus_owner_console;
GRANT SELECT ON nexus.owner_console_bot_members TO nexus_owner_console;
GRANT SELECT ON nexus.owner_console_bot_receipts TO nexus_owner_console;
GRANT SELECT ON nexus.owner_console_bot_messages TO nexus_owner_console;
