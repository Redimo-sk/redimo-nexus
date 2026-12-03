-- SPDX-License-Identifier: AGPL-3.0-only
-- Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Audit writes in the database (finding B-13). No data, no secrets. Safe to run again; only adds.
-- audit_row_hash() computes the chain of migration 0003 byte for byte:
--   sha256(prev_hash + JSON array of occurred_at (ISO, milliseconds, "Z"), origin, actor_ref, identity_id, action,
--   object_type, object_id, request_id, result, detail_json), compact separators, no ASCII escaping of non-ASCII text.
-- audit_append() is the only writer. It serialises on the single row audit_head (row lock, also under Galera) and
-- the unique prev_hash makes a fork of the chain impossible. audit_verify() walks the chain.
-- Roles: nexus_audit_writer may only call audit_append; nexus_audit_reader may only read and verify.
-- Inherit the instance replication policy.
USE nexus;
CREATE TABLE IF NOT EXISTS audit_head (
  singleton TINYINT UNSIGNED NOT NULL DEFAULT 1, last_id BIGINT UNSIGNED NULL, last_hash CHAR(64) NOT NULL,
  PRIMARY KEY (singleton), CONSTRAINT ck_audit_head_one CHECK (singleton = 1)
) ENGINE=InnoDB;
INSERT IGNORE INTO audit_head (singleton, last_id, last_hash)
  SELECT 1, MAX(id), COALESCE((SELECT hash FROM audit_log ORDER BY id DESC LIMIT 1), REPEAT('0', 64)) FROM audit_log;
CREATE UNIQUE INDEX IF NOT EXISTS uq_audit_prev ON audit_log (prev_hash);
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
CREATE OR REPLACE PROCEDURE audit_append(p_origin VARCHAR(20), p_actor VARCHAR(190), p_identity BIGINT UNSIGNED,
  p_action VARCHAR(120), p_object_type VARCHAR(60), p_object_id VARCHAR(190), p_request VARCHAR(64), p_result VARCHAR(10),
  p_detail LONGTEXT CHARSET utf8mb4, p_client_ip VARCHAR(45))
  MODIFIES SQL DATA SQL SECURITY DEFINER
BEGIN
  DECLARE v_prev CHAR(64);
  DECLARE v_at DATETIME(3) DEFAULT UTC_TIMESTAMP(3);
  DECLARE v_hash CHAR(64);
  -- the head row serialises writers; the chain tail itself is the truth (an older direct writer cannot desync it)
  SELECT last_hash INTO v_prev FROM audit_head WHERE singleton = 1 FOR UPDATE;
  SELECT COALESCE((SELECT hash FROM audit_log ORDER BY id DESC LIMIT 1), REPEAT('0', 64)) INTO v_prev;
  SET v_hash = audit_row_hash(v_prev, v_at, p_origin, p_actor, p_identity, p_action, p_object_type, p_object_id,
                              p_request, p_result, p_detail);
  INSERT INTO audit_log (occurred_at, origin, actor_ref, identity_id, action, object_type, object_id, request_id, result,
                         detail_json, client_ip, prev_hash, hash)
    VALUES (v_at, p_origin, p_actor, p_identity, p_action, p_object_type, p_object_id, p_request, p_result, p_detail,
            p_client_ip, v_prev, v_hash);
  UPDATE audit_head SET last_id = LAST_INSERT_ID(), last_hash = v_hash WHERE singleton = 1;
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
GRANT SELECT ON nexus.audit_log TO nexus_audit_reader;
GRANT EXECUTE ON PROCEDURE nexus.audit_verify TO nexus_audit_reader;
GRANT nexus_audit_writer TO nexus_owner_console;
