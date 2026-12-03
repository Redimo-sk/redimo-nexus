-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Candidate after B1, first-team-plan and the first-team worker-generation binding.
-- Only the owner-approved B1 pair may consume an active local K1 attempt. No additional sender.
USE nexus;
ALTER TABLE manager_pair_effect
 ADD COLUMN IF NOT EXISTS task_assignment_id BIGINT UNSIGNED NULL REFERENCES task_assignment(id),
 ADD UNIQUE INDEX IF NOT EXISTS uq_manager_pair_k1_assignment(task_assignment_id);
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_codex_k1_pilot AS
SELECT b.message,b.connection_id,b.thread,t.id AS task_id,a.id AS assignment_id,t.attempt_no,t.lease_epoch
 FROM owner_manager_pair_candidate b
 JOIN owner_public_handbook h ON h.revision=1 AND h.brief_sha256='0fede21970b822506b9a72aecf000abd7141dfbb903f7e60c2bdccdd370122fa'
 AND BINARY b.export_sha256=BINARY h.brief_sha256 AND BINARY b.preview=BINARY CONCAT(h.guide,CHAR(10),CHAR(10),h.migration_task)
 JOIN owner_console_setup cfg ON cfg.path='migration' AND cfg.draft_target IS NULL
 JOIN task goal ON goal.thread_id=b.thread AND goal.idempotency_key=CONCAT('first-team:',b.thread,':',cfg.roster_revision)
 JOIN task t ON t.parent_task_id=goal.id AND t.thread_id=b.thread AND t.idempotency_key LIKE 'first-team:%:step:%'
 JOIN task_event e ON e.task_id=t.id AND e.event_type='team_step_prepared'
 JOIN readiness_connection c ON c.connection_id=b.connection_id AND c.agent_id=t.assigned_agent_id
 JOIN readiness_selected sel ON sel.connection_id=c.connection_id AND sel.agent_id=c.agent_id
 JOIN task_assignment a ON a.task_id=t.id AND a.agent_id=c.agent_id AND a.attempt_no=t.attempt_no AND a.released_at IS NULL
 JOIN task_agent_binding w ON w.agent_id=a.agent_id AND w.valid_from<=TIMESTAMPADD(MICROSECOND,CAST(UNIX_TIMESTAMP(SYSDATE(6))*1000000 AS SIGNED),'1970-01-01 00:00:00') AND (w.valid_to IS NULL OR w.valid_to>TIMESTAMPADD(MICROSECOND,CAST(UNIX_TIMESTAMP(SYSDATE(6))*1000000 AS SIGNED),'1970-01-01 00:00:00'))
 JOIN task_agent_scope sc ON sc.agent_id=w.agent_id AND sc.thread_id=t.thread_id
 JOIN provider p ON p.provider_key=b.provider AND p.id=t.recipient_provider_id
 WHERE b.provider='codex' AND b.mode='subscription' AND BINARY b.method=BINARY 'chatgpt_device'
 AND c.access_mode='subscription' AND BINARY c.access_method=BINARY 'chatgpt_device' AND t.state IN ('claimed','in_progress') AND t.lease_expires_at>TIMESTAMPADD(MICROSECOND,CAST(UNIX_TIMESTAMP(SYSDATE(6))*1000000 AS SIGNED),'1970-01-01 00:00:00')
 AND a.lease_epoch=t.lease_epoch AND a.session_id=t.lease_session AND a.login_name=t.lease_login
 AND BINARY a.login_name=BINARY CONCAT(w.login_name,'@localhost')
 AND BINARY JSON_VALUE(a.reason_json,'$.worker_login')=BINARY w.login_name
 AND BINARY JSON_VALUE(a.reason_json,'$.connection_id')=BINARY b.connection_id
 AND CAST(JSON_VALUE(e.payload_json,'$.agent') AS UNSIGNED)=a.agent_id
 AND CAST(JSON_VALUE(e.payload_json,'$.provider') AS UNSIGNED)=p.id;
DELIMITER //
CREATE OR REPLACE TRIGGER manager_pair_k1_require_attempt BEFORE INSERT ON manager_pair_effect FOR EACH ROW
BEGIN
 DECLARE matched BIGINT UNSIGNED;
 IF EXISTS (SELECT 1 FROM manager_pair_review r WHERE r.message_id=NEW.message_id AND r.connection_id=NEW.connection_id
      AND r.export_sha256='0fede21970b822506b9a72aecf000abd7141dfbb903f7e60c2bdccdd370122fa') THEN
   SELECT assignment_id INTO matched FROM owner_codex_k1_pilot WHERE message=NEW.message_id AND connection_id=NEW.connection_id FOR UPDATE;
   IF matched IS NULL OR NOT (matched<=>NEW.task_assignment_id) THEN
     SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='codex_pilot_assignment_changed';
   END IF;
 ELSEIF NEW.task_assignment_id IS NOT NULL THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='codex_pilot_assignment_changed';
 END IF;
END//
DELIMITER ;
GRANT SELECT ON nexus.owner_codex_k1_pilot TO nexus_owner_console;
GRANT INSERT(task_assignment_id) ON nexus.manager_pair_effect TO nexus_owner_console;

-- The owner gets one metadata row per Codex account, including historical effects.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_pair_dispatch_status AS
 SELECT m.thread_id AS thread,x.message_id AS message,x.connection_id,x.task_assignment_id AS assignment_id,
        IF(x.reply IS NULL,'uncertain','sent') AS state
 FROM manager_pair_effect x JOIN manager_pair_target b
   ON b.message_id=x.message_id AND b.connection_id=x.connection_id
 JOIN provider p ON p.id=b.provider_id AND p.provider_key='codex'
 JOIN owner_console_messages m ON m.id=x.message_id
 UNION ALL
 SELECT c.thread,c.message,c.connection_id,k.assignment_id,'review'
 FROM owner_manager_pair_candidate c LEFT JOIN owner_codex_k1_pilot k
   ON k.thread=c.thread AND k.message=c.message AND k.connection_id=c.connection_id
 WHERE c.provider='codex' AND c.mode='subscription' AND BINARY c.method=BINARY 'chatgpt_device'
 AND (c.export_sha256<>'0fede21970b822506b9a72aecf000abd7141dfbb903f7e60c2bdccdd370122fa'
   OR (k.assignment_id IS NOT NULL AND NOT EXISTS (
     SELECT 1 FROM manager_pair_effect used WHERE used.task_assignment_id=k.assignment_id)))
 AND NOT EXISTS (SELECT 1 FROM manager_pair_effect x
   WHERE x.message_id=c.message AND x.connection_id=c.connection_id);
GRANT SELECT ON nexus.owner_pair_dispatch_status TO nexus_owner_console;
