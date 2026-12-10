-- SPDX-License-Identifier: AGPL-3.0-only
-- Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- R6a-CX: Codex (ChatGPT subscription, chatgpt_device) answers through the same holder bridge as Grok (0075, 0086).
-- One path, one registrar (nexus-grok-bridge-registrar, grants and bridge_minimal_principal unchanged): the views
-- and procedures below only widen the provider filter from Grok to the pairs (grok, grok_device) and
-- (codex, chatgpt_device). A Codex binding is "<holder>-codex"; its holder is the one in bridge_grok_holder.
-- Every Grok row, column and answer stays as before; nothing is deleted.
-- v1 limit: bridge_grok_delivery keeps one bridged answer per owner message (its key is message_id), so the console
-- sends a message through the bridge to one bridged provider at a time.
USE nexus;

CREATE OR REPLACE SQL SECURITY DEFINER VIEW bridge_grok_launch AS
SELECT b.login_name,c.agent_id,c.connection_id,c.generation,p.id AS project_id,p.owner_person_id AS owner_id,
       t.id AS thread_id,v.generation AS canonical_generation,v.scope_epoch AS canonical_scope_epoch,
       c.access_mode,s.provider_id,own.principal,terms.digest AS consent_digest,
       CAST(LEAST(COALESCE(b.valid_to,'9999-12-31'),COALESCE(m.valid_to,'9999-12-31'),
             COALESCE(a.valid_to,'9999-12-31'),COALESCE(s.valid_to,'9999-12-31'),
             COALESCE(p.valid_to,'9999-12-31')) AS DATETIME(6)) AS end_by,
       CAST(CONCAT('nbg.',LEFT(SHA2(CONCAT_WS('/',c.connection_id,c.generation,
            CONVERT(c.access_mode USING ascii) COLLATE ascii_bin,c.access_method,
            b.login_name,b.valid_from,IFNULL(b.valid_to,''),p.owner_person_id,p.id,t.id,
            m.id,m.valid_from,IFNULL(m.valid_to,''),terms.seq,terms.digest,own.instance_id,
            IFNULL(v.generation,0),IFNULL(v.scope_epoch,'')),256),60)) AS CHAR(64) CHARACTER SET ascii) AS issuer_lock,
       pr.provider_key
FROM readiness_connection c
JOIN readiness_selected sel ON sel.connection_id=c.connection_id AND sel.agent_id=c.agent_id
JOIN seat s ON s.id=c.seat_id AND s.is_active AND s.status='active'
JOIN provider pr ON pr.id=s.provider_id AND pr.provider_key IN ('grok','codex') AND pr.is_active
JOIN agent a ON a.id=c.agent_id AND a.seat_id=s.id AND a.is_active AND a.status='active'
JOIN task_agent_binding b ON b.agent_id=a.id
JOIN project_member m ON m.agent_id=a.id AND m.source='owner-manager-assignment'
  AND m.created_by='owner-console' AND BINARY m.source_ref=BINARY c.connection_id
  AND m.member_role<>'observer' AND m.is_active
JOIN project p ON p.id=m.project_id AND p.owner_person_id=m.owner_person_id AND p.owner_person_id=a.owner_person_id
  AND p.owner_person_id=s.owner_person_id
  AND p.status='active' AND p.is_active
JOIN task_agent_scope sc ON sc.agent_id=a.id
JOIN owner_thread t ON t.id=sc.thread_id AND t.owner_id=p.owner_person_id
LEFT JOIN owner_canonical_project_thread v ON t.project_id IS NULL AND v.thread_id=t.id AND v.project_id=p.id AND v.owner_id=p.owner_person_id
JOIN risk_console_binding own ON own.owner_id=p.owner_person_id
JOIN risk_console_latest terms ON BINARY terms.principal=BINARY own.principal AND terms.accepted=1
WHERE c.access_mode='subscription'
  AND ((pr.provider_key='grok' AND BINARY c.access_method='grok_device')
    OR (pr.provider_key='codex' AND BINARY c.access_method='chatgpt_device' AND BINARY b.login_name LIKE BINARY '%-codex'))
  AND (t.project_id=p.id OR v.generation IS NOT NULL)
  AND b.valid_from<=task_now() AND (b.valid_to IS NULL OR b.valid_to>task_now())
  AND m.valid_from<=task_now() AND (m.valid_to IS NULL OR m.valid_to>task_now())
  AND a.valid_from<=task_now() AND (a.valid_to IS NULL OR a.valid_to>task_now())
  AND s.valid_from<=task_now() AND (s.valid_to IS NULL OR s.valid_to>task_now())
  AND p.valid_from<=task_now() AND (p.valid_to IS NULL OR p.valid_to>task_now());

-- The recipient row is the one of the delivery's own provider (connection -> seat), so a Grok delivery reads exactly
-- the Grok recipient as before and a Codex delivery the Codex recipient.
CREATE OR REPLACE ALGORITHM=MERGE SQL SECURITY DEFINER VIEW bridge_grok_message AS
SELECT d.message_id,d.connection_id,d.route_key,d.offered_session,d.position_id,d.acknowledged_at,
       d.answered_at,d.answer,m.thread_id,m.body
FROM bridge_grok_delivery d JOIN owner_message m ON m.id=d.message_id AND m.draft_provider_id IS NULL
JOIN readiness_connection rc ON rc.connection_id=d.connection_id
JOIN seat st ON st.id=rc.seat_id
JOIN owner_message_recipient r ON r.message_id=m.id AND r.provider_id=st.provider_id
JOIN provider p ON p.id=r.provider_id AND p.provider_key IN ('grok','codex') AND p.is_active
WHERE BINARY d.source_sha=BINARY SHA2(m.body,256)
AND NOT EXISTS(SELECT 1 FROM owner_message_upload u WHERE u.message_id=m.id);

CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_bridge_history AS
 SELECT m.thread_id AS thread,m.id AS message,p.provider_key AS provider,g.connection_id,d.task_id,
 d.owner_decision AS digest,CASE WHEN d.answered_at IS NOT NULL THEN 'answered'
 WHEN d.acknowledged_at IS NOT NULL THEN 'bridge_received' ELSE 'bridge_queued' END AS state,d.answer AS reply
 FROM owner_console_messages m JOIN bridge_manual_delivery d ON d.message_id=m.id AND d.owner_decision IS NOT NULL
 JOIN bridge_work_session g ON g.session_id=d.session_id AND g.thread_id=m.thread_id
 JOIN manager_pair_target target ON target.message_id=m.id AND target.connection_id=g.connection_id
 JOIN provider p ON p.id=target.provider_id
 UNION ALL
 SELECT m.thread_id,m.id,COALESCE(hp.provider_key,'grok'),d.connection_id,NULL,d.consent_digest,
        CASE WHEN d.answered_at IS NOT NULL THEN 'answered' WHEN d.acknowledged_at IS NOT NULL
             THEN 'bridge_received' ELSE 'bridge_queued' END,d.answer
 FROM owner_console_messages m JOIN bridge_grok_delivery d ON d.message_id=m.id
 LEFT JOIN readiness_connection hc ON hc.connection_id=d.connection_id
 LEFT JOIN seat hs ON hs.id=hc.seat_id
 LEFT JOIN provider hp ON hp.id=hs.provider_id;

-- grok_bridge_ready keeps its name (the console reads it) and now also marks a Codex member with a bridge row.
-- Same three branches as 0084 (project and first thread, personal manager threads, canonical manager).
-- Fourth branch (R6a-CX): in the canonical thread of a clean install (project_id NULL) the bridged manager is a member
-- through its bridge row alone. That row already proves the selection, the active agent and seat, the console's project
-- membership, binding and task scope, the canonical thread of the same project and accepted terms. No manager_pair_scope
-- (the opt-in export to the pair route) is created or needed; a manager already listed by the canonical branch is not
-- repeated, so a recipient always counts once.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_thread_members AS
    SELECT t.id AS thread_id,p.provider_key,p.display_name,
           p.provider_key IN ('grok','codex') AND (SELECT COUNT(*) FROM bridge_grok_launch a
               WHERE a.thread_id=t.id AND a.provider_id=p.id)=1 AS grok_bridge_ready
    FROM owner_thread t JOIN owner_console_threads allowed ON allowed.id=t.id
    JOIN owner_setup_commits c ON c.revision=(SELECT MAX(revision) FROM owner_setup_commits)
    JOIN owner_setup_members m ON m.start_revision=c.start_revision
    JOIN provider p ON p.id=m.provider_id AND p.is_active=1
    WHERE (t.thread_key='first' AND t.project_id IS NULL) OR EXISTS (
        SELECT 1 FROM owner_project_manager_members pm WHERE pm.thread_id=t.id AND pm.provider_id=p.id
    )
 UNION ALL SELECT e.thread_id,e.provider_key,p.display_name,
           p.provider_key IN ('grok','codex') AND (SELECT COUNT(*) FROM bridge_grok_launch a
               WHERE a.thread_id=e.thread_id AND a.provider_id=p.id)=1
    FROM owner_manager_thread_live e JOIN provider p ON p.provider_key=e.provider_key
 UNION ALL SELECT n.thread,n.provider_key,n.display_name,
           n.provider_key IN ('grok','codex') AND (SELECT COUNT(*) FROM bridge_grok_launch a
               WHERE a.thread_id=n.thread AND a.provider_id=n.provider_id)=1
    FROM canonical_unique_manager n
 UNION ALL SELECT a.thread_id,p.provider_key,p.display_name,1
    FROM bridge_grok_launch a JOIN owner_thread t ON t.id=a.thread_id AND t.project_id IS NULL AND t.thread_key<>'first'
    JOIN owner_console_threads allowed ON allowed.id=t.id
    JOIN provider p ON p.id=a.provider_id AND p.is_active
    WHERE NOT EXISTS(SELECT 1 FROM canonical_unique_manager n WHERE n.thread=a.thread_id AND n.provider_id=a.provider_id)
      AND (SELECT COUNT(*) FROM bridge_grok_launch o WHERE o.thread_id=a.thread_id AND o.provider_id=a.provider_id)=1;

DELIMITER //
-- owner_codex_bridge_bind(expected_cid): the Codex counterpart of owner_grok_bridge_bind (0086, unchanged).
-- The console calls it right after a Codex chatgpt_device selection exists; the binding is "<holder>-codex" for the
-- holder recorded in bridge_grok_holder. Results: bound | conflict | holder_missing | thread_missing.
CREATE OR REPLACE PROCEDURE owner_codex_bridge_bind(IN expected_cid CHAR(36))
SQL SECURITY DEFINER MODIFIES SQL DATA
guard: BEGIN
 DECLARE setup_lock TINYINT;
 DECLARE aid,proj,own,other BIGINT UNSIGNED DEFAULT NULL;
 DECLARE th INT UNSIGNED DEFAULT NULL;
 DECLARE cid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
 DECLARE holder VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 SET SESSION timestamp=DEFAULT; SET SESSION time_zone=DEFAULT;
 START TRANSACTION;
 SELECT singleton INTO setup_lock FROM owner_setup_lock WHERE singleton=1 FOR UPDATE;
 SELECT c.agent_id,c.connection_id INTO aid,cid
 FROM readiness_selected s JOIN readiness_connection c ON c.connection_id=s.connection_id AND c.agent_id=s.agent_id
 JOIN readiness_personal_slot slot ON slot.agent_id=c.agent_id AND slot.app_id=c.app_id
 JOIN provider p ON p.id=slot.provider_id AND BINARY p.provider_key='codex'
 WHERE c.access_mode='subscription' AND BINARY c.access_method='chatgpt_device'
 AND BINARY CONCAT(c.reporter,'@localhost')=BINARY USER()
 LIMIT 1 FOR UPDATE;
 IF expected_cid IS NULL OR cid IS NULL OR NOT (BINARY cid=BINARY expected_cid) THEN
   COMMIT; SELECT 'conflict' AS result; LEAVE guard;
 END IF;
 SELECT CONCAT(LEFT(login_name,CHAR_LENGTH(login_name)-5),'-codex') INTO holder FROM bridge_grok_holder WHERE singleton=1;
 IF holder IS NULL THEN COMMIT; SELECT 'holder_missing' AS result; LEAVE guard; END IF;
 SELECT v.thread_id,p.id,p.owner_person_id INTO th,proj,own
 FROM agent a JOIN owner_canonical_project_thread v ON v.owner_id=a.owner_person_id
 JOIN owner_thread t ON t.id=v.thread_id AND t.owner_id=v.owner_id AND t.project_id IS NULL
 JOIN project p ON p.id=v.project_id AND p.owner_person_id=v.owner_id AND p.status='active' AND p.is_active
 WHERE a.id=aid LIMIT 1;
 IF th IS NULL THEN COMMIT; SELECT 'thread_missing' AS result; LEAVE guard; END IF;
 UPDATE project_member SET valid_to=task_now()
 WHERE project_id=proj AND agent_id=aid AND source='owner-manager-assignment' AND created_by='owner-console'
 AND BINARY source_ref<>BINARY cid AND is_active AND (valid_to IS NULL OR valid_to>task_now());
 IF NOT EXISTS(SELECT 1 FROM project_member WHERE project_id=proj AND agent_id=aid AND source='owner-manager-assignment'
     AND created_by='owner-console' AND BINARY source_ref=BINARY cid AND member_role<>'observer' AND is_active
     AND valid_from<=task_now() AND (valid_to IS NULL OR valid_to>task_now())) THEN
   INSERT INTO project_member(project_id,agent_id,member_role,source,source_ref,owner_person_id,is_active,valid_from,created_by)
   VALUES(proj,aid,'reviewer','owner-manager-assignment',cid,own,1,task_now(),'owner-console');
 END IF;
 SELECT agent_id INTO other FROM task_agent_binding WHERE BINARY login_name=BINARY holder FOR UPDATE;
 IF other IS NOT NULL AND other<>aid THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='login_bound_to_another_agent'; END IF;
 INSERT INTO task_agent_binding(login_name,agent_id,wake_channel,valid_from) VALUES(holder,aid,NULL,task_now())
  ON DUPLICATE KEY UPDATE valid_from=IF(valid_to IS NULL OR valid_to>task_now(),valid_from,task_now()),valid_to=NULL;
 INSERT IGNORE INTO task_agent_scope(agent_id,thread_id) VALUES(aid,th);
 IF (SELECT COUNT(*) FROM bridge_grok_launch WHERE BINARY login_name=BINARY holder AND BINARY connection_id=BINARY cid AND thread_id=th)<>1
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='launch_row_missing'; END IF;
 COMMIT;
 SELECT 'bound' AS result;
END//

-- As in 0086; a Codex holder "<name>-codex" matches the holder row "<name>-grok". Grok answers are unchanged.
CREATE OR REPLACE PROCEDURE bridge_grok_context(IN holder VARCHAR(80),IN cid CHAR(36),IN th INT UNSIGNED)
SQL SECURITY DEFINER READS SQL DATA
BEGIN
 DECLARE want VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
 SET SESSION timestamp=DEFAULT; SET SESSION time_zone=DEFAULT;
 IF NOT (BINARY mcp_socket_login()<=>BINARY 'nexus-grok-bridge-registrar')
 OR NOT bridge_minimal_principal('nexus-grok-bridge-registrar')
 OR (cid IS NULL)<>(th IS NULL)
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bridge_unavailable'; END IF;
 IF cid IS NOT NULL THEN
   SELECT a.generation,a.owner_id,a.project_id,a.agent_id,a.access_mode
   FROM bridge_grok_launch a
   WHERE BINARY a.login_name=BINARY holder AND BINARY a.connection_id=BINARY cid AND a.thread_id=th
   LIMIT 2;
 ELSE
   SELECT IF(BINARY holder LIKE BINARY '%-codex',CONCAT(LEFT(login_name,CHAR_LENGTH(login_name)-5),'-codex'),login_name)
   INTO want FROM bridge_grok_holder WHERE singleton=1;
   IF want IS NULL OR NOT (BINARY want=BINARY holder)
   THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='holder_mismatch'; END IF;
   SELECT a.generation,a.owner_id,a.project_id,a.agent_id,a.access_mode,a.connection_id,a.thread_id
   FROM bridge_grok_launch a JOIN owner_canonical_project_thread v ON v.thread_id=a.thread_id AND v.project_id=a.project_id
   WHERE BINARY a.login_name=BINARY holder
   LIMIT 2;
 END IF;
END//
DELIMITER ;

GRANT EXECUTE ON PROCEDURE nexus.owner_codex_bridge_bind TO nexus_owner_console;
