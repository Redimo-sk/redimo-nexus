-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
USE nexus;

-- Inherit the readiness view's owner and selection predicates. DISTINCT keeps
-- the projection read-only even for accounts with broader table privileges.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_limits_scope AS
SELECT DISTINCT s.provider_key, s.seat_id, s.connection_id, c.generation
FROM owner_readiness_scope s
JOIN owner_console_threads t ON t.id=s.thread_id AND t.thread_key='first'
JOIN readiness_connection c ON c.connection_id=s.connection_id AND c.seat_id=s.seat_id;

GRANT SELECT ON nexus.owner_limits_scope TO nexus_owner_console;
