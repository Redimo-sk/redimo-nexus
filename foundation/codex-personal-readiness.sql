-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
USE nexus;
DELIMITER //
CREATE OR REPLACE PROCEDURE owner_codex_readiness(IN op VARCHAR(12), IN cid CHAR(36))
SQL SECURITY DEFINER MODIFIES SQL DATA
guard: BEGIN
 DECLARE setup_lock TINYINT;
 DECLARE aid, app_ref, sid BIGINT UNSIGNED;
 IF cid IS NULL OR op IS NULL OR BINARY op NOT IN ('suspend','revoke') THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_codex_readiness_operation';
 END IF;
 -- Same lock order as readiness_personal_transition. Transactions belong to OwnerStore.
 SELECT singleton INTO setup_lock FROM owner_setup_lock WHERE singleton=1 FOR UPDATE;
 SELECT c.agent_id,c.app_id,c.seat_id INTO aid,app_ref,sid
 FROM readiness_selected s JOIN readiness_connection c ON c.connection_id=s.connection_id AND c.agent_id=s.agent_id
 JOIN readiness_personal_slot slot ON slot.agent_id=c.agent_id AND slot.app_id=c.app_id
 JOIN provider p ON p.id=slot.provider_id AND BINARY p.provider_key='codex'
 JOIN owner_manager_identity ident ON ident.provider_id=p.id AND ident.agent_id=c.agent_id
 JOIN owner_thread t ON t.thread_key='first' JOIN person own ON own.id=t.owner_id AND own.person_key='foundation-owner' AND own.is_active=1
 JOIN agent a ON a.id=c.agent_id AND a.owner_person_id=own.id
 JOIN app_client app ON app.id=c.app_id AND app.agent_id=a.id AND app.owner_person_id=own.id
 WHERE BINARY c.connection_id=BINARY cid AND c.access_mode='subscription' AND BINARY c.access_method='chatgpt_device'
 AND BINARY CONCAT(c.reporter,'@localhost')=BINARY USER() FOR UPDATE;
 IF aid IS NULL THEN SELECT 0 AS changed; LEAVE guard; END IF;
 UPDATE readiness_report SET authenticated=0,availability='offline' WHERE connection_id=cid;
 UPDATE mcp_launch_lease SET state='revoked',ended_at=task_now(),
   end_reason=IF(op='suspend','console_restart','owner_disconnect')
 WHERE connection_id=cid AND state IN ('active','issued');
 UPDATE app_client SET signed_in_seat_id=NULL,auth_state='unknown' WHERE id=app_ref;
 IF BINARY op='revoke' THEN
   DELETE FROM readiness_selected WHERE agent_id=aid AND connection_id=cid;
   UPDATE agent SET seat_id=NULL WHERE id=aid AND seat_id=sid;
 END IF;
 SELECT 1 AS changed;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.owner_codex_readiness TO nexus_owner_console;
