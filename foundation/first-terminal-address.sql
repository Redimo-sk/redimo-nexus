-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Candidate 0052 contract (unregistered). Apply after 0049, manager-public-pickup and claude-terminal-resume.
-- A confirmed terminal project permits local addressing only. No account is backfilled.
USE nexus;
CREATE TABLE IF NOT EXISTS mcp_terminal_confirmed_project (
 connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY REFERENCES mcp_terminal_account(connection_id) ON DELETE CASCADE,
 manager_thread INT UNSIGNED NOT NULL REFERENCES owner_thread(id),
 epoch INT UNSIGNED NOT NULL,
 project_id BIGINT UNSIGNED NOT NULL REFERENCES project(id)
) ENGINE=InnoDB;
DELIMITER //
CREATE OR REPLACE TRIGGER terminal_project_reset AFTER UPDATE ON mcp_terminal_account FOR EACH ROW
BEGIN
 IF NOT (OLD.account_pin <=> NEW.account_pin) OR BINARY OLD.login_name<>BINARY NEW.login_name THEN
   DELETE FROM mcp_terminal_confirmed_project WHERE connection_id=OLD.connection_id;
 END IF;
END//
CREATE OR REPLACE PROCEDURE mcp_terminal_offer()
SQL SECURITY DEFINER READS SQL DATA
BEGIN
 SELECT DISTINCT n.connection_id,n.thread_id,n.epoch,n.project_id,n.display_name FROM mcp_terminal_nomination n
 WHERE BINARY n.login_name=BINARY mcp_socket_login()
 AND NOT EXISTS (SELECT 1 FROM mcp_terminal_confirmed_project x WHERE x.connection_id=n.connection_id) LIMIT 2;
END//
CREATE OR REPLACE PROCEDURE mcp_terminal_confirm_offer(IN cid CHAR(36),IN thr INT UNSIGNED,IN ep INT UNSIGNED,
 IN project_ref BIGINT UNSIGNED,IN pin CHAR(64))
SQL SECURITY DEFINER MODIFIES SQL DATA
confirm_offer: BEGIN
 DECLARE matches,shown INT;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 SELECT COUNT(DISTINCT connection_id,thread_id,epoch,project_id),
        COUNT(DISTINCT CASE WHEN connection_id=cid AND thread_id=thr AND epoch=ep AND project_id=project_ref THEN project_id END)
 INTO matches,shown FROM mcp_terminal_nomination WHERE BINARY login_name=BINARY mcp_socket_login() FOR UPDATE;
 IF matches<>1 OR shown<>1 OR pin IS NULL OR pin NOT REGEXP '^[0-9a-f]{64}$' THEN
   ROLLBACK; SELECT 0; LEAVE confirm_offer;
 END IF;
 IF EXISTS (SELECT 1 FROM mcp_terminal_confirmed_project WHERE connection_id=cid
             AND (manager_thread<>thr OR epoch<>ep OR project_id<>project_ref)) THEN
   ROLLBACK; SELECT 0; LEAVE confirm_offer;
 END IF;
 CALL mcp_terminal_confirm(cid,pin);
 IF EXISTS (SELECT 1 FROM mcp_terminal_nomination WHERE connection_id=cid AND thread_id=thr AND epoch=ep
           AND project_id=project_ref AND BINARY login_name=BINARY mcp_socket_login()
           AND BINARY account_pin=BINARY SHA2(CONCAT(cid,':',pin),256)) THEN
   INSERT INTO mcp_terminal_confirmed_project VALUES(cid,thr,ep,project_ref)
   ON DUPLICATE KEY UPDATE connection_id=VALUES(connection_id);
 END IF;
 COMMIT;
END//
DELIMITER ;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_first_terminal_address AS
 SELECT fp.thread AS thread_id,MIN(fp.connection_id) AS connection_id
 FROM manager_first_pickup_lease fp
 JOIN mcp_launch_lease l ON l.lease_uuid=fp.lease_uuid
 JOIN mcp_terminal_confirmed_project x ON x.connection_id=l.connection_id AND x.epoch=l.epoch
   AND x.manager_thread=l.thread_id AND x.project_id=fp.project
 JOIN mcp_terminal_nomination n ON n.connection_id=x.connection_id AND n.project_id=x.project_id
   AND n.thread_id=x.manager_thread AND n.epoch=x.epoch AND n.account_pin IS NOT NULL AND BINARY n.login_name=BINARY l.login_name
 JOIN readiness_connection c ON c.connection_id=l.connection_id AND c.agent_id=l.agent_id
   AND c.generation=l.generation AND c.seat_id=l.seat_id
 JOIN project pr ON pr.id=x.project_id
 JOIN project_member owned ON owned.project_id=pr.id AND owned.agent_id=l.agent_id
   AND owned.source='owner-manager-assignment' AND BINARY owned.source_ref=BINARY l.connection_id
   AND owned.owner_person_id=pr.owner_person_id AND owned.created_by='owner-console'
   AND owned.is_active AND owned.valid_from<=CURRENT_TIMESTAMP(3) AND (owned.valid_to IS NULL OR owned.valid_to>CURRENT_TIMESTAMP(3))
 JOIN manager_pair_scope s ON s.thread_id=fp.thread AND s.project_id=x.project_id AND s.valid_until>task_now()
 JOIN manager_export_policy pol ON pol.project_id=s.project_id AND pol.revision=s.policy_revision AND pol.valid_until>task_now()
 JOIN owner_readiness_scope live ON live.thread_id=fp.thread AND live.provider_key='claude' AND live.agent_id=l.agent_id
   AND live.connection_id=l.connection_id AND live.identity_ok=1 AND live.local_manager=1 AND live.authenticated=1
 WHERE l.attached_at IS NOT NULL AND COALESCE(l.seen_at,l.attached_at)<=task_now()
 AND NOT EXISTS (SELECT 1 FROM mcp_terminal_nomination other WHERE BINARY other.login_name=BINARY n.login_name
       AND (other.connection_id<>x.connection_id OR other.thread_id<>x.manager_thread OR other.epoch<>x.epoch OR other.project_id<>x.project_id))
 GROUP BY fp.thread HAVING COUNT(DISTINCT l.lease_uuid)=1;
DELIMITER //
CREATE OR REPLACE PROCEDURE owner_first_terminal_scope(IN first_id INT UNSIGNED)
SQL SECURITY DEFINER READS SQL DATA
BEGIN
 SELECT connection_id FROM owner_first_terminal_address WHERE thread_id=first_id;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.owner_first_terminal_scope TO nexus_owner_console;


-- Replace only the member predicate of 0049; transactions, replay and projections are preserved.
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
     CALL task_create_row(prefix_key,t,NULL,'PripraviÄ‚â€žĂ„â€¦Ä‚â€žĂ˘â‚¬Ĺľ spoloĂ„â€šĂ˘â‚¬ĹľĂ„Ä…Ă‚Â¤nÄ‚â€žĂ˘â‚¬ĹˇÄ‚â€ąÄąÄ„ plÄ‚â€žĂ˘â‚¬ĹˇÄ‚â€ąĂ˘â‚¬Ë‡n migrÄ‚â€žĂ˘â‚¬ĹˇÄ‚â€ąĂ˘â‚¬Ë‡cie',NULL,'owner','owner',NULL,'D3',FALSE,FALSE,'P2',goal,exists_before);
     CALL task_append_event(goal,'team_goal_prepared',NULL,'new','owner','owner',NULL,prefix_key,
       JSON_OBJECT('roster_revision',roster_rev,'handbook_revision',handbook,'brief_digest',brief),ev);
     SET pos=1,prev_step=NULL;
     WHILE pos<=n DO
       SET aid=NULL,pid=NULL,pname=NULL;
       SELECT m.pid,m.aid,m.provider_key INTO pid,aid,pname FROM first_team_local_member m
       WHERE m.start_revision=start_rev AND m.position=pos AND m.owner_person_id=own LOCK IN SHARE MODE;
       IF aid IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='first_team_identity_missing'; END IF;
       SET k=CONCAT(prefix_key,':step:',pos);
       CALL task_create_row(k,t,NULL,CONCAT('Krok ',pos,' Ă„â€šĂ˘â‚¬ĹˇÄ‚â€šĂ‚Â· ',pname),NULL,'owner','owner',NULL,'D3',FALSE,FALSE,'P2',step_id,exists_before);
       IF exists_before THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='first_team_graph_conflict'; END IF;
       UPDATE task SET parent_task_id=goal,recipient_provider_id=pid WHERE id=step_id;
       CALL task_append_event(step_id,'team_step_prepared',NULL,'new','owner','owner',NULL,k,JSON_OBJECT('position',pos,'agent',aid,'provider',pid),ev);
       IF prev_step IS NOT NULL THEN INSERT INTO task_dependency(task_id,depends_on_task_id,kind,created_at)
         VALUES(step_id,prev_step,'hard',task_now()); END IF;
       SET prev_step=step_id,pos=pos+1;
     END WHILE;
     SET k=CONCAT(prefix_key,':result');
     CALL task_create_row(k,t,NULL,'SpoloĂ„â€šĂ˘â‚¬ĹľĂ„Ä…Ă‚Â¤nÄ‚â€žĂ˘â‚¬ĹˇÄ‚â€ąÄąÄ„ vÄ‚â€žĂ˘â‚¬ĹˇÄ‚â€ąÄąÄ„sledok plÄ‚â€žĂ˘â‚¬ĹˇÄ‚â€ąĂ˘â‚¬Ë‡nu migrÄ‚â€žĂ˘â‚¬ĹˇÄ‚â€ąĂ˘â‚¬Ë‡cie',NULL,'owner','owner',NULL,'D3',TRUE,FALSE,'P2',result_id,exists_before);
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
           AND live.local_manager=1 AND live.identity_ok=1 AND live.authenticated=1
           AND live.connection_id=BINARY JSON_VALUE(generations,CONCAT('$.',member.provider_key))
           AND ((member.provider_key='claude' AND EXISTS (SELECT 1 FROM owner_first_terminal_address local_cli
                WHERE local_cli.thread_id=t AND BINARY local_cli.connection_id=BINARY live.connection_id))
             OR (member.provider_key<>'claude' AND live.availability IN ('ready','busy')
                AND live.measured_at BETWEEN UTC_TIMESTAMP(3)-INTERVAL live.fresh_seconds SECOND AND UTC_TIMESTAMP(3)
                AND live.received_at BETWEEN UTC_TIMESTAMP(3)-INTERVAL live.fresh_seconds SECOND AND UTC_TIMESTAMP(3)))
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
DELIMITER ;
