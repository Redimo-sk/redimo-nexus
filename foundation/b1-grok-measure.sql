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
-- Each bot run is recorded before it starts (b1_bot_run) and charged exactly once, only with a valid measurement taken
-- after the run ended; without one the run stays open and no other bot starts. A run left open by a stopped launcher
-- is ended and charged by the next one (R7 0090 rounds 1 and 2).
-- Invariant of the charge (architect, R7 0090 bod 1): there is no lock across the whole chain (the console's Grok
-- manager would wait minutes), so another consumer may use Grok during a bot run. Usage inside one window only grows,
-- so in the same window delta = after - before >= the bot's own usage: the error can only go up (other usage in the
-- run counts to the bot's quota). Across a window change delta = (100 - before) + after, an upper bound of the bot's
-- usage in the old window (at most 100 - before) plus in the new one (at most after): never negative, never less than
-- the bot's own usage. The launcher starts no run when the reset comes sooner than a run's longest duration; a run
-- that crosses a reset anyway is charged with this bound and marked reset_crossed=1. A run lasts at most 15 minutes and
-- a window is a billing period of days, so a run crosses at most one reset.
-- A run is ended only when its process is proven dead: by the launcher that confirmed the stop, or by a later launcher
-- (one per host) when the recorded process (pid and its start time) no longer exists. A process that does not end is
-- marked stuck_at and no other run starts while it lives (R7 0090 kolo 2, architect's decision).
-- New: the tables b1_bot_run and b1_bot_run_audit and seven procedures for the launcher's own account; no existing table, column, row or
-- grant changes.
USE nexus;
-- One row per bot run of the launcher: opened before the bot process starts, ended when it has stopped, closed once
-- with its charge in b1_bot_usage (usage_id; b1_bot_usage is live since 0089 and is not altered). Rows are never
-- deleted (No-Delete). overlap=1: a measurement from another source (the console's native Grok session) was taken
-- between the run's start and the measurement that charged it, or another b1_bot_run overlaps it in time (both runs
-- are marked), so its delta may include usage that was not the bot's own. overlap=0 does not prove the bot was alone:
-- a consumer that writes no measurement (a Grok manager on the bridge launcher) is not visible here.
-- The invariant above holds either way. after_measured_at = the measurement that charged the run (after ended_at).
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
    reset_crossed TINYINT(1) NULL,
    launcher_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    pid INT UNSIGNED NULL,
    proc_start BIGINT UNSIGNED NULL,
    stuck_at DATETIME(3) NULL,
    KEY b1_run_open (closed_at,started_at)
) ENGINE=InnoDB;
-- Audit trail of the overlap flag (R7 0090 kolo 2, architect's condition 4): every mark records when, why and the
-- other run. A mark on a run that is already charged changes only its flag, never its charge (b1_bot_usage).
CREATE TABLE IF NOT EXISTS b1_bot_run_audit (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    run_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    other_run_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    reason VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    marked_at DATETIME(3) NOT NULL,
    KEY b1_run_audit_run (run_id,marked_at)
) ENGINE=InnoDB;
INSERT IGNORE INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id) VALUES
 ('b1_bot_run','','T1','while_active','bot runs of the launcher and their charge (overlap, measurement used)','0090'),
 ('b1_bot_run_audit','','T1','while_active','audit trail of the overlap flag of bot runs (time, reason, other run)','0090');
DELIMITER //
-- One measurement of the single active Grok subscription seat (kind credits, source device_app, method b1:spustac).
-- Refused without exactly one active Grok seat, with a percentage outside 0-100, a reset not in the next 32 days or
-- an observation time in the future or older than 2 minutes. The observation time is taken where the billing request
-- was read, under the profile lock. Refused as well (atomically: READ COMMITTED, so the checks after the seat row
-- lock read the newest committed rows, not a snapshot taken before the wait) when a newer valid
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
    DECLARE newer,higher INT UNSIGNED DEFAULT 0;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
    IF used IS NULL OR used NOT BETWEEN 0 AND 100 OR reset_time IS NULL OR reset_time<=UTC_TIMESTAMP(3)
       OR reset_time>UTC_TIMESTAMP(3)+INTERVAL 32 DAY OR observed IS NULL OR observed>UTC_TIMESTAMP(3)
       OR observed<UTC_TIMESTAMP(3)-INTERVAL 120 SECOND THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='zle_meranie';
    END IF;
    SET TRANSACTION ISOLATION LEVEL READ COMMITTED;
    START TRANSACTION;
    SELECT COUNT(*),MAX(s.id) INTO seats,seat_ref FROM seat s JOIN provider p ON p.id=s.provider_id AND p.provider_key='grok'
    WHERE s.status='active' AND s.is_active=1 AND s.valid_from<=CURRENT_TIMESTAMP(3)
      AND (s.valid_to IS NULL OR s.valid_to>CURRENT_TIMESTAMP(3));
    IF seats<>1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='grok_miesto';
    END IF;
    SELECT id INTO locked FROM seat WHERE id=seat_ref FOR UPDATE;
    -- explicit reads (a SELECT ... INTO reads the transaction's snapshot unless READ COMMITTED; the workshop's m12
    -- shows it on MariaDB 10.11, R7 0090 kolo 2, 1)
    SELECT COUNT(*) INTO newer FROM seat_limit_window w WHERE w.seat_id=seat_ref AND w.window_kind IN ('credits','weekly')
      AND w.source='device_app' AND w.window_absent=0 AND w.error_code IS NULL AND w.measured_at>observed;
    IF newer>0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='stare_meranie';
    END IF;
    SELECT COUNT(*) INTO higher FROM seat_limit_window w WHERE w.seat_id=seat_ref AND w.window_kind='credits'
      AND w.source='device_app' AND w.window_absent=0 AND w.error_code IS NULL AND w.resets_at=reset_time
      AND w.used_pct>used;
    IF higher>0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='regres';
    END IF;
    INSERT INTO seat_limit_window(seat_id,window_kind,used_pct,remaining_amount,resets_at,window_absent,measured_at,
                                  measure_method,source,error_code)
    VALUES(seat_ref,'credits',used,NULL,reset_time,0,observed,'b1:spustac','device_app',NULL);
    COMMIT;
END//

-- A bot run is recorded before its process starts, with the admission's measurement (the "before" of its charge) and
-- the launcher instance that runs it. Repeating the same run_id for the same bot and instance changes nothing; anything
-- else is refused.
CREATE OR REPLACE PROCEDURE b1_bot_run_open(IN rid CHAR(32),IN aid CHAR(20),IN before_reset DATETIME(3),
                                           IN before_used DECIMAL(5,1),IN launcher_in CHAR(32))
SQL SECURITY DEFINER MODIFIES SQL DATA
BEGIN
    IF rid IS NULL OR BINARY rid NOT REGEXP '^[0-9a-f]{32}$'
       OR launcher_in IS NULL OR BINARY launcher_in NOT REGEXP '^[0-9a-f]{32}$'
       OR NOT EXISTS (SELECT 1 FROM b1_active_bots WHERE BINARY identity_id=BINARY aid)
       OR before_reset IS NULL OR before_used IS NULL OR before_used NOT BETWEEN 0 AND 100 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='zly_beh';
    END IF;
    INSERT INTO b1_bot_run(run_id,identity_id,window_reset,before_pct,started_at,launcher_id)
    VALUES(rid,aid,before_reset,before_used,UTC_TIMESTAMP(3),launcher_in)
    ON DUPLICATE KEY UPDATE run_id=run_id;
    IF NOT EXISTS (SELECT 1 FROM b1_bot_run WHERE run_id=rid AND BINARY identity_id=BINARY aid
                   AND BINARY launcher_id=BINARY launcher_in) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='zly_beh';
    END IF;
END//

-- The bot process of a run: its pid and kernel start time (/proc/<pid>/stat field 22), set once while the run has no
-- end. A later launcher proves the process dead when that pid is gone or has another start time.
CREATE OR REPLACE PROCEDURE b1_bot_run_proc(IN rid CHAR(32),IN pid_in INT,IN start_in BIGINT)
SQL SECURITY DEFINER MODIFIES SQL DATA
BEGIN
    IF pid_in IS NULL OR pid_in<2 OR start_in IS NULL OR start_in<0
       OR NOT EXISTS (SELECT 1 FROM b1_bot_run WHERE run_id=rid AND ended_at IS NULL) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='zly_beh';
    END IF;
    UPDATE b1_bot_run SET pid=pid_in,proc_start=start_in WHERE run_id=rid AND ended_at IS NULL AND pid IS NULL;
END//

-- The run's process did not end after stop: marked once; the run stays without an end (no charge) and the launcher
-- starts no other run until the process is proven dead.
CREATE OR REPLACE PROCEDURE b1_bot_run_stuck(IN rid CHAR(32))
SQL SECURITY DEFINER MODIFIES SQL DATA
BEGIN
    IF NOT EXISTS (SELECT 1 FROM b1_bot_run WHERE run_id=rid AND ended_at IS NULL) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='zly_beh';
    END IF;
    UPDATE b1_bot_run SET stuck_at=UTC_TIMESTAMP(3) WHERE run_id=rid AND ended_at IS NULL AND stuck_at IS NULL;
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

-- Charge an ended run once with the newest valid measurement (b1_grok_measure: at most 15 minutes old) taken at or
-- after the run's end; without one (bez_merania) the run stays open. The delta follows the invariant above; a closed
-- run is not charged again. READ COMMITTED: after the run row lock every read sees the newest committed rows.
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
    SET TRANSACTION ISOLATION LEVEL READ COMMITTED;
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
        IF after_at IS NULL OR after_at<v_ended THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bez_merania';
        END IF;
        SET v_overlap=EXISTS (SELECT 1 FROM seat_limit_window w JOIN seat s ON s.id=w.seat_id
                              JOIN provider p ON p.id=s.provider_id AND p.provider_key='grok'
                              WHERE w.source='device_app' AND w.measure_method<>'b1:spustac'
                                AND w.measured_at BETWEEN v_started AND after_at)
                   OR EXISTS (SELECT 1 FROM b1_bot_run o WHERE o.run_id<>rid AND o.started_at<v_ended
                              AND COALESCE(o.ended_at,UTC_TIMESTAMP(3))>v_started);
        -- another run overlapping this one in time is marked as well (both runs, R7 0090 kolo 2); each mark is in the
        -- audit trail, and a run already charged keeps its charge (only the flag changes). Before the charge's insert,
        -- so that LAST_INSERT_ID() below is the charge.
        INSERT INTO b1_bot_run_audit(run_id,other_run_id,reason,marked_at)
        SELECT o.run_id,rid,IF(o.closed_at IS NULL,'prekryv_behov','prekryv_po_uzavreti'),UTC_TIMESTAMP(3)
        FROM b1_bot_run o WHERE o.run_id<>rid AND o.started_at<v_ended AND COALESCE(o.ended_at,UTC_TIMESTAMP(3))>v_started;
        INSERT INTO b1_bot_run_audit(run_id,other_run_id,reason,marked_at)
        SELECT rid,o.run_id,'prekryv_behov',UTC_TIMESTAMP(3)
        FROM b1_bot_run o WHERE o.run_id<>rid AND o.started_at<v_ended AND COALESCE(o.ended_at,UTC_TIMESTAMP(3))>v_started;
        UPDATE b1_bot_run SET overlap=1 WHERE run_id<>rid AND started_at<v_ended
               AND COALESCE(ended_at,UTC_TIMESTAMP(3))>v_started;
        -- the invariant above: same window after-before, across a reset (100-before)+after (>= the bot's own usage)
        INSERT INTO b1_bot_usage(identity_id,window_reset,started_at,ended_at,before_pct,after_pct,delta_pct,turns)
        VALUES(v_aid,after_reset,v_started,v_ended,v_before,after_used,
               CASE WHEN after_reset<>v_reset THEN (100-v_before)+after_used ELSE GREATEST(after_used-v_before,0) END,
               v_turns);
        UPDATE b1_bot_run SET closed_at=UTC_TIMESTAMP(3),after_measured_at=after_at,usage_id=LAST_INSERT_ID(),
               overlap=(v_overlap OR COALESCE(overlap,0)=1),reset_crossed=(after_reset<>v_reset) WHERE run_id=rid;
    END IF;
    COMMIT;
END//

-- Runs not charged yet (oldest first, 100 per call): the launcher ends the ones whose process is proven dead, measures
-- and closes them, and calls again until the answer is empty; no bot starts before that.
CREATE OR REPLACE PROCEDURE b1_bot_runs_open()
SQL SECURITY DEFINER READS SQL DATA
BEGIN
    SELECT run_id,ended_at IS NOT NULL AS ended,launcher_id,pid,proc_start,stuck_at IS NOT NULL AS stuck
    FROM b1_bot_run WHERE closed_at IS NULL ORDER BY started_at,run_id LIMIT 100;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.b1_grok_window TO 'nexus-grok-nexus'@'localhost';
GRANT EXECUTE ON PROCEDURE nexus.b1_bot_run_open TO 'nexus-grok-nexus'@'localhost';
GRANT EXECUTE ON PROCEDURE nexus.b1_bot_run_proc TO 'nexus-grok-nexus'@'localhost';
GRANT EXECUTE ON PROCEDURE nexus.b1_bot_run_stuck TO 'nexus-grok-nexus'@'localhost';
GRANT EXECUTE ON PROCEDURE nexus.b1_bot_run_end TO 'nexus-grok-nexus'@'localhost';
GRANT EXECUTE ON PROCEDURE nexus.b1_bot_run_close TO 'nexus-grok-nexus'@'localhost';
GRANT EXECUTE ON PROCEDURE nexus.b1_bot_runs_open TO 'nexus-grok-nexus'@'localhost';
