-- SPDX-License-Identifier: AGPL-3.0-only
-- Native Meta subscription evidence. Existing seat policies and grants stay scoped.
USE nexus;
ALTER TABLE seat_limit_window ADD COLUMN IF NOT EXISTS native_at DATETIME(3) NULL;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_readiness_windows AS
SELECT sc.thread_id,sc.agent_key,sc.connection_id,w.window_kind,w.used_pct,w.remaining_amount,w.resets_at,
 w.window_absent,w.measured_at,w.native_at,w.source,w.error_code,
 (BINARY w.measure_method=BINARY CONCAT('readiness:',sc.connection_id)) AS bound_evidence
FROM owner_readiness_scope sc JOIN agent a ON a.id=sc.agent_id
JOIN seat_limit_window w ON w.seat_id=a.seat_id AND sc.connection_id IS NOT NULL AND w.measured_at>=sc.bound_at
WHERE NOT EXISTS (SELECT 1 FROM seat_limit_window later WHERE later.seat_id=w.seat_id AND later.window_kind=w.window_kind
 AND later.measured_at>w.measured_at);
DELIMITER //
-- Initialize the newly created native seat before the immutable connection copies its policy.
-- Existing seats (including their owner's explicit budget) remain untouched.
CREATE OR REPLACE TRIGGER readiness_meta_seat_defaults BEFORE INSERT ON readiness_personal_seat
FOR EACH ROW
BEGIN
 IF NEW.access_mode='subscription' AND NEW.access_method='meta_device'
 AND NEW.required_windows='credits' AND NEW.quota_policy='numeric'
 AND EXISTS(SELECT 1 FROM provider p JOIN seat s ON s.provider_id=p.id
            WHERE p.id=NEW.provider_id AND p.provider_key='meta' AND s.id=NEW.seat_id
              AND s.source='owner_manager_setup' AND s.created_by='owner_manager_setup') THEN
  SET NEW.required_windows='five_hour,weekly';
 END IF;
END//
CREATE OR REPLACE PROCEDURE readiness_meta_window(IN cid CHAR(36),IN observed DATETIME(3),
 IN native_stamp DATETIME(3),IN kind VARCHAR(20),IN used DECIMAL(5,1),IN reset_time DATETIME(3))
SQL SECURITY DEFINER
meta_read: BEGIN
 DECLARE bound_since,previous_stamp,previous_reset DATETIME(3);
 DECLARE previous_used DECIMAL(5,1);
 DECLARE seat_ref BIGINT UNSIGNED;
 CALL readiness_personal_check('meta','subscription','meta_device',cid);
 CALL readiness_check_reporter(cid,observed,seat_ref);
 SELECT bound_at INTO bound_since FROM readiness_connection WHERE connection_id=cid;
 IF kind IS NULL OR kind NOT IN ('five_hour','weekly') OR used NOT BETWEEN 0 AND 100
 OR native_stamp IS NULL OR reset_time IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_meta_window'; END IF;
 IF native_stamp>=bound_since AND native_stamp BETWEEN observed-INTERVAL 120 SECOND AND observed
 AND reset_time>observed THEN
  SELECT w.native_at,w.used_pct,w.resets_at INTO previous_stamp,previous_used,previous_reset
  FROM seat_limit_window w WHERE w.seat_id=seat_ref AND w.window_kind=kind AND w.measured_at>=bound_since
   AND w.measure_method=CONCAT('readiness:',cid) AND w.native_at IS NOT NULL
  ORDER BY w.measured_at DESC LIMIT 1;
  IF previous_stamp>native_stamp OR (previous_stamp=native_stamp AND
   (NOT (previous_used <=> used) OR previous_reset<>reset_time))
  THEN LEAVE meta_read; END IF;
  INSERT INTO seat_limit_window(seat_id,window_kind,used_pct,resets_at,window_absent,
   measured_at,native_at,measure_method,source,error_code)
  VALUES(seat_ref,kind,used,reset_time,0,observed,native_stamp,CONCAT('readiness:',cid),
   'device_app',IF(used IS NULL,'native_over_quota',NULL));
 END IF;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.readiness_meta_window TO nexus_owner_console;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW l0_readiness_windows AS
SELECT w.thread_id,w.agent_key,w.window_kind,w.used_pct,w.remaining_amount,w.resets_at,
 w.window_absent,w.measured_at,w.native_at,w.source,w.error_code,w.bound_evidence
FROM owner_readiness_windows w JOIN l0_readiness_threads g ON g.thread_id=w.thread_id;
