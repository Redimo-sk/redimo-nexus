-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Pending append-only task-book migration. Roll out after existing writers are quiescent.
-- A message reference grants workflow visibility only. Reviewed exports use their own consent path.
USE nexus;
DELIMITER //
CREATE OR REPLACE PROCEDURE agent_task_inbox()
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 CALL task_agent_identity(me,trust);
 SELECT t.id AS task_id,t.thread_id,IF(t.message_id IS NULL,t.title,NULL) AS title,t.state,t.priority,t.row_version,t.lease_epoch,t.lease_expires_at,t.due_at,
   IF(t.state='in_review','reviewer','worker') AS role
 FROM task t JOIN task_agent_scope s ON s.thread_id=t.thread_id AND s.agent_id=me
 WHERE ((t.assigned_agent_id=me AND t.state IN ('assigned','notified','claimed','in_progress') AND task_recipient_allows(t.id,me))
    OR (t.state='in_review' AND (t.reviewer_agent_id=me OR (t.reviewer_agent_id IS NULL AND NOT (t.assigned_agent_id<=>me)))
        AND task_recipient_visible(t.id,me)))
 ORDER BY t.priority,t.id;
END//

CREATE OR REPLACE PROCEDURE agent_task_read(IN tid BIGINT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 CALL task_agent_identity(me,trust);
 IF NOT EXISTS (SELECT 1 FROM task t JOIN task_agent_scope s ON s.thread_id=t.thread_id AND s.agent_id=me
     WHERE t.id=tid AND (t.assigned_agent_id=me OR t.reviewer_agent_id=me OR t.state='in_review'))
    OR NOT IF((SELECT assigned_agent_id FROM task WHERE id=tid)<=>me,task_recipient_allows(tid,me),task_recipient_visible(tid,me)) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable';
 END IF;
 SELECT t.id AS task_id,t.thread_id,IF(t.message_id IS NULL,t.title,NULL) AS title,
   IF(t.message_id IS NULL,t.description,NULL) AS description,NULL AS message_body,t.state,t.priority,t.row_version,
   t.lease_epoch,t.review_required,t.has_side_effects,IF(t.message_id IS NULL,t.evidence_ref,NULL) AS evidence_ref,t.due_at
 FROM task t WHERE t.id=tid;
END//

DELIMITER ;

-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Apply after the pinned task book and the agent metadata projection, with writers fenced.
-- NULL preserves unknown provenance on existing rows. No historical title is rewritten.
-- Explicit standalone tasks stay visible to their authorized local assignees. Assignment
-- grants no provider export. Independent sensitivity labels for standalone text are out of scope.
-- An old manual title matching the legacy first-line rule is indistinguishable from a copy.
-- Its stored title and original chat survive; only the owner list substitutes a neutral label.
-- On a system older than unit 0031 with pending shadow work, that pinned unit runs its
-- own importer first. Fence the historical upgrade and review its stored titles separately.
-- Re-running unit 0031 reinstalls its procedures: reapply both reviewed addenda before serving.
USE nexus;
ALTER TABLE task ADD COLUMN IF NOT EXISTS title_source ENUM('explicit','automatic') NULL;
DELIMITER //
CREATE OR REPLACE PROCEDURE owner_task_create(IN rid CHAR(36),IN scope_id INT UNSIGNED,IN msg BIGINT UNSIGNED,
 IN title_in VARCHAR(200),IN assignee VARCHAR(120),IN review BOOL,IN effects BOOL)
SQL SECURITY DEFINER
BEGIN
 DECLARE tid BIGINT UNSIGNED;
 DECLARE existed BOOL;
 DECLARE found_thread INT UNSIGNED;
 DECLARE found_msg BIGINT UNSIGNED;
 DECLARE heading VARCHAR(200);
 DECLARE aid BIGINT UNSIGNED;
 DECLARE prior_task BIGINT UNSIGNED;
 DECLARE rkey VARCHAR(160);
 DECLARE msg_rid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 IF NOT task_valid_uuid(rid) OR review IS NULL OR effects IS NULL OR (msg IS NULL AND title_in IS NULL) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 -- The message lock comes before the first plain read: a repeat that waited for it then reads a
 -- snapshot that already holds the earlier request. Without a message the thread row is that
 -- lock: concurrent inserts of one unique task key could otherwise deadlock.
 IF msg IS NOT NULL THEN
   SELECT m.id,m.request_id INTO found_msg,msg_rid FROM owner_message m WHERE m.id=msg AND m.thread_id=scope_id FOR UPDATE;
 ELSE
   SELECT COUNT(*) INTO found_thread FROM owner_thread WHERE id=scope_id FOR UPDATE;
 END IF;
 -- A locking read on a base row does not establish visibility in the owner view.
 SET found_thread=(SELECT t.id FROM owner_console_threads t WHERE t.id=scope_id);
 IF found_thread IS NULL OR (msg IS NOT NULL AND found_msg IS NULL) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable';
 END IF;
 -- The request id of another owner message is never accepted, with or without a title.
 IF EXISTS (SELECT 1 FROM owner_message m WHERE m.request_id=rid AND NOT (m.id<=>msg)) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
 END IF;
 SET heading=COALESCE(NULLIF(TRIM(title_in),''),CONCAT('Task for message ',msg));
 SET rkey=CONCAT('owner:',rid);
 SET prior_task=(SELECT task_id FROM task_request WHERE idempotency_key=rkey);
 IF prior_task IS NOT NULL THEN
   IF NOT EXISTS (SELECT 1 FROM task t WHERE t.id=prior_task AND t.thread_id=scope_id AND t.message_id<=>msg
     AND CASE
       WHEN msg IS NULL THEN BINARY t.title=BINARY heading
       WHEN NULLIF(TRIM(title_in),'') IS NOT NULL THEN
         (t.title_source IS NULL OR t.title_source='explicit') AND BINARY t.title=BINARY heading
       WHEN t.title_source IS NULL THEN EXISTS (
         SELECT 1 FROM owner_message m WHERE m.id=msg AND m.thread_id=scope_id
           AND BINARY t.title=BINARY TRIM(LEFT(TRIM(SUBSTRING_INDEX(TRIM(m.body),CHAR(10),1)),200)))
       ELSE t.title_source='automatic'
     END) THEN
     SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
   END IF;
   CALL task_replay(rkey,'create',prior_task,'owner',existed);
 -- A new automatic task set for a message is keyed by that message's own request id: another
 -- id would found a second set. A task with the owner's own title may use a new id.
 ELSEIF msg IS NOT NULL AND NULLIF(TRIM(title_in),'') IS NULL AND NOT (BINARY msg_rid=BINARY rid) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
 ELSEIF task_message_addressed(msg) THEN
   CALL task_create_addressed(rkey,scope_id,msg,heading,assignee,review,effects);
 ELSE
   CALL task_create_row(rkey,scope_id,msg,heading,NULL,'owner','owner',NULL,'D3',review,effects,'P2',tid,existed);
   IF existed THEN
     CALL task_replay(rkey,'create',tid,'owner',existed);
   ELSE
     CALL task_try_ready(tid,rkey);
     IF assignee IS NOT NULL THEN
       SET aid=(SELECT id FROM agent WHERE BINARY agent_key=BINARY assignee);
       IF aid IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable'; END IF;
       CALL task_assign_to(tid,aid,rkey,'owner');
     END IF;
     CALL task_record_request(rkey,'create',tid,'owner');
   END IF;
 END IF;
 IF prior_task IS NULL AND msg IS NOT NULL THEN
   UPDATE task t JOIN task_request r ON r.task_id=t.id
     SET t.title_source=IF(NULLIF(TRIM(title_in),'') IS NULL,'automatic','explicit')
     WHERE t.message_id=msg AND (r.idempotency_key=rkey OR r.idempotency_key LIKE CONCAT(rkey,':%'));
 END IF;
 COMMIT;
 CALL task_result_set(rkey);
END//

CREATE OR REPLACE PROCEDURE task_book_import_m3()
SQL SECURITY DEFINER
BEGIN
 DECLARE tid BIGINT UNSIGNED;
 DECLARE src BIGINT UNSIGNED;
 DECLARE ev BIGINT UNSIGNED;
 DECLARE target VARCHAR(20);
 DECLARE rid CHAR(36);
 DECLARE msg,pid BIGINT UNSIGNED;
 DECLARE addressed BOOL;
 DECLARE ikey VARCHAR(160);
 DECLARE repaired INT UNSIGNED;
 DECLARE last_src BIGINT UNSIGNED DEFAULT 0;
 -- Held shadow tasks were never delivered: they wait for the owner's decision. A message
 -- addressed to named providers gives one task per provider. A thread-only lease never proved
 -- delivery to such a provider, so its report is kept as evidence and the owner decides.
 shadow: LOOP
   SET src=(SELECT MIN(m.id) FROM m3_task m JOIN owner_message o ON o.id=m.message_id WHERE m.id>last_src);
   IF src IS NULL THEN LEAVE shadow; END IF;
   SET last_src=src;
   SET msg=(SELECT message_id FROM m3_task WHERE id=src);
   SET addressed=task_message_addressed(msg);
   SET target=(SELECT CASE WHEN state='reported' AND NOT addressed THEN 'done'
     WHEN state IN ('effect_started','uncertain') THEN 'unknown_result' ELSE 'waiting_human' END FROM m3_task WHERE id=src);
   SET pid=IF(addressed,task_next_recipient(msg,0),NULL);
   recipients: LOOP
     SET ikey=CONCAT('import:m3:',src,IF(pid IS NULL,'',CONCAT(':',pid)));
     IF NOT EXISTS (SELECT 1 FROM task WHERE idempotency_key=ikey) THEN
       INSERT INTO task(idempotency_key,title,title_source,thread_id,message_id,origin,created_by_ref,state,required_trust_level,
         has_side_effects,evidence_ref,lease_epoch,legacy_source,legacy_id,recipient_provider_id,created_at,updated_at)
       SELECT ikey,CONCAT('Task for message ',m.message_id),'automatic',
         m.thread_id,m.message_id,'import','import',target,'D3',TRUE,
         IF(m.evidence_sha256 IS NULL,NULL,CONCAT('sha256:',m.evidence_sha256)),m.lease_epoch,'m3_task',CAST(m.id AS CHAR),pid,
         task_now(),task_now()
       FROM m3_task m WHERE m.id=src;
       SET tid=LAST_INSERT_ID();
       CALL task_append_event(tid,'imported',NULL,target,'import','import',NULL,ikey,
         CONCAT('{"m3_task_id":',src,IF(pid IS NULL,'',CONCAT(',"provider_id":',pid)),'}'),ev);
     END IF;
     IF pid IS NOT NULL THEN SET pid=task_next_recipient(msg,pid); END IF;
     IF pid IS NULL THEN LEAVE recipients; END IF;
   END LOOP;
 END LOOP;
 -- First-plan attempts: the latest attempt per (thread, provider).
 SET last_src=0;
 plans: LOOP
   SET rid=(SELECT a.request_id FROM owner_migration_attempt a
     WHERE NOT EXISTS (SELECT 1 FROM task t WHERE t.legacy_source='owner_migration_plan' AND t.legacy_id=CONCAT(a.thread_id,':',a.provider_id))
     -- A plan whose mirror failed is repaired as a regular task by task_plan_reconcile_run.
     AND NOT EXISTS (SELECT 1 FROM task_mirror_failure f WHERE f.thread_id=a.thread_id AND f.provider_id=a.provider_id)
     -- So is a plan with queued events: the processor mirrors it as a regular task.
     AND NOT EXISTS (SELECT 1 FROM task_mirror_event q WHERE q.thread_id=a.thread_id AND q.provider_id=a.provider_id)
     AND a.attempt_no=(SELECT MAX(b.attempt_no) FROM owner_migration_attempt b WHERE b.thread_id=a.thread_id AND b.provider_id=a.provider_id)
     ORDER BY a.thread_id,a.provider_id LIMIT 1);
   IF rid IS NULL THEN LEAVE plans; END IF;
   SET target=(SELECT CASE status WHEN 'answered' THEN 'done' WHEN 'not_sent' THEN 'ready' ELSE 'unknown_result' END
     FROM owner_migration_attempt WHERE request_id=rid);
   INSERT INTO task(idempotency_key,title,thread_id,origin,created_by_ref,state,priority,required_trust_level,max_attempts,
     attempt_no,has_side_effects,evidence_ref,legacy_source,legacy_id,created_at,updated_at)
   SELECT CONCAT('plan:',a.request_id),'Pripraviť plán migrácie existujúceho ekosystému do Redimo Nexus.',a.thread_id,'import','import',
     target,'P1','D3',20,LEAST(a.attempt_no,20),TRUE,IF(a.status='answered',CONCAT('sha256:',SHA2(a.reply,256)),NULL),
     'owner_migration_plan',CONCAT(a.thread_id,':',a.provider_id),task_now(),task_now()
   FROM owner_migration_attempt a WHERE a.request_id=rid;
   SET tid=LAST_INSERT_ID();
   CALL task_append_event(tid,'imported',NULL,target,'import','import',NULL,CONCAT('import:plan:',rid),NULL,ev);
 END LOOP;
 -- The queue, then plans whose mirror failed or lags behind their latest attempt.
 CALL task_plan_reconcile_run(repaired);
END//
DELIMITER ;

CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_task_book AS
 SELECT t.id AS task_id,t.thread_id,t.message_id,
   CASE WHEN t.message_id IS NOT NULL AND t.title_source IS NULL AND
       (t.legacy_source='m3_task' OR m.id IS NULL OR
        BINARY t.title=BINARY TRIM(LEFT(TRIM(SUBSTRING_INDEX(TRIM(m.body),CHAR(10),1)),200)))
     THEN CONCAT('Task for message ',t.message_id) ELSE t.title END AS title,t.origin,t.state,t.priority,a.agent_key AS assigned_agent,
   t.attempt_no,t.max_attempts,t.row_version,t.lease_expires_at,t.review_required,t.has_side_effects,t.evidence_ref,
   t.limit_reset_at,t.due_at,t.created_at,t.updated_at
 FROM task t JOIN owner_console_threads s ON s.id=t.thread_id LEFT JOIN owner_message m ON m.id=t.message_id AND m.thread_id=t.thread_id LEFT JOIN agent a ON a.id=t.assigned_agent_id;
