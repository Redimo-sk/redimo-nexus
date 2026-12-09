-- SPDX-License-Identifier: AGPL-3.0-only
-- Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- R6a.1: a console restart suspends a Grok connection the manager bridge still serves instead of revoking it.
-- The console's own Grok profile lives in memory and does not survive a restart, so before this unit every
-- start removed the owner's Grok selection and with it the bridge (bridge_grok_launch reads readiness_selected).
-- The bridge answers from the holder's persistent profile (er 121) and checks its sign-in before every message,
-- so the selection may stay while a launch row exists for exactly this connection. Like owner_codex_readiness
-- 'suspend': the console report goes offline and the app sign-in is cleared; selection, seat and binding stay.
-- Without a launch row nothing changes and the caller revokes as before.
USE nexus;
DELIMITER //
CREATE OR REPLACE PROCEDURE owner_grok_bridge_readiness(IN cid CHAR(36))
SQL SECURITY DEFINER MODIFIES SQL DATA
guard: BEGIN
 DECLARE setup_lock TINYINT;
 DECLARE aid, app_ref BIGINT UNSIGNED;
 IF cid IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_grok_bridge_readiness'; END IF;
 -- Same lock order as readiness_personal_transition and owner_codex_readiness.
 SELECT singleton INTO setup_lock FROM owner_setup_lock WHERE singleton=1 FOR UPDATE;
 SELECT c.agent_id,c.app_id INTO aid,app_ref
 FROM readiness_selected s JOIN readiness_connection c ON c.connection_id=s.connection_id AND c.agent_id=s.agent_id
 JOIN readiness_personal_slot slot ON slot.agent_id=c.agent_id AND slot.app_id=c.app_id
 JOIN provider p ON p.id=slot.provider_id AND BINARY p.provider_key='grok'
 JOIN owner_manager_identity ident ON ident.provider_id=p.id AND ident.agent_id=c.agent_id
 WHERE BINARY c.connection_id=BINARY cid AND c.access_mode='subscription' AND BINARY c.access_method='grok_device'
 AND BINARY CONCAT(c.reporter,'@localhost')=BINARY USER() FOR UPDATE;
 IF aid IS NULL OR NOT EXISTS(SELECT 1 FROM bridge_grok_launch l WHERE BINARY l.connection_id=BINARY cid AND l.agent_id=aid)
 THEN SELECT 0 AS changed; LEAVE guard; END IF;
 UPDATE readiness_report SET authenticated=0,availability='offline' WHERE connection_id=cid;
 UPDATE app_client SET signed_in_seat_id=NULL,auth_state='unknown' WHERE id=app_ref;
 SELECT 1 AS changed;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.owner_grok_bridge_readiness TO nexus_owner_console;
