-- SPDX-License-Identifier: AGPL-3.0-only
-- Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
USE nexus;
CREATE TABLE IF NOT EXISTS design_catalog_release(
 pin CHAR(64) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
 version VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
 entries MEDIUMTEXT CHARACTER SET utf8mb4 NOT NULL
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS design_catalog_selection(
 singleton SMALLINT PRIMARY KEY CHECK(singleton=1), revision BIGINT NOT NULL DEFAULT 0,
 active_pin CHAR(64) CHARACTER SET ascii COLLATE ascii_bin REFERENCES design_catalog_release(pin)
) ENGINE=InnoDB;
INSERT IGNORE INTO design_catalog_selection(singleton,revision,active_pin) VALUES(1,0,NULL);
GRANT SELECT, INSERT ON nexus.design_catalog_release TO nexus_owner_console;
GRANT SELECT, UPDATE(revision,active_pin) ON nexus.design_catalog_selection TO nexus_owner_console;
