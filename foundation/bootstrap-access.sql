-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
USE nexus;
CREATE TABLE IF NOT EXISTS browser_password_setup (
 singleton TINYINT PRIMARY KEY CHECK (singleton=1),
 finished_at DATETIME(6) NULL
) ENGINE=InnoDB;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW browser_password_window AS
 SELECT b.instance_id,b.principal FROM browser_password_setup s JOIN risk_console_binding b
 WHERE s.singleton=1 AND s.finished_at IS NULL;
GRANT SELECT ON nexus.browser_password_window TO nexus_owner_console;
DELIMITER //
CREATE OR REPLACE PROCEDURE owner_finish_browser_setup(IN actor VARCHAR(255))
SQL SECURITY DEFINER
BEGIN
 UPDATE browser_password_setup s SET s.finished_at=UTC_TIMESTAMP(6)
 WHERE s.singleton=1 AND s.finished_at IS NULL AND EXISTS (
   SELECT 1 FROM risk_console_binding b JOIN risk_console_latest d ON BINARY d.principal=BINARY b.principal
   JOIN owner_console_setup p WHERE BINARY b.principal=BINARY actor AND d.accepted=1
   AND p.managers_target IS NOT NULL AND p.nodes_target IS NOT NULL AND p.path IS NOT NULL
   AND p.draft_target IS NULL);
 SELECT ROW_COUNT() AS closed;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.owner_finish_browser_setup TO nexus_owner_console;
