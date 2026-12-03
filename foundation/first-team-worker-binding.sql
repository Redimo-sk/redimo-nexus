-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Candidate contract after first-team-plan. Fence K1 writers before installation.
-- Adds no login or grant. A prepared step uses the existing K1 assign -> inbox -> claim.
USE nexus;
DELIMITER //
CREATE OR REPLACE PROCEDURE task_first_team_binding(IN thread_ref INT UNSIGNED,IN parent_ref BIGINT UNSIGNED,
 IN step_ref BIGINT UNSIGNED,IN agent_ref BIGINT UNSIGNED,OUT generation_ref CHAR(36),OUT login_ref VARCHAR(80))
SQL SECURITY DEFINER
BEGIN
 DECLARE locked INT;
 DECLARE stamp DATETIME(3);
 DECLARE valid_logins INT;
 -- Serialize with roster, account rotation and the local authenticated observations.
 SELECT singleton INTO locked FROM owner_setup_lock WHERE singleton=1 LOCK IN SHARE MODE;
 SET stamp=UTC_TIMESTAMP(3);
 SELECT sel.connection_id INTO generation_ref FROM readiness_selected sel
 JOIN readiness_connection c ON c.connection_id=sel.connection_id AND c.agent_id=sel.agent_id
 JOIN readiness_report obs ON obs.connection_id=c.connection_id AND obs.authenticated=1 AND obs.availability='ready'
 WHERE sel.agent_id=agent_ref AND obs.measured_at>=c.bound_at
 AND obs.measured_at BETWEEN TIMESTAMPADD(SECOND,-c.fresh_seconds,stamp) AND stamp
 AND obs.received_at BETWEEN TIMESTAMPADD(SECOND,-c.fresh_seconds,stamp) AND stamp LOCK IN SHARE MODE;
 IF generation_ref IS NULL OR NOT EXISTS (
   SELECT 1 FROM owner_readiness_scope sc
   JOIN owner_console_thread_members m ON m.thread_id=sc.thread_id AND m.provider_key=sc.provider_key
   JOIN owner_console_threads first_thread ON first_thread.id=m.thread_id AND first_thread.thread_key='first'
   JOIN owner_console_setup cfg ON cfg.path='migration' AND cfg.draft_target IS NULL
   JOIN task_event goal ON goal.task_id=parent_ref AND goal.event_type='team_goal_prepared'
     AND CAST(JSON_VALUE(goal.payload_json,'$.roster_revision') AS UNSIGNED)=cfg.roster_revision
   JOIN task_event step ON step.task_id=step_ref AND step.event_type='team_step_prepared'
     AND CAST(JSON_VALUE(step.payload_json,'$.agent') AS UNSIGNED)=agent_ref
   JOIN owner_setup_commits commit_row ON commit_row.revision=cfg.roster_revision
   JOIN first_team_local_member choice ON choice.start_revision=commit_row.start_revision
     AND choice.aid=agent_ref AND choice.provider_key=m.provider_key
     AND choice.position=CAST(JSON_VALUE(step.payload_json,'$.position') AS UNSIGNED)
   WHERE sc.thread_id=thread_ref AND sc.agent_id=agent_ref AND sc.connection_id=generation_ref
   AND sc.local_manager AND sc.identity_ok AND EXISTS(SELECT 1 FROM risk_console_latest WHERE accepted=1)
   LOCK IN SHARE MODE)
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='first_team_connection_unavailable'; END IF;
 SELECT COUNT(*),MIN(b.login_name) INTO valid_logins,login_ref FROM task_agent_binding b
 WHERE b.agent_id=agent_ref AND b.valid_from<=stamp AND (b.valid_to IS NULL OR b.valid_to>stamp) LOCK IN SHARE MODE;
 IF valid_logins<>1 OR NOT EXISTS (
   SELECT 1 FROM task_agent_binding b JOIN task_agent_scope scope ON scope.agent_id=b.agent_id AND scope.thread_id=thread_ref
   JOIN mysql.user u ON BINARY u.User=BINARY b.login_name AND u.Host='localhost' AND u.plugin='unix_socket'
   JOIN mysql.global_priv priv ON BINARY priv.User=BINARY u.User AND priv.Host=u.Host
   WHERE COALESCE(JSON_LENGTH(JSON_EXTRACT(priv.Priv,'$.auth_or')),0)=0
   AND COALESCE(JSON_VALUE(priv.Priv,'$.account_locked'),0)=0 AND b.login_name=login_ref AND b.wake_channel IS NULL AND (u.authentication_string='' OR BINARY u.authentication_string=BINARY u.User)
   AND b.login_name<>'root' AND NOT EXISTS (SELECT 1 FROM mysql.roles_mapping roles WHERE BINARY roles.User=BINARY b.login_name
     AND roles.Host='localhost' AND roles.Role IN ('nexus_owner_console','nexus_task_core')) LOCK IN SHARE MODE)
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='first_team_worker_binding_required'; END IF;
END//
CREATE OR REPLACE TRIGGER task_first_team_freeze_binding BEFORE INSERT ON task_assignment FOR EACH ROW
BEGIN
 DECLARE scope_id INT UNSIGNED;
 DECLARE parent_id BIGINT UNSIGNED;
 DECLARE cid CHAR(36);
 DECLARE worker VARCHAR(80);
 SELECT thread_id,parent_task_id INTO scope_id,parent_id FROM task WHERE id=NEW.task_id AND idempotency_key LIKE 'first-team:%:step:%';
 IF parent_id IS NOT NULL THEN
   CALL task_first_team_binding(scope_id,parent_id,NEW.task_id,NEW.agent_id,cid,worker);
   SET NEW.reason_json=JSON_SET(COALESCE(NEW.reason_json,'{}'),'$.connection_id',cid,'$.worker_login',worker);
 END IF;
END//
CREATE OR REPLACE TRIGGER task_first_team_check_claim BEFORE UPDATE ON task FOR EACH ROW
BEGIN
 DECLARE cid CHAR(36);
 DECLARE worker VARCHAR(80);
 IF OLD.idempotency_key LIKE 'first-team:%:step:%' AND
   NEW.state='claimed' AND OLD.state IN ('assigned','notified') THEN
   CALL task_first_team_binding(OLD.thread_id,OLD.parent_task_id,OLD.id,NEW.assigned_agent_id,cid,worker);
   IF BINARY USER()<>BINARY CONCAT(worker,'@localhost') OR NOT EXISTS (
     SELECT 1 FROM task_assignment a WHERE a.task_id=OLD.id AND a.agent_id=NEW.assigned_agent_id
     AND a.attempt_no=OLD.attempt_no AND a.released_at IS NULL
     AND BINARY JSON_VALUE(a.reason_json,'$.connection_id')=BINARY cid
     AND BINARY JSON_VALUE(a.reason_json,'$.worker_login')=BINARY worker LOCK IN SHARE MODE)
   THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='first_team_generation_changed'; END IF;
 END IF;
END//
-- Installation administrator may grant only this routine to an individually enrolled pull worker.
-- No principal is created or modified by this migration.
CREATE OR REPLACE PROCEDURE agent_first_team_next()
SQL SECURITY DEFINER
body: BEGIN
 DECLARE me,tid,pid,version_ref BIGINT UNSIGNED;
 DECLARE t INT UNSIGNED;
 DECLARE trust CHAR(2);
 DECLARE locked INT;
 DECLARE cur_state VARCHAR(32);
 DECLARE cid CHAR(36);
 DECLARE worker VARCHAR(80);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 SELECT singleton INTO locked FROM owner_setup_lock WHERE singleton=1 FOR UPDATE;
 CALL task_agent_identity(me,trust);
 SELECT ch.id,ch.parent_task_id,ch.thread_id,ch.state INTO tid,pid,t,cur_state
 FROM owner_console_threads first_thread JOIN owner_console_setup cfg ON cfg.path='migration' AND cfg.draft_target IS NULL
 JOIN task g ON g.thread_id=first_thread.id AND g.idempotency_key=CONCAT('first-team:',first_thread.id,':',cfg.roster_revision)
 JOIN task ch ON ch.parent_task_id=g.id AND ch.thread_id=first_thread.id AND ch.idempotency_key LIKE 'first-team:%:step:%'
 JOIN task_event e ON e.task_id=ch.id AND e.event_type='team_step_prepared'
 JOIN task_agent_scope sc ON sc.thread_id=ch.thread_id AND sc.agent_id=me
 WHERE first_thread.thread_key='first' AND CAST(JSON_VALUE(e.payload_json,'$.agent') AS UNSIGNED)=me
 AND ch.state IN ('ready','assigned','notified','claimed','in_progress')
 AND NOT EXISTS(SELECT 1 FROM task_dependency dep JOIN task pred ON pred.id=dep.depends_on_task_id
   WHERE dep.task_id=ch.id AND dep.kind='hard' AND pred.state<>'done') FOR UPDATE;
 IF tid IS NULL THEN COMMIT; SELECT NULL AS task_id,NULL AS row_version,NULL AS state WHERE FALSE; LEAVE body; END IF;
 CALL task_first_team_binding(t,pid,tid,me,cid,worker);
 IF BINARY USER()<>BINARY CONCAT(worker,'@localhost') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable'; END IF;
 IF cur_state='ready' THEN
   CALL task_assign_to(tid,me,CONCAT('first-team-pull:',tid,':',(SELECT attempt_no+1 FROM task WHERE id=tid)),USER());
 ELSEIF NOT EXISTS(SELECT 1 FROM task_assignment a WHERE a.task_id=tid AND a.agent_id=me AND a.released_at IS NULL
    AND BINARY JSON_VALUE(a.reason_json,'$.connection_id')=BINARY cid AND BINARY JSON_VALUE(a.reason_json,'$.worker_login')=BINARY worker) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='first_team_generation_changed';
 END IF;
 SELECT row_version,state INTO version_ref,cur_state FROM task WHERE id=tid;
 COMMIT;
 SELECT tid AS task_id,version_ref AS row_version,cur_state AS state;
END//
DELIMITER ;
