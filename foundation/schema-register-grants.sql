-- SPDX-License-Identifier: AGPL-3.0-only
-- Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Expand unit: the service reads the schema register and stops before writing on an incompatible schema
-- (ARCHITEKTURA.md, relational DB). Read only; the register is written by nexus_migrate.py as administrator.
GRANT SELECT ON nexus.schema_migration TO nexus_owner_console;
