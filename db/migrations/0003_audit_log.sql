-- SPDX-License-Identifier: AGPL-3.0-only
-- Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Nexus migration 0003: append-only audit log (annex A.4.1). No data, no secrets.
-- Target: MariaDB 10.11 or newer. Run as the database administrator after 0001 and 0002. Safe to run again.
-- Not written to the binary log: schema nexus is not replicated (in the reference installation the replica copies only the legacy schema), and DDL on the master
-- must never reach the replica (a DDL statement that reached a replica once stopped it).
-- Chain: hash = sha256(prev_hash + canonical JSON of occurred_at, origin, actor_ref, identity_id, action, object_type, object_id,
-- request_id, result, detail_json), the first row has prev_hash = 64 zeros. client_ip is outside the hash, because it is emptied
-- after its retention period (annex C.11). Writers serialise with GET_LOCK('nexus.audit_log'). nexus-core --verify-audit checks the chain.
SET SESSION sql_log_bin = 0;
USE nexus;
CREATE TABLE IF NOT EXISTS audit_log (id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT, occurred_at DATETIME(3) NOT NULL,
  origin ENUM('console','gateway_lan','gateway_public','core','watch','import') NOT NULL, actor_ref VARCHAR(190) NULL, identity_id BIGINT UNSIGNED NULL,
  action VARCHAR(120) NOT NULL, object_type VARCHAR(60) NULL, object_id VARCHAR(190) NULL, request_id VARCHAR(64) NULL, result ENUM('ok','denied','error') NOT NULL,
  detail_json LONGTEXT NULL COMMENT 'after DLP, never a secret', client_ip VARCHAR(45) NULL COMMENT 'outside the hash, emptied after the retention period',
  prev_hash CHAR(64) NOT NULL, hash CHAR(64) NOT NULL,
  PRIMARY KEY (id), UNIQUE KEY uq_audit_hash (hash), KEY ix_audit_time (occurred_at), KEY ix_audit_object (object_type, object_id), KEY ix_audit_result (result, occurred_at),
  KEY ix_audit_identity (identity_id),
  CONSTRAINT ck_audit_detail CHECK (detail_json IS NULL OR JSON_VALID(detail_json)),
  CONSTRAINT ck_audit_hash CHECK (hash COLLATE utf8mb4_bin REGEXP '^[0-9a-f]{64}$' AND prev_hash COLLATE utf8mb4_bin REGEXP '^[0-9a-f]{64}$')
) ENGINE=InnoDB;
