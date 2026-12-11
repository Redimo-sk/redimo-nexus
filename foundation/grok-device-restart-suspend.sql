-- SPDX-License-Identifier: AGPL-3.0-only
-- Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- R7 R6a3c F3: a console restart suspends the owner's Grok device selection also before the manager bridge first
-- started (no bridge_grok_launch row yet), instead of revoking it. Since R6a.3 the grok_device sign-in lives only in
-- the holder's persistent profile (er 121), never in the console process, so a restart loses nothing the selection
-- depends on. A clean installation (rule 132) creates the selection on the card before any bridge launch; revoking
-- it on every restart until then made the card start over with a new CID.
-- Like 0083 and owner_codex_readiness 'suspend': the console report goes offline and the app sign-in is cleared;
-- selection, CID, seat and binding stay. The console takes the CID over again only after the launcher reads OVERENE
-- for exactly this CID and refresh accepts it. Identity checks stay: only grok_device, only the reporter's own
-- connection, only with the owner's manager identity; otherwise nothing changes and the caller revokes as before.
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
 IF aid IS NULL THEN SELECT 0 AS changed; LEAVE guard; END IF;
 UPDATE readiness_report SET authenticated=0,availability='offline' WHERE connection_id=cid;
 UPDATE app_client SET signed_in_seat_id=NULL,auth_state='unknown' WHERE id=app_ref;
 SELECT 1 AS changed;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.owner_grok_bridge_readiness TO nexus_owner_console;
