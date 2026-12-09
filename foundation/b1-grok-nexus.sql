-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- B1 "Grok v Nexuse" (bot type grok-nexus), on top of the console bots (0082) and the K7 bot scope (0076).
-- A grok-nexus bot runs inside this Nexus on the holder's Grok subscription. It has its own identity in the core
-- (owner_create_bot, role bot-zakladny), its own gateway connection with a generation, and no row in
-- task_agent_binding (variant A). Its profile (role, instructions) is instance data with versions; nothing is deleted
-- (No-Delete): a change closes the previous version with valid_to. Limits: the bots together may use at most the
-- owner's share of the weekly Grok usage (default 40 %, 0-80 %), each bot its own part of it; from 80 % of the total
-- only the owner's direct messages wake a bot, from 95 % no bot runs. Without a fresh measurement no bot runs.
-- Paid on-demand usage is never enabled by this unit or by any procedure here.
USE nexus;

-- 1. The new bot type for console bots (expand only: the enum grows at its end).
DELIMITER //
BEGIN NOT ATOMIC
    DECLARE current_type TEXT;
    SELECT COLUMN_TYPE INTO current_type FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA='nexus' AND TABLE_NAME='k7_bot_console_identity' AND COLUMN_NAME='bot_type';
    IF current_type='enum(''grok-bot'',''mcp'')' THEN
        ALTER TABLE k7_bot_console_identity MODIFY COLUMN bot_type ENUM('grok-bot','mcp','grok-nexus') NOT NULL,
            ALGORITHM=INPLACE, LOCK=NONE;
    ELSEIF current_type IS NULL OR current_type<>'enum(''grok-bot'',''mcp'',''grok-nexus'')' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='unrecognized_console_bot_type';
    END IF;
END//
DELIMITER ;

INSERT IGNORE INTO provider(provider_key,display_name,source,created_by)
VALUES ('grok-nexus','Grok v Nexuse','b1-grok-nexus','migration-b1-grok-nexus');

-- 2. Profile of a bot: versions, the current one has valid_to NULL. sha256 = SHA2(role_text LF instructions).
CREATE TABLE IF NOT EXISTS b1_bot_profile (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    identity_id CHAR(20) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES k7_bot_identity(id),
    version INT UNSIGNED NOT NULL,
    role_text VARCHAR(400) NOT NULL,
    instructions TEXT NOT NULL,
    sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    changed_by ENUM('create','owner','restore') NOT NULL,
    restored_from INT UNSIGNED NULL,
    owner_uid INT UNSIGNED NULL,
    valid_from DATETIME(6) NOT NULL DEFAULT UTC_TIMESTAMP(6),
    valid_to DATETIME(6) NULL,
    UNIQUE KEY b1_profile_version (identity_id,version),
    CHECK (CHAR_LENGTH(instructions)<=4000)
) ENGINE=InnoDB;
-- The profile the bot loaded last (for "the bot runs with an older version of its instructions").
CREATE TABLE IF NOT EXISTS b1_bot_profile_loaded (
    identity_id CHAR(20) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY REFERENCES k7_bot_identity(id),
    version INT UNSIGNED NOT NULL,
    sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    connection_id CHAR(20) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    generation INT UNSIGNED NOT NULL,
    loaded_at DATETIME(6) NOT NULL
) ENGINE=InnoDB;
-- 3. Limits. The current setting and weights have valid_to NULL.
CREATE TABLE IF NOT EXISTS b1_limit_setting (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    share_pct TINYINT UNSIGNED NOT NULL CHECK (share_pct<=80),
    split_mode ENUM('equal','weight') NOT NULL,
    owner_uid INT UNSIGNED NULL,
    valid_from DATETIME(6) NOT NULL DEFAULT UTC_TIMESTAMP(6),
    valid_to DATETIME(6) NULL
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS b1_bot_weight (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    identity_id CHAR(20) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES k7_bot_identity(id),
    weight TINYINT UNSIGNED NOT NULL CHECK (weight BETWEEN 1 AND 100),
    owner_uid INT UNSIGNED NULL,
    valid_from DATETIME(6) NOT NULL DEFAULT UTC_TIMESTAMP(6),
    valid_to DATETIME(6) NULL,
    KEY b1_weight_current (identity_id,valid_to)
) ENGINE=InnoDB;
-- One row per bot run: the measured total usage before and after it. A run is charged the whole growth of the
-- total in that time (also the manager's), which can only overstate the bots' usage (the safe side).
CREATE TABLE IF NOT EXISTS b1_bot_usage (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    identity_id CHAR(20) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES k7_bot_identity(id),
    window_reset DATETIME(3) NOT NULL,
    started_at DATETIME(3) NOT NULL,
    ended_at DATETIME(3) NOT NULL,
    before_pct DECIMAL(5,1) NOT NULL,
    after_pct DECIMAL(5,1) NULL,
    delta_pct DECIMAL(5,1) NOT NULL,
    turns SMALLINT UNSIGNED NOT NULL,
    KEY b1_usage_window (window_reset,identity_id)
) ENGINE=InnoDB;
INSERT INTO b1_limit_setting(share_pct,split_mode)
SELECT 40,'equal' FROM DUAL WHERE NOT EXISTS (SELECT 1 FROM b1_limit_setting);

INSERT IGNORE INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id) VALUES
 ('b1_bot_profile','','T3','while_active','grok-nexus bot role and instructions, versions','0083'),
 ('b1_bot_profile_loaded','','T1','while_active','profile version and hash the bot loaded last','0083'),
 ('b1_limit_setting','','T1','while_active','bots share of the Grok subscription, versions','0083'),
 ('b1_bot_weight','','T1','while_active','weight of a bot in the bots share, versions','0083'),
 ('b1_bot_usage','','T1','while_active','measured Grok usage around bot runs','0083');

-- Active grok-nexus bots (console bots of this type, active bot row).
CREATE OR REPLACE SQL SECURITY DEFINER VIEW b1_active_bots AS
SELECT i.id AS identity_id,i.agent_key,i.connection_id,i.generation
FROM k7_bot_identity i
JOIN k7_bot_console_identity c ON c.identity_id=i.id AND c.bot_type='grok-nexus'
JOIN bot b ON b.id=i.bot_id AND b.status='active' AND b.is_active
WHERE b.valid_from<=CURRENT_TIMESTAMP(3) AND (b.valid_to IS NULL OR b.valid_to>CURRENT_TIMESTAMP(3));

DELIMITER //
-- Console bots (0082) plus grok-nexus. Same checks and result set as 0082; a grok-nexus bot also gets profile
-- version 1 (empty instructions) in the same transaction.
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
    IF type_in IS NULL OR BINARY type_in NOT IN (BINARY 'grok-bot',BINARY 'mcp',BINARY 'grok-nexus') THEN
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
        SELECT id INTO prov FROM provider
        WHERE provider_key=CASE type_in WHEN 'grok-bot' THEN 'grokbot' WHEN 'grok-nexus' THEN 'grok-nexus' ELSE 'mcp-bot' END
          AND is_active=1;
        IF prov IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='zly_typ'; END IF;
        SET aid=CONCAT('idt_',LOWER(HEX(RANDOM_BYTES(8))));
        INSERT INTO bot(bot_key,display_name,provider_id,bot_kind,controlled_by,status,owner_person_id,source,created_by)
        VALUES(CONCAT('konzola-',aid),name_in,prov,IF(type_in IN ('grok-bot','grok-nexus'),'grok_bot','other'),'owner_only','active',
               owner_ref,'bot-connect-console','owner-console');
        SET bot_ref=LAST_INSERT_ID();
        INSERT INTO k7_bot_identity(id,bot_id,agent_key,role_key) VALUES(aid,bot_ref,name_in,'bot-zakladny');
        INSERT INTO k7_bot_console_identity(identity_id,request_id,request_hash,owner_uid,bot_type)
        VALUES(aid,rid,want,caller_uid,type_in);
        IF type_in='grok-nexus' THEN
            INSERT INTO b1_bot_profile(identity_id,version,role_text,instructions,sha256,changed_by,owner_uid)
            VALUES(aid,1,'bot-zakladny','',SHA2(CONCAT_WS(CHAR(10),'bot-zakladny',''),256),'create',caller_uid);
        END IF;
    END IF;
    SELECT agent_key INTO aname FROM k7_bot_identity WHERE id=aid;
    COMMIT;
    SELECT aid AS identity_id,aname AS agent_key,scope_level AS level_id,scope_name AS level_name,replay AS replayed;
END//

-- Internal, no grant: the owner bound to this console, else nepovolene_uid.
CREATE OR REPLACE PROCEDURE b1_owner_check(IN caller_uid BIGINT)
SQL SECURITY DEFINER
BEGIN
    IF caller_uid IS NULL OR caller_uid<0 OR NOT EXISTS (
        SELECT 1 FROM risk_console_binding b
        WHERE BINARY LEFT(b.principal,CHAR_LENGTH(CONCAT('unix:',caller_uid,':')))=BINARY CONCAT('unix:',caller_uid,':')) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='nepovolene_uid';
    END IF;
END//

-- Internal, no grant: the newest usage measurement of the single active Grok subscription seat, from the device
-- app, at most 15 minutes old and before its reset. Anything else (no seat, two seats, stale, error) is NULL.
CREATE OR REPLACE PROCEDURE b1_grok_measure(OUT v_used DECIMAL(5,1),OUT v_reset DATETIME(3),OUT v_measured DATETIME(3))
SQL SECURITY DEFINER
BEGIN
    -- Only aggregate or scalar subqueries here: a SELECT INTO without a row would raise NOT FOUND in the caller.
    DECLARE seats INT UNSIGNED DEFAULT 0;
    DECLARE seat_ref BIGINT UNSIGNED;
    SET v_used=NULL,v_reset=NULL,v_measured=NULL;
    SELECT COUNT(*),MAX(s.id) INTO seats,seat_ref FROM seat s JOIN provider p ON p.id=s.provider_id AND p.provider_key='grok'
    WHERE s.status='active' AND s.is_active=1 AND s.valid_from<=CURRENT_TIMESTAMP(3)
      AND (s.valid_to IS NULL OR s.valid_to>CURRENT_TIMESTAMP(3));
    IF seats=1 THEN
        SET v_measured=(SELECT MAX(w.measured_at) FROM seat_limit_window w
                        WHERE w.seat_id=seat_ref AND w.window_kind IN ('credits','weekly') AND w.source='device_app');
        -- The newest row must itself be a valid measurement; an older valid row never replaces a newer error.
        SET v_used=(SELECT w.used_pct FROM seat_limit_window w
                    WHERE w.seat_id=seat_ref AND w.measured_at=v_measured AND w.window_kind IN ('credits','weekly')
                      AND w.source='device_app' AND w.window_absent=0 AND w.error_code IS NULL
                    ORDER BY w.id DESC LIMIT 1);
        SET v_reset=(SELECT w.resets_at FROM seat_limit_window w
                     WHERE w.seat_id=seat_ref AND w.measured_at=v_measured AND w.window_kind IN ('credits','weekly')
                       AND w.source='device_app' AND w.window_absent=0 AND w.error_code IS NULL
                     ORDER BY w.id DESC LIMIT 1);
    END IF;
    IF v_used IS NULL OR v_used NOT BETWEEN 0 AND 100 OR v_reset IS NULL OR v_measured IS NULL
       OR v_measured>UTC_TIMESTAMP(3) OR v_measured<UTC_TIMESTAMP(3)-INTERVAL 900 SECOND OR v_reset<=UTC_TIMESTAMP(3) THEN
        SET v_used=NULL,v_reset=NULL,v_measured=NULL;
    END IF;
END//

-- Internal, no grant: may this bot run now? Codes: ok, len_priame (80-95 %: only the owner's direct messages),
-- zastavene (>= 95 %), vypnute (share 0 %), strop_botov, strop_bota, bez_merania, neznamy_bot.
CREATE OR REPLACE PROCEDURE b1_bot_state(IN aid CHAR(20),OUT v_allowed BOOLEAN,OUT v_direct BOOLEAN,OUT v_code VARCHAR(20),
                                        OUT v_used DECIMAL(5,1),OUT v_reset DATETIME(3),OUT v_measured DATETIME(3),
                                        OUT v_bots_used DECIMAL(6,1),OUT v_bot_used DECIMAL(6,1),OUT v_share TINYINT UNSIGNED,
                                        OUT v_cap DECIMAL(6,2),OUT v_split VARCHAR(8))
SQL SECURITY DEFINER
BEGIN
    DECLARE nbots,weight_sum,own_weight INT UNSIGNED DEFAULT 0;
    CALL b1_grok_measure(v_used,v_reset,v_measured);
    SET v_share=(SELECT share_pct FROM b1_limit_setting WHERE valid_to IS NULL ORDER BY id DESC LIMIT 1),
        v_split=(SELECT split_mode FROM b1_limit_setting WHERE valid_to IS NULL ORDER BY id DESC LIMIT 1);
    IF v_share IS NULL OR v_split IS NULL THEN SET v_share=40,v_split='equal'; END IF;
    SELECT COUNT(*),COALESCE(SUM(COALESCE(w.weight,1)),0) INTO nbots,weight_sum
    FROM b1_active_bots a LEFT JOIN b1_bot_weight w ON w.identity_id=a.identity_id AND w.valid_to IS NULL;
    SELECT COALESCE(MAX(weight),1) INTO own_weight FROM b1_bot_weight WHERE BINARY identity_id=BINARY aid AND valid_to IS NULL;
    SET v_cap=IF(nbots=0,0,IF(v_split='weight',v_share*own_weight/GREATEST(weight_sum,1),v_share/nbots));
    SET v_bots_used=0,v_bot_used=0;
    IF v_reset IS NOT NULL THEN
        SELECT COALESCE(SUM(delta_pct),0),COALESCE(SUM(IF(BINARY identity_id=BINARY aid,delta_pct,0)),0)
        INTO v_bots_used,v_bot_used FROM b1_bot_usage WHERE window_reset=v_reset;
    END IF;
    SET v_allowed=FALSE,v_direct=FALSE;
    IF NOT EXISTS (SELECT 1 FROM b1_active_bots WHERE BINARY identity_id=BINARY aid) THEN SET v_code='neznamy_bot';
    ELSEIF v_used IS NULL THEN SET v_code='bez_merania';
    ELSEIF v_used>=95 THEN SET v_code='zastavene';
    ELSEIF v_share=0 THEN SET v_code='vypnute';
    ELSEIF v_bots_used>=v_share THEN SET v_code='strop_botov';
    ELSEIF v_bot_used>=v_cap THEN SET v_code='strop_bota';
    ELSEIF v_used>=80 THEN SET v_code='len_priame',v_allowed=TRUE,v_direct=TRUE;
    ELSE SET v_code='ok',v_allowed=TRUE;
    END IF;
END//

-- ---------- the B1 launcher (account nexus-grok-nexus) ----------
-- Bots whose live connection has an unacknowledged message: the head of each connection's queue, the head among
-- the owner's direct messages, and the current profile.
CREATE OR REPLACE PROCEDURE b1_bot_queue()
SQL SECURITY DEFINER
BEGIN
    SELECT a.identity_id,a.agent_key,a.connection_id,a.generation,
           (SELECT MIN(r.message_id) FROM owner_message_recipient_identity r
            JOIN owner_message o ON o.id=r.message_id AND o.thread_id=s.thread_id
            WHERE r.bot_identity_id=a.identity_id AND r.connection_id=a.connection_id AND r.acknowledged_at IS NULL) AS head_any,
           (SELECT MIN(r.message_id) FROM owner_message_recipient_identity r
            JOIN owner_message o ON o.id=r.message_id AND o.thread_id=s.thread_id
            JOIN k7_bot_message m ON m.message_id=r.message_id AND m.sender_id IS NULL
            WHERE r.bot_identity_id=a.identity_id AND r.connection_id=a.connection_id AND r.acknowledged_at IS NULL) AS head_owner,
           p.version AS profile_version,p.sha256 AS profile_sha256,p.role_text,p.instructions
    FROM b1_active_bots a CROSS JOIN k7_bot_active_scope s
    LEFT JOIN b1_bot_profile p ON p.identity_id=a.identity_id AND p.valid_to IS NULL
    WHERE a.connection_id IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM k7_bot_revocation v WHERE v.connection_id=a.connection_id AND v.generation>=a.generation)
    ORDER BY a.agent_key;
END//

CREATE OR REPLACE PROCEDURE b1_bot_admission(IN aid CHAR(20))
SQL SECURITY DEFINER
BEGIN
    DECLARE v_allowed,v_direct BOOLEAN;
    DECLARE v_code VARCHAR(20);
    DECLARE v_split VARCHAR(8);
    DECLARE v_used DECIMAL(5,1);
    DECLARE v_reset,v_measured DATETIME(3);
    DECLARE v_bots_used,v_bot_used DECIMAL(6,1);
    DECLARE v_share TINYINT UNSIGNED;
    DECLARE v_cap DECIMAL(6,2);
    CALL b1_bot_state(aid,v_allowed,v_direct,v_code,v_used,v_reset,v_measured,v_bots_used,v_bot_used,v_share,v_cap,v_split);
    SELECT v_allowed AS allowed,v_direct AS direct_only,v_code AS code,v_used AS used_pct,v_reset AS resets_at,
           v_measured AS measured_at,v_bots_used AS bots_used,v_bot_used AS bot_used,v_share AS share_pct,v_cap AS bot_cap;
END//

-- A finished run: the total before and after it. A changed reset starts a new window and charges the run the whole
-- new total; a missing measurement after the run charges nothing now (the next admission then refuses anyway).
CREATE OR REPLACE PROCEDURE b1_bot_usage_record(IN aid CHAR(20),IN before_reset DATETIME(3),IN before_used DECIMAL(5,1),
                                               IN started DATETIME(3),IN turns_in INT)
SQL SECURITY DEFINER
BEGIN
    DECLARE after_used DECIMAL(5,1);
    DECLARE after_reset,after_at DATETIME(3);
    IF NOT EXISTS (SELECT 1 FROM b1_active_bots WHERE BINARY identity_id=BINARY aid) OR before_reset IS NULL
       OR before_used IS NULL OR before_used NOT BETWEEN 0 AND 100 OR started IS NULL OR turns_in IS NULL
       OR turns_in NOT BETWEEN 0 AND 1000 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='zle_meranie';
    END IF;
    CALL b1_grok_measure(after_used,after_reset,after_at);
    INSERT INTO b1_bot_usage(identity_id,window_reset,started_at,ended_at,before_pct,after_pct,delta_pct,turns)
    VALUES(aid,COALESCE(after_reset,before_reset),started,UTC_TIMESTAMP(3),before_used,after_used,
           CASE WHEN after_used IS NULL THEN 0
                WHEN after_reset<>before_reset THEN after_used
                ELSE GREATEST(after_used-before_used,0) END,
           turns_in);
END//

CREATE OR REPLACE PROCEDURE b1_bot_profile_loaded(IN aid CHAR(20),IN version_in INT UNSIGNED,IN sha_in CHAR(64),
                                                 IN cid CHAR(20),IN gen INT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
    IF NOT EXISTS (SELECT 1 FROM b1_bot_profile WHERE BINARY identity_id=BINARY aid AND version=version_in
                   AND BINARY sha256=BINARY sha_in)
       OR cid IS NULL OR BINARY cid NOT REGEXP '^con_[0-9a-f]{16}$' OR gen IS NULL OR gen=0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='zly_profil';
    END IF;
    INSERT INTO b1_bot_profile_loaded VALUES(aid,version_in,sha_in,cid,gen,UTC_TIMESTAMP(6))
    ON DUPLICATE KEY UPDATE version=VALUES(version),sha256=VALUES(sha256),connection_id=VALUES(connection_id),
                            generation=VALUES(generation),loaded_at=VALUES(loaded_at);
END//

-- ---------- the owner's console ----------
-- One result set: the setting, the measurement and one row per grok-nexus bot with its limit state and profile.
CREATE OR REPLACE PROCEDURE owner_b1_status(IN caller_uid BIGINT)
SQL SECURITY DEFINER
BEGIN
    DECLARE done BOOLEAN DEFAULT FALSE;
    DECLARE aid CHAR(20);
    DECLARE v_allowed,v_direct BOOLEAN;
    DECLARE v_code VARCHAR(20);
    DECLARE v_split VARCHAR(8);
    DECLARE v_used DECIMAL(5,1);
    DECLARE v_reset,v_measured DATETIME(3);
    DECLARE v_bots_used,v_bot_used DECIMAL(6,1);
    DECLARE v_share TINYINT UNSIGNED;
    DECLARE v_cap DECIMAL(6,2);
    DECLARE bots CURSOR FOR SELECT identity_id FROM b1_active_bots ORDER BY agent_key;
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET done=TRUE;
    CALL b1_owner_check(caller_uid);
    CREATE OR REPLACE TEMPORARY TABLE b1_status_rows (identity_id CHAR(20) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
        allowed BOOLEAN,direct_only BOOLEAN,code VARCHAR(20),bot_used DECIMAL(6,1),bot_cap DECIMAL(6,2));
    OPEN bots;
    each_bot: LOOP
        FETCH bots INTO aid;
        IF done THEN LEAVE each_bot; END IF;
        CALL b1_bot_state(aid,v_allowed,v_direct,v_code,v_used,v_reset,v_measured,v_bots_used,v_bot_used,v_share,v_cap,v_split);
        INSERT INTO b1_status_rows VALUES(aid,v_allowed,v_direct,v_code,v_bot_used,v_cap);
    END LOOP;
    CLOSE bots;
    CALL b1_bot_state('',v_allowed,v_direct,v_code,v_used,v_reset,v_measured,v_bots_used,v_bot_used,v_share,v_cap,v_split);
    -- Bot rows have a name; the last row (name NULL) carries the setting and the measurement.
    SELECT a.agent_key AS name,r.allowed,r.direct_only,r.code,r.bot_used,r.bot_cap,COALESCE(w.weight,1) AS weight,
           p.version AS profile_version,p.sha256 AS profile_sha256,l.version AS loaded_version,l.sha256 AS loaded_sha256,
           v_share AS share_pct,v_split AS split_mode,v_used AS used_pct,v_reset AS resets_at,v_measured AS measured_at,
           v_bots_used AS bots_used
    FROM b1_active_bots a JOIN b1_status_rows r ON r.identity_id=a.identity_id
    LEFT JOIN b1_bot_weight w ON w.identity_id=a.identity_id AND w.valid_to IS NULL
    LEFT JOIN b1_bot_profile p ON p.identity_id=a.identity_id AND p.valid_to IS NULL
    LEFT JOIN b1_bot_profile_loaded l ON l.identity_id=a.identity_id
    UNION ALL
    SELECT NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,v_share,v_split,v_used,v_reset,v_measured,v_bots_used;
    DROP TEMPORARY TABLE b1_status_rows;
END//

CREATE OR REPLACE PROCEDURE owner_b1_set_limit(IN caller_uid BIGINT,IN share_in INT,IN split_in VARCHAR(8))
SQL SECURITY DEFINER
BEGIN
    DECLARE same INT UNSIGNED DEFAULT 0;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
    CALL b1_owner_check(caller_uid);
    IF share_in IS NULL OR share_in NOT BETWEEN 0 AND 80 OR split_in IS NULL OR split_in NOT IN ('equal','weight') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='zly_limit';
    END IF;
    START TRANSACTION;
    SELECT COUNT(*) INTO same FROM b1_limit_setting WHERE valid_to IS NULL AND share_pct=share_in AND split_mode=split_in FOR UPDATE;
    IF same=0 THEN
        UPDATE b1_limit_setting SET valid_to=UTC_TIMESTAMP(6) WHERE valid_to IS NULL;
        INSERT INTO b1_limit_setting(share_pct,split_mode,owner_uid) VALUES(share_in,split_in,caller_uid);
    END IF;
    COMMIT;
    SELECT share_in AS share_pct,split_in AS split_mode;
END//

CREATE OR REPLACE PROCEDURE owner_b1_set_weight(IN caller_uid BIGINT,IN name_in VARCHAR(64),IN weight_in INT)
SQL SECURITY DEFINER
BEGIN
    DECLARE aid CHAR(20);
    DECLARE same INT UNSIGNED DEFAULT 0;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
    CALL b1_owner_check(caller_uid);
    SELECT identity_id INTO aid FROM b1_active_bots WHERE BINARY agent_key=BINARY name_in;
    IF aid IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='neznamy_bot'; END IF;
    IF weight_in IS NULL OR weight_in NOT BETWEEN 1 AND 100 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='zla_vaha'; END IF;
    START TRANSACTION;
    SELECT COUNT(*) INTO same FROM b1_bot_weight WHERE identity_id=aid AND valid_to IS NULL AND weight=weight_in FOR UPDATE;
    IF same=0 THEN
        UPDATE b1_bot_weight SET valid_to=UTC_TIMESTAMP(6) WHERE identity_id=aid AND valid_to IS NULL;
        INSERT INTO b1_bot_weight(identity_id,weight,owner_uid) VALUES(aid,weight_in,caller_uid);
    END IF;
    COMMIT;
    SELECT name_in AS name,weight_in AS weight;
END//

-- The owner's current profile of a bot and its version list (newest first).
CREATE OR REPLACE PROCEDURE owner_b1_profile(IN caller_uid BIGINT,IN name_in VARCHAR(64))
SQL SECURITY DEFINER
BEGIN
    DECLARE aid CHAR(20);
    CALL b1_owner_check(caller_uid);
    SELECT identity_id INTO aid FROM b1_active_bots WHERE BINARY agent_key=BINARY name_in;
    IF aid IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='neznamy_bot'; END IF;
    SELECT version,role_text,instructions,sha256,changed_by,restored_from,valid_from,valid_to,(valid_to IS NULL) AS current
    FROM b1_bot_profile WHERE identity_id=aid ORDER BY version DESC LIMIT 50;
END//

-- Only the owner changes a profile: a new version from the expected current one (else stara_verzia). Restoring an
-- earlier version creates a new version with its content. Managers have no grant on these procedures.
CREATE OR REPLACE PROCEDURE owner_b1_profile_set(IN caller_uid BIGINT,IN name_in VARCHAR(64),IN expected INT UNSIGNED,
                                                IN role_in VARCHAR(400),IN instructions_in TEXT,IN restore_from INT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
    DECLARE aid CHAR(20);
    DECLARE cur_version INT UNSIGNED;
    DECLARE new_role VARCHAR(400);
    DECLARE new_text TEXT;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
    CALL b1_owner_check(caller_uid);
    START TRANSACTION;
    SELECT identity_id INTO aid FROM b1_active_bots WHERE BINARY agent_key=BINARY name_in;
    IF aid IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='neznamy_bot'; END IF;
    SELECT version INTO cur_version FROM b1_bot_profile WHERE identity_id=aid AND valid_to IS NULL FOR UPDATE;
    IF cur_version IS NULL OR expected IS NULL OR cur_version<>expected THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='stara_verzia';
    END IF;
    IF restore_from IS NOT NULL THEN
        SELECT role_text,instructions INTO new_role,new_text FROM b1_bot_profile WHERE identity_id=aid AND version=restore_from;
        IF new_role IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='neznama_verzia'; END IF;
    ELSE
        SET new_role=role_in,new_text=instructions_in;
    END IF;
    IF new_role IS NULL OR CHAR_LENGTH(TRIM(new_role)) NOT BETWEEN 1 AND 400 OR new_text IS NULL
       OR CHAR_LENGTH(new_text)>4000 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='zly_profil';
    END IF;
    UPDATE b1_bot_profile SET valid_to=UTC_TIMESTAMP(6) WHERE identity_id=aid AND valid_to IS NULL;
    INSERT INTO b1_bot_profile(identity_id,version,role_text,instructions,sha256,changed_by,restored_from,owner_uid)
    VALUES(aid,cur_version+1,new_role,new_text,SHA2(CONCAT_WS(CHAR(10),new_role,new_text),256),
           IF(restore_from IS NULL,'owner','restore'),restore_from,caller_uid);
    COMMIT;
    SELECT cur_version+1 AS version,SHA2(CONCAT_WS(CHAR(10),new_role,new_text),256) AS sha256;
END//
DELIMITER ;

CREATE USER IF NOT EXISTS 'nexus-grok-nexus'@'localhost' IDENTIFIED VIA unix_socket;
DELIMITER //
BEGIN NOT ATOMIC
    IF NOT EXISTS (SELECT 1 FROM mysql.global_priv
                   WHERE User='nexus-grok-nexus' AND Host='localhost'
                     AND JSON_VALUE(Priv,'$.plugin')='unix_socket'
                     AND JSON_QUERY(Priv,'$.auth_or') IS NULL
                     AND COALESCE(JSON_VALUE(Priv,'$.authentication_string'),'')='') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='b1_socket_account_required';
    END IF;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.b1_bot_queue TO 'nexus-grok-nexus'@'localhost';
GRANT EXECUTE ON PROCEDURE nexus.b1_bot_admission TO 'nexus-grok-nexus'@'localhost';
GRANT EXECUTE ON PROCEDURE nexus.b1_bot_usage_record TO 'nexus-grok-nexus'@'localhost';
GRANT EXECUTE ON PROCEDURE nexus.b1_bot_profile_loaded TO 'nexus-grok-nexus'@'localhost';
GRANT EXECUTE ON PROCEDURE nexus.owner_b1_status TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_b1_set_limit TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_b1_set_weight TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_b1_profile TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_b1_profile_set TO nexus_owner_console;
