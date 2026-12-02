-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
USE nexus;
-- An imported project worker may use the same provider as a manager. Only
-- an explicitly linked manager identity can receive that project's messages.
CREATE TABLE IF NOT EXISTS owner_manager_identity (
    provider_id BIGINT UNSIGNED PRIMARY KEY REFERENCES provider(id),
    agent_id BIGINT UNSIGNED NOT NULL UNIQUE REFERENCES agent(id)
) ENGINE=InnoDB;
-- Administrative import/identity reconciliation. Deliberately not granted to the web role.
DELIMITER //
CREATE OR REPLACE PROCEDURE owner_link_manager_identity(IN slot_key VARCHAR(40), IN canonical_agent VARCHAR(120))
SQL SECURITY DEFINER
BEGIN
    DECLARE who,pid,aid,previous BIGINT UNSIGNED;
    DECLARE singleton_id TINYINT;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
    START TRANSACTION;
    SELECT singleton INTO singleton_id FROM owner_setup_lock WHERE singleton=1 FOR UPDATE;
    SELECT id INTO who FROM person WHERE person_key='foundation-owner' AND is_active=1 FOR UPDATE;
    SELECT p.id,a.id INTO pid,aid FROM agent a JOIN seat s ON s.id=a.seat_id
      JOIN provider p ON p.id=s.provider_id JOIN owner_setup_members m ON m.provider_id=p.id
      JOIN owner_setup_commits c ON c.start_revision=m.start_revision
      WHERE c.revision=(SELECT MAX(revision) FROM owner_setup_commits)
        AND BINARY p.provider_key=BINARY slot_key AND BINARY a.agent_key=BINARY canonical_agent
        AND a.owner_person_id=who AND a.is_active=1 AND a.status='active'
        AND p.is_active=1 AND s.is_active=1 AND s.status='active'
        AND a.valid_from<=CURRENT_TIMESTAMP(3) AND (a.valid_to IS NULL OR a.valid_to>CURRENT_TIMESTAMP(3))
      LOCK IN SHARE MODE;
    IF pid IS NULL OR aid IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_manager_identity'; END IF;
    SELECT agent_id INTO previous FROM owner_manager_identity WHERE provider_id=pid FOR UPDATE;
    IF previous IS NULL THEN INSERT INTO owner_manager_identity VALUES(pid,aid);
    ELSEIF previous<>aid THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='manager_identity_conflict'; END IF;
    COMMIT;
END//
DELIMITER ;
CREATE OR REPLACE ALGORITHM=MERGE SQL SECURITY DEFINER VIEW owner_project_manager_members AS
    SELECT t.id AS thread_id,b.provider_id,pm.id AS membership_id
    FROM owner_thread t JOIN project_member pm ON pm.project_id=t.project_id
    JOIN owner_manager_identity b ON b.agent_id=pm.agent_id
    JOIN agent a ON a.id=b.agent_id AND a.owner_person_id=t.owner_id
    JOIN seat s ON s.id=a.seat_id AND s.provider_id=b.provider_id
    WHERE pm.is_active=1 AND a.is_active=1 AND a.status='active' AND s.is_active=1 AND s.status='active'
      AND pm.valid_from<=CURRENT_TIMESTAMP(3) AND (pm.valid_to IS NULL OR pm.valid_to>CURRENT_TIMESTAMP(3))
      AND a.valid_from<=CURRENT_TIMESTAMP(3) AND (a.valid_to IS NULL OR a.valid_to>CURRENT_TIMESTAMP(3))
      AND s.valid_from<=CURRENT_TIMESTAMP(3) AND (s.valid_to IS NULL OR s.valid_to>CURRENT_TIMESTAMP(3));
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_thread_members AS
    SELECT t.id AS thread_id,p.provider_key,p.display_name
    FROM owner_thread t JOIN owner_console_threads allowed ON allowed.id=t.id
    JOIN owner_setup_commits c ON c.revision=(SELECT MAX(revision) FROM owner_setup_commits)
    JOIN owner_setup_members m ON m.start_revision=c.start_revision
    JOIN provider p ON p.id=m.provider_id AND p.is_active=1
    WHERE (t.thread_key='first' AND t.project_id IS NULL) OR EXISTS (
        SELECT 1 FROM owner_project_manager_members pm WHERE pm.thread_id=t.id AND pm.provider_id=p.id
    );
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_message_recipients AS
    SELECT r.message_id,p.provider_key FROM owner_message_recipient r
    JOIN owner_console_messages visible ON visible.id=r.message_id JOIN provider p ON p.id=r.provider_id;
GRANT SELECT ON nexus.owner_console_thread_members TO nexus_owner_console;
GRANT SELECT ON nexus.owner_console_message_recipients TO nexus_owner_console;
