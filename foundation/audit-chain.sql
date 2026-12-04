-- SPDX-License-Identifier: AGPL-3.0-only
-- Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Audit writes in the database (finding B-13). No data, no secrets. Safe to run again; only adds.
-- audit_row_hash() computes the chain of migration 0003 byte for byte:
--   sha256(prev_hash + JSON array of occurred_at (ISO, milliseconds, "Z"), origin, actor_ref, identity_id, action,
--   object_type, object_id, request_id, result, detail_json), compact separators, no ASCII escaping of non-ASCII text.
-- Writes reach the chain in two steps, so an audited write never waits on another writer and is never refused:
--   audit triggers insert into audit_pending in the writer's own transaction (commits or rolls back with the write);
--   audit_seal() moves committed pending rows into audit_log in id order. When the pending insert itself fails,
--   the trigger records the gap in audit_gap and the write still commits; the health check reports gaps.
-- audit_append() writes one row directly (denials, retention). It and audit_seal() serialise on the single row
-- audit_head (row lock, also under Galera); the unique prev_hash makes a fork of the chain impossible.
-- The client address is kept outside audit_log, in audit_log_ip, and removed after 14 days (audit-maintenance.sql);
-- audit_log.client_ip stays empty. audit_verify() walks the chain.
-- Roles: nexus_audit_writer may only call audit_append and audit_seal; nexus_audit_reader may only read and verify.
-- Inherit the instance replication policy.
USE nexus;
CREATE TABLE IF NOT EXISTS audit_head (
  singleton TINYINT UNSIGNED NOT NULL DEFAULT 1, last_id BIGINT UNSIGNED NULL, last_hash CHAR(64) NOT NULL,
  PRIMARY KEY (singleton), CONSTRAINT ck_audit_head_one CHECK (singleton = 1)
) ENGINE=InnoDB;
INSERT IGNORE INTO audit_head (singleton, last_id, last_hash)
  SELECT 1, MAX(id), COALESCE((SELECT hash FROM audit_log ORDER BY id DESC LIMIT 1), REPEAT('0', 64)) FROM audit_log;
CREATE UNIQUE INDEX IF NOT EXISTS uq_audit_prev ON audit_log (prev_hash);
CREATE TABLE IF NOT EXISTS audit_pending (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT, occurred_at DATETIME(3) NOT NULL,
  origin ENUM('console','gateway_lan','gateway_public','core','watch','import') NOT NULL, actor_ref VARCHAR(190) NULL,
  action VARCHAR(120) NOT NULL, object_type VARCHAR(60) NULL, object_id VARCHAR(190) NULL, request_id VARCHAR(64) NULL,
  detail_json LONGTEXT NULL, audit_id BIGINT UNSIGNED NULL COMMENT 'audit_log row after sealing',
  PRIMARY KEY (id), KEY ix_audit_pending_open (audit_id, id),
  CONSTRAINT ck_audit_pending_detail CHECK (detail_json IS NULL OR JSON_VALID(detail_json))
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS audit_gap (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT, occurred_at DATETIME(3) NOT NULL, table_name VARCHAR(64) NOT NULL,
  op ENUM('insert','update','delete') NOT NULL, object_id VARCHAR(190) NULL, request_id VARCHAR(64) NULL,
  error_code INT UNSIGNED NULL, acknowledged_at DATETIME(3) NULL, acknowledged_by VARCHAR(190) NULL,
  PRIMARY KEY (id), KEY ix_audit_gap_time (occurred_at), KEY ix_audit_gap_open (acknowledged_at)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS audit_log_ip (
  audit_id BIGINT UNSIGNED NOT NULL, client_ip VARCHAR(45) NOT NULL, expires_at DATETIME(3) NOT NULL,
  PRIMARY KEY (audit_id), KEY ix_audit_log_ip_expires (expires_at),
  CONSTRAINT fk_audit_log_ip_row FOREIGN KEY (audit_id) REFERENCES audit_log (id)
) ENGINE=InnoDB;
DELIMITER //
-- JSON string exactly as Python json.dumps(ensure_ascii=False): escapes backslash, quote and the control characters
-- U+0000..U+001F (short forms \b \t \n \f \r, otherwise \u00xx in lower case). JSON_QUOTE is not used: MariaDB
-- writes upper-case hex (\u001F), which would change the hash.
CREATE OR REPLACE FUNCTION audit_json_text(v LONGTEXT CHARSET utf8mb4) RETURNS LONGTEXT CHARSET utf8mb4
  DETERMINISTIC NO SQL
BEGIN
  DECLARE s LONGTEXT CHARSET utf8mb4;
  DECLARE i INT DEFAULT 0;
  IF v IS NULL THEN RETURN 'null'; END IF;
  SET s = REPLACE(REPLACE(v, '\\', '\\\\'), '"', '\\"');
  WHILE i < 32 DO
    SET s = REPLACE(s, CONVERT(CHAR(i) USING utf8mb4), CASE i WHEN 8 THEN '\\b' WHEN 9 THEN '\\t' WHEN 10 THEN '\\n'
      WHEN 12 THEN '\\f' WHEN 13 THEN '\\r' ELSE CONCAT('\\u00', LOWER(LPAD(HEX(i), 2, '0'))) END);
    SET i = i + 1;
  END WHILE;
  RETURN CONCAT('"', s, '"');
END//
CREATE OR REPLACE FUNCTION audit_row_hash(p_prev CHAR(64), p_at DATETIME(3), p_origin VARCHAR(20), p_actor VARCHAR(190),
  p_identity BIGINT UNSIGNED, p_action VARCHAR(120), p_object_type VARCHAR(60), p_object_id VARCHAR(190),
  p_request VARCHAR(64), p_result VARCHAR(10), p_detail LONGTEXT CHARSET utf8mb4) RETURNS CHAR(64) CHARSET ascii
  DETERMINISTIC NO SQL
  RETURN SHA2(CONVERT(CONCAT(p_prev, '[',
    audit_json_text(CONCAT(DATE_FORMAT(p_at, '%Y-%m-%dT%H:%i:%s.'), LPAD(FLOOR(MICROSECOND(p_at) / 1000), 3, '0'), 'Z')), ',',
    audit_json_text(p_origin), ',', audit_json_text(p_actor), ',', IFNULL(CAST(p_identity AS CHAR), 'null'), ',',
    audit_json_text(p_action), ',', audit_json_text(p_object_type), ',', audit_json_text(p_object_id), ',',
    audit_json_text(p_request), ',', audit_json_text(p_result), ',', audit_json_text(p_detail), ']') USING utf8mb4), 256)//
-- Internal: appends one row after the chain tail. The caller holds the audit_head row lock. Not granted to any role.
CREATE OR REPLACE PROCEDURE audit_chain_insert(p_at DATETIME(3), p_origin VARCHAR(20), p_actor VARCHAR(190),
  p_identity BIGINT UNSIGNED, p_action VARCHAR(120), p_object_type VARCHAR(60), p_object_id VARCHAR(190),
  p_request VARCHAR(64), p_result VARCHAR(10), p_detail LONGTEXT CHARSET utf8mb4, p_client_ip VARCHAR(45),
  OUT p_id BIGINT UNSIGNED)
  MODIFIES SQL DATA SQL SECURITY DEFINER
BEGIN
  DECLARE v_prev CHAR(64);
  DECLARE v_hash CHAR(64);
  -- the chain tail itself is the truth (an older direct writer cannot desync it). A locking read returns the latest
  -- committed tail also inside a caller's REPEATABLE READ transaction whose snapshot predates other appends.
  SET v_prev = NULL;
  SELECT hash INTO v_prev FROM audit_log ORDER BY id DESC LIMIT 1 FOR UPDATE;
  SET v_prev = COALESCE(v_prev, REPEAT('0', 64));
  SET v_hash = audit_row_hash(v_prev, p_at, p_origin, p_actor, p_identity, p_action, p_object_type, p_object_id,
                              p_request, p_result, p_detail);
  INSERT INTO audit_log (occurred_at, origin, actor_ref, identity_id, action, object_type, object_id, request_id, result,
                         detail_json, client_ip, prev_hash, hash)
    VALUES (p_at, p_origin, p_actor, p_identity, p_action, p_object_type, p_object_id, p_request, p_result, p_detail,
            NULL, v_prev, v_hash);
  SET p_id = LAST_INSERT_ID();
  IF p_client_ip IS NOT NULL THEN
    INSERT INTO audit_log_ip (audit_id, client_ip, expires_at) VALUES (p_id, p_client_ip, p_at + INTERVAL 14 DAY);
  END IF;
  UPDATE audit_head SET last_id = p_id, last_hash = v_hash WHERE singleton = 1;
END//
-- Internal: seals committed pending rows in id order. The caller holds the audit_head row lock. Pending rows are taken
-- with a locking read that skips rows still locked by their writer (uncommitted): it sees the current state also from
-- a caller's REPEATABLE READ snapshot (a row another transaction sealed is never sealed twice), and a writer inserting
-- a new pending row never waits on the sealer.
CREATE OR REPLACE PROCEDURE audit_seal_locked(OUT p_sealed BIGINT UNSIGNED)
  MODIFIES SQL DATA SQL SECURITY DEFINER
BEGIN
  DECLARE v_id, v_audit BIGINT UNSIGNED;
  DECLARE v_at DATETIME(3);
  DECLARE v_origin VARCHAR(20);
  DECLARE v_actor, v_object_id VARCHAR(190);
  DECLARE v_action VARCHAR(120);
  DECLARE v_object_type VARCHAR(60);
  DECLARE v_request VARCHAR(64);
  DECLARE v_detail LONGTEXT CHARSET utf8mb4;
  SET p_sealed = 0;
  seal: LOOP
    SET v_id = NULL;
    SELECT id, occurred_at, origin, actor_ref, action, object_type, object_id, request_id, detail_json
      INTO v_id, v_at, v_origin, v_actor, v_action, v_object_type, v_object_id, v_request, v_detail
      FROM audit_pending WHERE audit_id IS NULL ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED;
    IF v_id IS NULL THEN LEAVE seal; END IF;
    CALL audit_chain_insert(v_at, v_origin, v_actor, NULL, v_action, v_object_type, v_object_id, v_request, 'ok',
                            v_detail, NULL, v_audit);
    UPDATE audit_pending SET audit_id = v_audit WHERE id = v_id;
    SET p_sealed = p_sealed + 1;
  END LOOP;
END//
-- Seals the pending rows of audited writes into the chain. Runs in its own transaction unless the caller has one.
CREATE OR REPLACE PROCEDURE audit_seal()
  MODIFIES SQL DATA SQL SECURITY DEFINER
BEGIN
  DECLARE v_own INT DEFAULT 0;
  DECLARE v_head CHAR(64);
  DECLARE v_sealed BIGINT UNSIGNED DEFAULT 0;
  DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN IF v_own THEN ROLLBACK; END IF; RESIGNAL; END;
  IF @@in_transaction = 0 THEN START TRANSACTION; SET v_own = 1; END IF;
  SELECT last_hash INTO v_head FROM audit_head WHERE singleton = 1 FOR UPDATE;
  CALL audit_seal_locked(v_sealed);
  IF v_own THEN COMMIT; END IF;
  SELECT v_sealed AS sealed;
END//
-- Writes one row directly. Pending rows of audited writes are sealed first, so the chain keeps their order.
CREATE OR REPLACE PROCEDURE audit_append(p_origin VARCHAR(20), p_actor VARCHAR(190), p_identity BIGINT UNSIGNED,
  p_action VARCHAR(120), p_object_type VARCHAR(60), p_object_id VARCHAR(190), p_request VARCHAR(64), p_result VARCHAR(10),
  p_detail LONGTEXT CHARSET utf8mb4, p_client_ip VARCHAR(45))
  MODIFIES SQL DATA SQL SECURITY DEFINER
BEGIN
  DECLARE v_own INT DEFAULT 0;
  DECLARE v_head CHAR(64);
  DECLARE v_sealed, v_id BIGINT UNSIGNED;
  DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN IF v_own THEN ROLLBACK; END IF; RESIGNAL; END;
  IF @@in_transaction = 0 THEN START TRANSACTION; SET v_own = 1; END IF;
  SELECT last_hash INTO v_head FROM audit_head WHERE singleton = 1 FOR UPDATE;
  CALL audit_seal_locked(v_sealed);
  CALL audit_chain_insert(UTC_TIMESTAMP(3), p_origin, p_actor, p_identity, p_action, p_object_type, p_object_id,
                          p_request, p_result, p_detail, p_client_ip, v_id);
  IF v_own THEN COMMIT; END IF;
END//
CREATE OR REPLACE PROCEDURE audit_verify()
  READS SQL DATA SQL SECURITY DEFINER
BEGIN
  DECLARE v_done INT DEFAULT 0;
  DECLARE v_rows BIGINT UNSIGNED DEFAULT 0;
  DECLARE v_bad BIGINT UNSIGNED DEFAULT NULL;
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
  DECLARE cur CURSOR FOR SELECT id, occurred_at, origin, actor_ref, identity_id, action, object_type, object_id, request_id,
    result, detail_json, prev_hash, hash FROM audit_log ORDER BY id;
  DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_done = 1;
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
    SET v_expect = c_hash;
  END LOOP;
  CLOSE cur;
  SELECT v_rows AS rows_checked, v_bad IS NULL AS ok, v_bad AS first_bad_id,
         IF(v_bad IS NULL, v_expect, NULL) AS last_hash,
         (SELECT last_hash FROM audit_head WHERE singleton = 1) = IF(v_bad IS NULL, v_expect, NULL) AS head_matches;
END//
DELIMITER ;
CREATE ROLE IF NOT EXISTS nexus_audit_writer;
CREATE ROLE IF NOT EXISTS nexus_audit_reader;
GRANT EXECUTE ON PROCEDURE nexus.audit_append TO nexus_audit_writer;
GRANT EXECUTE ON PROCEDURE nexus.audit_seal TO nexus_audit_writer;
GRANT SELECT ON nexus.audit_log TO nexus_audit_reader;
GRANT SELECT ON nexus.audit_gap TO nexus_audit_reader;
GRANT EXECUTE ON PROCEDURE nexus.audit_verify TO nexus_audit_reader;
GRANT nexus_audit_writer TO nexus_owner_console;
