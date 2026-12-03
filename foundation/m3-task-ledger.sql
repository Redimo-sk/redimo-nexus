-- SPDX-License-Identifier: AGPL-3.0-only
-- Shadow ledger: the held outbox contains only an ID. There is no transport grant or consumer.
USE nexus;
CREATE TABLE IF NOT EXISTS m3_task (
 id BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
 thread_id INT UNSIGNED NOT NULL REFERENCES owner_thread(id),
 message_id BIGINT UNSIGNED REFERENCES owner_message(id),
 request_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin UNIQUE,
 plan_request_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin UNIQUE REFERENCES owner_migration_attempt(request_id),
 state ENUM('queued','leased','effect_started','reported','uncertain','not_sent','plan_outcome_unconfirmed') NOT NULL,
 lease_epoch BIGINT UNSIGNED NOT NULL DEFAULT 0,
 holder VARCHAR(160) CHARACTER SET ascii COLLATE ascii_bin,
 session_ref CHAR(36) CHARACTER SET ascii COLLATE ascii_bin,
 lease_expires_at DATETIME(6),
 evidence_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin,
 revision BIGINT UNSIGNED NOT NULL DEFAULT 1,
 CHECK ((message_id IS NOT NULL AND request_id IS NOT NULL AND plan_request_id IS NULL) OR
        (message_id IS NULL AND request_id IS NULL AND plan_request_id IS NOT NULL))
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS m3_task_event (
 task_id BIGINT UNSIGNED NOT NULL REFERENCES m3_task(id),
 seq BIGINT UNSIGNED NOT NULL,
 old_state VARCHAR(32) CHARACTER SET ascii, new_state VARCHAR(32) CHARACTER SET ascii NOT NULL,
 lease_epoch BIGINT UNSIGNED NOT NULL,
 actor_ref VARCHAR(160) CHARACTER SET ascii NOT NULL,
 occurred_at DATETIME(6) NOT NULL, evidence_sha256 CHAR(64) CHARACTER SET ascii,
 previous_hash CHAR(64) CHARACTER SET ascii, event_hash CHAR(64) CHARACTER SET ascii NOT NULL,
 PRIMARY KEY(task_id,seq)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS m3_outbox (
 task_id BIGINT UNSIGNED PRIMARY KEY REFERENCES m3_task(id),
 mode ENUM('held') NOT NULL DEFAULT 'held'
) ENGINE=InnoDB;
-- Explicit private SQL identities per thread. No implicit grant when an owner creates a task.
CREATE TABLE IF NOT EXISTS m3_shadow_worker_scope (
 login_name VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 thread_id INT UNSIGNED NOT NULL REFERENCES owner_thread(id),
 PRIMARY KEY(login_name,thread_id)
) ENGINE=InnoDB;

DELIMITER //
-- Keep canonical serialization independent of the calling expression's SQL type.
CREATE OR REPLACE FUNCTION m3_event_digest(tid BIGINT UNSIGNED,n BIGINT UNSIGNED,
 prev_state VARCHAR(32),next_state VARCHAR(32),epoch BIGINT UNSIGNED,actor VARCHAR(160),
 stamp DATETIME(6),evidence CHAR(64),prior CHAR(64))
RETURNS CHAR(64) CHARACTER SET ascii DETERMINISTIC NO SQL SQL SECURITY INVOKER
RETURN SHA2(JSON_ARRAY(tid,n,prev_state,next_state,epoch,actor,
 DATE_FORMAT(stamp,'%Y-%m-%dT%H:%i:%s.%f'),evidence,prior),256)//
CREATE OR REPLACE PROCEDURE m3_append_event(IN tid BIGINT UNSIGNED,IN n BIGINT UNSIGNED,
 IN previous_state VARCHAR(32),IN next_state VARCHAR(32),IN epoch BIGINT UNSIGNED,IN evidence CHAR(64))
SQL SECURITY DEFINER
BEGIN
 DECLARE prior CHAR(64) DEFAULT NULL;
 DECLARE stamp DATETIME(6);
 DECLARE actor VARCHAR(160);
 SET stamp=UTC_TIMESTAMP(6), actor=USER();
 IF n>1 THEN
   SELECT event_hash INTO prior FROM m3_task_event WHERE task_id=tid AND seq=n-1;
   IF prior IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='event_chain_incomplete'; END IF;
 END IF;
 INSERT INTO m3_task_event VALUES(tid,n,previous_state,next_state,epoch,actor,stamp,evidence,prior,
   m3_event_digest(tid,n,previous_state,next_state,epoch,actor,stamp,evidence,prior));
END//
CREATE OR REPLACE TRIGGER m3_task_created AFTER INSERT ON m3_task FOR EACH ROW
BEGIN
 CALL m3_append_event(NEW.id,1,NULL,NEW.state,NEW.lease_epoch,NEW.evidence_sha256);
 INSERT INTO m3_outbox(task_id) VALUES(NEW.id);
END//
CREATE OR REPLACE TRIGGER m3_task_changed AFTER UPDATE ON m3_task FOR EACH ROW
BEGIN
 IF NEW.revision<>OLD.revision THEN
   CALL m3_append_event(NEW.id,NEW.revision,OLD.state,NEW.state,NEW.lease_epoch,NEW.evidence_sha256);
 END IF;
END//
CREATE OR REPLACE PROCEDURE owner_shadow_task_create(IN rid CHAR(36),IN scope_id INT UNSIGNED,IN msg BIGINT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE saved BIGINT UNSIGNED;
 DECLARE observed BIGINT UNSIGNED;
 DECLARE found_scope INT UNSIGNED;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 IF rid IS NULL OR BINARY rid NOT REGEXP '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 SELECT m.id INTO observed FROM owner_message m JOIN owner_console_threads t ON t.id=m.thread_id
   WHERE m.id=msg AND t.id=scope_id FOR UPDATE;
 IF observed IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable'; END IF;
 INSERT INTO m3_task(thread_id,message_id,request_id,state) VALUES(scope_id,msg,rid,'queued')
   ON DUPLICATE KEY UPDATE request_id=request_id;
 SELECT id,thread_id,message_id INTO saved,found_scope,observed FROM m3_task WHERE request_id=rid FOR UPDATE;
 IF found_scope<>scope_id OR observed<>msg THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict'; END IF;
 COMMIT;
 SELECT saved AS task_id;
END//
CREATE OR REPLACE PROCEDURE m3_shadow_step(IN tid BIGINT UNSIGNED, IN sid CHAR(36),
 IN expected_epoch BIGINT UNSIGNED, IN command_name VARCHAR(16), IN evidence CHAR(64))
SQL SECURITY DEFINER
BEGIN
 DECLARE current_state VARCHAR(32);
 DECLARE epoch BIGINT UNSIGNED;
 DECLARE principal VARCHAR(160);
 DECLARE session_id CHAR(36);
 DECLARE expiry,stamp DATETIME(6);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 IF sid IS NULL OR BINARY sid NOT REGEXP '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
    OR expected_epoch IS NULL OR command_name IS NULL
    OR BINARY command_name NOT IN ('claim','heartbeat','begin_effect','report','uncertain')
    OR (command_name='report' AND (evidence IS NULL OR BINARY evidence NOT REGEXP '^[0-9a-f]{64}$'))
    OR (command_name<>'report' AND evidence IS NOT NULL) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 SELECT t.state,t.lease_epoch,t.holder,t.session_ref,t.lease_expires_at INTO current_state,epoch,principal,session_id,expiry
 FROM m3_task t JOIN m3_shadow_worker_scope g ON g.thread_id=t.thread_id AND g.login_name=SUBSTRING_INDEX(USER(),'@',1)
 WHERE t.id=tid AND t.plan_request_id IS NULL AND SUBSTRING_INDEX(USER(),'@',-1)='localhost' FOR UPDATE;
 IF current_state IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable'; END IF;
 -- The caller can set its session timestamp. Reset it and measure wall-clock time
 -- after locking the row; expiry never grants a second permit for an in-flight effect.
 SET SESSION timestamp=DEFAULT;
 SET stamp=TIMESTAMPADD(MICROSECOND,CAST(UNIX_TIMESTAMP(SYSDATE(6))*1000000 AS SIGNED),'1970-01-01 00:00:00');
 IF current_state='effect_started' AND expiry<=stamp THEN
   UPDATE m3_task SET state='uncertain',revision=revision+1,lease_expires_at=NULL WHERE id=tid;
   COMMIT;
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='effect_uncertain';
 END IF;
 IF expected_epoch<>epoch THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='lease_lost'; END IF;
 IF command_name='claim' AND (current_state='queued' OR (current_state='leased' AND expiry<=stamp)) THEN
   UPDATE m3_task SET state='leased',holder=USER(),session_ref=sid,lease_epoch=lease_epoch+1,
      lease_expires_at=stamp+INTERVAL 15 MINUTE,revision=revision+1 WHERE id=tid;
   SET epoch=epoch+1;
 ELSEIF current_state IN ('leased','effect_started') AND principal=USER() AND session_id=sid AND expiry>stamp THEN
   CASE
     WHEN command_name='heartbeat' THEN UPDATE m3_task SET lease_expires_at=stamp+INTERVAL 15 MINUTE,revision=revision+1 WHERE id=tid;
     WHEN command_name='begin_effect' AND current_state='leased' THEN UPDATE m3_task SET state='effect_started',revision=revision+1 WHERE id=tid;
     WHEN command_name='report' THEN UPDATE m3_task SET state='reported',evidence_sha256=evidence,lease_expires_at=NULL,revision=revision+1 WHERE id=tid;
     WHEN command_name='uncertain' AND current_state='effect_started' THEN UPDATE m3_task SET state='uncertain',lease_expires_at=NULL,revision=revision+1 WHERE id=tid;
     ELSE SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_transition';
   END CASE;
 ELSE SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='lease_lost';
 END IF;
 COMMIT;
 SELECT epoch AS lease_epoch;
END//
-- Observe the existing transport atomically. No outbox permission to deliver a plan.
CREATE OR REPLACE TRIGGER m3_plan_insert AFTER INSERT ON owner_migration_attempt FOR EACH ROW
BEGIN
 INSERT INTO m3_task(thread_id,plan_request_id,state,evidence_sha256)
 VALUES(NEW.thread_id,NEW.request_id,
 CASE NEW.status WHEN 'answered' THEN 'reported' WHEN 'sending' THEN 'plan_outcome_unconfirmed' ELSE NEW.status END,
 IF(NEW.status='answered',SHA2(NEW.reply,256),NULL));
END//
CREATE OR REPLACE TRIGGER m3_plan_update AFTER UPDATE ON owner_migration_attempt FOR EACH ROW
BEGIN
 IF NEW.status<>OLD.status OR NOT (NEW.reply<=>OLD.reply) THEN
   UPDATE m3_task SET state=CASE NEW.status WHEN 'answered' THEN 'reported'
     WHEN 'sending' THEN 'plan_outcome_unconfirmed' ELSE NEW.status END,
     evidence_sha256=IF(NEW.status='answered',SHA2(NEW.reply,256),NULL),revision=revision+1
     WHERE plan_request_id=NEW.request_id;
 END IF;
END//
DELIMITER ;
-- Apply during fenced installation/upgrade. Existing attempts keep their original identifiers and statuses.
INSERT INTO m3_task(thread_id,plan_request_id,state,evidence_sha256)
 SELECT a.thread_id,a.request_id,CASE a.status WHEN 'answered' THEN 'reported' WHEN 'sending' THEN 'plan_outcome_unconfirmed' ELSE a.status END,
 IF(a.status='answered',SHA2(a.reply,256),NULL)
 FROM owner_migration_attempt a LEFT JOIN m3_task t ON t.plan_request_id=a.request_id WHERE t.id IS NULL;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_task_ledger AS
 SELECT t.id AS task_id,t.thread_id,t.message_id,t.plan_request_id,
   CASE WHEN t.state='effect_started' AND t.lease_expires_at<=UTC_TIMESTAMP(6) THEN 'uncertain' ELSE t.state END AS state,
   t.lease_epoch,t.lease_expires_at,t.evidence_sha256,o.mode AS outbox_mode
 FROM m3_task t JOIN owner_console_threads s ON s.id=t.thread_id JOIN m3_outbox o ON o.task_id=t.id;
GRANT SELECT ON nexus.owner_console_task_ledger TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_shadow_task_create TO nexus_owner_console;
-- The installer deliberately provisions no worker, sender or worker scope.
