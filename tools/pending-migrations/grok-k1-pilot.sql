-- SPDX-License-Identifier: AGPL-3.0-only
-- Review after Codex K1 / B1. No worker grant, scope, connection or feature is activated.
USE nexus;
ALTER TABLE manager_pair_effect ADD COLUMN IF NOT EXISTS native_envelope VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NULL;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_grok_k1_candidate AS
SELECT b.message,b.connection_id,b.thread,b.manager_thread,b.provider,b.mode,b.method,b.project,b.policy_revision,
 r.export_text AS preview,r.export_sha256,b.source_sha256,LEAST(b.deadline,r.valid_until) AS deadline,
 consent.seq AS consent_revision,consent.digest AS consent_digest,t.id AS task_id,a.id AS assignment_id,t.attempt_no,t.lease_epoch
 FROM manager_pair_eligible b JOIN manager_pair_review r ON r.message_id=b.message AND r.connection_id=b.connection_id
 JOIN manager_export_reporter_scope issuer ON issuer.db_login=r.db_login AND issuer.connection_id=b.connection_id AND issuer.project_id=b.project
 JOIN risk_console_latest consent ON consent.accepted=1
 JOIN owner_public_handbook h ON h.revision=1 AND h.brief_sha256='0fede21970b822506b9a72aecf000abd7141dfbb903f7e60c2bdccdd370122fa'
 AND BINARY h.brief_sha256=BINARY r.export_sha256 AND BINARY r.export_text=BINARY CONCAT(h.guide,CHAR(10,10),h.migration_task)
 JOIN owner_console_setup cfg ON cfg.path='migration' AND cfg.draft_target IS NULL
 JOIN owner_console_threads first_chat ON first_chat.id=b.thread AND first_chat.thread_key='first'
 JOIN task goal ON goal.thread_id=b.thread AND goal.idempotency_key=CONCAT('first-team:',b.thread,':',cfg.roster_revision)
 JOIN task t ON t.parent_task_id=goal.id AND t.thread_id=b.thread AND t.idempotency_key LIKE 'first-team:%:step:%'
 JOIN task_event e ON e.task_id=t.id AND e.event_type='team_step_prepared'
 JOIN readiness_connection c ON c.connection_id=b.connection_id AND c.agent_id=t.assigned_agent_id
 JOIN readiness_selected sel ON sel.connection_id=c.connection_id AND sel.agent_id=c.agent_id
 JOIN provider p ON p.provider_key=b.provider AND p.id=t.recipient_provider_id
 JOIN task_assignment a ON a.task_id=t.id AND a.agent_id=c.agent_id AND a.attempt_no=t.attempt_no AND a.released_at IS NULL
 JOIN task_agent_binding w ON w.agent_id=a.agent_id AND BINARY a.login_name=BINARY CONCAT(w.login_name,'@localhost')
 JOIN task_agent_scope sc ON sc.agent_id=w.agent_id AND sc.thread_id=t.thread_id
 WHERE b.provider='grok' AND b.mode='subscription' AND b.method='grok_device' AND c.access_mode=b.mode AND c.access_method=b.method
 AND t.state IN ('claimed','in_progress') AND a.lease_epoch=t.lease_epoch AND a.session_id=t.lease_session AND a.login_name=t.lease_login
 AND BINARY JSON_VALUE(a.reason_json,'$.worker_login')=BINARY w.login_name AND BINARY JSON_VALUE(a.reason_json,'$.connection_id')=BINARY b.connection_id
 AND CAST(JSON_VALUE(e.payload_json,'$.agent') AS UNSIGNED)=a.agent_id AND CAST(JSON_VALUE(e.payload_json,'$.provider') AS UNSIGNED)=p.id
 AND w.valid_from<=TIMESTAMPADD(MICROSECOND,CAST(UNIX_TIMESTAMP(SYSDATE(6))*1000000 AS SIGNED),'1970-01-01 00:00:00') AND (w.valid_to IS NULL OR w.valid_to>TIMESTAMPADD(MICROSECOND,CAST(UNIX_TIMESTAMP(SYSDATE(6))*1000000 AS SIGNED),'1970-01-01 00:00:00'))
 AND t.lease_expires_at>TIMESTAMPADD(MICROSECOND,CAST(UNIX_TIMESTAMP(SYSDATE(6))*1000000 AS SIGNED),'1970-01-01 00:00:00') AND r.valid_until>TIMESTAMPADD(MICROSECOND,CAST(UNIX_TIMESTAMP(SYSDATE(6))*1000000 AS SIGNED),'1970-01-01 00:00:00');
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_grok_k1_receipt AS
 SELECT m.thread_id AS thread,e.message_id AS message,e.connection_id,a.task_id,e.task_assignment_id AS assignment_id,
        IF(e.reply IS NULL,'uncertain','sent') AS state
 FROM manager_pair_effect e JOIN manager_pair_target b
   ON b.message_id=e.message_id AND b.connection_id=e.connection_id
 JOIN provider p ON p.id=b.provider_id AND p.provider_key='grok'
 JOIN owner_console_messages m ON m.id=e.message_id
 JOIN task_assignment a ON a.id=e.task_assignment_id
 WHERE BINARY e.native_envelope=BINARY 'grok-build-1.0.98-device-title-and-answer-v1';
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_grok_k1_status AS
 SELECT c.thread,c.message,c.connection_id,c.task_id,c.assignment_id,c.consent_digest,'review' AS state
 FROM owner_grok_k1_candidate c WHERE NOT EXISTS (
   SELECT 1 FROM manager_pair_effect e WHERE e.task_assignment_id=c.assignment_id
   OR (e.message_id=c.message AND e.connection_id=c.connection_id));
GRANT SELECT ON nexus.owner_grok_k1_receipt TO nexus_owner_console;
GRANT SELECT ON nexus.owner_grok_k1_status TO nexus_owner_console;
DELIMITER //
CREATE OR REPLACE TRIGGER manager_pair_k1_require_attempt BEFORE INSERT ON manager_pair_effect FOR EACH ROW
BEGIN
 DECLARE matched BIGINT UNSIGNED;
 IF NEW.native_envelope IS NOT NULL THEN
   IF BINARY NEW.native_envelope<>BINARY 'grok-build-1.0.98-device-title-and-answer-v1' THEN
     SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='grok_pilot_approval_changed';
   END IF;
   SELECT assignment_id INTO matched FROM owner_grok_k1_candidate WHERE message=NEW.message_id AND connection_id=NEW.connection_id FOR UPDATE;
   IF matched IS NULL OR NOT (matched<=>NEW.task_assignment_id) THEN
     SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='grok_pilot_approval_changed';
   END IF;
 ELSEIF EXISTS (SELECT 1 FROM manager_pair_review r WHERE r.message_id=NEW.message_id AND r.connection_id=NEW.connection_id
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
GRANT SELECT ON nexus.owner_grok_k1_candidate TO nexus_owner_console;
GRANT INSERT(native_envelope) ON nexus.manager_pair_effect TO nexus_owner_console;
