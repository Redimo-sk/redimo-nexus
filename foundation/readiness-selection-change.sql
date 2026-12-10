-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- R6a.3: change of a provider's personal selection with the expected original connection.
-- readiness_personal_transition takes owner_setup_lock only inside and replaces whatever is selected, so a check
-- made by the caller before the CALL can be overtaken by a selection made or removed elsewhere in between.
-- Here the check and the write run in one transaction under owner_setup_lock (taken first, the same lock order as
-- readiness_personal_transition, owner_codex_readiness and owner_grok_bridge_readiness). expected_cid NULL means
-- nothing is selected. A different current selection returns conflict=1 and changes nothing; otherwise the
-- unchanged readiness_personal_transition runs in the same transaction and its 'bound' row is the answer.
USE nexus;
DELIMITER //
CREATE OR REPLACE PROCEDURE readiness_selection_change(IN pkey VARCHAR(40), IN mode_key VARCHAR(16),
 IN method_key VARCHAR(64), IN expected_cid CHAR(36), IN cid CHAR(36))
SQL SECURITY DEFINER MODIFIES SQL DATA
change_body: BEGIN
 DECLARE setup_lock TINYINT;
 DECLARE current_cid CHAR(36) DEFAULT NULL;
 SELECT singleton INTO setup_lock FROM owner_setup_lock WHERE singleton=1 FOR UPDATE;
 IF setup_lock IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='personal_owner_required'; END IF;
 SELECT s.connection_id INTO current_cid FROM readiness_selected s
 JOIN readiness_personal_slot ps ON ps.agent_id=s.agent_id
 JOIN provider p ON p.id=ps.provider_id AND BINARY p.provider_key=BINARY pkey FOR UPDATE;
 IF NOT (BINARY current_cid <=> BINARY expected_cid) THEN
  SELECT 0 AS bound, 1 AS conflict;
  LEAVE change_body;
 END IF;
 CALL readiness_personal_transition(pkey, mode_key, method_key, cid);
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.readiness_selection_change TO nexus_owner_console;
