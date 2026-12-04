-- SPDX-License-Identifier: AGPL-3.0-only
-- Local administrator only. Install AFTER the reviewed pickup, Codex K1 and Grok K1 (grok-k1-pilot.sql) units.
-- team_pilot_check_dispatch reads manager_pair_effect.native_envelope, which grok-k1-pilot.sql adds.
USE nexus;
CREATE TABLE IF NOT EXISTS team_pilot_setting (
 mode ENUM('codex','claude') PRIMARY KEY,
 enabled BOOLEAN NOT NULL DEFAULT FALSE CHECK(enabled IN (0,1))
) ENGINE=InnoDB;
ALTER TABLE team_pilot_setting MODIFY mode ENUM('codex','claude','grok') NOT NULL;
INSERT INTO team_pilot_setting(mode) VALUES('codex'),('claude'),('grok')
 ON DUPLICATE KEY UPDATE mode=VALUES(mode);

DELIMITER //
CREATE OR REPLACE PROCEDURE team_pilot_require(IN wanted VARCHAR(8))
SQL SECURITY DEFINER
BEGIN
 DECLARE allowed BOOLEAN DEFAULT FALSE;
 SELECT enabled INTO allowed FROM team_pilot_setting WHERE mode=wanted LOCK IN SHARE MODE;
 IF NOT (allowed <=> 1) OR NOT team_pilot_schema_ready(wanted) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='team_pilot_disabled'; END IF;
END//
CREATE OR REPLACE TRIGGER team_pilot_check_dispatch BEFORE INSERT ON manager_pair_effect
FOR EACH ROW
BEGIN
 IF EXISTS (SELECT 1 FROM manager_pair_target b JOIN provider p ON p.id=b.provider_id
   WHERE b.message_id=NEW.message_id AND b.connection_id=NEW.connection_id AND p.provider_key='codex') THEN
   CALL team_pilot_require('codex');
   IF NOT EXISTS(SELECT 1 FROM manager_pair_review r WHERE r.message_id=NEW.message_id AND r.connection_id=NEW.connection_id
        AND r.export_sha256='0fede21970b822506b9a72aecf000abd7141dfbb903f7e60c2bdccdd370122fa'
        AND BINARY SHA2(r.export_text,256)=r.export_sha256) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='codex_pilot_assignment_changed'; END IF;
 ELSEIF EXISTS (SELECT 1 FROM manager_pair_target b JOIN provider p ON p.id=b.provider_id
   WHERE b.message_id=NEW.message_id AND b.connection_id=NEW.connection_id AND p.provider_key='grok') THEN
   CALL team_pilot_require('grok');
   -- Grok receives only the distributed public handbook, through its reviewed native envelope version (the same
   -- string manager_pair_k1_require_attempt in grok-k1-pilot.sql enforces).
   IF NOT (BINARY NEW.native_envelope <=> BINARY 'grok-build-1.0.98-device-title-and-answer-v1') OR NOT EXISTS(SELECT 1 FROM manager_pair_review r WHERE r.message_id=NEW.message_id
        AND r.connection_id=NEW.connection_id
        AND r.export_sha256='0fede21970b822506b9a72aecf000abd7141dfbb903f7e60c2bdccdd370122fa'
        AND BINARY SHA2(r.export_text,256)=r.export_sha256) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='grok_pilot_approval_changed'; END IF;
 ELSE
   -- Fail closed: Claude and any other provider have no reviewed pair transport.
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='pair_transport_unreviewed';
 END IF;
END//
CREATE OR REPLACE TRIGGER team_pilot_check_approval BEFORE INSERT ON manager_public_pickup FOR EACH ROW
BEGIN
 CALL team_pilot_require('claude');
END//
CREATE OR REPLACE TRIGGER team_pilot_check_pickup BEFORE UPDATE ON manager_public_pickup FOR EACH ROW
BEGIN
 IF OLD.collected_at IS NULL AND NEW.collected_at IS NOT NULL THEN CALL team_pilot_require('claude'); END IF;
END//
-- No application or worker receives EXECUTE on this administrator procedure or writes to settings.
CREATE OR REPLACE FUNCTION team_pilot_schema_ready(wanted VARCHAR(8)) RETURNS BOOLEAN
NOT DETERMINISTIC READS SQL DATA SQL SECURITY DEFINER
RETURN CASE BINARY wanted WHEN 'codex' THEN
   (SELECT COUNT(*) FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA=DATABASE()
       AND TRIGGER_NAME IN ('manager_pair_bind_recipient','manager_pair_k1_require_attempt','team_pilot_check_dispatch'))=3
   AND (SELECT COUNT(*) FROM information_schema.VIEWS WHERE TABLE_SCHEMA=DATABASE()
       AND TABLE_NAME IN ('owner_codex_k1_pilot','owner_pair_dispatch_status','owner_manager_pair_candidate'))=3
   AND EXISTS(SELECT 1 FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE()
       AND TABLE_NAME='manager_pair_effect' AND COLUMN_NAME='task_assignment_id')
 WHEN 'grok' THEN
   (SELECT COUNT(*) FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA=DATABASE()
       AND TRIGGER_NAME IN ('manager_pair_bind_recipient','manager_pair_k1_require_attempt','team_pilot_check_dispatch'))=3
   AND (SELECT COUNT(*) FROM information_schema.VIEWS WHERE TABLE_SCHEMA=DATABASE()
       AND TABLE_NAME IN ('owner_grok_k1_candidate','owner_grok_k1_status','owner_grok_k1_receipt'))=3
   AND EXISTS(SELECT 1 FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE()
       AND TABLE_NAME='manager_pair_effect' AND COLUMN_NAME='native_envelope')
 WHEN 'claude' THEN
   (SELECT COUNT(*) FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA=DATABASE()
       AND TRIGGER_NAME IN ('manager_pair_bind_recipient','reject_worker_pair_review',
           'team_pilot_check_approval','team_pilot_check_pickup'))=4
   AND (SELECT COUNT(*) FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA=DATABASE()
       AND ROUTINE_NAME IN ('owner_approve_public_pickup','agent_public_pickup','mcp_lease_check','mcp_thread_live'))=4
   AND (SELECT COUNT(*) FROM information_schema.VIEWS WHERE TABLE_SCHEMA=DATABASE()
       AND TABLE_NAME IN ('owner_public_pickup_candidate','owner_public_pickup_status'))=2
 ELSE FALSE END//
CREATE OR REPLACE PROCEDURE team_pilot_set(IN wanted VARCHAR(8),IN turn_on TINYINT)
SQL SECURITY DEFINER
BEGIN
 IF wanted IS NULL OR BINARY wanted NOT IN ('codex','claude','grok') OR turn_on IS NULL OR turn_on NOT IN (0,1) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_team_pilot_setting';
 END IF;
 IF turn_on=1 THEN
   IF NOT team_pilot_schema_ready(wanted) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='team_pilot_schema_incomplete'; END IF;
   IF wanted='codex' THEN
     SELECT assignment_id FROM owner_codex_k1_pilot LIMIT 0;
     SELECT assignment_id FROM owner_pair_dispatch_status LIMIT 0;
   ELSEIF wanted='grok' THEN
     SELECT assignment_id,task_id,state FROM owner_grok_k1_status LIMIT 0;
   ELSE
     SELECT terms,state FROM owner_public_pickup_status LIMIT 0;
   END IF;
 END IF;
 UPDATE team_pilot_setting SET enabled=turn_on WHERE mode=wanted;
END//
DELIMITER ;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_team_pilot_settings AS
 SELECT mode,enabled,IF(enabled,team_pilot_schema_ready(mode),1) AS schema_ready FROM team_pilot_setting;
GRANT SELECT ON nexus.owner_team_pilot_settings TO nexus_owner_console;
