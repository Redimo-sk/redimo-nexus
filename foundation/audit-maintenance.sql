-- SPDX-License-Identifier: AGPL-3.0-only
-- Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Maintenance and health of the audit chain (finding B-13). No data, no secrets. Safe to run again; only adds.
-- audit_verify_incremental() checks only the rows after the last verified checkpoint and records a new one, so the
--   health check stays cheap on a long chain; a broken chain records nothing and reports the first bad row.
-- audit_clear_client_ip() removes client addresses whose 14 days have passed (data class T3, profile ip_14d) and
--   records the removal in the chain. New addresses live in audit_log_ip (audit-chain.sql). Rows written before that
--   unit may still carry an address in audit_log.client_ip: migration 0003 keeps that column outside the hash and
--   empties it after the retention period, so the procedure sets it to NULL once 14 days have passed. That is the only
--   change ever made to an audit_log row; the chain and its hashes stay as they are, and the count of emptied rows is
--   recorded in the chain. No role may write audit_log directly, so no current writer fills the column again.
--   Only the role nexus_audit_retention may call it; the console role may not.
-- Inherit the instance replication policy.
USE nexus;
CREATE TABLE IF NOT EXISTS audit_checkpoint (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT, verified_to_id BIGINT UNSIGNED NOT NULL, verified_hash CHAR(64) NOT NULL,
  rows_checked BIGINT UNSIGNED NOT NULL, verified_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id), KEY ix_audit_checkpoint_to (verified_to_id),
  CONSTRAINT ck_audit_checkpoint_hash CHECK (verified_hash COLLATE utf8mb4_bin REGEXP '^[0-9a-f]{64}$')
) ENGINE=InnoDB;
-- finds the remaining old addresses without reading the whole chain; empty once they have expired
CREATE INDEX IF NOT EXISTS ix_audit_client_ip ON audit_log (client_ip);
DELIMITER //
CREATE OR REPLACE PROCEDURE audit_verify_incremental()
  MODIFIES SQL DATA SQL SECURITY DEFINER
BEGIN
  DECLARE v_done INT DEFAULT 0;
  DECLARE v_rows BIGINT UNSIGNED DEFAULT 0;
  DECLARE v_bad BIGINT UNSIGNED DEFAULT NULL;
  DECLARE v_from BIGINT UNSIGNED DEFAULT 0;
  DECLARE v_last BIGINT UNSIGNED DEFAULT 0;
  DECLARE v_expect CHAR(64) DEFAULT REPEAT('0', 64);
  DECLARE c_id BIGINT UNSIGNED;
  DECLARE c_at DATETIME(3);
  DECLARE c_origin, c_result VARCHAR(20);
  DECLARE c_actor, c_object_id VARCHAR(190);
  DECLARE c_identity BIGINT UNSIGNED;
  DECLARE c_action VARCHAR(120);
  DECLARE c_object_type VARCHAR(60);
  DECLARE c_request VARCHAR(64);
  DECLARE c_detail LONGTEXT CHARSET utf8mb4;
  DECLARE c_prev, c_hash CHAR(64);
  DECLARE v_head_id BIGINT UNSIGNED DEFAULT NULL;
  DECLARE v_head_hash CHAR(64) DEFAULT NULL;
  DECLARE cur CURSOR FOR SELECT id, occurred_at, origin, actor_ref, identity_id, action, object_type, object_id, request_id,
    result, detail_json, prev_hash, hash FROM audit_log WHERE id > v_from ORDER BY id;
  DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_done = 1;
  -- the checkpoint itself must still match the stored row; otherwise start again from the first row
  SELECT k.verified_to_id, k.verified_hash INTO v_from, v_expect FROM audit_checkpoint k
    JOIN audit_log a ON a.id = k.verified_to_id AND a.hash = k.verified_hash ORDER BY k.id DESC LIMIT 1;
  IF v_done THEN SET v_done = 0, v_from = 0, v_expect = REPEAT('0', 64); END IF;
  SET v_last = v_from;
  OPEN cur;
  walk: LOOP
    FETCH cur INTO c_id, c_at, c_origin, c_actor, c_identity, c_action, c_object_type, c_object_id, c_request, c_result,
      c_detail, c_prev, c_hash;
    IF v_done THEN LEAVE walk; END IF;
    SET v_rows = v_rows + 1;
    IF c_prev <> v_expect OR c_hash <> audit_row_hash(c_prev, c_at, c_origin, c_actor, c_identity, c_action, c_object_type,
        c_object_id, c_request, c_result, c_detail) THEN
      SET v_bad = c_id;
      LEAVE walk;
    END IF;
    SET v_expect = c_hash, v_last = c_id;
  END LOOP;
  CLOSE cur;
  -- the verified end must reach audit_head: rows removed from the end of the chain leave a contiguous prefix that
  -- verifies, but the head still names the removed last row (an older direct writer may only add rows past the head)
  SELECT h.last_id, h.last_hash INTO v_head_id, v_head_hash FROM audit_head h WHERE h.singleton = 1;
  IF v_bad IS NULL AND v_head_id IS NOT NULL AND (v_last < v_head_id OR NOT EXISTS (
      SELECT 1 FROM audit_log a WHERE a.id = v_head_id AND a.hash = v_head_hash)) THEN
    SET v_bad = IF(v_last < v_head_id, v_last + 1, v_head_id);
  END IF;
  IF v_bad IS NULL AND v_last > v_from THEN
    INSERT INTO audit_checkpoint (verified_to_id, verified_hash, rows_checked, verified_at)
      VALUES (v_last, v_expect, v_rows, UTC_TIMESTAMP(3));
  END IF;
  SELECT v_from AS from_id, v_rows AS rows_checked, v_bad IS NULL AS ok, v_bad AS first_bad_id, v_last AS verified_to_id;
END//
CREATE OR REPLACE PROCEDURE audit_clear_client_ip()
  MODIFIES SQL DATA SQL SECURITY DEFINER
BEGIN
  DECLARE v_own INT DEFAULT 0;
  DECLARE v_n BIGINT UNSIGNED DEFAULT 0;
  DECLARE v_legacy BIGINT UNSIGNED DEFAULT 0;
  DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN IF v_own THEN ROLLBACK; END IF; RESIGNAL; END;
  IF @@in_transaction = 0 THEN START TRANSACTION; SET v_own = 1; END IF;
  DELETE FROM audit_log_ip WHERE expires_at < UTC_TIMESTAMP(3);
  SET v_n = ROW_COUNT();
  -- addresses of rows written before audit-chain.sql (outside the hash since migration 0003)
  UPDATE audit_log SET client_ip = NULL
    WHERE client_ip IS NOT NULL AND occurred_at < UTC_TIMESTAMP(3) - INTERVAL 14 DAY;
  SET v_legacy = ROW_COUNT();
  IF v_n + v_legacy > 0 THEN
    CALL audit_append('core', LEFT(SESSION_USER(), 190), NULL, 'audit.client_ip.expire', 'audit_log_ip', NULL, NULL,
                      'ok', CONCAT('{"removed":', v_n, ',"removed_in_audit_log":', v_legacy, '}'), NULL);
  END IF;
  IF v_own THEN COMMIT; END IF;
  SELECT v_n + v_legacy AS cleared;
END//
-- The owner acknowledges a gap after reading it; the acknowledgement itself is a row of the chain.
CREATE OR REPLACE PROCEDURE audit_gap_acknowledge(p_id BIGINT UNSIGNED, p_actor VARCHAR(190))
  MODIFIES SQL DATA SQL SECURITY DEFINER
BEGIN
  DECLARE v_own INT DEFAULT 0;
  DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN IF v_own THEN ROLLBACK; END IF; RESIGNAL; END;
  IF @@in_transaction = 0 THEN START TRANSACTION; SET v_own = 1; END IF;
  UPDATE audit_gap SET acknowledged_at = UTC_TIMESTAMP(3), acknowledged_by = p_actor
    WHERE id = p_id AND acknowledged_at IS NULL;
  IF ROW_COUNT() = 1 THEN
    CALL audit_append('console', p_actor, NULL, 'audit.gap.acknowledge', 'audit_gap', CAST(p_id AS CHAR), NULL, 'ok',
                      NULL, NULL);
  END IF;
  IF v_own THEN COMMIT; END IF;
END//
DELIMITER ;
-- Health of the audit: alarm while a gap is not acknowledged or a pending row waits longer than 5 minutes (the
-- sealing timer stopped). The health check reads it on every tick; the console shows it to the owner.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW audit_health AS
SELECT (SELECT COUNT(*) FROM audit_gap WHERE acknowledged_at IS NULL) AS open_gaps,
       (SELECT MIN(occurred_at) FROM audit_gap WHERE acknowledged_at IS NULL) AS first_open_gap_at,
       (SELECT COUNT(*) FROM audit_pending WHERE audit_id IS NULL) AS pending,
       (SELECT MIN(occurred_at) FROM audit_pending WHERE audit_id IS NULL) AS oldest_pending_at,
       IF(EXISTS (SELECT 1 FROM audit_gap WHERE acknowledged_at IS NULL)
          OR EXISTS (SELECT 1 FROM audit_pending WHERE audit_id IS NULL
                     AND occurred_at < UTC_TIMESTAMP(3) - INTERVAL 5 MINUTE), 'alarm', 'ok') AS state;
CREATE ROLE IF NOT EXISTS nexus_audit_retention;
GRANT EXECUTE ON PROCEDURE nexus.audit_clear_client_ip TO nexus_audit_retention;
GRANT EXECUTE ON PROCEDURE nexus.audit_verify_incremental TO nexus_audit_reader;
GRANT EXECUTE ON PROCEDURE nexus.audit_verify_incremental TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.audit_gap_acknowledge TO nexus_owner_console;
GRANT SELECT ON nexus.audit_health TO nexus_owner_console;
GRANT SELECT ON nexus.audit_health TO nexus_audit_reader;
