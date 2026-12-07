-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Unit 0067: the original Claude holder reads the launch context of its own live, attached lease.
-- Only the calling Unix login (unix_socket) sees its own row of bridge_claude_launch (unit 0064).
-- The values are a hint for the local bridge launcher; bridge_register_local verifies all of them again.
USE nexus;
DELIMITER //
CREATE OR REPLACE PROCEDURE bridge_launch_context(IN s CHAR(36))
SQL SECURITY DEFINER READS SQL DATA
BEGIN
 SELECT a.connection_id,a.generation,a.owner_id,a.project_id,a.thread_id,a.agent_id
 FROM bridge_claude_launch a
 WHERE BINARY a.sid=BINARY s AND BINARY a.login_name=BINARY mcp_socket_login()
 LIMIT 2;
END//
DELIMITER ;