-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Pending contract unit after K1. The guard affects only newly prepared team steps.
USE nexus;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_setup AS
    SELECT COALESCE((SELECT MAX(revision) FROM owner_setup_decision),0) AS revision,
        c.target AS managers_target,
        (SELECT JSON_ARRAYAGG(provider_key ORDER BY position) FROM owner_setup_members WHERE start_revision=c.start_revision) AS manager_providers,
        (SELECT CAST(choice AS UNSIGNED) FROM owner_setup_decision WHERE step='nodes' ORDER BY revision DESC LIMIT 1) AS nodes_target,
        (SELECT choice FROM owner_setup_decision WHERE step='path' ORDER BY revision DESC LIMIT 1) AS path,
        (SELECT verified_nodes FROM notification_topology_evidence ORDER BY source_revision DESC LIMIT 1) AS verified_nodes,
        d.revision AS draft_revision,CAST(d.choice AS UNSIGNED) AS draft_target,
        (SELECT JSON_ARRAYAGG(provider_key ORDER BY position) FROM owner_setup_members WHERE start_revision=d.revision) AS draft_providers,
        c.revision AS roster_revision
    FROM owner_setup_lock l LEFT JOIN owner_setup_commits c ON c.revision=(SELECT MAX(revision) FROM owner_setup_commits)
    LEFT JOIN owner_setup_decision d ON d.revision=(SELECT MAX(revision) FROM owner_setup_decision WHERE step='manager_count')
        AND d.revision>COALESCE(c.revision,0) WHERE l.singleton=1;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW first_team_local_member AS
 SELECT member.start_revision,member.position,p.id AS pid,a.id AS aid,p.provider_key,a.owner_person_id FROM owner_setup_members member
       JOIN provider p ON p.id=member.provider_id AND p.is_active
       JOIN owner_manager_identity im ON im.provider_id=p.id
       JOIN agent a ON a.id=im.agent_id AND a.is_active AND a.status='active'
       JOIN readiness_personal_slot slot ON slot.provider_id=p.id AND slot.agent_id=a.id
       JOIN app_client app ON app.id=slot.app_id AND app.agent_id=a.id AND app.owner_person_id=a.owner_person_id
;
DELIMITER //
CREATE OR REPLACE TRIGGER task_first_team_step_identity BEFORE UPDATE ON task FOR EACH ROW
BEGIN
 IF OLD.idempotency_key LIKE 'first-team:%:step:%' AND NEW.assigned_agent_id IS NOT NULL
 AND (NOT (NEW.assigned_agent_id<=>OLD.assigned_agent_id) OR NEW.state IN ('assigned','notified','claimed','in_progress')) THEN
   IF NOT EXISTS (SELECT 1 FROM task_event e
     JOIN owner_manager_identity ident ON ident.agent_id=NEW.assigned_agent_id AND ident.provider_id=OLD.recipient_provider_id
     JOIN owner_readiness_managers m ON m.thread_id=OLD.thread_id AND m.local_manager=1
     JOIN agent a ON a.agent_key=m.agent_key AND a.id=ident.agent_id AND a.is_active=1
     JOIN provider p ON p.provider_key=m.provider_key AND p.id=ident.provider_id
     WHERE e.task_id=OLD.id AND e.event_type='team_step_prepared'
     AND CAST(JSON_VALUE(e.payload_json,'$.agent') AS UNSIGNED)=a.id)
   THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='first_team_identity_changed'; END IF;
 END IF;
END//
CREATE OR REPLACE PROCEDURE owner_prepare_first_team(IN rid CHAR(36),IN roster_rev BIGINT UNSIGNED,IN brief CHAR(64))
SQL SECURITY DEFINER
BEGIN
 DECLARE t INT UNSIGNED;
 DECLARE own,goal,step_id,result_id,prev_step,aid,pid,ev,prior_goal BIGINT UNSIGNED;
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
   CALL task_record_request(request_key,'prepare_first_team',goal,'owner');
 END IF;
 COMMIT;
 END;
 END IF;
 SELECT capable AS can_prepare_local;
 -- Stable graph projection; current K1 states are independent of this receipt.
 SELECT g.id AS goal_task_id,ch.id AS task_id,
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
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.owner_prepare_first_team TO nexus_owner_console;
