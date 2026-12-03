-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Task book: tasks, append-only chained events, numbered leases, dependencies,
-- a transactional wake outbox and one delivery row per attempt.
-- An expand unit of schema-migrations.json, applied by nexus_migrate.py on a clean
-- installation and on upgrade. Safe to apply again; existing rows are kept.
-- Every state change goes through task_move (one writer). The transition table
-- below is the only list of permitted changes. No client role receives a table
-- privilege; agents, the owner console and the core dispatcher only EXECUTE
-- procedures that are granted to them explicitly.
USE nexus;

CREATE TABLE IF NOT EXISTS task_state_transition (
 from_state VARCHAR(20) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 to_state VARCHAR(20) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 actor_type ENUM('core','agent','owner','reviewer','creator') CHARACTER SET ascii NOT NULL,
 rule_note VARCHAR(200) CHARACTER SET ascii NOT NULL,
 PRIMARY KEY(from_state,to_state,actor_type)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS task (
 id BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
 idempotency_key VARCHAR(160) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
 title VARCHAR(200) NOT NULL,
 description TEXT NULL,
 thread_id INT UNSIGNED NOT NULL REFERENCES owner_thread(id),
 message_id BIGINT UNSIGNED NULL REFERENCES owner_message(id),
 project_id BIGINT UNSIGNED NULL REFERENCES project(id),
 parent_task_id BIGINT UNSIGNED NULL REFERENCES task(id),
 origin ENUM('owner','manager','agent','schedule','import') CHARACTER SET ascii NOT NULL,
 created_by_ref VARCHAR(160) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 created_by_agent_id BIGINT UNSIGNED NULL REFERENCES agent(id),
 state ENUM('new','ready','waiting_human','waiting_limit','assigned','notified','claimed','in_progress',
   'submitted','in_review','done','failed','unknown_result','cancelled') CHARACTER SET ascii NOT NULL DEFAULT 'new',
 priority ENUM('P0','P1','P2','P3') CHARACTER SET ascii NOT NULL DEFAULT 'P2',
 required_capability VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NULL,
 required_trust_level CHAR(2) CHARACTER SET ascii NOT NULL DEFAULT 'D2',
 assigned_agent_id BIGINT UNSIGNED NULL REFERENCES agent(id),
 reviewer_agent_id BIGINT UNSIGNED NULL REFERENCES agent(id),
 lease_login VARCHAR(160) CHARACTER SET ascii COLLATE ascii_bin NULL,
 lease_session CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL,
 lease_epoch BIGINT UNSIGNED NOT NULL DEFAULT 0,
 lease_expires_at DATETIME(6) NULL,
 heartbeat_at DATETIME(6) NULL,
 attempt_no INT UNSIGNED NOT NULL DEFAULT 0,
 max_attempts INT UNSIGNED NOT NULL DEFAULT 3,
 next_attempt_at DATETIME(6) NULL,
 limit_reset_at DATETIME(6) NULL,
 review_required BOOL NOT NULL DEFAULT FALSE,
 author_model_family VARCHAR(32) CHARACTER SET ascii NULL,
 has_side_effects BOOL NOT NULL DEFAULT FALSE,
 evidence_ref VARCHAR(255) CHARACTER SET ascii COLLATE ascii_bin NULL,
 knowledge_ref VARCHAR(255) CHARACTER SET ascii COLLATE ascii_bin NULL,
 due_at DATETIME(6) NULL,
 row_version BIGINT UNSIGNED NOT NULL DEFAULT 1,
 legacy_source VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin NULL,
 legacy_id VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL,
 recipient_provider_id BIGINT UNSIGNED NULL REFERENCES provider(id),
 created_at DATETIME(6) NOT NULL,
 updated_at DATETIME(6) NOT NULL,
 KEY ix_task_state (state,next_attempt_at),
 KEY ix_task_lease (state,lease_expires_at),
 KEY ix_task_agent (assigned_agent_id,state),
 KEY ix_task_legacy (legacy_source,legacy_id),
 CONSTRAINT ck_task_trust CHECK (required_trust_level IN ('D1','D2','D3')),
 CONSTRAINT ck_task_attempts CHECK (max_attempts BETWEEN 1 AND 20),
 CONSTRAINT ck_task_title CHECK (CHAR_LENGTH(TRIM(title)) BETWEEN 1 AND 200)
) ENGINE=InnoDB;
-- A message addressed to named providers gives one task per provider; this is that provider.
ALTER TABLE task ADD COLUMN IF NOT EXISTS recipient_provider_id BIGINT UNSIGNED NULL REFERENCES provider(id) AFTER legacy_id;

-- Append only: the first-plan mirror queue. The onboarding triggers write exactly one row here
-- and nothing else; task_plan_reconcile mirrors it into the book later. Deliberately no unique
-- key and no foreign key besides the auto-increment primary key: an insert never waits for, or
-- conflicts with, another row. The processor reads this table only with consistent
-- (non-locking) reads and keeps its progress in task_mirror_applied.
CREATE TABLE IF NOT EXISTS task_mirror_event (
 id BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
 queued_at DATETIME(6) NOT NULL,
 thread_id INT UNSIGNED NOT NULL,
 provider_id BIGINT UNSIGNED NOT NULL,
 request_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 attempt_status VARCHAR(16) CHARACTER SET ascii NOT NULL,
 reply_sha256 CHAR(64) CHARACTER SET ascii NULL,
 is_new_attempt BOOL NOT NULL
) ENGINE=InnoDB;
-- The processor's own progress: one row per queue event it has handled.
CREATE TABLE IF NOT EXISTS task_mirror_applied (
 event_id BIGINT UNSIGNED PRIMARY KEY,
 applied_at DATETIME(6) NOT NULL,
 outcome ENUM('mirrored','skipped','failed') CHARACTER SET ascii NOT NULL
) ENGINE=InnoDB;
-- One row on which processors serialise; the onboarding writer never touches it.
CREATE TABLE IF NOT EXISTS task_mirror_processor (
 id TINYINT UNSIGNED PRIMARY KEY,
 CONSTRAINT ck_task_mirror_processor CHECK (id=1)
) ENGINE=InnoDB;
INSERT IGNORE INTO task_mirror_processor(id) VALUES(1);
-- Append only: a first-plan mirror or queue write that failed. The onboarding write itself
-- proceeds; task_plan_reconcile repairs the mirror from the latest attempt.
CREATE TABLE IF NOT EXISTS task_mirror_failure (
 id BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
 failed_at DATETIME(6) NOT NULL,
 thread_id INT UNSIGNED NOT NULL,
 provider_id BIGINT UNSIGNED NOT NULL,
 request_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 attempt_status VARCHAR(16) CHARACTER SET ascii NOT NULL,
 error_code VARCHAR(64) CHARACTER SET ascii NOT NULL,
 KEY ix_task_mirror_failure_plan (thread_id,provider_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS task_event (
 id BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
 task_id BIGINT UNSIGNED NOT NULL REFERENCES task(id),
 seq BIGINT UNSIGNED NOT NULL,
 event_type VARCHAR(32) CHARACTER SET ascii NOT NULL,
 from_state VARCHAR(20) CHARACTER SET ascii NULL,
 to_state VARCHAR(20) CHARACTER SET ascii NOT NULL,
 actor_type ENUM('core','agent','owner','reviewer','creator','import') CHARACTER SET ascii NOT NULL,
 actor_ref VARCHAR(160) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 agent_id BIGINT UNSIGNED NULL,
 idempotency_key VARCHAR(200) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
 payload_json VARCHAR(1000) CHARACTER SET ascii NULL,
 row_version BIGINT UNSIGNED NOT NULL,
 lease_epoch BIGINT UNSIGNED NOT NULL,
 occurred_at DATETIME(6) NOT NULL,
 prev_hash CHAR(64) CHARACTER SET ascii NULL,
 hash CHAR(64) CHARACTER SET ascii NOT NULL,
 UNIQUE KEY uq_task_event_seq (task_id,seq),
 CONSTRAINT ck_task_event_payload CHECK (payload_json IS NULL OR JSON_VALID(payload_json))
) ENGINE=InnoDB;

-- One row per accepted request: a repeated idempotency key returns this result.
CREATE TABLE IF NOT EXISTS task_request (
 idempotency_key VARCHAR(160) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
 operation VARCHAR(32) CHARACTER SET ascii NOT NULL,
 task_id BIGINT UNSIGNED NOT NULL REFERENCES task(id),
 actor_ref VARCHAR(160) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 result_state VARCHAR(20) CHARACTER SET ascii NOT NULL,
 result_version BIGINT UNSIGNED NOT NULL,
 result_epoch BIGINT UNSIGNED NOT NULL,
 result_expires_at DATETIME(6) NULL,
 created_at DATETIME(6) NOT NULL
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS task_assignment (
 id BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
 task_id BIGINT UNSIGNED NOT NULL REFERENCES task(id),
 attempt_no INT UNSIGNED NOT NULL,
 agent_id BIGINT UNSIGNED NULL REFERENCES agent(id),
 lease_epoch BIGINT UNSIGNED NULL,
 login_name VARCHAR(160) CHARACTER SET ascii COLLATE ascii_bin NULL,
 session_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL,
 assigned_at DATETIME(6) NOT NULL,
 claimed_at DATETIME(6) NULL,
 released_at DATETIME(6) NULL,
 release_reason VARCHAR(40) CHARACTER SET ascii NULL,
 reason_json VARCHAR(1000) CHARACTER SET ascii NULL,
 UNIQUE KEY uq_task_assignment_epoch (task_id,lease_epoch),
 KEY ix_task_assignment_open (task_id,released_at),
 CONSTRAINT ck_task_assignment_reason CHECK (reason_json IS NULL OR JSON_VALID(reason_json))
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS task_dependency (
 task_id BIGINT UNSIGNED NOT NULL REFERENCES task(id),
 depends_on_task_id BIGINT UNSIGNED NOT NULL REFERENCES task(id),
 kind ENUM('hard','soft') CHARACTER SET ascii NOT NULL,
 created_at DATETIME(6) NOT NULL,
 PRIMARY KEY(task_id,depends_on_task_id),
 KEY ix_task_dependency_reverse (depends_on_task_id),
 CONSTRAINT ck_task_dependency_self CHECK (task_id<>depends_on_task_id)
) ENGINE=InnoDB;

-- Explicit, administrative bindings. A SQL login without a binding row has no task access,
-- even if it was granted EXECUTE on the agent procedures.
CREATE TABLE IF NOT EXISTS task_agent_binding (
 login_name VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
 agent_id BIGINT UNSIGNED NOT NULL REFERENCES agent(id),
 wake_channel VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin NULL,
 valid_from DATETIME(6) NOT NULL,
 valid_to DATETIME(6) NULL,
 KEY ix_task_binding_agent (agent_id),
 CONSTRAINT ck_task_binding_login CHECK (login_name REGEXP '^[a-zA-Z0-9_-]{1,80}$'),
 CONSTRAINT ck_task_binding_channel CHECK (wake_channel IS NULL OR wake_channel REGEXP '^[a-z0-9_-]{1,40}$')
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS task_agent_scope (
 agent_id BIGINT UNSIGNED NOT NULL REFERENCES agent(id),
 thread_id INT UNSIGNED NOT NULL REFERENCES owner_thread(id),
 PRIMARY KEY(agent_id,thread_id)
) ENGINE=InnoDB;

-- The payload carries numbers only; the agent fetches content through its own procedures.
CREATE TABLE IF NOT EXISTS task_outbox (
 id BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
 event_id BIGINT UNSIGNED NOT NULL REFERENCES task_event(id),
 task_id BIGINT UNSIGNED NOT NULL REFERENCES task(id),
 task_attempt_no INT UNSIGNED NOT NULL,
 kind ENUM('wake','notify_owner','reconcile') CHARACTER SET ascii NOT NULL,
 target_type ENUM('agent','owner') CHARACTER SET ascii NOT NULL,
 target_ref BIGINT UNSIGNED NOT NULL,
 channel VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 idempotency_key VARCHAR(190) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
 payload_json VARCHAR(255) CHARACTER SET ascii NOT NULL,
 state ENUM('pending','in_flight','sent','delivered','unknown_result','failed','undeliverable') CHARACTER SET ascii NOT NULL DEFAULT 'pending',
 attempts INT UNSIGNED NOT NULL DEFAULT 0,
 unknown_repeats INT UNSIGNED NOT NULL DEFAULT 0,
 next_attempt_at DATETIME(6) NOT NULL,
 locked_until DATETIME(6) NULL,
 claimed_at DATETIME(6) NULL,
 created_at DATETIME(6) NOT NULL,
 updated_at DATETIME(6) NOT NULL,
 KEY ix_task_outbox_due (state,next_attempt_at),
 CONSTRAINT ck_task_outbox_numbers CHECK (payload_json REGEXP '^[{]"task_id":[0-9]+(,"[a-z_]+":[0-9]+)*[}]$'),
 CONSTRAINT ck_task_outbox_attempts CHECK (attempts<=5 AND unknown_repeats<=1)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS task_delivery (
 id BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
 outbox_id BIGINT UNSIGNED NOT NULL REFERENCES task_outbox(id),
 attempt_no INT UNSIGNED NOT NULL,
 started_at DATETIME(6) NOT NULL,
 finished_at DATETIME(6) NOT NULL,
 result ENUM('delivered','rejected','timeout','unknown','error') CHARACTER SET ascii NOT NULL,
 channel_receipt_ref VARCHAR(190) CHARACTER SET ascii COLLATE ascii_bin NULL,
 error_code VARCHAR(64) CHARACTER SET ascii NULL,
 UNIQUE KEY uq_task_delivery_attempt (outbox_id,attempt_no)
) ENGINE=InnoDB;

-- A.4.2, every row. Kept in one table so code and tests read the same list.
INSERT INTO task_state_transition(from_state,to_state,actor_type,rule_note) VALUES
 ('new','ready','core','hard dependencies are done'),
 ('new','waiting_human','core','a human decision is required'),
 ('ready','waiting_human','core','a human decision is required or only a manual seat fits'),
 ('ready','assigned','core','a seat was selected'),
 ('ready','waiting_limit','core','no permitted seat has a free limit'),
 ('assigned','notified','core','wake delivery confirmed'),
 ('assigned','claimed','agent','seat without wake claims directly; a lease is created'),
 ('assigned','ready','core','assignment withdrawn or not claimed in time'),
 ('notified','ready','core','assignment withdrawn or not claimed in time'),
 ('notified','claimed','agent','assigned identity claims; a lease is created'),
 ('claimed','in_progress','agent','first heartbeat with the valid lease epoch'),
 ('claimed','ready','core','lease expired before work started'),
 ('in_progress','submitted','agent','result with evidence_ref'),
 ('in_progress','waiting_human','agent','question for a human'),
 ('in_progress','waiting_limit','agent','limit exhausted'),
 ('in_progress','unknown_result','core','lease expired and the task has side effects'),
 ('in_progress','ready','core','lease expired without side effects, or reported failure with attempts left'),
 ('in_progress','failed','core','failure and attempts exhausted'),
 ('submitted','in_review','core','review_required'),
 ('submitted','done','core','no review required and evidence recorded'),
 ('in_review','done','reviewer','approved by another model family'),
 ('in_review','done','owner','approved by the owner'),
 ('in_review','assigned','reviewer','returned to the same agent'),
 ('waiting_human','ready','owner','answer or approval'),
 ('waiting_human','ready','core','answer or approval'),
 ('waiting_limit','ready','owner','limit reset or permitted substitute'),
 ('waiting_limit','ready','core','limit reset or permitted substitute'),
 ('unknown_result','ready','core','reconciled: not executed'),
 ('unknown_result','submitted','core','reconciled: executed, with evidence'),
 ('unknown_result','failed','core','reconciled: failed'),
 ('unknown_result','waiting_human','core','reconciled: cannot be determined'),
 ('failed','ready','owner','deliberate reopening, new attempt')
ON DUPLICATE KEY UPDATE rule_note=VALUES(rule_note);
INSERT INTO task_state_transition(from_state,to_state,actor_type,rule_note)
SELECT s.name,'cancelled',a.name,'cancel according to trust rights' FROM
 (SELECT 'new' AS name UNION ALL SELECT 'ready' UNION ALL SELECT 'waiting_human' UNION ALL SELECT 'waiting_limit'
  UNION ALL SELECT 'assigned' UNION ALL SELECT 'notified' UNION ALL SELECT 'claimed' UNION ALL SELECT 'in_progress'
  UNION ALL SELECT 'submitted' UNION ALL SELECT 'in_review' UNION ALL SELECT 'failed' UNION ALL SELECT 'unknown_result') s
 CROSS JOIN (SELECT 'owner' AS name UNION ALL SELECT 'creator') a WHERE TRUE
ON DUPLICATE KEY UPDATE rule_note=VALUES(rule_note);

DELIMITER //
-- Wall-clock UTC that a caller cannot shift with SET timestamp.
CREATE OR REPLACE FUNCTION task_now() RETURNS DATETIME(6) NOT DETERMINISTIC NO SQL SQL SECURITY INVOKER
RETURN TIMESTAMPADD(MICROSECOND,CAST(UNIX_TIMESTAMP(SYSDATE(6))*1000000 AS SIGNED),'1970-01-01 00:00:00')//

CREATE OR REPLACE FUNCTION task_event_digest(tid BIGINT UNSIGNED,n BIGINT UNSIGNED,etype VARCHAR(32),
 prev_state VARCHAR(20),next_state VARCHAR(20),actor VARCHAR(16),actor_name VARCHAR(160),actor_agent BIGINT UNSIGNED,
 ekey VARCHAR(200),payload VARCHAR(1000),ver BIGINT UNSIGNED,epoch BIGINT UNSIGNED,stamp DATETIME(6),prior CHAR(64))
RETURNS CHAR(64) CHARACTER SET ascii DETERMINISTIC NO SQL SQL SECURITY INVOKER
RETURN SHA2(JSON_ARRAY(tid,n,etype,prev_state,next_state,actor,actor_name,actor_agent,ekey,payload,ver,epoch,
 DATE_FORMAT(stamp,'%Y-%m-%dT%H:%i:%s.%f'),prior),256)//

CREATE OR REPLACE TRIGGER task_event_no_update BEFORE UPDATE ON task_event FOR EACH ROW
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='append_only'//
CREATE OR REPLACE TRIGGER task_event_no_delete BEFORE DELETE ON task_event FOR EACH ROW
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='append_only'//
CREATE OR REPLACE TRIGGER task_delivery_no_update BEFORE UPDATE ON task_delivery FOR EACH ROW
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='append_only'//
CREATE OR REPLACE TRIGGER task_delivery_no_delete BEFORE DELETE ON task_delivery FOR EACH ROW
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='append_only'//
CREATE OR REPLACE TRIGGER task_mirror_failure_no_update BEFORE UPDATE ON task_mirror_failure FOR EACH ROW
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='append_only'//
CREATE OR REPLACE TRIGGER task_mirror_failure_no_delete BEFORE DELETE ON task_mirror_failure FOR EACH ROW
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='append_only'//
CREATE OR REPLACE TRIGGER task_mirror_event_no_update BEFORE UPDATE ON task_mirror_event FOR EACH ROW
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='append_only'//
CREATE OR REPLACE TRIGGER task_mirror_event_no_delete BEFORE DELETE ON task_mirror_event FOR EACH ROW
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='append_only'//

-- ---------------------------------------------------------------- message recipients
-- A message addressed to named providers (owner_message_recipient, or the older
-- owner_message.draft_provider_id) may reach only an agent of one of those providers.
-- Thread access alone is not enough. A message without named recipients keeps thread scope.
-- The provider of an agent: its manager identity or its seat; unknown or conflicting -> NULL.
CREATE OR REPLACE FUNCTION task_agent_provider(aid BIGINT UNSIGNED) RETURNS BIGINT UNSIGNED
NOT DETERMINISTIC READS SQL DATA SQL SECURITY DEFINER
BEGIN
 DECLARE managed,seated BIGINT UNSIGNED;
 SET managed=(SELECT provider_id FROM owner_manager_identity WHERE agent_id=aid);
 SET seated=(SELECT s.provider_id FROM agent a JOIN seat s ON s.id=a.seat_id WHERE a.id=aid);
 IF managed IS NOT NULL AND seated IS NOT NULL AND managed<>seated THEN RETURN NULL; END IF;
 RETURN COALESCE(managed,seated);
END//
CREATE OR REPLACE FUNCTION task_message_addressed(msg BIGINT UNSIGNED) RETURNS BOOL
NOT DETERMINISTIC READS SQL DATA SQL SECURITY DEFINER
RETURN msg IS NOT NULL AND (EXISTS (SELECT 1 FROM owner_message WHERE id=msg AND draft_provider_id IS NOT NULL)
 OR EXISTS (SELECT 1 FROM owner_message_recipient WHERE message_id=msg))//
CREATE OR REPLACE FUNCTION task_message_names(msg BIGINT UNSIGNED,pid BIGINT UNSIGNED) RETURNS BOOL
NOT DETERMINISTIC READS SQL DATA SQL SECURITY DEFINER
RETURN msg IS NOT NULL AND pid IS NOT NULL AND (EXISTS (SELECT 1 FROM owner_message WHERE id=msg AND draft_provider_id=pid)
 OR EXISTS (SELECT 1 FROM owner_message_recipient WHERE message_id=msg AND provider_id=pid))//
-- Named recipients in provider order: the smallest one after after_pid, or NULL.
CREATE OR REPLACE FUNCTION task_next_recipient(msg BIGINT UNSIGNED,after_pid BIGINT UNSIGNED) RETURNS BIGINT UNSIGNED
NOT DETERMINISTIC READS SQL DATA SQL SECURITY DEFINER
RETURN (SELECT MIN(r.pid) FROM (SELECT provider_id AS pid FROM owner_message_recipient WHERE message_id=msg
  UNION ALL SELECT draft_provider_id FROM owner_message WHERE id=msg AND draft_provider_id IS NOT NULL) r WHERE r.pid>after_pid)//
-- Worker rule: assign, claim and work only as an agent of the task's own named recipient.
CREATE OR REPLACE FUNCTION task_recipient_allows(tid BIGINT UNSIGNED,aid BIGINT UNSIGNED) RETURNS BOOL
NOT DETERMINISTIC READS SQL DATA SQL SECURITY DEFINER
BEGIN
 DECLARE msg,target BIGINT UNSIGNED;
 SET msg=(SELECT message_id FROM task WHERE id=tid), target=(SELECT recipient_provider_id FROM task WHERE id=tid);
 IF NOT task_message_addressed(msg) THEN RETURN TRUE; END IF;
 RETURN aid IS NOT NULL AND target IS NOT NULL AND task_message_names(msg,target) AND task_agent_provider(aid)<=>target;
END//
-- Reader rule (inbox, read, review): an agent of any named recipient of the message.
CREATE OR REPLACE FUNCTION task_recipient_visible(tid BIGINT UNSIGNED,aid BIGINT UNSIGNED) RETURNS BOOL
NOT DETERMINISTIC READS SQL DATA SQL SECURITY DEFINER
BEGIN
 DECLARE msg BIGINT UNSIGNED;
 SET msg=(SELECT message_id FROM task WHERE id=tid);
 IF NOT task_message_addressed(msg) THEN RETURN TRUE; END IF;
 RETURN aid IS NOT NULL AND task_message_names(msg,task_agent_provider(aid));
END//

CREATE OR REPLACE FUNCTION task_valid_key(rkey VARCHAR(255)) RETURNS BOOL DETERMINISTIC NO SQL SQL SECURITY INVOKER
RETURN rkey IS NOT NULL AND BINARY rkey REGEXP '^[A-Za-z0-9][A-Za-z0-9:._-]{7,159}$'//
CREATE OR REPLACE FUNCTION task_valid_uuid(v VARCHAR(64)) RETURNS BOOL DETERMINISTIC NO SQL SQL SECURITY INVOKER
RETURN v IS NOT NULL AND BINARY v REGEXP '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'//
CREATE OR REPLACE FUNCTION task_valid_ref(v VARCHAR(512)) RETURNS BOOL DETERMINISTIC NO SQL SQL SECURITY INVOKER
RETURN v IS NOT NULL AND BINARY v REGEXP '^[A-Za-z0-9][A-Za-z0-9:/._#@+=-]{2,254}$'//

-- Model family for the review rule. Manager seats created during setup are 'other';
-- their provider decides the family. An unknown family never satisfies the rule.
CREATE OR REPLACE FUNCTION task_agent_family(aid BIGINT UNSIGNED) RETURNS VARCHAR(32) CHARACTER SET ascii
NOT DETERMINISTIC READS SQL DATA SQL SECURITY DEFINER
BEGIN
 DECLARE fam VARCHAR(32);
 DECLARE pkey VARCHAR(40);
 SET fam=(SELECT model_family FROM agent WHERE id=aid);
 IF fam IS NOT NULL AND fam<>'other' THEN RETURN fam; END IF;
 SET pkey=(SELECT p.provider_key FROM owner_manager_identity m JOIN provider p ON p.id=m.provider_id WHERE m.agent_id=aid LIMIT 1);
 IF pkey IS NULL THEN
   SET pkey=(SELECT p.provider_key FROM agent a JOIN seat s ON s.id=a.seat_id JOIN provider p ON p.id=s.provider_id WHERE a.id=aid);
 END IF;
 RETURN CASE pkey WHEN 'codex' THEN 'openai' WHEN 'claude' THEN 'anthropic' WHEN 'grok' THEN 'xai'
   WHEN 'mistral' THEN 'mistral' WHEN 'kimi' THEN 'moonshot' WHEN 'qwen' THEN 'alibaba' WHEN 'meta' THEN 'meta'
   WHEN 'deepseek' THEN 'deepseek' WHEN 'groq' THEN 'groq' WHEN 'cerebras' THEN 'cerebras' ELSE 'other' END;
END//

CREATE OR REPLACE PROCEDURE task_append_event(IN tid BIGINT UNSIGNED,IN etype VARCHAR(32),IN prev_state VARCHAR(20),
 IN next_state VARCHAR(20),IN actor VARCHAR(16),IN actor_name VARCHAR(160),IN actor_agent BIGINT UNSIGNED,
 IN rkey VARCHAR(160),IN payload VARCHAR(1000),OUT ev BIGINT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE n BIGINT UNSIGNED;
 DECLARE prior CHAR(64);
 DECLARE stamp DATETIME(6);
 DECLARE ver,epoch BIGINT UNSIGNED;
 DECLARE ekey VARCHAR(200);
 SET ver=(SELECT row_version FROM task WHERE id=tid), epoch=(SELECT lease_epoch FROM task WHERE id=tid);
 SET n=(SELECT MAX(seq) FROM task_event WHERE task_id=tid);
 SET prior=(SELECT hash FROM task_event WHERE task_id=tid AND seq=n);
 IF n IS NOT NULL AND prior IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='event_chain_incomplete'; END IF;
 SET n=COALESCE(n,0)+1, stamp=task_now(), ekey=CONCAT(rkey,'#',tid,'.',n);
 INSERT INTO task_event(task_id,seq,event_type,from_state,to_state,actor_type,actor_ref,agent_id,idempotency_key,
   payload_json,row_version,lease_epoch,occurred_at,prev_hash,hash)
 VALUES(tid,n,etype,prev_state,next_state,actor,actor_name,actor_agent,ekey,payload,ver,epoch,stamp,prior,
   task_event_digest(tid,n,etype,prev_state,next_state,actor,actor_name,actor_agent,ekey,payload,ver,epoch,stamp,prior));
 SET ev=LAST_INSERT_ID();
END//

-- The one writer of task.state. The caller has locked the row in the same transaction
-- and has already updated the non-state columns that belong to this change.
CREATE OR REPLACE PROCEDURE task_move(IN tid BIGINT UNSIGNED,IN next_state VARCHAR(20),IN etype VARCHAR(32),
 IN actor VARCHAR(16),IN actor_name VARCHAR(160),IN actor_agent BIGINT UNSIGNED,IN rkey VARCHAR(160),
 IN payload VARCHAR(1000),OUT ev BIGINT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE cur_state VARCHAR(20);
 DECLARE ver BIGINT UNSIGNED;
 DECLARE target BIGINT UNSIGNED;
 DECLARE attempt INT UNSIGNED;
 DECLARE chan VARCHAR(40);
 SELECT state,row_version,assigned_agent_id,attempt_no INTO cur_state,ver,target,attempt FROM task WHERE id=tid FOR UPDATE;
 IF cur_state IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable'; END IF;
 IF BINARY next_state=BINARY cur_state THEN
   IF etype NOT IN ('heartbeat','progress') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_transition'; END IF;
 ELSEIF NOT EXISTS (SELECT 1 FROM task_state_transition WHERE BINARY from_state=BINARY cur_state
     AND BINARY to_state=BINARY next_state AND actor_type=actor) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_transition';
 END IF;
 UPDATE task SET state=next_state,row_version=row_version+1,updated_at=task_now() WHERE id=tid AND row_version=ver;
 IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='version_conflict'; END IF;
 CALL task_append_event(tid,etype,cur_state,next_state,actor,actor_name,actor_agent,rkey,payload,ev);
 IF next_state='assigned' AND target IS NOT NULL THEN
   SET chan=(SELECT wake_channel FROM task_agent_binding WHERE agent_id=target AND wake_channel IS NOT NULL
     AND valid_from<=task_now() AND (valid_to IS NULL OR valid_to>task_now()) ORDER BY login_name LIMIT 1);
   IF chan IS NOT NULL THEN
     INSERT INTO task_outbox(event_id,task_id,task_attempt_no,kind,target_type,target_ref,channel,idempotency_key,
       payload_json,state,next_attempt_at,created_at,updated_at)
     VALUES(ev,tid,attempt,'wake','agent',target,chan,CONCAT('ev:',ev,':agent:',target),
       CONCAT('{"task_id":',tid,',"attempt_no":',attempt,'}'),'pending',task_now(),task_now(),task_now());
   END IF;
 END IF;
END//

CREATE OR REPLACE PROCEDURE task_replay(IN rkey VARCHAR(160),IN op VARCHAR(32),IN tid BIGINT UNSIGNED,
 IN actor_name VARCHAR(160),OUT hit BOOL)
SQL SECURITY DEFINER
BEGIN
 DECLARE saved_op VARCHAR(32);
 DECLARE saved_task BIGINT UNSIGNED;
 DECLARE saved_actor VARCHAR(160);
 SET saved_op=(SELECT operation FROM task_request WHERE idempotency_key=rkey),
     saved_task=(SELECT task_id FROM task_request WHERE idempotency_key=rkey),
     saved_actor=(SELECT actor_ref FROM task_request WHERE idempotency_key=rkey);
 SET hit=saved_op IS NOT NULL;
 IF hit AND (BINARY saved_op<>BINARY op OR (tid IS NOT NULL AND saved_task<>tid) OR BINARY saved_actor<>BINARY actor_name) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='idempotency_conflict';
 END IF;
END//

CREATE OR REPLACE PROCEDURE task_record_request(IN rkey VARCHAR(160),IN op VARCHAR(32),IN tid BIGINT UNSIGNED,IN actor_name VARCHAR(160))
SQL SECURITY DEFINER
INSERT INTO task_request(idempotency_key,operation,task_id,actor_ref,result_state,result_version,result_epoch,result_expires_at,created_at)
SELECT rkey,op,id,actor_name,state,row_version,lease_epoch,lease_expires_at,task_now() FROM task WHERE id=tid//

CREATE OR REPLACE PROCEDURE task_check_version(IN tid BIGINT UNSIGNED,IN expected BIGINT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 IF expected IS NULL OR expected<>(SELECT row_version FROM task WHERE id=tid) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='version_conflict';
 END IF;
END//

CREATE OR REPLACE PROCEDURE task_close_assignment(IN tid BIGINT UNSIGNED,IN why VARCHAR(40))
SQL SECURITY DEFINER
UPDATE task_assignment SET released_at=task_now(),release_reason=why WHERE task_id=tid AND released_at IS NULL//

CREATE OR REPLACE PROCEDURE task_clear_lease(IN tid BIGINT UNSIGNED,IN why VARCHAR(40))
SQL SECURITY DEFINER
BEGIN
 UPDATE task SET lease_login=NULL,lease_session=NULL,lease_expires_at=NULL WHERE id=tid;
 CALL task_close_assignment(tid,why);
END//

-- Promote dependants whose hard dependencies are all done.
CREATE OR REPLACE PROCEDURE task_promote_dependants(IN tid BIGINT UNSIGNED,IN rkey VARCHAR(160))
SQL SECURITY DEFINER
BEGIN
 DECLARE nxt BIGINT UNSIGNED;
 DECLARE ev BIGINT UNSIGNED;
 DECLARE last_id BIGINT UNSIGNED DEFAULT 0;
 promote: LOOP
   SET nxt=(SELECT MIN(t.id) FROM task_dependency d JOIN task t ON t.id=d.task_id
     WHERE d.depends_on_task_id=tid AND d.kind='hard' AND t.state='new' AND t.id>last_id
     AND NOT EXISTS (SELECT 1 FROM task_dependency o JOIN task p ON p.id=o.depends_on_task_id
       WHERE o.task_id=t.id AND o.kind='hard' AND p.state<>'done'));
   IF nxt IS NULL THEN LEAVE promote; END IF;
   SET last_id=nxt;
   SELECT id INTO nxt FROM task WHERE id=nxt FOR UPDATE;
   CALL task_move(nxt,'ready','dependencies_done','core','core',NULL,rkey,CONCAT('{"after_task":',tid,'}'),ev);
 END LOOP;
END//

-- Finish a submitted task: review by another family, or done with its evidence.
CREATE OR REPLACE PROCEDURE task_after_submit(IN tid BIGINT UNSIGNED,IN rkey VARCHAR(160))
SQL SECURITY DEFINER
BEGIN
 DECLARE ev BIGINT UNSIGNED;
 IF (SELECT review_required FROM task WHERE id=tid) THEN
   CALL task_move(tid,'in_review','review_requested','core','core',NULL,rkey,NULL,ev);
 ELSE
   CALL task_move(tid,'done','completed','core','core',NULL,rkey,NULL,ev);
   CALL task_promote_dependants(tid,rkey);
 END IF;
END//

CREATE OR REPLACE PROCEDURE task_assign_to(IN tid BIGINT UNSIGNED,IN aid BIGINT UNSIGNED,IN rkey VARCHAR(160),IN actor_name VARCHAR(160))
SQL SECURITY DEFINER
BEGIN
 DECLARE ev BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 DECLARE needed CHAR(2);
 DECLARE scoped BOOL;
 SET trust=(SELECT trust_level_code FROM agent WHERE id=aid AND is_active=1 AND status='active');
 SET needed=(SELECT required_trust_level FROM task WHERE id=tid);
 SET scoped=EXISTS(SELECT 1 FROM task_agent_scope s JOIN task t ON t.thread_id=s.thread_id WHERE t.id=tid AND s.agent_id=aid);
 IF trust IS NULL OR NOT scoped OR trust NOT IN ('D1','D2','D3') OR trust>needed OR NOT task_recipient_allows(tid,aid) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable';
 END IF;
 UPDATE task SET assigned_agent_id=aid,attempt_no=attempt_no+1 WHERE id=tid;
 INSERT INTO task_assignment(task_id,attempt_no,agent_id,assigned_at,reason_json)
 SELECT id,attempt_no,aid,task_now(),NULL FROM task WHERE id=tid;
 CALL task_move(tid,'assigned','assigned','core',actor_name,aid,rkey,CONCAT('{"agent_id":',aid,'}'),ev);
END//

-- Back to ready after a failed or lost attempt; failed when no attempt is left.
CREATE OR REPLACE PROCEDURE task_retry_or_fail(IN tid BIGINT UNSIGNED,IN etype VARCHAR(32),IN rkey VARCHAR(160),IN payload VARCHAR(1000))
SQL SECURITY DEFINER
BEGIN
 DECLARE ev BIGINT UNSIGNED;
 IF (SELECT attempt_no<max_attempts FROM task WHERE id=tid) THEN
   CALL task_move(tid,'ready',etype,'core','core',NULL,rkey,payload,ev);
 ELSE
   CALL task_move(tid,'failed',etype,'core','core',NULL,rkey,payload,ev);
 END IF;
END//

-- Agent identity: the bound local SQL login. No binding, no task access.
CREATE OR REPLACE PROCEDURE task_agent_identity(OUT me BIGINT UNSIGNED,OUT trust CHAR(2))
SQL SECURITY DEFINER
BEGIN
 SET me=(SELECT b.agent_id FROM task_agent_binding b JOIN agent a ON a.id=b.agent_id
   WHERE BINARY b.login_name=BINARY SUBSTRING_INDEX(USER(),'@',1) AND SUBSTRING_INDEX(USER(),'@',-1)='localhost'
   AND b.valid_from<=task_now() AND (b.valid_to IS NULL OR b.valid_to>task_now())
   AND a.is_active=1 AND a.status='active' AND a.trust_level_code IN ('D1','D2','D3'));
 IF me IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable'; END IF;
 SET trust=(SELECT trust_level_code FROM agent WHERE id=me);
END//

-- Lock a task the agent works on; hides tasks outside the agent's threads.
CREATE OR REPLACE PROCEDURE task_agent_lock(IN tid BIGINT UNSIGNED,IN me BIGINT UNSIGNED,IN as_worker BOOL)
SQL SECURITY DEFINER
BEGIN
 DECLARE found BIGINT UNSIGNED;
 SELECT t.id INTO found FROM task t JOIN task_agent_scope s ON s.thread_id=t.thread_id AND s.agent_id=me
   WHERE t.id=tid AND (NOT as_worker OR t.assigned_agent_id=me) FOR UPDATE;
 IF found IS NULL OR NOT IF(as_worker,task_recipient_allows(tid,me),task_recipient_visible(tid,me)) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable';
 END IF;
END//

-- The caller's lease must be the current one: same epoch, session, login and not expired.
CREATE OR REPLACE PROCEDURE task_check_lease(IN tid BIGINT UNSIGNED,IN epoch BIGINT UNSIGNED,IN sid CHAR(36))
SQL SECURITY DEFINER
BEGIN
 IF NOT EXISTS (SELECT 1 FROM task WHERE id=tid AND state IN ('claimed','in_progress') AND lease_epoch=epoch
     AND BINARY lease_session=BINARY sid AND BINARY lease_login=BINARY USER() AND lease_expires_at>task_now()) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='lease_lost';
 END IF;
END//

CREATE OR REPLACE PROCEDURE task_result(IN rkey VARCHAR(160))
SQL SECURITY DEFINER
SELECT task_id,result_state AS state,result_version AS row_version,result_epoch AS lease_epoch,
  result_expires_at AS lease_expires_at FROM task_request WHERE idempotency_key=rkey//

-- ---------------------------------------------------------------- creation
CREATE OR REPLACE PROCEDURE task_create_row(IN rkey VARCHAR(160),IN scope_id INT UNSIGNED,IN msg BIGINT UNSIGNED,
 IN title_in VARCHAR(200),IN body_in TEXT,IN origin_in VARCHAR(16),IN actor_name VARCHAR(160),IN creator BIGINT UNSIGNED,
 IN trust_needed CHAR(2),IN review BOOL,IN effects BOOL,IN prio CHAR(2),OUT tid BIGINT UNSIGNED,OUT existed BOOL)
SQL SECURITY DEFINER
BEGIN
 DECLARE ev BIGINT UNSIGNED;
 DECLARE saved_thread INT UNSIGNED;
 DECLARE saved_msg BIGINT UNSIGNED;
 DECLARE saved_title VARCHAR(200);
 IF title_in IS NULL OR CHAR_LENGTH(TRIM(title_in)) NOT BETWEEN 1 AND 200 OR (body_in IS NOT NULL AND CHAR_LENGTH(body_in)>12000)
    OR prio NOT IN ('P0','P1','P2','P3') OR trust_needed NOT IN ('D1','D2','D3') THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 INSERT INTO task(idempotency_key,title,description,thread_id,message_id,origin,created_by_ref,created_by_agent_id,
   state,priority,required_trust_level,review_required,has_side_effects,created_at,updated_at)
 VALUES(rkey,TRIM(title_in),body_in,scope_id,msg,origin_in,actor_name,creator,'new',prio,trust_needed,review,effects,task_now(),task_now())
 ON DUPLICATE KEY UPDATE idempotency_key=idempotency_key;
 SELECT id,thread_id,message_id,title INTO tid,saved_thread,saved_msg,saved_title FROM task WHERE idempotency_key=rkey FOR UPDATE;
 -- A new row has no event yet; this does not depend on the client's found-rows flag.
 SET existed=EXISTS(SELECT 1 FROM task_event WHERE task_id=tid);
 IF existed THEN
   IF saved_thread<>scope_id OR NOT (saved_msg<=>msg) OR BINARY saved_title<>BINARY TRIM(title_in) THEN
     SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
   END IF;
 ELSE
   CALL task_append_event(tid,'created',NULL,'new',CASE origin_in WHEN 'owner' THEN 'owner' WHEN 'import' THEN 'import'
     WHEN 'schedule' THEN 'core' ELSE 'agent' END,actor_name,creator,rkey,NULL,ev);
 END IF;
END//

-- new -> ready once every hard dependency is done.
CREATE OR REPLACE PROCEDURE task_try_ready(IN tid BIGINT UNSIGNED,IN rkey VARCHAR(160))
SQL SECURITY DEFINER
BEGIN
 DECLARE ev BIGINT UNSIGNED;
 IF (SELECT state FROM task WHERE id=tid)='new' AND NOT EXISTS (SELECT 1 FROM task_dependency d JOIN task p ON p.id=d.depends_on_task_id
     WHERE d.task_id=tid AND d.kind='hard' AND p.state<>'done') THEN
   CALL task_move(tid,'ready','dependencies_done','core','core',NULL,rkey,NULL,ev);
 END IF;
END//

-- Results of one request: one row per named recipient, else the single task.
CREATE OR REPLACE PROCEDURE task_result_set(IN rkey VARCHAR(160))
SQL SECURITY DEFINER
BEGIN
 IF EXISTS (SELECT 1 FROM task_request WHERE idempotency_key LIKE CONCAT(rkey,':%')) THEN
   SELECT task_id,result_state AS state,result_version AS row_version,result_epoch AS lease_epoch,
     result_expires_at AS lease_expires_at FROM task_request WHERE idempotency_key LIKE CONCAT(rkey,':%') ORDER BY task_id;
 ELSE
   CALL task_result(rkey);
 END IF;
END//

-- A message addressed to named providers: one task per provider, key <rkey>:<provider_id>.
-- The caller holds the message row lock, so one request_id cannot create twice.
CREATE OR REPLACE PROCEDURE task_create_addressed(IN rkey VARCHAR(160),IN scope_id INT UNSIGNED,IN msg BIGINT UNSIGNED,
 IN heading VARCHAR(200),IN assignee VARCHAR(120),IN review BOOL,IN effects BOOL)
SQL SECURITY DEFINER
BEGIN
 DECLARE tid,first_tid,aid,wanted,pid BIGINT UNSIGNED;
 DECLARE existed BOOL;
 DECLARE pkey VARCHAR(160);
 IF assignee IS NOT NULL THEN
   SET aid=(SELECT id FROM agent WHERE BINARY agent_key=BINARY assignee);
   SET wanted=task_agent_provider(aid);
   IF aid IS NULL OR NOT task_message_names(msg,wanted) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable'; END IF;
 END IF;
 SET pid=task_next_recipient(msg,0);
 WHILE pid IS NOT NULL DO
   SET pkey=CONCAT(rkey,':',pid);
   CALL task_create_row(pkey,scope_id,msg,heading,NULL,'owner','owner',NULL,'D3',review,effects,'P2',tid,existed);
   IF existed THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict'; END IF;
   UPDATE task SET recipient_provider_id=pid WHERE id=tid;
   CALL task_try_ready(tid,pkey);
   IF pid<=>wanted THEN CALL task_assign_to(tid,aid,pkey,'owner'); END IF;
   CALL task_record_request(pkey,'create',tid,'owner');
   SET first_tid=COALESCE(first_tid,tid), pid=task_next_recipient(msg,pid);
 END WHILE;
 CALL task_record_request(rkey,'create',first_tid,'owner');
END//

-- Owner: a chat message (or a title) becomes a task, idempotent by request_id, own threads only.
-- A message with named recipients gives one task per recipient (task_create_addressed).
CREATE OR REPLACE PROCEDURE owner_task_create(IN rid CHAR(36),IN scope_id INT UNSIGNED,IN msg BIGINT UNSIGNED,
 IN title_in VARCHAR(200),IN assignee VARCHAR(120),IN review BOOL,IN effects BOOL)
SQL SECURITY DEFINER
BEGIN
 DECLARE tid BIGINT UNSIGNED;
 DECLARE existed BOOL;
 DECLARE found_thread INT UNSIGNED;
 DECLARE body_text TEXT;
 DECLARE heading VARCHAR(200);
 DECLARE aid BIGINT UNSIGNED;
 DECLARE prior_task BIGINT UNSIGNED;
 DECLARE rkey VARCHAR(160);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 IF NOT task_valid_uuid(rid) OR review IS NULL OR effects IS NULL OR (msg IS NULL AND title_in IS NULL) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 -- The message lock comes before the first plain read: a repeat that waited for it then reads a
 -- snapshot that already holds the earlier request. Without a message the thread row is that
 -- lock: concurrent inserts of one unique task key could otherwise deadlock.
 IF msg IS NOT NULL THEN
   SELECT m.body INTO body_text FROM owner_message m WHERE m.id=msg AND m.thread_id=scope_id FOR UPDATE;
 ELSE
   SELECT COUNT(*) INTO found_thread FROM owner_thread WHERE id=scope_id FOR UPDATE;
 END IF;
 SELECT t.id INTO found_thread FROM owner_console_threads t WHERE t.id=scope_id;
 IF found_thread IS NULL OR (msg IS NOT NULL AND body_text IS NULL) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable';
 END IF;
 SET heading=COALESCE(title_in,LEFT(TRIM(SUBSTRING_INDEX(TRIM(body_text),'\n',1)),200));
 SET rkey=CONCAT('owner:',rid);
 SET prior_task=(SELECT task_id FROM task_request WHERE idempotency_key=rkey);
 IF prior_task IS NOT NULL AND NOT EXISTS (SELECT 1 FROM task WHERE id=prior_task AND thread_id=scope_id
     AND message_id<=>msg AND BINARY title=BINARY TRIM(heading)) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
 END IF;
 IF prior_task IS NOT NULL AND task_message_addressed(msg) THEN
   CALL task_replay(rkey,'create',prior_task,'owner',existed);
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
 COMMIT;
 CALL task_result_set(rkey);
END//

CREATE OR REPLACE PROCEDURE owner_task_lock(IN tid BIGINT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE found BIGINT UNSIGNED;
 -- Lock only the task row; a task never changes its thread.
 SELECT id INTO found FROM task WHERE id=tid FOR UPDATE;
 IF found IS NULL OR NOT EXISTS (SELECT 1 FROM task t JOIN owner_console_threads s ON s.id=t.thread_id WHERE t.id=tid) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable';
 END IF;
END//

CREATE OR REPLACE PROCEDURE owner_task_assign(IN tid BIGINT UNSIGNED,IN expected BIGINT UNSIGNED,IN rid CHAR(36),IN assignee VARCHAR(120))
SQL SECURITY DEFINER
body: BEGIN
 DECLARE hit BOOL;
 DECLARE aid BIGINT UNSIGNED;
 DECLARE rkey VARCHAR(160);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 IF NOT task_valid_uuid(rid) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request'; END IF;
 SET rkey=CONCAT('owner:',rid);
 CALL owner_task_lock(tid);
 CALL task_replay(rkey,'assign',tid,'owner',hit);
 IF hit THEN COMMIT; CALL task_result(rkey); LEAVE body; END IF;
 CALL task_check_version(tid,expected);
 SET aid=(SELECT id FROM agent WHERE BINARY agent_key=BINARY assignee);
 IF aid IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable'; END IF;
 IF (SELECT state FROM task WHERE id=tid)<>'ready' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_transition'; END IF;
 CALL task_assign_to(tid,aid,rkey,'owner');
 CALL task_record_request(rkey,'assign',tid,'owner');
 COMMIT;
 CALL task_result(rkey);
END//

-- Owner decisions. Reconciliation of an unknown result is recorded as the core row of A.4.2
-- with the owner as the requester; the owner never re-runs anything blindly.
CREATE OR REPLACE PROCEDURE owner_task_decide(IN tid BIGINT UNSIGNED,IN expected BIGINT UNSIGNED,IN rid CHAR(36),
 IN action_in VARCHAR(32),IN evidence VARCHAR(255))
SQL SECURITY DEFINER
body: BEGIN
 DECLARE hit BOOL;
 DECLARE ev BIGINT UNSIGNED;
 DECLARE rkey VARCHAR(160);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 IF NOT task_valid_uuid(rid) OR action_in IS NULL OR BINARY action_in NOT IN ('approve','return','resume','reopen','cancel',
    'reconcile_ready','reconcile_submitted','reconcile_failed','reconcile_waiting_human')
    OR (evidence IS NOT NULL AND NOT task_valid_ref(evidence)) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 SET rkey=CONCAT('owner:',rid);
 CALL owner_task_lock(tid);
 CALL task_replay(rkey,action_in,tid,'owner',hit);
 IF hit THEN COMMIT; CALL task_result(rkey); LEAVE body; END IF;
 CALL task_check_version(tid,expected);
 CASE action_in
   WHEN 'approve' THEN
     CALL task_move(tid,'done','approved','owner','owner',NULL,rkey,'{"approver":"owner"}',ev);
     CALL task_promote_dependants(tid,rkey);
   WHEN 'return' THEN
     IF (SELECT state FROM task WHERE id=tid)<>'in_review' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_transition'; END IF;
     IF NOT task_recipient_allows(tid,(SELECT assigned_agent_id FROM task WHERE id=tid)) THEN
       SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable';
     END IF;
     UPDATE task SET evidence_ref=NULL WHERE id=tid;
     INSERT INTO task_assignment(task_id,attempt_no,agent_id,assigned_at,reason_json)
       SELECT id,attempt_no,assigned_agent_id,task_now(),'{"returned_by":"owner"}' FROM task WHERE id=tid;
     CALL task_move(tid,'assigned','returned','reviewer','owner',NULL,rkey,'{"approver":"owner"}',ev);
   WHEN 'resume' THEN
     UPDATE task SET limit_reset_at=NULL WHERE id=tid;
     CALL task_move(tid,'ready','resumed','owner','owner',NULL,rkey,NULL,ev);
   WHEN 'reopen' THEN
     UPDATE task SET max_attempts=LEAST(20,GREATEST(max_attempts,attempt_no+1)) WHERE id=tid AND state='failed';
     CALL task_move(tid,'ready','reopened','owner','owner',NULL,rkey,NULL,ev);
   WHEN 'cancel' THEN
     CALL task_clear_lease(tid,'cancelled');
     CALL task_move(tid,'cancelled','cancelled','owner','owner',NULL,rkey,NULL,ev);
   ELSE
     IF action_in='reconcile_submitted' THEN
       IF evidence IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='evidence_required'; END IF;
       UPDATE task SET evidence_ref=evidence WHERE id=tid AND state='unknown_result';
     END IF;
     CALL task_move(tid,SUBSTRING(action_in,11),'reconciled','core','core',NULL,rkey,'{"requested_by":"owner"}',ev);
     IF action_in='reconcile_submitted' THEN CALL task_after_submit(tid,rkey); END IF;
 END CASE;
 CALL task_record_request(rkey,action_in,tid,'owner');
 COMMIT;
 CALL task_result(rkey);
END//

-- ---------------------------------------------------------------- agent interface
CREATE OR REPLACE PROCEDURE agent_task_inbox()
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 CALL task_agent_identity(me,trust);
 SELECT t.id AS task_id,t.thread_id,t.title,t.state,t.priority,t.row_version,t.lease_epoch,t.lease_expires_at,t.due_at,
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
 SELECT t.id AS task_id,t.thread_id,t.title,t.description,m.body AS message_body,t.state,t.priority,t.row_version,
   t.lease_epoch,t.review_required,t.has_side_effects,t.evidence_ref,t.due_at
 FROM task t LEFT JOIN owner_message m ON m.id=t.message_id AND m.thread_id=t.thread_id WHERE t.id=tid;
END//

CREATE OR REPLACE PROCEDURE agent_task_claim(IN tid BIGINT UNSIGNED,IN expected BIGINT UNSIGNED,IN sid CHAR(36),IN rkey VARCHAR(160))
SQL SECURITY DEFINER
body: BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 DECLARE hit BOOL;
 DECLARE ev BIGINT UNSIGNED;
 DECLARE cur_state VARCHAR(20);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 IF NOT task_valid_key(rkey) OR NOT task_valid_uuid(sid) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request'; END IF;
 CALL task_agent_identity(me,trust);
 CALL task_agent_lock(tid,me,TRUE);
 CALL task_replay(rkey,'claim',tid,USER(),hit);
 IF hit THEN COMMIT; CALL task_result(rkey); LEAVE body; END IF;
 SET cur_state=(SELECT state FROM task WHERE id=tid);
 IF cur_state IN ('claimed','in_progress') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='lease_lost'; END IF;
 IF trust>(SELECT required_trust_level FROM task WHERE id=tid) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='permission_denied'; END IF;
 CALL task_check_version(tid,expected);
 UPDATE task SET lease_epoch=lease_epoch+1,lease_session=sid,lease_login=USER(),
   lease_expires_at=task_now()+INTERVAL 15 MINUTE,heartbeat_at=task_now(),author_model_family=task_agent_family(me)
   WHERE id=tid AND state IN ('assigned','notified');
 IF NOT EXISTS (SELECT 1 FROM task_assignment WHERE task_id=tid AND released_at IS NULL) THEN
   INSERT INTO task_assignment(task_id,attempt_no,agent_id,assigned_at) SELECT id,attempt_no,me,task_now() FROM task WHERE id=tid;
 END IF;
 UPDATE task_assignment a JOIN task t ON t.id=a.task_id SET a.lease_epoch=t.lease_epoch,a.login_name=USER(),
   a.session_id=sid,a.claimed_at=task_now() WHERE a.task_id=tid AND a.released_at IS NULL AND t.state IN ('assigned','notified');
 CALL task_move(tid,'claimed','claimed','agent',USER(),me,rkey,NULL,ev);
 CALL task_record_request(rkey,'claim',tid,USER());
 COMMIT;
 CALL task_result(rkey);
END//

CREATE OR REPLACE PROCEDURE agent_task_heartbeat(IN tid BIGINT UNSIGNED,IN expected BIGINT UNSIGNED,IN epoch BIGINT UNSIGNED,
 IN sid CHAR(36),IN rkey VARCHAR(160),IN progress TINYINT UNSIGNED)
SQL SECURITY DEFINER
body: BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 DECLARE hit BOOL;
 DECLARE ev BIGINT UNSIGNED;
 DECLARE was VARCHAR(20);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 IF NOT task_valid_key(rkey) OR NOT task_valid_uuid(sid) OR epoch IS NULL OR (progress IS NOT NULL AND progress>100) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 CALL task_agent_identity(me,trust);
 CALL task_agent_lock(tid,me,TRUE);
 CALL task_replay(rkey,'heartbeat',tid,USER(),hit);
 IF hit THEN COMMIT; CALL task_result(rkey); LEAVE body; END IF;
 CALL task_check_lease(tid,epoch,sid);
 CALL task_check_version(tid,expected);
 SET was=(SELECT state FROM task WHERE id=tid);
 UPDATE task SET lease_expires_at=task_now()+INTERVAL 15 MINUTE,heartbeat_at=task_now() WHERE id=tid;
 CALL task_move(tid,'in_progress',IF(was='claimed','started',IF(progress IS NULL,'heartbeat','progress')),'agent',USER(),me,rkey,
   IF(progress IS NULL,NULL,CONCAT('{"progress":',progress,'}')),ev);
 CALL task_record_request(rkey,'heartbeat',tid,USER());
 COMMIT;
 CALL task_result(rkey);
END//

CREATE OR REPLACE PROCEDURE agent_task_submit(IN tid BIGINT UNSIGNED,IN expected BIGINT UNSIGNED,IN epoch BIGINT UNSIGNED,
 IN sid CHAR(36),IN rkey VARCHAR(160),IN evidence VARCHAR(255))
SQL SECURITY DEFINER
body: BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 DECLARE hit BOOL;
 DECLARE ev BIGINT UNSIGNED;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 IF NOT task_valid_key(rkey) OR NOT task_valid_uuid(sid) OR epoch IS NULL THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 CALL task_agent_identity(me,trust);
 CALL task_agent_lock(tid,me,TRUE);
 CALL task_replay(rkey,'submit',tid,USER(),hit);
 IF hit THEN COMMIT; CALL task_result(rkey); LEAVE body; END IF;
 CALL task_check_lease(tid,epoch,sid);
 IF evidence IS NULL OR TRIM(evidence)='' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='evidence_required'; END IF;
 IF NOT task_valid_ref(evidence) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request'; END IF;
 CALL task_check_version(tid,expected);
 IF (SELECT state FROM task WHERE id=tid)<>'in_progress' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_transition'; END IF;
 UPDATE task SET evidence_ref=evidence WHERE id=tid;
 CALL task_clear_lease(tid,'submitted');
 CALL task_move(tid,'submitted','submitted','agent',USER(),me,rkey,NULL,ev);
 CALL task_after_submit(tid,rkey);
 CALL task_record_request(rkey,'submit',tid,USER());
 COMMIT;
 CALL task_result(rkey);
END//

-- release: limit -> waiting_limit; failed -> ready or failed by remaining attempts; handoff -> ready.
CREATE OR REPLACE PROCEDURE agent_task_release(IN tid BIGINT UNSIGNED,IN expected BIGINT UNSIGNED,IN epoch BIGINT UNSIGNED,
 IN sid CHAR(36),IN rkey VARCHAR(160),IN reason VARCHAR(16),IN reset_at DATETIME(6))
SQL SECURITY DEFINER
body: BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 DECLARE hit BOOL;
 DECLARE ev BIGINT UNSIGNED;
 DECLARE was VARCHAR(20);
 DECLARE note VARCHAR(100);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 IF NOT task_valid_key(rkey) OR NOT task_valid_uuid(sid) OR epoch IS NULL OR reason IS NULL
    OR BINARY reason NOT IN ('limit','failed','handoff') OR (reset_at IS NOT NULL AND reason<>'limit') THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 CALL task_agent_identity(me,trust);
 CALL task_agent_lock(tid,me,TRUE);
 CALL task_replay(rkey,'release',tid,USER(),hit);
 IF hit THEN COMMIT; CALL task_result(rkey); LEAVE body; END IF;
 CALL task_check_lease(tid,epoch,sid);
 CALL task_check_version(tid,expected);
 SET was=(SELECT state FROM task WHERE id=tid), note=CONCAT('{"reason":"',reason,'","agent_id":',me,'}');
 CALL task_clear_lease(tid,CONCAT('released_',reason));
 IF reason='limit' THEN UPDATE task SET limit_reset_at=reset_at WHERE id=tid; END IF;
 IF was='claimed' THEN
   CALL task_move(tid,'ready','released','core','core',NULL,rkey,note,ev);
   IF reason='limit' THEN CALL task_move(tid,'waiting_limit','limit_exhausted','core','core',NULL,rkey,note,ev); END IF;
 ELSEIF reason='limit' THEN
   CALL task_move(tid,'waiting_limit','limit_exhausted','agent',USER(),me,rkey,note,ev);
 ELSEIF reason='failed' THEN
   CALL task_retry_or_fail(tid,'failure_reported',rkey,note);
 ELSE
   CALL task_move(tid,'ready','released','core','core',NULL,rkey,note,ev);
 END IF;
 CALL task_record_request(rkey,'release',tid,USER());
 COMMIT;
 CALL task_result(rkey);
END//

CREATE OR REPLACE PROCEDURE agent_task_ask_human(IN tid BIGINT UNSIGNED,IN expected BIGINT UNSIGNED,IN epoch BIGINT UNSIGNED,
 IN sid CHAR(36),IN rkey VARCHAR(160))
SQL SECURITY DEFINER
body: BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 DECLARE hit BOOL;
 DECLARE ev BIGINT UNSIGNED;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 IF NOT task_valid_key(rkey) OR NOT task_valid_uuid(sid) OR epoch IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request'; END IF;
 CALL task_agent_identity(me,trust);
 CALL task_agent_lock(tid,me,TRUE);
 CALL task_replay(rkey,'ask_human',tid,USER(),hit);
 IF hit THEN COMMIT; CALL task_result(rkey); LEAVE body; END IF;
 CALL task_check_lease(tid,epoch,sid);
 CALL task_check_version(tid,expected);
 IF (SELECT state FROM task WHERE id=tid)<>'in_progress' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_transition'; END IF;
 CALL task_clear_lease(tid,'asked_human');
 CALL task_move(tid,'waiting_human','asked_human','agent',USER(),me,rkey,NULL,ev);
 CALL task_record_request(rkey,'ask_human',tid,USER());
 COMMIT;
 CALL task_result(rkey);
END//

-- Review by an agent of another model family. approve -> done; return -> assigned to the same agent.
CREATE OR REPLACE PROCEDURE agent_task_review(IN tid BIGINT UNSIGNED,IN expected BIGINT UNSIGNED,IN rkey VARCHAR(160),IN verdict VARCHAR(16))
SQL SECURITY DEFINER
body: BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 DECLARE hit BOOL;
 DECLARE ev BIGINT UNSIGNED;
 DECLARE mine VARCHAR(32);
 DECLARE author VARCHAR(32);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 IF NOT task_valid_key(rkey) OR verdict IS NULL OR BINARY verdict NOT IN ('approve','return') THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 CALL task_agent_identity(me,trust);
 CALL task_agent_lock(tid,me,FALSE);
 CALL task_replay(rkey,'review',tid,USER(),hit);
 IF hit THEN COMMIT; CALL task_result(rkey); LEAVE body; END IF;
 IF EXISTS (SELECT 1 FROM task WHERE id=tid AND (assigned_agent_id<=>me OR (reviewer_agent_id IS NOT NULL AND reviewer_agent_id<>me))) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable';
 END IF;
 CALL task_check_version(tid,expected);
 SET mine=task_agent_family(me), author=(SELECT author_model_family FROM task WHERE id=tid);
 IF (SELECT state FROM task WHERE id=tid)='in_review' AND (author IS NULL OR author='other' OR mine='other' OR BINARY mine=BINARY author) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='review_same_family';
 END IF;
 IF verdict='approve' THEN
   CALL task_move(tid,'done','approved','reviewer',USER(),me,rkey,CONCAT('{"approver_model_family":"',mine,'"}'),ev);
   CALL task_promote_dependants(tid,rkey);
 ELSE
   IF (SELECT state FROM task WHERE id=tid)<>'in_review' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_transition'; END IF;
   IF NOT task_recipient_allows(tid,(SELECT assigned_agent_id FROM task WHERE id=tid)) THEN
     SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable';
   END IF;
   UPDATE task SET evidence_ref=NULL WHERE id=tid;
   INSERT INTO task_assignment(task_id,attempt_no,agent_id,assigned_at,reason_json)
     SELECT id,attempt_no,assigned_agent_id,task_now(),CONCAT('{"returned_by":',me,'}') FROM task WHERE id=tid;
   CALL task_move(tid,'assigned','returned','reviewer',USER(),me,rkey,CONCAT('{"approver_model_family":"',mine,'"}'),ev);
 END IF;
 CALL task_record_request(rkey,'review',tid,USER());
 COMMIT;
 CALL task_result(rkey);
END//

-- Agent-created task (annex C.3): D2 for D2/D3 in its threads, D3 only for itself or D3.
CREATE OR REPLACE PROCEDURE agent_task_create(IN rkey VARCHAR(160),IN scope_id INT UNSIGNED,IN title_in VARCHAR(200),
 IN body_in TEXT,IN trust_needed CHAR(2),IN assignee VARCHAR(120),IN review BOOL,IN effects BOOL,IN after_task BIGINT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 DECLARE tid BIGINT UNSIGNED;
 DECLARE existed BOOL;
 DECLARE aid BIGINT UNSIGNED;
 DECLARE aid_trust CHAR(2);
 DECLARE origin_kind VARCHAR(16);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 IF NOT task_valid_key(rkey) OR review IS NULL OR effects IS NULL OR trust_needed IS NULL THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 CALL task_agent_identity(me,trust);
 IF NOT EXISTS (SELECT 1 FROM task_agent_scope WHERE agent_id=me AND thread_id=scope_id) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable';
 END IF;
 IF after_task IS NOT NULL AND NOT EXISTS (SELECT 1 FROM task WHERE id=after_task AND thread_id=scope_id) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable';
 END IF;
 IF NOT (SELECT may_create_tasks FROM trust_level WHERE code=trust) OR trust_needed<trust THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='permission_denied';
 END IF;
 IF assignee IS NOT NULL THEN
   SET aid=(SELECT id FROM agent WHERE BINARY agent_key=BINARY assignee);
   SET aid_trust=(SELECT trust_level_code FROM agent WHERE id=aid);
   IF aid IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable'; END IF;
   IF trust='D3' AND aid<>me AND aid_trust<>'D3' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='permission_denied'; END IF;
 END IF;
 SET origin_kind=IF(EXISTS(SELECT 1 FROM owner_manager_identity WHERE agent_id=me),'manager','agent');
 CALL task_create_row(CONCAT('agent:',rkey),scope_id,NULL,title_in,body_in,origin_kind,USER(),me,trust_needed,review,effects,'P2',tid,existed);
 IF existed THEN
   CALL task_replay(CONCAT('agent:',rkey),'create',tid,USER(),existed);
 ELSE
   IF after_task IS NOT NULL THEN
     INSERT INTO task_dependency(task_id,depends_on_task_id,kind,created_at) VALUES(tid,after_task,'hard',task_now());
   END IF;
   CALL task_try_ready(tid,CONCAT('agent:',rkey));
   IF aid IS NOT NULL AND (SELECT state FROM task WHERE id=tid)='ready' THEN
     CALL task_assign_to(tid,aid,CONCAT('agent:',rkey),'core');
   END IF;
   CALL task_record_request(CONCAT('agent:',rkey),'create',tid,USER());
 END IF;
 COMMIT;
 CALL task_result(CONCAT('agent:',rkey));
END//

CREATE OR REPLACE PROCEDURE agent_task_cancel(IN tid BIGINT UNSIGNED,IN expected BIGINT UNSIGNED,IN rkey VARCHAR(160))
SQL SECURITY DEFINER
body: BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 DECLARE hit BOOL;
 DECLARE ev BIGINT UNSIGNED;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 IF NOT task_valid_key(rkey) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request'; END IF;
 CALL task_agent_identity(me,trust);
 CALL task_agent_lock(tid,me,FALSE);
 IF NOT EXISTS (SELECT 1 FROM task WHERE id=tid AND created_by_agent_id=me) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable'; END IF;
 CALL task_replay(rkey,'cancel',tid,USER(),hit);
 IF hit THEN COMMIT; CALL task_result(rkey); LEAVE body; END IF;
 CALL task_check_version(tid,expected);
 CALL task_clear_lease(tid,'cancelled');
 CALL task_move(tid,'cancelled','cancelled','creator',USER(),me,rkey,NULL,ev);
 CALL task_record_request(rkey,'cancel',tid,USER());
 COMMIT;
 CALL task_result(rkey);
END//

-- ---------------------------------------------------------------- core (dispatcher identity)
-- Hard dependency with a cycle check on write. Only a task that is still new may gain one.
CREATE OR REPLACE PROCEDURE task_core_add_dependency(IN tid BIGINT UNSIGNED,IN before_id BIGINT UNSIGNED,IN dep_kind VARCHAR(8))
SQL SECURITY DEFINER
BEGIN
 DECLARE found BIGINT UNSIGNED;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 IF dep_kind IS NULL OR BINARY dep_kind NOT IN ('hard','soft') OR tid IS NULL OR before_id IS NULL THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 IF tid=before_id THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='dependency_cycle'; END IF;
 -- Serialise dependency writes so two concurrent edges cannot close a cycle together.
 SELECT id INTO found FROM task WHERE id=LEAST(tid,before_id) FOR UPDATE;
 SELECT id INTO found FROM task WHERE id=GREATEST(tid,before_id) FOR UPDATE;
 IF (SELECT COUNT(*) FROM task WHERE id IN (tid,before_id))<>2 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable'; END IF;
 IF EXISTS (WITH RECURSIVE upstream(id) AS (
     SELECT depends_on_task_id FROM task_dependency WHERE task_id=before_id
     UNION SELECT d.depends_on_task_id FROM task_dependency d JOIN upstream u ON d.task_id=u.id)
   SELECT 1 FROM upstream WHERE id=tid) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='dependency_cycle';
 END IF;
 IF dep_kind='hard' AND (SELECT state FROM task WHERE id=tid)<>'new' THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_transition';
 END IF;
 INSERT INTO task_dependency(task_id,depends_on_task_id,kind,created_at) VALUES(tid,before_id,dep_kind,task_now())
   ON DUPLICATE KEY UPDATE kind=VALUES(kind);
 COMMIT;
END//

-- Scheduled task. An unfinished hard predecessor keeps it in new until that one is done.
CREATE OR REPLACE PROCEDURE task_core_create(IN rkey VARCHAR(160),IN scope_id INT UNSIGNED,IN title_in VARCHAR(200),
 IN after_task BIGINT UNSIGNED,IN assignee VARCHAR(120),IN review BOOL,IN effects BOOL)
SQL SECURITY DEFINER
BEGIN
 DECLARE tid BIGINT UNSIGNED;
 DECLARE existed BOOL;
 DECLARE aid BIGINT UNSIGNED;
 DECLARE ckey VARCHAR(160);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 IF NOT task_valid_key(rkey) OR review IS NULL OR effects IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request'; END IF;
 IF NOT EXISTS (SELECT 1 FROM owner_thread WHERE id=scope_id) OR (after_task IS NOT NULL AND NOT EXISTS (SELECT 1 FROM task WHERE id=after_task)) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable';
 END IF;
 SET ckey=CONCAT('core:',rkey);
 CALL task_create_row(ckey,scope_id,NULL,title_in,NULL,'schedule','core',NULL,'D3',review,effects,'P2',tid,existed);
 IF existed THEN
   CALL task_replay(ckey,'create',tid,'core',existed);
 ELSE
   IF after_task IS NOT NULL THEN
     INSERT INTO task_dependency(task_id,depends_on_task_id,kind,created_at) VALUES(tid,after_task,'hard',task_now());
   END IF;
   CALL task_try_ready(tid,ckey);
   IF assignee IS NOT NULL AND (SELECT state FROM task WHERE id=tid)='ready' THEN
     SET aid=(SELECT id FROM agent WHERE BINARY agent_key=BINARY assignee);
     IF aid IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable'; END IF;
     CALL task_assign_to(tid,aid,ckey,'core');
   END IF;
   CALL task_record_request(ckey,'create',tid,'core');
 END IF;
 COMMIT;
 CALL task_result(ckey);
END//

-- Generic core transitions of A.4.2 that need no extra data.
CREATE OR REPLACE PROCEDURE task_core_step(IN tid BIGINT UNSIGNED,IN expected BIGINT UNSIGNED,IN rkey VARCHAR(160),IN next_state VARCHAR(20))
SQL SECURITY DEFINER
body: BEGIN
 DECLARE hit BOOL;
 DECLARE ev BIGINT UNSIGNED;
 DECLARE was VARCHAR(20);
 DECLARE found BIGINT UNSIGNED;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 IF NOT task_valid_key(rkey) OR next_state IS NULL OR BINARY next_state NOT IN ('ready','waiting_human','waiting_limit','failed') THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 SELECT id,state INTO found,was FROM task WHERE id=tid FOR UPDATE;
 IF found IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable'; END IF;
 CALL task_replay(rkey,'core_step',tid,'core',hit);
 IF hit THEN COMMIT; CALL task_result(rkey); LEAVE body; END IF;
 CALL task_check_version(tid,expected);
 IF was='new' AND next_state='ready' AND EXISTS (SELECT 1 FROM task_dependency d JOIN task p ON p.id=d.depends_on_task_id
     WHERE d.task_id=tid AND d.kind='hard' AND p.state<>'done') THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='dependency_pending';
 END IF;
 IF was IN ('assigned','notified','claimed','in_progress') THEN CALL task_clear_lease(tid,'withdrawn'); END IF;
 IF was IN ('waiting_limit','waiting_human') THEN UPDATE task SET limit_reset_at=NULL WHERE id=tid; END IF;
 CALL task_move(tid,next_state,'core_step','core','core',NULL,rkey,NULL,ev);
 CALL task_record_request(rkey,'core_step',tid,'core');
 COMMIT;
 CALL task_result(rkey);
END//

CREATE OR REPLACE PROCEDURE task_core_assign(IN tid BIGINT UNSIGNED,IN expected BIGINT UNSIGNED,IN rkey VARCHAR(160),IN assignee VARCHAR(120))
SQL SECURITY DEFINER
body: BEGIN
 DECLARE hit BOOL;
 DECLARE found BIGINT UNSIGNED;
 DECLARE aid BIGINT UNSIGNED;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 IF NOT task_valid_key(rkey) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request'; END IF;
 SELECT id INTO found FROM task WHERE id=tid FOR UPDATE;
 IF found IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable'; END IF;
 CALL task_replay(rkey,'assign',tid,'core',hit);
 IF hit THEN COMMIT; CALL task_result(rkey); LEAVE body; END IF;
 CALL task_check_version(tid,expected);
 IF (SELECT state FROM task WHERE id=tid)<>'ready' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_transition'; END IF;
 SET aid=(SELECT id FROM agent WHERE BINARY agent_key=BINARY assignee);
 IF aid IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable'; END IF;
 CALL task_assign_to(tid,aid,rkey,'core');
 CALL task_record_request(rkey,'assign',tid,'core');
 COMMIT;
 CALL task_result(rkey);
END//

-- Expired leases, one task per transaction. Nothing is re-run: work with side effects becomes unknown_result.
CREATE OR REPLACE PROCEDURE task_core_sweep()
SQL SECURITY DEFINER
BEGIN
 DECLARE tid BIGINT UNSIGNED;
 DECLARE was VARCHAR(20);
 DECLARE epoch BIGINT UNSIGNED;
 DECLARE effects BOOL;
 DECLARE ev BIGINT UNSIGNED;
 DECLARE rkey VARCHAR(160);
 DECLARE moved INT UNSIGNED DEFAULT 0;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 sweep: LOOP
   START TRANSACTION;
   SET tid=NULL;
   SELECT id,state,lease_epoch,has_side_effects INTO tid,was,epoch,effects FROM task
     WHERE state IN ('claimed','in_progress') AND lease_expires_at<=task_now() ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED;
   IF tid IS NULL THEN COMMIT; LEAVE sweep; END IF;
   SET rkey=CONCAT('sweep:',tid,':',epoch);
   CALL task_clear_lease(tid,'lease_expired');
   IF was='claimed' THEN
     CALL task_move(tid,'ready','lease_expired','core','core',NULL,rkey,NULL,ev);
   ELSEIF effects THEN
     CALL task_move(tid,'unknown_result','lease_expired','core','core',NULL,rkey,NULL,ev);
   ELSE
     CALL task_retry_or_fail(tid,'lease_expired',rkey,NULL);
   END IF;
   CALL task_record_request(rkey,'sweep',tid,'core');
   COMMIT;
   SET moved=moved+1;
 END LOOP;
 SELECT moved;
END//

-- Outbox: lease due rows to this dispatcher. Each row is in_flight until reported or locked_until.
CREATE OR REPLACE PROCEDURE task_outbox_claim(IN batch INT UNSIGNED,IN lock_seconds INT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE oid BIGINT UNSIGNED;
 DECLARE taken INT UNSIGNED DEFAULT 0;
 DECLARE ids VARCHAR(4000) CHARACTER SET ascii DEFAULT ',';
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 IF batch IS NULL OR batch NOT BETWEEN 1 AND 20 OR lock_seconds IS NULL OR lock_seconds NOT BETWEEN 5 AND 600 THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 -- A dispatcher that stopped mid-send leaves an unknown outcome behind.
 CALL task_outbox_expire();
 START TRANSACTION;
 claim: WHILE taken<batch DO
   SET oid=NULL;
   SELECT id INTO oid FROM task_outbox WHERE state='pending' AND next_attempt_at<=task_now()
     ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED;
   IF oid IS NULL THEN LEAVE claim; END IF;
   UPDATE task_outbox SET state='in_flight',attempts=attempts+1,locked_until=task_now()+INTERVAL lock_seconds SECOND,
     claimed_at=task_now(),updated_at=task_now() WHERE id=oid;
   SET ids=CONCAT(ids,oid,','), taken=taken+1;
 END WHILE;
 COMMIT;
 SELECT id AS outbox_id,task_id,kind,target_type,target_ref,channel,idempotency_key,payload_json,attempts AS attempt_no
 FROM task_outbox WHERE LOCATE(CONCAT(',',id,','),ids)>0 ORDER BY id;
END//

CREATE OR REPLACE PROCEDURE task_outbox_apply(IN oid BIGINT UNSIGNED,IN attempt INT UNSIGNED,IN outcome VARCHAR(16),
 IN receipt VARCHAR(190),IN err VARCHAR(64))
SQL SECURITY DEFINER
BEGIN
 DECLARE tid BIGINT UNSIGNED;
 DECLARE task_attempt INT UNSIGNED;
 DECLARE made INT UNSIGNED;
 DECLARE repeats INT UNSIGNED;
 DECLARE started DATETIME(6);
 DECLARE ev BIGINT UNSIGNED;
 DECLARE next_state VARCHAR(20);
 DECLARE rkey VARCHAR(160);
 SELECT task_id,task_attempt_no,attempts,unknown_repeats,claimed_at INTO tid,task_attempt,made,repeats,started
   FROM task_outbox WHERE id=oid AND state='in_flight' FOR UPDATE;
 IF tid IS NULL OR made<>attempt THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='delivery_stale'; END IF;
 INSERT INTO task_delivery(outbox_id,attempt_no,started_at,finished_at,result,channel_receipt_ref,error_code)
   VALUES(oid,attempt,started,task_now(),outcome,receipt,err);
 SET rkey=CONCAT('wake:',oid,':',attempt);
 IF outcome='delivered' THEN SET next_state='delivered';
 ELSEIF outcome='rejected' THEN SET next_state='failed';
 ELSEIF outcome='unknown' AND repeats=0 AND made<5 THEN SET next_state='pending';
 ELSEIF outcome='unknown' THEN SET next_state='unknown_result';
 ELSEIF made>=5 THEN SET next_state='undeliverable';
 ELSE SET next_state='pending';
 END IF;
 UPDATE task_outbox SET state=next_state,locked_until=NULL,updated_at=task_now(),
   unknown_repeats=unknown_repeats+IF(outcome='unknown' AND next_state='pending',1,0),
   next_attempt_at=CASE WHEN outcome='unknown' THEN task_now()
     ELSE task_now()+INTERVAL CAST(LEAST(60*POW(2,made),3600) AS UNSIGNED) SECOND END
   WHERE id=oid;
 -- The task moves only if it still waits for this very assignment.
 SELECT id INTO tid FROM task WHERE id=tid FOR UPDATE;
 IF EXISTS (SELECT 1 FROM task WHERE id=tid AND state='assigned' AND attempt_no=task_attempt) THEN
   IF next_state='delivered' THEN
     CALL task_move(tid,'notified','wake_delivered','core','core',NULL,rkey,CONCAT('{"outbox_id":',oid,'}'),ev);
   ELSEIF next_state IN ('undeliverable','failed') THEN
     CALL task_close_assignment(tid,'undeliverable');
     CALL task_move(tid,'ready','wake_undeliverable','core','core',NULL,rkey,CONCAT('{"outbox_id":',oid,'}'),ev);
     IF (SELECT attempt_no>=max_attempts FROM task WHERE id=tid) THEN
       CALL task_move(tid,'waiting_human','attempts_exhausted','core','core',NULL,rkey,NULL,ev);
     END IF;
   END IF;
 END IF;
END//

CREATE OR REPLACE PROCEDURE task_outbox_expire()
SQL SECURITY DEFINER
BEGIN
 DECLARE oid BIGINT UNSIGNED;
 DECLARE made INT UNSIGNED;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 expire: LOOP
   START TRANSACTION;
   SET oid=NULL;
   SELECT id,attempts INTO oid,made FROM task_outbox WHERE state='in_flight' AND locked_until<=task_now()
     ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED;
   IF oid IS NULL THEN COMMIT; LEAVE expire; END IF;
   CALL task_outbox_apply(oid,made,'unknown',NULL,'lock_expired');
   COMMIT;
 END LOOP;
END//

CREATE OR REPLACE PROCEDURE task_outbox_report(IN oid BIGINT UNSIGNED,IN attempt INT UNSIGNED,IN outcome VARCHAR(16),
 IN receipt VARCHAR(190),IN err VARCHAR(64))
SQL SECURITY DEFINER
BEGIN
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 IF outcome IS NULL OR BINARY outcome NOT IN ('delivered','rejected','timeout','unknown','error')
    OR (receipt IS NOT NULL AND NOT task_valid_ref(receipt)) OR (err IS NOT NULL AND BINARY err NOT REGEXP '^[a-z0-9_]{1,64}$') THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 CALL task_outbox_apply(oid,attempt,outcome,receipt,err);
 COMMIT;
 SELECT o.id AS outbox_id,o.state AS outbox_state,o.attempts,o.next_attempt_at,t.id AS task_id,t.state AS task_state
 FROM task_outbox o JOIN task t ON t.id=o.task_id WHERE o.id=oid;
END//

-- ---------------------------------------------------------------- first plan (onboarding)
-- Each owner_migration_attempt is one attempt of one regular task per (thread, provider).
-- The console process is the runtime of the manager's official application.
-- The onboarding request that holds the latest assignment of a first-plan task.
CREATE OR REPLACE FUNCTION task_plan_session(tid BIGINT UNSIGNED) RETURNS CHAR(36) CHARACTER SET ascii
NOT DETERMINISTIC READS SQL DATA SQL SECURITY DEFINER
RETURN (SELECT session_id FROM task_assignment WHERE task_id=tid ORDER BY id DESC LIMIT 1)//

CREATE OR REPLACE PROCEDURE task_plan_mirror(IN thread_ref INT UNSIGNED,IN provider_ref BIGINT UNSIGNED,
 IN rid CHAR(36),IN status_in VARCHAR(16),IN reply_digest CHAR(64),IN is_new_attempt BOOL)
SQL SECURITY DEFINER
BEGIN
 DECLARE tid BIGINT UNSIGNED;
 DECLARE existed BOOL;
 DECLARE was VARCHAR(20);
 DECLARE aid BIGINT UNSIGNED;
 DECLARE ev BIGINT UNSIGNED;
 DECLARE rkey VARCHAR(160);
 DECLARE plan_ref VARCHAR(64);
 DECLARE runtime VARCHAR(160);
 SET plan_ref=CONCAT(thread_ref,':',provider_ref), rkey=CONCAT('plan:',rid,IF(is_new_attempt,'',CONCAT(':',status_in)));
 SET runtime=CONCAT('console-runtime:',COALESCE((SELECT provider_key FROM provider WHERE id=provider_ref),provider_ref));
 SET aid=(SELECT agent_id FROM owner_manager_identity WHERE provider_id=provider_ref);
 SET tid=(SELECT MAX(id) FROM task WHERE legacy_source='owner_migration_plan' AND legacy_id=plan_ref
   AND state NOT IN ('done','cancelled','failed'));
 IF NOT is_new_attempt AND NOT (task_plan_session(tid)<=>rid
     OR (task_plan_session(tid) IS NULL AND EXISTS (SELECT 1 FROM task WHERE id=tid AND idempotency_key=CONCAT('plan:',rid)))) THEN
   SET tid=NULL;
 END IF;
 IF tid IS NOT NULL OR is_new_attempt THEN
   IF tid IS NULL THEN
     INSERT INTO task(idempotency_key,title,thread_id,origin,created_by_ref,state,priority,required_trust_level,
       max_attempts,has_side_effects,legacy_source,legacy_id,created_at,updated_at)
     VALUES(CONCAT('plan:',rid),'Pripraviť plán migrácie existujúceho ekosystému do Redimo Nexus.',thread_ref,'owner','owner',
       'new','P1','D3',20,TRUE,'owner_migration_plan',plan_ref,task_now(),task_now());
     SET tid=LAST_INSERT_ID();
     CALL task_append_event(tid,'created',NULL,'new','owner','owner',NULL,rkey,NULL,ev);
   END IF;
   SELECT state INTO was FROM task WHERE id=tid FOR UPDATE;
   IF is_new_attempt THEN
     IF was='new' THEN CALL task_move(tid,'ready','dependencies_done','core','core',NULL,rkey,NULL,ev); END IF;
     IF was='unknown_result' THEN CALL task_move(tid,'ready','reconciled','core','core',NULL,rkey,'{"requested_by":"owner"}',ev); END IF;
     IF was IN ('assigned','notified') THEN
       CALL task_close_assignment(tid,'superseded');
       CALL task_move(tid,'ready','superseded','core','core',NULL,rkey,NULL,ev);
     END IF;
     IF was IN ('in_progress','claimed') THEN
       CALL task_clear_lease(tid,'superseded');
       CALL task_move(tid,IF(was='claimed','ready','unknown_result'),'superseded','core','core',NULL,rkey,NULL,ev);
       IF was='in_progress' THEN CALL task_move(tid,'ready','reconciled','core','core',NULL,rkey,'{"requested_by":"owner"}',ev); END IF;
     END IF;
     IF (SELECT state FROM task WHERE id=tid) IN ('waiting_human','waiting_limit') THEN
       CALL task_move(tid,'ready','resumed','owner','owner',NULL,rkey,NULL,ev);
     END IF;
     -- The console delivers this brief itself, so the assignment queues no wake.
     UPDATE task SET assigned_agent_id=NULL,attempt_no=attempt_no+1 WHERE id=tid;
     INSERT INTO task_assignment(task_id,attempt_no,agent_id,assigned_at,reason_json)
       SELECT id,attempt_no,aid,task_now(),CONCAT('{"provider_id":',provider_ref,'}') FROM task WHERE id=tid;
     CALL task_move(tid,'assigned','assigned','core','owner',aid,rkey,CONCAT('{"provider_id":',provider_ref,'}'),ev);
     UPDATE task SET assigned_agent_id=aid WHERE id=tid;
     UPDATE task SET lease_epoch=lease_epoch+1,lease_session=rid,lease_login=runtime,heartbeat_at=task_now(),
       lease_expires_at=task_now()+INTERVAL 15 MINUTE,author_model_family=IF(aid IS NULL,NULL,task_agent_family(aid)) WHERE id=tid;
     UPDATE task_assignment a JOIN task t ON t.id=a.task_id SET a.lease_epoch=t.lease_epoch,a.login_name=runtime,a.session_id=rid,
       a.claimed_at=task_now() WHERE a.task_id=tid AND a.released_at IS NULL;
     CALL task_move(tid,'claimed','claimed','agent',runtime,aid,rkey,NULL,ev);
     CALL task_move(tid,'in_progress','started','agent',runtime,aid,rkey,NULL,ev);
   END IF;
   SET was=(SELECT state FROM task WHERE id=tid);
   IF status_in='answered' AND was IN ('in_progress','unknown_result') THEN
     UPDATE task SET evidence_ref=CONCAT('sha256:',reply_digest) WHERE id=tid;
     CALL task_clear_lease(tid,'submitted');
     IF was='in_progress' THEN CALL task_move(tid,'submitted','submitted','agent',runtime,aid,rkey,NULL,ev);
     ELSE CALL task_move(tid,'submitted','reconciled','core','core',NULL,rkey,NULL,ev); END IF;
     CALL task_after_submit(tid,rkey);
   ELSEIF status_in='uncertain' AND was='in_progress' THEN
     CALL task_clear_lease(tid,'outcome_unknown');
     CALL task_move(tid,'unknown_result','outcome_unknown','core','core',NULL,rkey,NULL,ev);
   ELSEIF status_in='not_sent' AND was IN ('in_progress','unknown_result') THEN
     CALL task_clear_lease(tid,'not_sent');
     CALL task_move(tid,'ready',IF(was='in_progress','not_sent','reconciled'),'core','core',NULL,rkey,NULL,ev);
   END IF;
 END IF;
END//
-- ---------------------------------------------------------------- first-plan mirror queue
-- Migration rule c (non-refusing trigger on an existing table).
-- task_book_plan_insert (AFTER INSERT) and task_book_plan_update (AFTER UPDATE, on a status
-- change) are triggers on owner_migration_attempt, a table of an earlier unit that the
-- onboarding writer of the previous release keeps writing. This unit stays an expand unit
-- because of the following properties of those triggers.
-- What the trigger does: it calls task_mirror_enqueue, which makes at most one write, an
-- append to task_mirror_event (the mirror queue). It never reads, locks or changes a row of
-- the task book. task_plan_reconcile (the processor) mirrors the queue into the book later,
-- each plan in its own transaction, and records its own failures in task_mirror_failure.
-- Why it does not refuse the write: the queue has only an auto-increment primary key, no
-- unique or foreign key and no locking reader, so the append cannot conflict with another
-- row. Any other error of the append (for example a full table or a changed table) is caught;
-- one failure row is appended instead, inside its own CONTINUE handler, and if even that fails
-- the onboarding write still proceeds. The lost event is repaired by task_plan_reconcile from
-- the latest attempt of every (thread, provider), which it reads from owner_migration_attempt.
-- Deadlock (1213, SQLSTATE 40001) and the other conditions that mean the server has rolled
-- back the statement or the transaction (1205 lock wait timeout, 1317 and 1927 interrupted or
-- killed, 1969 statement timeout) are never consumed: a more specific handler re-raises them
-- with RESIGNAL (a handler for an error number takes precedence over SQLEXCEPTION). After a
-- deadlock MariaDB has already rolled back the whole transaction; continuing would make the
-- onboarding statement look successful while its write is gone. With RESIGNAL the onboarding
-- statement fails visibly with the same error and the caller can repeat it, exactly as without
-- the trigger.
-- Why it never waits for task book locks: the trigger path touches no task book row, and the
-- processor reads the queue only with consistent (non-locking) reads, so no lock of the book,
-- of the queue or of the processor can make the onboarding writer wait.
-- No START TRANSACTION, COMMIT, ROLLBACK or savepoint on the trigger path.
-- Proof, in the task-book mode of tools/test-manager-bootstrap.sh (tools/test_task_book.py):
-- "mirror queue: a held task book lock does not delay onboarding ...", "mirror queue: a
-- deadlock (1213) in the queue write fails the onboarding statement ...", "mirror queue: another
-- queue write error keeps the onboarding write ...", "mirror queue: a failing failure row ...",
-- "onboarding: a forced mirror failure in the processor ..." and "mirror queue: queue and
-- reconciliation in both orders, twice, give one plan ..."; the fresh mode runs the real
-- onboarding and the processor.
-- Residual cases, stated plainly:
-- * The first plan is in the book only after the processor has run, not at once. Nothing in
--   this unit runs it automatically (see the documentation, "Running the processor").
-- * Lost connection or server stop: the server rolls back the open transaction, the queue row
--   with it, exactly as it would without the trigger; nothing partial remains.
-- * Events that commit out of id order may be handled in a later run; the final state is
--   always the latest attempt, which reconciliation enforces in every run.
-- * The queue and the processor's progress table only grow; pruning is a later decision.
-- The append_only triggers above are on tables this unit creates (migration rule a).
CREATE OR REPLACE PROCEDURE task_mirror_enqueue(IN thread_ref INT UNSIGNED,IN provider_ref BIGINT UNSIGNED,
 IN rid CHAR(36),IN status_in VARCHAR(16),IN reply_digest CHAR(64),IN is_new_attempt BOOL)
SQL SECURITY DEFINER
BEGIN
 DECLARE errno INT;
 DECLARE msg_text VARCHAR(512);
 -- A rolled-back statement or transaction always reaches the caller.
 DECLARE EXIT HANDLER FOR 1213, 1205, 1317, 1927, 1969, SQLSTATE '40001' RESIGNAL;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION
 BEGIN
   GET DIAGNOSTICS CONDITION 1 errno=MYSQL_ERRNO, msg_text=MESSAGE_TEXT;
   BEGIN
     -- Not even a failure row may fail the onboarding write; reconciliation repairs the plan.
     DECLARE EXIT HANDLER FOR 1213, 1205, 1317, 1927, 1969, SQLSTATE '40001' RESIGNAL;
     DECLARE CONTINUE HANDLER FOR SQLEXCEPTION BEGIN END;
     INSERT INTO task_mirror_failure(failed_at,thread_id,provider_id,request_id,attempt_status,error_code)
     VALUES(task_now(),thread_ref,provider_ref,rid,LEFT(status_in,16),
       IF(errno=1644 AND BINARY msg_text REGEXP '^[a-z0-9_]{1,64}$',msg_text,CONCAT('sql_',errno)));
   END;
 END;
 INSERT INTO task_mirror_event(queued_at,thread_id,provider_id,request_id,attempt_status,reply_sha256,is_new_attempt)
 VALUES(task_now(),thread_ref,provider_ref,rid,LEFT(status_in,16),reply_digest,is_new_attempt);
END//
CREATE OR REPLACE TRIGGER task_book_plan_insert AFTER INSERT ON owner_migration_attempt FOR EACH ROW
 CALL task_mirror_enqueue(NEW.thread_id,NEW.provider_id,NEW.request_id,NEW.status,
   IF(NEW.status='answered',SHA2(NEW.reply,256),NULL),TRUE)//
CREATE OR REPLACE TRIGGER task_book_plan_update AFTER UPDATE ON owner_migration_attempt FOR EACH ROW
BEGIN
 IF NEW.status<>OLD.status THEN
   CALL task_mirror_enqueue(NEW.thread_id,NEW.provider_id,NEW.request_id,NEW.status,
     IF(NEW.status='answered',SHA2(NEW.reply,256),NULL),FALSE);
 END IF;
END//

-- TRUE when this attempt, or a later attempt of the same plan, is already in the book.
CREATE OR REPLACE FUNCTION task_plan_attempt_mirrored(rid CHAR(36)) RETURNS BOOL
NOT DETERMINISTIC READS SQL DATA SQL SECURITY DEFINER
RETURN EXISTS (SELECT 1 FROM owner_migration_attempt a
 JOIN owner_migration_attempt b ON b.thread_id=a.thread_id AND b.provider_id=a.provider_id AND b.attempt_no>=a.attempt_no
 JOIN task t ON t.legacy_source='owner_migration_plan' AND t.legacy_id=CONCAT(a.thread_id,':',a.provider_id)
 WHERE a.request_id=rid AND (t.idempotency_key=CONCAT('plan:',b.request_id)
   OR EXISTS (SELECT 1 FROM task_assignment s WHERE s.task_id=t.id AND s.session_id=b.request_id)))//

-- The processor: mirror one queue event (event_ref) or one reconciled plan (event_ref NULL) in
-- its own transaction. Processors are serialised on the single task_mirror_processor row; the
-- onboarding writer never touches that row. A new attempt that is already in the book (from
-- the queue or from reconciliation) is only advanced, never started twice. A failure is rolled
-- back and recorded in task_mirror_failure; reconciliation repairs the plan later.
CREATE OR REPLACE PROCEDURE task_plan_apply(IN event_ref BIGINT UNSIGNED,IN thread_ref INT UNSIGNED,
 IN provider_ref BIGINT UNSIGNED,IN rid CHAR(36),IN status_in VARCHAR(16),IN reply_digest CHAR(64),
 IN is_new_attempt BOOL,OUT changed BOOL)
SQL SECURITY DEFINER
BEGIN
 DECLARE errno INT;
 DECLARE msg_text VARCHAR(512);
 DECLARE events_before BIGINT UNSIGNED;
 DECLARE lock_row TINYINT UNSIGNED;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION
 BEGIN
   GET DIAGNOSTICS CONDITION 1 errno=MYSQL_ERRNO, msg_text=MESSAGE_TEXT;
   ROLLBACK;
   START TRANSACTION;
   INSERT INTO task_mirror_failure(failed_at,thread_id,provider_id,request_id,attempt_status,error_code)
   VALUES(task_now(),thread_ref,provider_ref,rid,LEFT(status_in,16),
     IF(errno=1644 AND BINARY msg_text REGEXP '^[a-z0-9_]{1,64}$',msg_text,CONCAT('sql_',errno)));
   IF event_ref IS NOT NULL THEN
     INSERT IGNORE INTO task_mirror_applied(event_id,applied_at,outcome) VALUES(event_ref,task_now(),'failed');
   END IF;
   COMMIT;
   SET changed=FALSE;
 END;
 SET changed=FALSE;
 START TRANSACTION;
 SELECT id INTO lock_row FROM task_mirror_processor WHERE id=1 FOR UPDATE;
 apply: BEGIN
   IF event_ref IS NOT NULL AND EXISTS (SELECT 1 FROM task_mirror_applied WHERE event_id=event_ref) THEN
     LEAVE apply;                                    -- another processor has handled it
   END IF;
   SET events_before=(SELECT COALESCE(MAX(id),0) FROM task_event);
   CALL task_plan_mirror(thread_ref,provider_ref,rid,status_in,reply_digest,
     is_new_attempt AND NOT task_plan_attempt_mirrored(rid));
   SET changed=(SELECT COALESCE(MAX(id),0) FROM task_event)>events_before;
   IF event_ref IS NOT NULL THEN
     INSERT INTO task_mirror_applied(event_id,applied_at,outcome) VALUES(event_ref,task_now(),IF(changed,'mirrored','skipped'));
   END IF;
 END;
 COMMIT;
END//
-- Drain the queue in id order. Consistent reads only: the queue is never locked.
CREATE OR REPLACE PROCEDURE task_mirror_drain_run(OUT handled INT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE eid BIGINT UNSIGNED;
 DECLARE last_event BIGINT UNSIGNED DEFAULT 0;
 DECLARE thread_ref INT UNSIGNED;
 DECLARE provider_ref BIGINT UNSIGNED;
 DECLARE rid CHAR(36);
 DECLARE status_in VARCHAR(16);
 DECLARE digest CHAR(64);
 DECLARE is_new BOOL;
 DECLARE changed BOOL;
 SET handled=0;
 events: LOOP
   SET eid=(SELECT MIN(e.id) FROM task_mirror_event e WHERE e.id>last_event
     AND NOT EXISTS (SELECT 1 FROM task_mirror_applied p WHERE p.event_id=e.id));
   IF eid IS NULL THEN LEAVE events; END IF;
   SET last_event=eid;
   SELECT thread_id,provider_id,request_id,attempt_status,reply_sha256,is_new_attempt
     INTO thread_ref,provider_ref,rid,status_in,digest,is_new FROM task_mirror_event WHERE id=eid;
   CALL task_plan_apply(eid,thread_ref,provider_ref,rid,status_in,digest,is_new,changed);
   IF changed THEN SET handled=handled+1; END IF;
 END LOOP;
END//
-- Repair missing and lagging first-plan mirrors from the latest attempt per (thread, provider),
-- read without locks from owner_migration_attempt. Idempotent: an attempt already in the book is
-- only advanced to its current status.
CREATE OR REPLACE PROCEDURE task_plan_reconcile_attempts(OUT repaired INT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE rid CHAR(36);
 DECLARE thread_ref INT UNSIGNED;
 DECLARE provider_ref BIGINT UNSIGNED;
 DECLARE status_now VARCHAR(16);
 DECLARE digest CHAR(64);
 DECLARE changed BOOL;
 DECLARE last_thread INT UNSIGNED DEFAULT 0;
 DECLARE last_provider BIGINT UNSIGNED DEFAULT 0;
 SET repaired=0;
 plans: LOOP
   SET rid=(SELECT a.request_id FROM owner_migration_attempt a
     WHERE (a.thread_id>last_thread OR (a.thread_id=last_thread AND a.provider_id>last_provider))
     AND a.attempt_no=(SELECT MAX(b.attempt_no) FROM owner_migration_attempt b WHERE b.thread_id=a.thread_id AND b.provider_id=a.provider_id)
     ORDER BY a.thread_id,a.provider_id LIMIT 1);
   IF rid IS NULL THEN LEAVE plans; END IF;
   SELECT thread_id,provider_id,status,IF(status='answered',SHA2(reply,256),NULL) INTO thread_ref,provider_ref,status_now,digest
     FROM owner_migration_attempt WHERE request_id=rid;
   SET last_thread=thread_ref, last_provider=provider_ref;
   CALL task_plan_apply(NULL,thread_ref,provider_ref,rid,status_now,digest,TRUE,changed);
   IF changed THEN SET repaired=repaired+1; END IF;
 END LOOP;
END//
-- The processor run: the queue first, then reconciliation of every plan.
CREATE OR REPLACE PROCEDURE task_plan_reconcile_run(OUT repaired INT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE drained INT UNSIGNED;
 DECLARE reconciled INT UNSIGNED;
 CALL task_mirror_drain_run(drained);
 CALL task_plan_reconcile_attempts(reconciled);
 SET repaired=drained+reconciled;
END//
CREATE OR REPLACE PROCEDURE task_plan_reconcile()
SQL SECURITY DEFINER
BEGIN
 DECLARE repaired INT UNSIGNED;
 CALL task_plan_reconcile_run(repaired);
 SELECT repaired;
END//

-- ---------------------------------------------------------------- upgrade from m3
-- Existing data is kept where it is; the task book gets one imported row per history item.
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
       INSERT INTO task(idempotency_key,title,thread_id,message_id,origin,created_by_ref,state,required_trust_level,
         has_side_effects,evidence_ref,lease_epoch,legacy_source,legacy_id,recipient_provider_id,created_at,updated_at)
       SELECT ikey,LEFT(COALESCE(NULLIF(TRIM(SUBSTRING_INDEX(TRIM(o.body),'\n',1)),''),CONCAT('Task ',m.id)),200),
         m.thread_id,m.message_id,'import','import',target,'D3',TRUE,
         IF(m.evidence_sha256 IS NULL,NULL,CONCAT('sha256:',m.evidence_sha256)),m.lease_epoch,'m3_task',CAST(m.id AS CHAR),pid,
         task_now(),task_now()
       FROM m3_task m JOIN owner_message o ON o.id=m.message_id WHERE m.id=src;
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

CALL task_book_import_m3();

-- Owner view of the book, limited to the owner's own threads.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_task_book AS
 SELECT t.id AS task_id,t.thread_id,t.message_id,t.title,t.origin,t.state,t.priority,a.agent_key AS assigned_agent,
   t.attempt_no,t.max_attempts,t.row_version,t.lease_expires_at,t.review_required,t.has_side_effects,t.evidence_ref,
   t.limit_reset_at,t.due_at,t.created_at,t.updated_at
 FROM task t JOIN owner_console_threads s ON s.id=t.thread_id LEFT JOIN agent a ON a.id=t.assigned_agent_id;
GRANT SELECT ON nexus.owner_console_task_book TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_task_create TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_task_assign TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_task_decide TO nexus_owner_console;
-- Core dispatcher role. The installer grants it to no account; see docs.
CREATE ROLE IF NOT EXISTS nexus_task_core;
GRANT EXECUTE ON PROCEDURE nexus.task_core_create TO nexus_task_core;
GRANT EXECUTE ON PROCEDURE nexus.task_core_step TO nexus_task_core;
GRANT EXECUTE ON PROCEDURE nexus.task_core_assign TO nexus_task_core;
GRANT EXECUTE ON PROCEDURE nexus.task_core_add_dependency TO nexus_task_core;
GRANT EXECUTE ON PROCEDURE nexus.task_core_sweep TO nexus_task_core;
GRANT EXECUTE ON PROCEDURE nexus.task_plan_reconcile TO nexus_task_core;
GRANT EXECUTE ON PROCEDURE nexus.task_outbox_claim TO nexus_task_core;
GRANT EXECUTE ON PROCEDURE nexus.task_outbox_report TO nexus_task_core;
-- Agent procedures are granted per identity only (task_book.grant_statements); no role carries them.
