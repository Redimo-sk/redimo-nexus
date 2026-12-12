-- SPDX-License-Identifier: AGPL-3.0-only
-- Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- B1 "Grok v Nexuse": the launcher records its own Grok usage measurement (expand, appended after 0089 and 0086-0088).
-- 0089 admits a bot only with a measurement of the single active Grok seat at most 15 minutes old (b1_grok_measure).
-- Only the console's native Grok session wrote such a measurement; a Grok manager on the bridge launcher writes none,
-- so with that manager no bot could ever run (bez_merania). The B1 launcher (grok_nexus_spustac.py) now reads the
-- holder's included usage itself: a short run under the holder's uid with the bots' own Grok profile and its lock
-- (never during a bot's turn), only the billing request of the pinned Grok application. It measures before a run when
-- the newest measurement is older than a minute, and after each run, and records the result here.
-- Each bot run is recorded before it starts (b1_bot_run) and charged exactly once with the newest valid measurement
-- after it; a run left open by a stopped launcher is ended and charged by the next one (R7 0090 round 1).
-- Invariant of the charge (architect, R7 0090 bod 1): there is no lock across the whole chain (the console's Grok
-- manager would wait minutes), so another consumer may use Grok during a bot run. Usage inside one window only grows,
-- so in the same window delta = after - before >= the bot's own usage: the error can only go up (other usage in the
-- run counts to the bot's quota, the run is marked overlap=1). On a window change delta = after (the whole usage of
-- the current window so far): never negative and never less than the bot's usage in the current window.
-- New: the table b1_bot_run and five procedures for the launcher's own account; no existing table, column, row or
-- grant changes.
USE nexus;
-- One row per bot run of the launcher: opened before the bot process starts, ended when it has stopped, closed once
-- with its charge in b1_bot_usage (usage_id; b1_bot_usage is live since 0089 and is not altered). Rows are never
-- deleted (No-Delete); overlap = a measurement from another source
-- (the console's native Grok session) fell inside the run, so its delta may include usage that was not the bot's own;
-- after_measured_at older than ended_at = the reading after the run failed and the charge used an earlier one.
CREATE TABLE IF NOT EXISTS b1_bot_run (
    run_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL PRIMARY KEY,
    identity_id CHAR(20) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES k7_bot_identity(id),
    window_reset DATETIME(3) NOT NULL,
    before_pct DECIMAL(5,1) NOT NULL,
    started_at DATETIME(3) NOT NULL,
    ended_at DATETIME(3) NULL,
    turns SMALLINT UNSIGNED NULL,
    closed_at DATETIME(3) NULL,
    after_measured_at DATETIME(3) NULL,
    usage_id BIGINT UNSIGNED NULL,
    overlap TINYINT(1) NULL,
    KEY b1_run_open (closed_at,started_at)
) ENGINE=InnoDB;
INSERT IGNORE INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id) VALUES
 ('b1_bot_run','','T1','while_active','bot runs of the launcher and their charge (overlap, measurement used)','0090');
DELIMITER //
-- One measurement of the single active Grok subscription seat (kind credits, source device_app, method b1:spustac).
-- Refused without exactly one active Grok seat, with a percentage outside 0-100, a reset not in the next 32 days or
-- an observation time in the future or older than 2 minutes. The observation time is taken where the billing request
-- was read, under the profile lock. Refused as well (atomically, under the seat row lock) when a newer valid
-- measurement of the seat already exists (stare_meranie), or when a valid measurement of the same window with a
-- higher percentage exists (regres): usage never falls inside one window, so such a sample is an older reading.
-- A failed reading is never recorded: the admission refuses as before once the newest measurement is older than
-- 15 minutes.
CREATE OR REPLACE PROCEDURE b1_grok_window(IN used DECIMAL(5,1),IN reset_time DATETIME(3),IN observed DATETIME(3))
SQL SECURITY DEFINER MODIFIES SQL DATA
BEGIN
    DECLARE seats INT UNSIGNED DEFAULT 0;
    DECLARE seat_ref BIGINT UNSIGNED;
    DECLARE locked BIGINT UNSIGNED;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
    IF used IS NULL OR used NOT BETWEEN 0 AND 100 OR reset_time IS NULL OR reset_time<=UTC_TIMESTAMP(3)
       OR reset_time>UTC_TIMESTAMP(3)+INTERVAL 32 DAY OR observed IS NULL OR observed>UTC_TIMESTAMP(3)
       OR observed<UTC_TIMESTAMP(3)-INTERVAL 120 SECOND THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='zle_meranie';
    END IF;
    START TRANSACTION;
    SELECT COUNT(*),MAX(s.id) INTO seats,seat_ref FROM seat s JOIN provider p ON p.id=s.provider_id AND p.provider_key='grok'
    WHERE s.status='active' AND s.is_active=1 AND s.valid_from<=CURRENT_TIMESTAMP(3)
      AND (s.valid_to IS NULL OR s.valid_to>CURRENT_TIMESTAMP(3));
    IF seats<>1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='grok_miesto';
    END IF;
    SELECT id INTO locked FROM seat WHERE id=seat_ref FOR UPDATE;
    IF EXISTS (SELECT 1 FROM seat_limit_window w WHERE w.seat_id=seat_ref AND w.window_kind IN ('credits','weekly')
               AND w.source='device_app' AND w.window_absent=0 AND w.error_code IS NULL AND w.measured_at>observed) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='stare_meranie';
    END IF;
    IF EXISTS (SELECT 1 FROM seat_limit_window w WHERE w.seat_id=seat_ref AND w.window_kind='credits'
               AND w.source='device_app' AND w.window_absent=0 AND w.error_code IS NULL AND w.resets_at=reset_time
               AND w.used_pct>used) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='regres';
    END IF;
    INSERT INTO seat_limit_window(seat_id,window_kind,used_pct,remaining_amount,resets_at,window_absent,measured_at,
                                  measure_method,source,error_code)
    VALUES(seat_ref,'credits',used,NULL,reset_time,0,observed,'b1:spustac','device_app',NULL);
    COMMIT;
END//

-- A bot run is recorded before its process starts, with the admission's measurement (the "before" of its charge).
-- Repeating the same run_id for the same bot changes nothing; for another bot it is refused.
CREATE OR REPLACE PROCEDURE b1_bot_run_open(IN rid CHAR(32),IN aid CHAR(20),IN before_reset DATETIME(3),
                                           IN before_used DECIMAL(5,1))
SQL SECURITY DEFINER MODIFIES SQL DATA
BEGIN
    IF rid IS NULL OR BINARY rid NOT REGEXP '^[0-9a-f]{32}$'
       OR NOT EXISTS (SELECT 1 FROM b1_active_bots WHERE BINARY identity_id=BINARY aid)
       OR before_reset IS NULL OR before_used IS NULL OR before_used NOT BETWEEN 0 AND 100 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='zly_beh';
    END IF;
    INSERT INTO b1_bot_run(run_id,identity_id,window_reset,before_pct,started_at)
    VALUES(rid,aid,before_reset,before_used,UTC_TIMESTAMP(3))
    ON DUPLICATE KEY UPDATE run_id=run_id;
    IF NOT EXISTS (SELECT 1 FROM b1_bot_run WHERE run_id=rid AND BINARY identity_id=BINARY aid) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='zly_beh';
    END IF;
END//

-- The bot process has stopped: its end time and its answers, set once (a repeated call changes nothing).
CREATE OR REPLACE PROCEDURE b1_bot_run_end(IN rid CHAR(32),IN turns_in INT)
SQL SECURITY DEFINER MODIFIES SQL DATA
BEGIN
    IF turns_in IS NULL OR turns_in NOT BETWEEN 0 AND 1000
       OR NOT EXISTS (SELECT 1 FROM b1_bot_run WHERE run_id=rid) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='zly_beh';
    END IF;
    UPDATE b1_bot_run SET ended_at=UTC_TIMESTAMP(3),turns=turns_in WHERE run_id=rid AND ended_at IS NULL;
END//

-- Charge an ended run once with the newest valid measurement (b1_grok_measure: at most 15 minutes old); without one
-- (bez_merania) the run stays open. The delta is the same as b1_bot_usage_record's; a closed run is not charged again.
CREATE OR REPLACE PROCEDURE b1_bot_run_close(IN rid CHAR(32))
SQL SECURITY DEFINER MODIFIES SQL DATA
BEGIN
    DECLARE n INT UNSIGNED DEFAULT 0;
    DECLARE v_aid CHAR(20);
    DECLARE v_reset,v_started,v_ended,v_closed DATETIME(3);
    DECLARE v_before DECIMAL(5,1);
    DECLARE v_turns INT;
    DECLARE after_used DECIMAL(5,1);
    DECLARE after_reset,after_at DATETIME(3);
    DECLARE v_overlap TINYINT(1);
    DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
    START TRANSACTION;
    SELECT COUNT(*) INTO n FROM b1_bot_run WHERE run_id=rid;
    IF n<>1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='zly_beh';
    END IF;
    SELECT identity_id,window_reset,before_pct,started_at,ended_at,closed_at,turns
    INTO v_aid,v_reset,v_before,v_started,v_ended,v_closed,v_turns FROM b1_bot_run WHERE run_id=rid FOR UPDATE;
    IF v_closed IS NULL THEN
        IF v_ended IS NULL THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='beh_bezi';
        END IF;
        CALL b1_grok_measure(after_used,after_reset,after_at);
        IF after_at IS NULL THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bez_merania';
        END IF;
        SET v_overlap=EXISTS (SELECT 1 FROM seat_limit_window w JOIN seat s ON s.id=w.seat_id
                              JOIN provider p ON p.id=s.provider_id AND p.provider_key='grok'
                              WHERE w.source='device_app' AND w.measure_method<>'b1:spustac'
                                AND w.measured_at BETWEEN v_started AND v_ended);
        -- the invariant above: same window after-before (>= the bot's own usage), a new window its whole usage
        INSERT INTO b1_bot_usage(identity_id,window_reset,started_at,ended_at,before_pct,after_pct,delta_pct,turns)
        VALUES(v_aid,after_reset,v_started,v_ended,v_before,after_used,
               CASE WHEN after_reset<>v_reset THEN after_used ELSE GREATEST(after_used-v_before,0) END,v_turns);
        UPDATE b1_bot_run SET closed_at=UTC_TIMESTAMP(3),after_measured_at=after_at,usage_id=LAST_INSERT_ID(),
               overlap=v_overlap WHERE run_id=rid;
    END IF;
    COMMIT;
END//

-- Runs not charged yet (oldest first): the launcher ends the ones without an end, measures and closes them.
CREATE OR REPLACE PROCEDURE b1_bot_runs_open()
SQL SECURITY DEFINER READS SQL DATA
BEGIN
    SELECT run_id,ended_at IS NOT NULL AS ended FROM b1_bot_run WHERE closed_at IS NULL ORDER BY started_at LIMIT 100;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.b1_grok_window TO 'nexus-grok-nexus'@'localhost';
GRANT EXECUTE ON PROCEDURE nexus.b1_bot_run_open TO 'nexus-grok-nexus'@'localhost';
GRANT EXECUTE ON PROCEDURE nexus.b1_bot_run_end TO 'nexus-grok-nexus'@'localhost';
GRANT EXECUTE ON PROCEDURE nexus.b1_bot_run_close TO 'nexus-grok-nexus'@'localhost';
GRANT EXECUTE ON PROCEDURE nexus.b1_bot_runs_open TO 'nexus-grok-nexus'@'localhost';
