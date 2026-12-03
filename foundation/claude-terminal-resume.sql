-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
USE nexus;
CREATE TABLE IF NOT EXISTS mcp_terminal_suspension (
 connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY REFERENCES readiness_connection(connection_id),
 suspended_at DATETIME(6) NOT NULL
) ENGINE=InnoDB;
-- Only visible through caller-bound definer procedures. No table/view grants.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW mcp_terminal_nomination AS
 SELECT n.connection_id,n.login_name,n.account_pin,e.thread_id,e.epoch,pr.id AS project_id,pr.display_name,
 c.agent_id,c.app_id,c.seat_id
 FROM mcp_terminal_account n JOIN readiness_connection c ON c.connection_id=n.connection_id
 JOIN readiness_selected sel ON sel.connection_id=c.connection_id AND sel.agent_id=c.agent_id
 JOIN task_agent_binding b ON b.login_name=n.login_name AND b.agent_id=c.agent_id
 JOIN readiness_personal_slot slot ON slot.agent_id=c.agent_id AND slot.app_id=c.app_id
 JOIN provider p ON p.id=slot.provider_id AND p.provider_key='claude' AND p.is_active=1
 JOIN owner_manager_identity ident ON ident.provider_id=p.id AND ident.agent_id=c.agent_id
 JOIN manager_thread_epoch e ON e.connection_id=c.connection_id
 JOIN owner_console_threads visible ON visible.id=e.thread_id
 JOIN task_agent_scope scoped ON scoped.agent_id=c.agent_id
 JOIN owner_thread t ON t.id=scoped.thread_id JOIN project pr ON pr.id=t.project_id
 JOIN owner_setup_commits cfg ON cfg.revision=(SELECT MAX(revision) FROM owner_setup_commits)
 JOIN owner_setup_members member ON member.start_revision=cfg.start_revision AND member.provider_id=p.id
 WHERE c.access_mode='subscription' AND BINARY c.access_method='claude_manager_terminal'
 AND n.valid_until>task_now() AND b.valid_from<=task_now() AND (b.valid_to IS NULL OR b.valid_to>task_now())
 AND NOT EXISTS (SELECT 1 FROM manager_thread_epoch newer WHERE newer.predecessor=e.thread_id)
 AND mcp_thread_live(c.agent_id,t.id);
DELIMITER //
CREATE OR REPLACE PROCEDURE mcp_terminal_offer()
SQL SECURITY DEFINER READS SQL DATA
BEGIN
 SELECT DISTINCT connection_id,thread_id,epoch,project_id,display_name FROM mcp_terminal_nomination
 WHERE BINARY login_name=BINARY mcp_socket_login() AND account_pin IS NULL LIMIT 2;
END//
CREATE OR REPLACE PROCEDURE mcp_terminal_confirm_offer(IN cid CHAR(36),IN thr INT UNSIGNED,IN ep INT UNSIGNED,
 IN project_ref BIGINT UNSIGNED,IN pin CHAR(64))
SQL SECURITY DEFINER MODIFIES SQL DATA
BEGIN
 DECLARE matches,shown INT;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 SELECT COUNT(DISTINCT connection_id,thread_id,epoch,project_id),
        COUNT(DISTINCT CASE WHEN connection_id=cid AND thread_id=thr AND epoch=ep AND project_id=project_ref THEN project_id END)
 INTO matches,shown FROM mcp_terminal_nomination WHERE login_name=mcp_socket_login() AND account_pin IS NULL FOR UPDATE;
 IF matches=1 AND shown=1 THEN CALL mcp_terminal_confirm(cid,pin); ELSE SELECT 0; END IF;
 COMMIT;
END//
CREATE OR REPLACE PROCEDURE owner_terminal_suspend(IN cid CHAR(36))
SQL SECURITY DEFINER MODIFIES SQL DATA
suspend: BEGIN
 DECLARE aid,app_ref BIGINT UNSIGNED;
 SELECT c.agent_id,c.app_id INTO aid,app_ref FROM readiness_selected s JOIN readiness_connection c ON c.connection_id=s.connection_id
 JOIN readiness_personal_slot slot ON slot.agent_id=c.agent_id AND slot.app_id=c.app_id
 JOIN provider p ON p.id=slot.provider_id AND p.provider_key='claude'
 WHERE c.connection_id=cid AND c.access_mode='subscription' AND BINARY c.access_method='claude_manager_terminal' FOR UPDATE;
 IF aid IS NULL THEN SELECT 0 AS held; LEAVE suspend; END IF;
 UPDATE mcp_launch_lease SET state='revoked',ended_at=task_now(),end_reason='console_restart'
 WHERE connection_id=cid AND state IN ('active','issued');
 UPDATE readiness_report SET authenticated=0,availability='offline' WHERE connection_id=cid;
 UPDATE app_client SET signed_in_seat_id=NULL,auth_state='unknown' WHERE id=app_ref;
 INSERT INTO mcp_terminal_suspension VALUES(cid,task_now()) ON DUPLICATE KEY UPDATE suspended_at=VALUES(suspended_at);
 SELECT 1 AS held;
END//
CREATE OR REPLACE PROCEDURE mcp_terminal_resume_scope(IN lease CHAR(36),IN pin CHAR(64))
SQL SECURITY DEFINER MODIFIES SQL DATA
resume_scope: BEGIN
 DECLARE cid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin; DECLARE app_ref,seat_ref BIGINT UNSIGNED;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 IF pin IS NULL OR pin NOT REGEXP '^[0-9a-f]{64}$' THEN LEAVE resume_scope; END IF;
 START TRANSACTION;
 SELECT DISTINCT n.connection_id,n.app_id,n.seat_id INTO cid,app_ref,seat_ref FROM mcp_terminal_nomination n
 WHERE BINARY n.login_name=BINARY mcp_socket_login() AND BINARY n.account_pin=BINARY SHA2(CONCAT(n.connection_id,':',pin),256) FOR UPDATE;
 IF cid IS NULL THEN ROLLBACK; LEAVE resume_scope; END IF;
 DELETE FROM mcp_terminal_suspension WHERE connection_id=cid;
 IF ROW_COUNT()=1 THEN
   -- Verified login alone establishes no model response, capacity, quota or accepted task.
   UPDATE readiness_report SET authenticated=1,availability='offline',evidence='official_app',
     measured_at=UTC_TIMESTAMP(3),received_at=UTC_TIMESTAMP(3),last_ack_at=NULL,last_reply_at=NULL WHERE connection_id=cid;
   UPDATE app_client SET auth_state='signed_in',signed_in_seat_id=seat_ref,last_reported_at=UTC_TIMESTAMP(3) WHERE id=app_ref;
 END IF;
 COMMIT;
 CALL mcp_terminal_launch_scope(lease,pin);
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.owner_terminal_suspend TO nexus_owner_console;
