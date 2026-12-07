-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Unregistered candidate. No content export, login enrolment or grants.
USE nexus;
DELIMITER //
CREATE OR REPLACE PROCEDURE mcp_owner_chat_assignment(
 IN tid BIGINT UNSIGNED,IN thr INT UNSIGNED,IN mid BIGINT UNSIGNED,
 IN cid CHAR(36),IN gen BIGINT UNSIGNED,IN attempt INT UNSIGNED,IN observed_pin CHAR(64))
SQL SECURITY DEFINER READS SQL DATA
BEGIN
 DECLARE actor BIGINT UNSIGNED;
 DECLARE trust_level CHAR(2);
 SET SESSION time_zone=DEFAULT; SET SESSION timestamp=DEFAULT;
 CALL task_agent_identity(actor,trust_level);
 SELECT t.id AS task_id,m.id AS message_id,first_thread.id AS thread_id,
        c.connection_id,c.generation,t.attempt_no
 FROM owner_thread first_thread JOIN owner_console_threads visible ON visible.id=first_thread.id
 JOIN owner_message m ON m.thread_id=first_thread.id AND m.draft_provider_id IS NULL
 JOIN task t ON t.id=tid AND t.thread_id=m.thread_id AND t.message_id=m.id
 JOIN provider p ON p.id=t.recipient_provider_id AND p.provider_key='claude' AND p.is_active
 JOIN owner_message_recipient rec ON rec.message_id=m.id AND rec.provider_id=p.id
 JOIN owner_console_thread_members member ON member.thread_id=first_thread.id AND member.provider_key=p.provider_key
 JOIN task_agent_scope scoped ON scoped.agent_id=actor AND scoped.thread_id=first_thread.id
 JOIN owner_manager_identity ident ON ident.provider_id=p.id AND ident.agent_id=actor
 JOIN readiness_personal_slot slot ON slot.provider_id=p.id AND slot.agent_id=actor
 JOIN readiness_selected sel ON sel.agent_id=actor
 JOIN readiness_connection c ON c.connection_id=sel.connection_id AND c.agent_id=actor AND c.app_id=slot.app_id
 JOIN readiness_personal_seat seat ON seat.provider_id=p.id AND seat.seat_id=c.seat_id
    AND seat.access_mode=c.access_mode AND seat.access_method=c.access_method
 JOIN mcp_terminal_account acct ON acct.connection_id=c.connection_id AND BINARY acct.login_name=BINARY mcp_socket_login()
 JOIN owner_manager_thread_live current_thread ON current_thread.connection_id=c.connection_id AND current_thread.provider_key=p.provider_key
 JOIN owner_thread personal ON personal.id=current_thread.thread_id AND personal.owner_id=first_thread.owner_id
 JOIN owner_readiness_scope live ON live.connection_id=c.connection_id AND live.agent_id=actor AND live.thread_id=first_thread.id
 WHERE first_thread.thread_key='first' AND first_thread.project_id IS NULL AND first_thread.id=thr AND m.id=mid
   AND t.origin='owner' AND t.project_id IS NULL AND t.created_by_agent_id IS NULL AND t.assigned_agent_id=actor
   AND t.state IN ('assigned','notified','claimed','in_progress') AND t.attempt_no=attempt AND task_recipient_allows(t.id,actor)
   AND c.connection_id=BINARY cid AND c.generation=gen AND c.access_mode='subscription' AND BINARY c.access_method='claude_manager_terminal'
   AND observed_pin REGEXP BINARY '^[0-9a-f]{64}$' AND acct.account_pin=BINARY SHA2(CONCAT(c.connection_id,':',observed_pin),256)
   AND acct.valid_until>task_now() AND NOT EXISTS(SELECT 1 FROM mcp_terminal_suspension z WHERE z.connection_id=c.connection_id)
   AND live.local_manager=1 AND live.authenticated=1 AND live.identity_ok=1
   AND live.measured_at BETWEEN UTC_TIMESTAMP(3)-INTERVAL live.fresh_seconds SECOND AND UTC_TIMESTAMP(3)
   AND live.received_at BETWEEN UTC_TIMESTAMP(3)-INTERVAL live.fresh_seconds SECOND AND UTC_TIMESTAMP(3)
   AND NOT EXISTS(SELECT 1 FROM owner_message_upload u WHERE u.message_id=m.id)
   AND EXISTS(SELECT 1 FROM risk_console_latest WHERE accepted=1)
   AND NOT EXISTS(SELECT 1 FROM owner_message_recipient recv JOIN provider rp ON rp.id=recv.provider_id
       WHERE recv.message_id=m.id AND (rp.provider_key NOT IN ('codex','grok','claude') OR NOT EXISTS(
           SELECT 1 FROM owner_console_thread_members allowed WHERE allowed.thread_id=m.thread_id AND allowed.provider_key=rp.provider_key)));
END//
DELIMITER ;
