-- SPDX-License-Identifier: AGPL-3.0-only
-- Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Identity of the installation (finding B-20, identity part). No data, no secrets. Safe to run again; only adds.
-- One UUID per installation, created with the schema and never changed. An installation that already bound its owner
-- keeps the instance_id of risk_owner_install; bind-risk-owner.sh takes the UUID from here, so there is one identity.
-- Membership of threads and several persons per installation are outside this unit.
-- Inherit the instance replication policy.
USE nexus;
CREATE TABLE IF NOT EXISTS instance_identity (
  singleton TINYINT UNSIGNED NOT NULL DEFAULT 1,
  instance_uuid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  created_at DATETIME(3) NOT NULL, source ENUM('installed','owner_binding') NOT NULL,
  PRIMARY KEY (singleton), UNIQUE KEY uq_instance_uuid (instance_uuid),
  CONSTRAINT ck_instance_identity_one CHECK (singleton = 1),
  CONSTRAINT ck_instance_uuid CHECK (instance_uuid REGEXP '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')
) ENGINE=InnoDB;
INSERT IGNORE INTO instance_identity (singleton, instance_uuid, created_at, source)
  SELECT 1, COALESCE(b.instance_id, LOWER(UUID())), UTC_TIMESTAMP(3), IF(b.instance_id IS NULL, 'installed', 'owner_binding')
  FROM (SELECT 1 AS one) x LEFT JOIN risk_owner_install b ON b.singleton = 1;
GRANT SELECT ON nexus.instance_identity TO nexus_owner_console;
