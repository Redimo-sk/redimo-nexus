-- SPDX-License-Identifier: AGPL-3.0-only
-- Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Clean installation only (kind clean_only in schema-migrations.json): an upgrade records it as skipped.
-- Only a newly created database offers the Ubuntu password bootstrap.
INSERT INTO nexus.browser_password_setup(singleton) VALUES(1);
-- Only this clean-schema path creates the short initial enrollment window.
INSERT INTO nexus.browser_first_install(singleton) VALUES(1);
