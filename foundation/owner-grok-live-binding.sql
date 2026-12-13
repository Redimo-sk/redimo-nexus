-- SPDX-License-Identifier: AGPL-3.0-only
-- Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- 2001247 (R7 kolo 1, nález 1): the console confirms the Grok holder binding against the live binding itself, not
-- only against the selection, the owner and the canonical thread. bridge_grok_launch is the registrar's view and the
-- console role cannot read it; this projection exposes only the identifiers the console compares, for Grok only, so
-- a binding that disappeared (agent scope, membership, seat, terms or project ended) also ends the registration
-- detail. Expand only: no table, column, row or existing grant is changed; nothing is removed (No-Delete).
USE nexus;

CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_grok_live_binding AS
SELECT DISTINCT l.connection_id,l.generation,l.owner_id,l.project_id,l.thread_id,l.agent_id,l.access_mode,
       CAST(SHA2(CONCAT('nexus-holder/',l.login_name),256) AS CHAR(64) CHARACTER SET ascii) AS holder_ref
FROM bridge_grok_launch l
WHERE l.provider_key='grok';

GRANT SELECT ON nexus.owner_grok_live_binding TO nexus_owner_console;
