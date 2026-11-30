-- SPDX-License-Identifier: AGPL-3.0-only
-- Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Nexus reference data 0001: trust levels D0-D4. Safe to run repeatedly.
USE nexus;
INSERT INTO trust_level (code, name, memory_write, may_create_tasks, production_tools, description) VALUES
 ('D0', 'core', 'direct', 1, 1, 'Core and watch services: code without AI, the only writer of task state, register and signatures.'),
 ('D1', 'owner console', 'direct', 1, 1, 'The owner in the console with a second factor: the only one who changes rights, levels, budgets and switches.'),
 ('D2', 'trusted device agent', 'direct', 1, 1, 'Agent on our trusted device in the local network; production only through the server git gate and reversible procedures.'),
 ('D3', 'cloud agent', 'quarantine', 1, 0, 'Cloud agent, web or mobile through the public gateway: mostly read, memory writes go to quarantine, tasks only for itself and D3, no production tools.'),
 ('D4', 'manual or record only', 'none', 0, 0, 'No gateway identity: manual-only seats, called services and devices that are only recorded.')
ON DUPLICATE KEY UPDATE name = VALUES(name), memory_write = VALUES(memory_write), may_create_tasks = VALUES(may_create_tasks), production_tools = VALUES(production_tools), description = VALUES(description);
