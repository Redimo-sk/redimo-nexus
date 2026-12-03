-- SPDX-License-Identifier: AGPL-3.0-only
-- Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Schema register owned by nexus_migrate.py. No data, no secrets. Safe to run again; only adds.
-- schema_migration: one row per unit of schema-migrations.json (applied, adopted from an older installation,
--   skipped clean-only unit, or a running/failed unit that blocks writes until the pre-change backup is restored).
-- schema_release: releases that ran the runner, with the SHA-256 of their manifest (pairs a backup with its schema).
-- data_class: data class of every table and column (T0 public, T1 operational, T2 confidential business,
--   T3 personal data, T4 secret = reference to the vault only), retention profile and purpose.
--   column_name '' is the table default. Free text is T3 unless a row says otherwise.
-- Inherit the instance replication policy.
USE nexus;
CREATE TABLE IF NOT EXISTS schema_migration (
  unit_id CHAR(4) NOT NULL, seq INT UNSIGNED NOT NULL, file_name VARCHAR(120) NOT NULL, sha256 CHAR(64) NOT NULL,
  kind ENUM('baseline','clean_only','expand','contract') NOT NULL,
  state ENUM('running','applied','adopted','skipped','failed') NOT NULL,
  release_rev CHAR(64) NULL, started_at DATETIME(3) NOT NULL, finished_at DATETIME(3) NULL, applied_by VARCHAR(40) NOT NULL,
  PRIMARY KEY (unit_id), UNIQUE KEY uq_schema_migration_seq (seq),
  CONSTRAINT ck_schema_migration_id CHECK (unit_id COLLATE utf8mb4_bin REGEXP '^[0-9]{4}$'),
  CONSTRAINT ck_schema_migration_sha CHECK (sha256 COLLATE utf8mb4_bin REGEXP '^[0-9a-f]{64}$'),
  CONSTRAINT ck_schema_migration_rev CHECK (release_rev IS NULL OR release_rev COLLATE utf8mb4_bin REGEXP '^[0-9a-f]{64}$'),
  CONSTRAINT ck_schema_migration_done CHECK (state IN ('running') OR finished_at IS NOT NULL)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS schema_release (
  rev CHAR(64) NOT NULL, manifest_sha256 CHAR(64) NOT NULL, first_seen_at DATETIME(3) NOT NULL,
  activated_at DATETIME(3) NULL, previous_rev CHAR(64) NULL,
  PRIMARY KEY (rev),
  CONSTRAINT ck_schema_release_hex CHECK (rev COLLATE utf8mb4_bin REGEXP '^[0-9a-f]{64}$'
    AND manifest_sha256 COLLATE utf8mb4_bin REGEXP '^[0-9a-f]{64}$'
    AND (previous_rev IS NULL OR previous_rev COLLATE utf8mb4_bin REGEXP '^[0-9a-f]{64}$'))
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS data_class (
  table_name VARCHAR(64) NOT NULL, column_name VARCHAR(64) NOT NULL DEFAULT '',
  class ENUM('T0','T1','T2','T3','T4') NOT NULL, retention_profile VARCHAR(40) NOT NULL, purpose VARCHAR(200) NOT NULL,
  unit_id CHAR(4) NOT NULL COMMENT 'migration unit that introduced the row',
  PRIMARY KEY (table_name, column_name)
) ENGINE=InnoDB;
