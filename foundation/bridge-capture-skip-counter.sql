-- SPDX-License-Identifier: AGPL-3.0-only
-- Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- 2000786 (R7 B1.1 round 2, N1): the optional Codex capture of 0071 swallowed every ordinary SQL error (1370,
-- 1142, 1449, 1452 ...) and returned quietly when the reviewed_codex_pair_setting row singleton=1 was missing. The
-- owner message was saved with Codex as a recipient, Codex never got it and nobody could see why.
-- This unit keeps the behaviour (the message is saved as before; deadlocks, lock waits, interruptions and
-- rolled-back transactions are still re-raised) and makes every skip visible:
--  * bridge_capture_skip: one row per skipped capture, without any text: time, reason, MariaDB error number,
--    message and provider ids. Reasons: sql_error (the capture statement failed) and setting_missing (no
--    singleton=1 row although the message has a reviewed pair target); error_code NULL = number not available.
--    capture_enabled=0 is the owner's own stop
--    and is not counted. Only Codex recipients with a reviewed pair target are captured and counted; others leave
--    before the candidate view is opened. Each counter row is written under its own handler: the counter never
--    blocks the owner message (if it cannot be written either, the message stays saved, as with audit_gap).
--  * owner_bridge_capture_health: the counter for the owner console (SELECT for nexus_owner_console).
--  * bridge_owner_capture_candidate is created again with an explicit DEFINER (the account that runs this DDL,
--    root@localhost through nexus_migrate.py); the unit stops before any change unless that account exists.
-- The bytes of 0071 are unchanged; this unit replaces its view and trigger (CREATE OR REPLACE). No table, row or
-- grant is removed (No-Delete).
USE nexus;
DELIMITER //
BEGIN NOT ATOMIC
  DECLARE u VARCHAR(128) DEFAULT SUBSTRING(CURRENT_USER(), 1, CHAR_LENGTH(CURRENT_USER()) - CHAR_LENGTH(SUBSTRING_INDEX(CURRENT_USER(), '@', -1)) - 1);
  DECLARE h VARCHAR(255) DEFAULT SUBSTRING_INDEX(CURRENT_USER(), '@', -1);
  IF NOT EXISTS (SELECT 1 FROM mysql.user WHERE User = u AND Host = h) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'bridge_capture_definer_missing';
  END IF;
END//
DELIMITER ;

CREATE TABLE IF NOT EXISTS bridge_capture_skip (
 id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
 occurred_at DATETIME(3) NOT NULL,
 reason ENUM('sql_error','setting_missing') NOT NULL,
 error_code SMALLINT UNSIGNED NULL,
 message_id BIGINT UNSIGNED NOT NULL,
 provider_id BIGINT UNSIGNED NOT NULL,
 KEY ix_bridge_capture_skip_at (occurred_at),
 CONSTRAINT ck_bridge_capture_skip_code CHECK (reason = 'sql_error' OR error_code IS NULL)
) ENGINE=InnoDB;

INSERT INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id)
SELECT 'bridge_capture_skip','','T2','audit_chain','Skipped optional Codex capture of an owner message: time, reason, error number and ids. No text.','0101'
WHERE NOT EXISTS (SELECT 1 FROM data_class WHERE table_name='bridge_capture_skip' AND column_name='');

CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_bridge_capture_health AS
 SELECT COUNT(*) AS skipped,
        COALESCE(SUM(reason='sql_error'),0) AS sql_errors,
        COALESCE(SUM(reason='setting_missing'),0) AS setting_missing,
        MAX(occurred_at) AS last_skipped_at
 FROM bridge_capture_skip;
GRANT SELECT ON nexus.owner_bridge_capture_health TO nexus_owner_console;

CREATE OR REPLACE ALGORITHM=MERGE DEFINER=CURRENT_USER SQL SECURITY DEFINER VIEW bridge_owner_capture_candidate AS
 SELECT m.id AS message_id,b.provider_id,b.connection_id,b.source_sha256 AS source_sha,
        b.project_id,b.scope_epoch,b.policy_revision,b.manager_thread,rb.instance_id,rb.owner_id,
        terms.seq,terms.digest,rb.principal,m.request_id
 FROM owner_message m JOIN owner_thread th ON th.id=m.thread_id
 JOIN manager_pair_target b ON b.message_id=m.id
 JOIN provider p ON p.id=b.provider_id AND p.provider_key='codex'
 JOIN risk_console_binding rb ON rb.owner_id=th.owner_id
 JOIN risk_console_latest terms ON BINARY terms.principal=BINARY rb.principal AND terms.accepted=1
 WHERE m.draft_provider_id IS NULL AND b.source_sha256=BINARY SHA2(m.body,256);

DELIMITER //
CREATE OR REPLACE DEFINER=CURRENT_USER TRIGGER bridge_capture_owner_input AFTER INSERT ON owner_message_recipient FOR EACH ROW
 FOLLOWS codex_single_capture
capture: BEGIN
 DECLARE v_code INT UNSIGNED DEFAULT NULL;
 DECLARE v_count, v_i INT DEFAULT 0;
 DECLARE v_state CHAR(5);
 DECLARE v_errno INT UNSIGNED;
 -- A transaction already rolled back by the engine cannot be reported as saved.
 DECLARE EXIT HANDLER FOR 1213,1205,1317,1927,1969,SQLSTATE '40001' RESIGNAL;
 -- A bridge-only statement error must not roll back an otherwise valid local owner message, but it is counted.
 DECLARE EXIT HANDLER FOR SQLEXCEPTION
 BEGIN
   -- The error number of the first exception condition: earlier warnings and notes (class 00/01/02) and the stack
   -- trace entries MariaDB appends after the error (4094 "At line ...") are skipped; NULL when none is available.
   GET DIAGNOSTICS v_count = NUMBER;
   SET v_i = 1;
   WHILE v_i <= v_count AND v_code IS NULL DO
     GET DIAGNOSTICS CONDITION v_i v_state = RETURNED_SQLSTATE, v_errno = MYSQL_ERRNO;
     IF LEFT(v_state, 2) NOT IN ('00', '01', '02') AND v_errno <> 4094 THEN SET v_code = v_errno; END IF;
     SET v_i = v_i + 1;
   END WHILE;
   BEGIN
     DECLARE EXIT HANDLER FOR 1213,1205,1317,1927,1969,SQLSTATE '40001' RESIGNAL;
     -- The counter never blocks the owner message: if even this row cannot be written, the message stays saved
     -- (the same rule as audit_gap in audit-triggers.sql).
     DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN END;
     INSERT INTO bridge_capture_skip(occurred_at,reason,error_code,message_id,provider_id)
     VALUES (UTC_TIMESTAMP(3),'sql_error',LEAST(v_code,65535),NEW.message_id,NEW.provider_id);
   END;
 END;
 IF @p4_direct_request IS NULL OR NOT (@nexus_origin <=> 'console') THEN LEAVE capture; END IF;
 -- Only Codex recipients with a reviewed pair target can be captured (the candidate view selects provider_key='codex'
 -- and joins manager_pair_target): other recipients and messages without a target are neither captured nor counted,
 -- and the candidate view is not opened for them.
 IF NOT EXISTS (SELECT 1 FROM provider WHERE id=NEW.provider_id AND provider_key='codex') THEN LEAVE capture; END IF;
 IF NOT EXISTS (SELECT 1 FROM manager_pair_target WHERE message_id=NEW.message_id AND provider_id=NEW.provider_id)
 THEN LEAVE capture; END IF;
 IF NOT EXISTS (SELECT 1 FROM reviewed_codex_pair_setting WHERE singleton=1) THEN
   BEGIN
     DECLARE EXIT HANDLER FOR 1213,1205,1317,1927,1969,SQLSTATE '40001' RESIGNAL;
     DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN END;
     INSERT INTO bridge_capture_skip(occurred_at,reason,error_code,message_id,provider_id)
     VALUES (UTC_TIMESTAMP(3),'setting_missing',NULL,NEW.message_id,NEW.provider_id);
   END;
   LEAVE capture;
 END IF;
 IF NOT EXISTS (SELECT 1 FROM reviewed_codex_pair_setting WHERE singleton=1 AND capture_enabled=1)
 THEN LEAVE capture; END IF;
 -- MIN is used solely to project the one surviving tuple. Different grants never compete on order.
 INSERT INTO bridge_owner_input(message_id,provider_id,connection_id,source_sha)
 SELECT a.message_id,a.provider_id,MIN(a.connection_id),MIN(a.source_sha)
 FROM (
   SELECT DISTINCT message_id,provider_id,connection_id,source_sha,project_id,scope_epoch,
          policy_revision,manager_thread,instance_id,owner_id,seq,digest
   FROM bridge_owner_capture_candidate
   WHERE message_id=NEW.message_id AND provider_id=NEW.provider_id
     AND BINARY principal=BINARY @nexus_actor AND BINARY request_id=BINARY @p4_direct_request
 ) a GROUP BY a.message_id,a.provider_id HAVING COUNT(*)=1;
END//
DELIMITER ;
