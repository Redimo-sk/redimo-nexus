-- SPDX-License-Identifier: AGPL-3.0-only
-- Optional, worker-side upkeep of the held M3 ledger. No account receives this role
-- automatically. An administrator grants it to a dedicated unix_socket manager login
-- with both an existing readiness_l0_grant and m3_shadow_worker_scope on the thread.
USE nexus;
CREATE ROLE IF NOT EXISTS nexus_m3_recovery;

CREATE OR REPLACE SQL SECURITY DEFINER VIEW m3_recovery_health AS
SELECT s.thread_id,s.agent_id,s.agent_key,s.connection_id
FROM owner_readiness_scope s
JOIN owner_readiness_managers m ON m.thread_id=s.thread_id AND m.agent_key=s.agent_key AND m.provider_key=s.provider_key
WHERE s.identity_ok=1 AND s.authenticated=1 AND s.availability='ready' AND s.busy_count=0
 AND s.measured_at>=s.bound_at
 AND s.measured_at BETWEEN UTC_TIMESTAMP(3)-INTERVAL s.fresh_seconds SECOND AND UTC_TIMESTAMP(3)
 AND s.received_at BETWEEN UTC_TIMESTAMP(3)-INTERVAL s.fresh_seconds SECOND AND UTC_TIMESTAMP(3)
 AND ((s.last_ack_at BETWEEN GREATEST(s.bound_at,UTC_TIMESTAMP(3)-INTERVAL s.fresh_seconds SECOND) AND s.measured_at)
   OR (s.last_reply_at BETWEEN GREATEST(s.bound_at,UTC_TIMESTAMP(3)-INTERVAL s.fresh_seconds SECOND) AND s.measured_at))
 AND (s.access_mode<>'api' OR s.api_allowed=1)
 -- This maintenance role requires measured numeric headroom. Unknown provider
 -- ceilings and owner budgets do not certify a healthy takeover worker.
 AND s.required_windows<>'' AND s.quota_policy='numeric'
 AND (1+LENGTH(s.required_windows)-LENGTH(REPLACE(s.required_windows,',','')))=(
    SELECT COUNT(DISTINCT w.window_kind) FROM owner_readiness_windows w
    WHERE w.thread_id=s.thread_id AND w.connection_id=s.connection_id AND w.agent_key=s.agent_key
      AND FIND_IN_SET(w.window_kind,s.required_windows)>0 AND w.window_absent=0)
 AND NOT EXISTS (SELECT 1 FROM owner_readiness_windows w
    WHERE w.thread_id=s.thread_id AND w.agent_key=s.agent_key AND w.connection_id=s.connection_id
    AND (w.bound_evidence<>1 OR w.measured_at<>s.measured_at OR w.error_code IS NOT NULL
      OR COALESCE(w.native_at,w.measured_at) NOT BETWEEN UTC_TIMESTAMP(3)-INTERVAL s.fresh_seconds SECOND AND UTC_TIMESTAMP(3)
      OR w.resets_at<=UTC_TIMESTAMP(3) OR w.used_pct>=100 OR w.remaining_amount<=0
      OR (w.window_absent=1 AND (w.used_pct IS NOT NULL OR w.remaining_amount IS NOT NULL))
      OR (w.window_absent=0 AND w.used_pct IS NULL AND w.remaining_amount IS NULL)));

DELIMITER //
CREATE OR REPLACE PROCEDURE m3_recover_peer(IN scope_id INT UNSIGNED)
SQL SECURITY DEFINER
proc: BEGIN
 DECLARE tid,manager_id BIGINT UNSIGNED DEFAULT NULL;
 DECLARE updated_state VARCHAR(20);
 IF @@in_transaction OR @@GLOBAL.wsrep_on OR SUBSTRING_INDEX(USER(),'@',-1)<>'localhost' THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable';
 END IF;
 BEGIN
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 SET SESSION time_zone=@@global.time_zone;
 SET SESSION timestamp=DEFAULT;
 SET TRANSACTION ISOLATION LEVEL READ COMMITTED;
 START TRANSACTION;
 SELECT g.viewer_agent_id INTO manager_id FROM readiness_l0_grant g
 JOIN m3_shadow_worker_scope w ON w.login_name=g.login_name AND w.thread_id=g.thread_id
 JOIN m3_recovery_health h ON h.agent_id=g.viewer_agent_id AND h.thread_id=g.thread_id
 WHERE BINARY USER()=BINARY CONCAT(g.login_name,'@localhost') AND g.thread_id=scope_id
 AND g.valid_from<=UTC_TIMESTAMP(3) AND (g.valid_to IS NULL OR g.valid_to>UTC_TIMESTAMP(3))
 FOR UPDATE;
 IF manager_id IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='recovery_not_ready'; END IF;

 SELECT t.id,IF(t.state='leased','queued','uncertain') INTO tid,updated_state FROM m3_task t
 JOIN m3_outbox o ON o.task_id=t.id AND o.mode='held'
 JOIN owner_message msg ON msg.id=t.message_id AND msg.thread_id=t.thread_id
 WHERE t.thread_id=scope_id AND t.plan_request_id IS NULL AND msg.draft_provider_id IS NULL
 AND NOT EXISTS(SELECT 1 FROM owner_message_recipient r WHERE r.message_id=msg.id)
 AND t.state IN ('leased','effect_started') AND t.lease_expires_at<=UTC_TIMESTAMP(6)
 AND BINARY t.holder<>BINARY USER()
 AND EXISTS (SELECT 1 FROM readiness_l0_grant prev JOIN owner_manager_identity ident ON ident.agent_id=prev.viewer_agent_id
   WHERE prev.thread_id=scope_id AND prev.viewer_agent_id<>manager_id AND BINARY t.holder=BINARY CONCAT(prev.login_name,'@localhost'))
 AND NOT EXISTS (SELECT 1 FROM readiness_l0_grant same_agent WHERE same_agent.thread_id=scope_id
   AND same_agent.viewer_agent_id=manager_id AND BINARY t.holder=BINARY CONCAT(same_agent.login_name,'@localhost'))
 ORDER BY t.lease_expires_at,t.id LIMIT 1 FOR UPDATE SKIP LOCKED;
 IF tid IS NULL THEN COMMIT; SELECT 'idle' AS outcome; LEAVE proc; END IF;
 UPDATE m3_task SET state=updated_state,lease_epoch=lease_epoch+1,revision=revision+1,
   holder=NULL,session_ref=NULL,lease_expires_at=NULL WHERE id=tid;
 COMMIT;
 SELECT updated_state AS outcome;
 END;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.m3_recover_peer TO nexus_m3_recovery;
