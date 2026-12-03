-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
USE nexus;
-- Written solely by the installation administrator after independent account enrollment.
CREATE TABLE IF NOT EXISTS mcp_terminal_account (
 connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY REFERENCES readiness_connection(connection_id),
 login_name VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 account_pin CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL CHECK(account_pin REGEXP '^[0-9a-f]{64}$'),
 valid_until DATETIME(6) NOT NULL
) ENGINE=InnoDB;
-- Hide retired Claude API offers, including project offers whose membership remains valid.
-- The status view keeps completed receipts through its independent historical branch.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_public_pickup_candidate AS
 SELECT r.task_id,r.thread,r.message,r.provider,r.connection_id,r.agent_id,r.project,r.policy_revision,r.export_sha256,r.preview,r.terms,r.approval
 FROM manager_public_pickup_review r
 JOIN readiness_connection c ON c.connection_id=r.connection_id AND c.agent_id=r.agent_id
 WHERE r.scope_ready AND (r.provider<>'claude' OR
   (c.access_mode='subscription' AND BINARY c.access_method='claude_manager_terminal'));
DELIMITER //
CREATE OR REPLACE FUNCTION mcp_lease_live(aid BIGINT UNSIGNED,cid CHAR(36),thr INT UNSIGNED,ep INT UNSIGNED) RETURNS BOOL
NOT DETERMINISTIC READS SQL DATA SQL SECURITY DEFINER
RETURN EXISTS (SELECT 1 FROM readiness_selected sel
 JOIN readiness_connection c ON c.connection_id=sel.connection_id AND c.agent_id=sel.agent_id
 WHERE sel.agent_id=aid AND BINARY sel.connection_id=BINARY cid
 AND BINARY c.access_method='claude_manager_terminal' AND c.access_mode='subscription'
    AND EXISTS (SELECT 1 FROM mcp_terminal_account approval JOIN app_client app ON app.id=c.app_id
       WHERE approval.connection_id=cid AND approval.account_pin IS NOT NULL
       AND approval.valid_until>task_now() AND app.auth_state='signed_in' AND app.signed_in_seat_id=c.seat_id))
 AND EXISTS (SELECT 1 FROM owner_manager_identity m JOIN provider p ON p.id=m.provider_id AND p.provider_key='claude'
   JOIN readiness_personal_slot ps ON ps.provider_id=p.id AND ps.agent_id=m.agent_id WHERE m.agent_id=aid)
 AND (SELECT COUNT(*) FROM owner_manager_thread_live live JOIN agent a ON a.agent_key=live.agent_key
   WHERE a.id=aid AND live.provider_key='claude')=1
 AND EXISTS (SELECT 1 FROM owner_manager_thread_live live JOIN agent a ON a.agent_key=live.agent_key
   WHERE a.id=aid AND live.provider_key='claude' AND live.thread_id=thr AND live.epoch=ep
     AND BINARY live.connection_id=BINARY cid)
 AND EXISTS (SELECT 1 FROM task_agent_scope s WHERE s.agent_id=aid AND mcp_thread_live(aid,s.thread_id))//

-- The DBA nominates a single binding row with NULL pin and bounded validity.
-- Only this enrolled OS user can complete it. A different account needs a new generation.
CREATE OR REPLACE PROCEDURE mcp_terminal_confirm(IN cid CHAR(36),IN pin CHAR(64))
SQL SECURITY DEFINER MODIFIES SQL DATA
BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 CALL task_agent_identity(me,trust);
 IF pin IS NULL OR pin NOT REGEXP '^[0-9a-f]{64}$' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='account_not_bound'; END IF;
 UPDATE mcp_terminal_account approval
 JOIN readiness_connection c ON c.connection_id=approval.connection_id AND c.agent_id=me
 JOIN readiness_selected sel ON sel.connection_id=c.connection_id AND sel.agent_id=me
 JOIN owner_manager_identity m ON m.agent_id=me
 JOIN provider p ON p.id=m.provider_id AND p.provider_key='claude'
 JOIN readiness_personal_seat ps ON ps.provider_id=p.id AND ps.seat_id=c.seat_id
 SET approval.account_pin=SHA2(CONCAT(cid,':',pin),256)
 WHERE approval.connection_id=cid AND BINARY approval.login_name=BINARY mcp_socket_login()
   AND c.access_mode='subscription' AND BINARY c.access_method='claude_manager_terminal'
   AND approval.valid_until>task_now() AND approval.account_pin IS NULL;
 CALL mcp_terminal_binding_matches(cid,pin);
END//
CREATE OR REPLACE PROCEDURE mcp_terminal_binding_matches(IN cid CHAR(36),IN pin CHAR(64))
SQL SECURITY DEFINER READS SQL DATA
BEGIN
 SELECT EXISTS(SELECT 1 FROM mcp_terminal_account approval
   JOIN readiness_connection c ON c.connection_id=approval.connection_id
   JOIN readiness_selected sel ON sel.connection_id=c.connection_id AND sel.agent_id=c.agent_id
   JOIN task_agent_binding b ON b.agent_id=c.agent_id AND b.login_name=approval.login_name
   WHERE approval.connection_id=cid AND pin REGEXP '^[0-9a-f]{64}$'
     AND approval.account_pin=SHA2(CONCAT(cid,':',pin),256) AND approval.valid_until>task_now()
     AND b.valid_from<=task_now() AND (b.valid_to IS NULL OR b.valid_to>task_now())
     AND BINARY approval.login_name=BINARY mcp_socket_login() AND c.access_mode='subscription'
     AND BINARY c.access_method='claude_manager_terminal') AS matches_account;
END//
CREATE OR REPLACE PROCEDURE mcp_issue_launch_scope(IN lease CHAR(36),IN observed_pin CHAR(64))
SQL SECURITY DEFINER
launch: BEGIN
 DECLARE login VARCHAR(80) CHARACTER SET ascii;
 DECLARE me,seat_ref,gen,locked BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 DECLARE cid CHAR(36) CHARACTER SET ascii;
 DECLARE thr,ep INT UNSIGNED;
 DECLARE is_terminal BOOL;
 DECLARE live_rows INT UNSIGNED DEFAULT 0;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION ROLLBACK;
 IF lease IS NULL OR NOT task_valid_uuid(lease) THEN LEAVE launch; END IF;
 SET login=mcp_socket_login();
 IF login IS NULL THEN LEAVE launch; END IF;
 CALL task_agent_identity(me,trust);
 START TRANSACTION;
 -- One launch of an agent at a time; the selected seat row is the lock.
 SELECT agent_id INTO locked FROM readiness_selected WHERE agent_id=me FOR UPDATE;
 SELECT c.connection_id,c.generation,c.seat_id,
   c.access_mode='subscription' AND BINARY c.access_method='claude_manager_terminal' INTO cid,gen,seat_ref,is_terminal FROM readiness_selected sel
   JOIN readiness_connection c ON c.connection_id=sel.connection_id AND c.agent_id=sel.agent_id WHERE sel.agent_id=me;
 SELECT COUNT(*),MIN(live.thread_id),MIN(live.epoch) INTO live_rows,thr,ep FROM owner_manager_thread_live live
   JOIN agent a ON a.agent_key=live.agent_key WHERE a.id=me AND live.provider_key='claude';
 IF locked IS NULL OR cid IS NULL OR live_rows<>1 OR NOT mcp_lease_live(me,cid,thr,ep)
    OR NOT is_terminal OR observed_pin IS NULL
    OR NOT EXISTS (SELECT 1 FROM mcp_terminal_account a WHERE a.connection_id=cid
       AND a.login_name=login AND a.valid_until>task_now() AND a.account_pin=SHA2(CONCAT(cid,':',observed_pin),256))
    OR EXISTS (SELECT 1 FROM mcp_launch_lease WHERE lease_uuid=lease) THEN
   ROLLBACK;
   LEAVE launch;
 END IF;
 UPDATE mcp_launch_lease SET state='expired',ended_at=task_now(),end_reason='not_attached'
   WHERE state='issued' AND attach_by<task_now();
 UPDATE mcp_launch_lease SET state='superseded',ended_at=task_now(),end_reason='new_launch',superseded_by=lease
   WHERE agent_id=me AND state IN ('issued','active');
 INSERT INTO mcp_launch_lease(lease_uuid,login_name,agent_id,seat_id,connection_id,generation,thread_id,epoch,state,
   issued_at,attach_by) VALUES(lease,login,me,seat_ref,cid,gen,thr,ep,'issued',task_now(),task_now()+INTERVAL 120 SECOND);
 COMMIT;
 SELECT 1 AS protocol,thr AS thread_id,cid AS generation,ep AS epoch;
END//
-- Keep the old ABI. Without the confirmed terminal account it issues no lease.
CREATE OR REPLACE PROCEDURE mcp_claude_launch_scope(IN lease CHAR(36))
SQL SECURITY DEFINER BEGIN CALL mcp_issue_launch_scope(lease,NULL); END//
CREATE OR REPLACE PROCEDURE mcp_terminal_launch_scope(IN lease CHAR(36),IN pin CHAR(64))
SQL SECURITY DEFINER BEGIN
 IF pin IS NOT NULL AND pin REGEXP '^[0-9a-f]{64}$' THEN CALL mcp_issue_launch_scope(lease,pin); END IF;
END//
DELIMITER ;
