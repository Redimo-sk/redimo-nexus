-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Proposed 0049 expand, after the separately reviewed first-team and per-recipient units.
-- No activation, approval, role membership, backfill, wake or provider call.
USE nexus;
DELIMITER //
CREATE OR REPLACE PROCEDURE first_team_prepare_core(IN rid CHAR(36),IN roster_rev BIGINT UNSIGNED,IN brief CHAR(64),IN generations JSON)
SQL SECURITY DEFINER
BEGIN
 DECLARE t INT UNSIGNED;
 DECLARE own,goal,step_id,result_id,prev_step,aid,pid,ev,prior_goal BIGINT UNSIGNED;
 DECLARE mid BIGINT UNSIGNED;
 DECLARE latest,start_rev,handbook BIGINT UNSIGNED;
 DECLARE n,pos,locked INT;
 DECLARE pname VARCHAR(40);
 DECLARE prefix_key,k,request_key VARCHAR(160);
 DECLARE exists_before BOOL;
 DECLARE capable BOOL DEFAULT FALSE;
 IF rid IS NULL THEN
   SELECT visible.id,ot.owner_id INTO t,own FROM owner_console_threads visible JOIN owner_thread ot ON ot.id=visible.id
   WHERE visible.thread_key='first' AND ot.project_id IS NULL;
   IF t IS NOT NULL AND EXISTS (SELECT 1 FROM risk_console_latest WHERE accepted=1)
    AND EXISTS (SELECT 1 FROM owner_console_setup WHERE roster_revision=roster_rev AND path='migration')
    AND EXISTS (SELECT 1 FROM owner_public_handbook WHERE brief_sha256=BINARY brief
         AND SHA2(CONCAT(guide,CHAR(10),CHAR(10),migration_task),256)=BINARY brief) THEN
     SET prefix_key=CONCAT('first-team:',t,':',roster_rev);
     SET goal=(SELECT g.id FROM task g JOIN task_event e ON e.task_id=g.id AND e.event_type='team_goal_prepared'
       WHERE g.idempotency_key=prefix_key AND g.thread_id=t AND BINARY JSON_VALUE(e.payload_json,'$.brief_digest')=BINARY brief);
     SELECT c.target IN (2,3) AND s.draft_target IS NULL AND NOT EXISTS (SELECT 1 FROM task ch JOIN task_event e ON e.task_id=ch.id AND e.event_type='team_step_prepared'
     WHERE ch.parent_task_id=goal AND NOT EXISTS (SELECT 1 FROM first_team_local_member m WHERE m.start_revision=c.start_revision
     AND m.position=CAST(JSON_VALUE(e.payload_json,'$.position') AS UNSIGNED)
     AND m.aid=CAST(JSON_VALUE(e.payload_json,'$.agent') AS UNSIGNED) AND m.pid=ch.recipient_provider_id AND m.owner_person_id=own)) AND c.target=(SELECT COUNT(*) FROM first_team_local_member m
       WHERE m.start_revision=c.start_revision AND m.owner_person_id=own)
       INTO capable FROM owner_setup_commits c JOIN owner_console_setup s ON s.roster_revision=c.revision WHERE c.revision=roster_rev;
   END IF;
 ELSE
 BEGIN
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 IF NOT task_valid_uuid(rid) OR roster_rev IS NULL OR roster_rev=0 OR brief IS NULL
 OR BINARY brief NOT REGEXP '^[0-9a-f]{64}$' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request'; END IF;
 SELECT singleton INTO locked FROM owner_setup_lock WHERE singleton=1 FOR UPDATE;
 SELECT visible.id,ot.owner_id INTO t,own FROM owner_console_threads visible JOIN owner_thread ot ON ot.id=visible.id
 WHERE visible.thread_key='first' AND ot.project_id IS NULL FOR UPDATE;
 IF t IS NULL OR locked IS NULL OR NOT EXISTS (SELECT 1 FROM risk_console_latest WHERE accepted=1)
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='owner_consent_required'; END IF;
 SET prefix_key=CONCAT('first-team:',t,':',roster_rev),request_key=CONCAT('first-team-request:',rid);
 SET goal=(SELECT id FROM task WHERE idempotency_key=prefix_key);
 IF goal IS NOT NULL AND NOT EXISTS (SELECT 1 FROM task_event WHERE task_id=goal AND event_type='team_goal_prepared'
    AND BINARY JSON_VALUE(payload_json,'$.brief_digest')=BINARY brief)
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='brief_preview_changed'; END IF;
 SET prior_goal=(SELECT task_id FROM task_request WHERE idempotency_key=request_key);
 IF prior_goal IS NOT NULL THEN
   IF NOT EXISTS (SELECT 1 FROM task WHERE id=prior_goal AND thread_id=t AND BINARY idempotency_key=BINARY prefix_key)
   THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict'; END IF;
   SET goal=prior_goal;
 ELSE
   CALL owner_require_migration();
   SELECT revision,start_revision,target INTO latest,start_rev,n FROM owner_setup_commits ORDER BY revision DESC LIMIT 1;
   IF latest IS NULL OR latest<>roster_rev OR n NOT IN (2,3) OR EXISTS(SELECT 1 FROM owner_console_setup WHERE draft_target IS NOT NULL)
   THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='first_team_roster_changed'; END IF;
   SELECT revision INTO handbook FROM owner_public_handbook WHERE brief_sha256=BINARY brief
    AND SHA2(CONCAT(guide,CHAR(10),CHAR(10),migration_task),256)=BINARY brief;
   IF handbook IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='brief_preview_changed'; END IF;
   IF goal IS NOT NULL AND EXISTS (SELECT 1 FROM task ch JOIN task_event e ON e.task_id=ch.id AND e.event_type='team_step_prepared'
     WHERE ch.parent_task_id=goal AND NOT EXISTS (SELECT 1 FROM first_team_local_member m WHERE m.start_revision=start_rev
     AND m.position=CAST(JSON_VALUE(e.payload_json,'$.position') AS UNSIGNED)
     AND m.aid=CAST(JSON_VALUE(e.payload_json,'$.agent') AS UNSIGNED) AND m.pid=ch.recipient_provider_id AND m.owner_person_id=own))
   THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='first_team_identity_changed'; END IF;
   IF goal IS NULL THEN
     CALL task_create_row(prefix_key,t,NULL,'Pripraviť spoločný plán migrácie',NULL,'owner','owner',NULL,'D3',FALSE,FALSE,'P2',goal,exists_before);
     CALL task_append_event(goal,'team_goal_prepared',NULL,'new','owner','owner',NULL,prefix_key,
       JSON_OBJECT('roster_revision',roster_rev,'handbook_revision',handbook,'brief_digest',brief),ev);
     SET pos=1,prev_step=NULL;
     WHILE pos<=n DO
       SET aid=NULL,pid=NULL,pname=NULL;
       SELECT m.pid,m.aid,m.provider_key INTO pid,aid,pname FROM first_team_local_member m
       WHERE m.start_revision=start_rev AND m.position=pos AND m.owner_person_id=own LOCK IN SHARE MODE;
       IF aid IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='first_team_identity_missing'; END IF;
       SET k=CONCAT(prefix_key,':step:',pos);
       CALL task_create_row(k,t,NULL,CONCAT('Krok ',pos,' · ',pname),NULL,'owner','owner',NULL,'D3',FALSE,FALSE,'P2',step_id,exists_before);
       IF exists_before THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='first_team_graph_conflict'; END IF;
       UPDATE task SET parent_task_id=goal,recipient_provider_id=pid WHERE id=step_id;
       CALL task_append_event(step_id,'team_step_prepared',NULL,'new','owner','owner',NULL,k,JSON_OBJECT('position',pos,'agent',aid,'provider',pid),ev);
       IF prev_step IS NOT NULL THEN INSERT INTO task_dependency(task_id,depends_on_task_id,kind,created_at)
         VALUES(step_id,prev_step,'hard',task_now()); END IF;
       SET prev_step=step_id,pos=pos+1;
     END WHILE;
     SET k=CONCAT(prefix_key,':result');
     CALL task_create_row(k,t,NULL,'Spoločný výsledok plánu migrácie',NULL,'owner','owner',NULL,'D3',TRUE,FALSE,'P2',result_id,exists_before);
     IF exists_before THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='first_team_graph_conflict'; END IF;
     UPDATE task SET parent_task_id=goal WHERE id=result_id;
     INSERT INTO task_dependency(task_id,depends_on_task_id,kind,created_at) VALUES(result_id,prev_step,'hard',task_now()),(goal,result_id,'hard',task_now());
     SET k=CONCAT(prefix_key,':step:1');
     SET step_id=(SELECT id FROM task WHERE idempotency_key=k);
     CALL task_try_ready(step_id,k);
   END IF;
   IF generations IS NOT NULL AND NOT EXISTS (SELECT 1 FROM task WHERE idempotency_key=CONCAT(prefix_key,':step:1') AND message_id IS NOT NULL) THEN
     IF JSON_TYPE(generations)<>'OBJECT' OR JSON_LENGTH(generations)<>n OR
       n<>(SELECT COUNT(DISTINCT member.position) FROM first_team_local_member member
         JOIN owner_console_thread_members allowed ON allowed.thread_id=t AND allowed.provider_key=member.provider_key
         JOIN owner_readiness_scope live ON live.thread_id=t AND live.agent_id=member.aid AND live.provider_key=member.provider_key
           AND live.local_manager=1 AND live.identity_ok=1 AND live.authenticated=1 AND live.availability IN ('ready','busy')
           AND live.connection_id=BINARY JSON_VALUE(generations,CONCAT('$.',member.provider_key))
           AND live.measured_at BETWEEN UTC_TIMESTAMP(3)-INTERVAL live.fresh_seconds SECOND AND UTC_TIMESTAMP(3)
           AND live.received_at BETWEEN UTC_TIMESTAMP(3)-INTERVAL live.fresh_seconds SECOND AND UTC_TIMESTAMP(3)
         WHERE member.start_revision=start_rev AND member.owner_person_id=own LOCK IN SHARE MODE)
     THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='first_assignment_managers_unavailable'; END IF;
     IF n<>(SELECT COUNT(*) FROM task ch WHERE ch.parent_task_id=goal AND ch.recipient_provider_id IS NOT NULL
       AND ch.message_id IS NULL AND ch.assigned_agent_id IS NULL AND ch.state IN ('new','ready') AND ch.attempt_no=0 FOR UPDATE)
     THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='first_team_already_started'; END IF;
     IF EXISTS (SELECT 1 FROM owner_message WHERE request_id=rid FOR UPDATE) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict'; END IF;
     INSERT INTO owner_message(thread_id,request_id,body)
       SELECT t,rid,CONCAT(guide,CHAR(10),CHAR(10),migration_task) FROM owner_public_handbook WHERE revision=handbook AND brief_sha256=BINARY brief;
     SET mid=LAST_INSERT_ID();
     INSERT INTO owner_message_recipient(message_id,provider_id)
       SELECT mid,m.pid FROM first_team_local_member m WHERE m.start_revision=start_rev AND m.owner_person_id=own ORDER BY m.position;
     IF ROW_COUNT()<>n THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='first_team_roster_changed'; END IF;
     UPDATE task SET message_id=mid WHERE parent_task_id=goal AND recipient_provider_id IS NOT NULL;
     IF ROW_COUNT()<>n THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='first_team_graph_conflict'; END IF;
   END IF;
   CALL task_record_request(request_key,'prepare_first_team',goal,'owner');
 END IF;
 COMMIT;
 END;
 END IF;
 SELECT capable AS can_prepare_local;
 -- Stable graph projection; current K1 states are independent of this receipt.
 SELECT g.id AS goal_task_id,ch.id AS task_id,
   (SELECT first_step.message_id FROM task first_step WHERE first_step.idempotency_key=CONCAT(prefix_key,':step:1')) AS addressed_message_id,
   IF(e.id IS NULL,'result','step') AS kind,
   CAST(JSON_VALUE(e.payload_json,'$.position') AS UNSIGNED) AS step_position,
   a.agent_key AS agent,p.provider_key AS provider,d.depends_on_task_id,
   g.state AS goal_state,ch.state AS task_state
 FROM task g JOIN owner_console_threads visible ON visible.id=g.thread_id AND visible.thread_key='first' JOIN task ch ON ch.parent_task_id=g.id
 LEFT JOIN task_event e ON e.task_id=ch.id AND e.event_type='team_step_prepared'
 LEFT JOIN provider p ON p.id=ch.recipient_provider_id
 LEFT JOIN agent a ON a.id=CAST(JSON_VALUE(e.payload_json,'$.agent') AS UNSIGNED)
 LEFT JOIN task_dependency d ON d.task_id=ch.id AND d.kind='hard'
 WHERE g.id=goal AND (ch.idempotency_key=CONCAT(prefix_key,':result') OR ch.idempotency_key LIKE CONCAT(prefix_key,':step:%'))
 ORDER BY e.id IS NULL,step_position;
END//
CREATE OR REPLACE PROCEDURE owner_prepare_first_team(IN rid CHAR(36),IN rev BIGINT UNSIGNED,IN brief CHAR(64))
SQL SECURITY DEFINER CALL first_team_prepare_core(rid,rev,brief,NULL)//
CREATE OR REPLACE PROCEDURE owner_prepare_addressed_team(IN rid CHAR(36),IN rev BIGINT UNSIGNED,IN brief CHAR(64),IN generations JSON)
SQL SECURITY DEFINER CALL first_team_prepare_core(rid,rev,brief,COALESCE(generations,JSON_OBJECT()))//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.owner_prepare_addressed_team TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_prepare_first_team TO nexus_owner_console;

CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_codex_k1_pilot AS
SELECT b.message,b.connection_id,b.thread,t.id AS task_id,a.id AS assignment_id,t.attempt_no,t.lease_epoch
 FROM owner_manager_pair_candidate b
 JOIN owner_public_handbook h ON h.revision=1 AND h.brief_sha256='0fede21970b822506b9a72aecf000abd7141dfbb903f7e60c2bdccdd370122fa'
 AND BINARY b.export_sha256=BINARY h.brief_sha256 AND BINARY b.preview=BINARY CONCAT(h.guide,CHAR(10),CHAR(10),h.migration_task)
 JOIN owner_console_setup cfg ON cfg.path='migration' AND cfg.draft_target IS NULL
 JOIN task goal ON goal.thread_id=b.thread AND goal.idempotency_key=CONCAT('first-team:',b.thread,':',cfg.roster_revision)
 JOIN task t ON t.parent_task_id=goal.id AND t.thread_id=b.thread AND (t.message_id IS NULL OR t.message_id=b.message) AND t.idempotency_key LIKE 'first-team:%:step:%'
 JOIN task_event e ON e.task_id=t.id AND e.event_type='team_step_prepared'
 JOIN readiness_connection c ON c.connection_id=b.connection_id AND c.agent_id=t.assigned_agent_id
 JOIN readiness_selected sel ON sel.connection_id=c.connection_id AND sel.agent_id=c.agent_id
 JOIN task_assignment a ON a.task_id=t.id AND a.agent_id=c.agent_id AND a.attempt_no=t.attempt_no AND a.released_at IS NULL
 JOIN task_agent_binding w ON w.agent_id=a.agent_id AND w.valid_from<=TIMESTAMPADD(MICROSECOND,CAST(UNIX_TIMESTAMP(SYSDATE(6))*1000000 AS SIGNED),'1970-01-01 00:00:00') AND (w.valid_to IS NULL OR w.valid_to>TIMESTAMPADD(MICROSECOND,CAST(UNIX_TIMESTAMP(SYSDATE(6))*1000000 AS SIGNED),'1970-01-01 00:00:00'))
 JOIN task_agent_scope sc ON sc.agent_id=w.agent_id AND sc.thread_id=t.thread_id
 JOIN provider p ON p.provider_key=b.provider AND p.id=t.recipient_provider_id
 WHERE b.provider='codex' AND b.mode='subscription' AND BINARY b.method=BINARY 'chatgpt_device' AND c.access_mode='subscription' AND BINARY c.access_method=BINARY 'chatgpt_device' AND t.state IN ('claimed','in_progress') AND t.lease_expires_at>TIMESTAMPADD(MICROSECOND,CAST(UNIX_TIMESTAMP(SYSDATE(6))*1000000 AS SIGNED),'1970-01-01 00:00:00')
 AND a.lease_epoch=t.lease_epoch AND a.session_id=t.lease_session AND a.login_name=t.lease_login
 AND BINARY a.login_name=BINARY CONCAT(w.login_name,'@localhost')
 AND BINARY JSON_VALUE(a.reason_json,'$.worker_login')=BINARY w.login_name
 AND BINARY JSON_VALUE(a.reason_json,'$.connection_id')=BINARY b.connection_id
 AND CAST(JSON_VALUE(e.payload_json,'$.agent') AS UNSIGNED)=a.agent_id
 AND CAST(JSON_VALUE(e.payload_json,'$.provider') AS UNSIGNED)=p.id;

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
 JOIN task t ON t.parent_task_id=goal.id AND t.thread_id=b.thread AND (t.message_id IS NULL OR t.message_id=b.message) AND t.idempotency_key LIKE 'first-team:%:step:%'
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
