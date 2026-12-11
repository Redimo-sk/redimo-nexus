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
-- Only this procedure and only for the launcher's own account; no table, column, row or other grant changes.
USE nexus;
DELIMITER //
-- One measurement of the single active Grok subscription seat (kind credits, source device_app, method b1:spustac).
-- Refused without exactly one active Grok seat, with a percentage outside 0-100, a reset not in the next 32 days or
-- an observation time in the future or older than 2 minutes. A failed reading is never recorded: the launcher then
-- records nothing and the admission refuses as before once the newest measurement is older than 15 minutes.
CREATE OR REPLACE PROCEDURE b1_grok_window(IN used DECIMAL(5,1),IN reset_time DATETIME(3),IN observed DATETIME(3))
SQL SECURITY DEFINER MODIFIES SQL DATA
BEGIN
    DECLARE seats INT UNSIGNED DEFAULT 0;
    DECLARE seat_ref BIGINT UNSIGNED;
    SELECT COUNT(*),MAX(s.id) INTO seats,seat_ref FROM seat s JOIN provider p ON p.id=s.provider_id AND p.provider_key='grok'
    WHERE s.status='active' AND s.is_active=1 AND s.valid_from<=CURRENT_TIMESTAMP(3)
      AND (s.valid_to IS NULL OR s.valid_to>CURRENT_TIMESTAMP(3));
    IF seats<>1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='grok_miesto';
    END IF;
    IF used IS NULL OR used NOT BETWEEN 0 AND 100 OR reset_time IS NULL OR reset_time<=UTC_TIMESTAMP(3)
       OR reset_time>UTC_TIMESTAMP(3)+INTERVAL 32 DAY OR observed IS NULL OR observed>UTC_TIMESTAMP(3)
       OR observed<UTC_TIMESTAMP(3)-INTERVAL 120 SECOND THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='zle_meranie';
    END IF;
    INSERT INTO seat_limit_window(seat_id,window_kind,used_pct,remaining_amount,resets_at,window_absent,measured_at,
                                  measure_method,source,error_code)
    VALUES(seat_ref,'credits',used,NULL,reset_time,0,observed,'b1:spustac','device_app',NULL);
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.b1_grok_window TO 'nexus-grok-nexus'@'localhost';
