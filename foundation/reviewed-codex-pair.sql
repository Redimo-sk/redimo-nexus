-- SPDX-License-Identifier: AGPL-3.0-only
-- Candidate, unnumbered. Install only through the reviewed schema migration release.
USE nexus;
CREATE TABLE IF NOT EXISTS reviewed_codex_pair_setting (
 singleton TINYINT PRIMARY KEY CHECK(singleton=1),
 enabled BOOLEAN NOT NULL DEFAULT FALSE CHECK(enabled IN (0,1))
) ENGINE=InnoDB;
INSERT INTO reviewed_codex_pair_setting(singleton) VALUES(1)
 ON DUPLICATE KEY UPDATE singleton=VALUES(singleton);
GRANT SELECT ON nexus.reviewed_codex_pair_setting TO nexus_owner_console;
DELIMITER //
CREATE OR REPLACE TRIGGER team_pilot_check_dispatch BEFORE INSERT ON manager_pair_effect
FOR EACH ROW FOLLOWS manager_pair_k1_require_attempt
BEGIN
 DECLARE allow_reviewed BOOLEAN DEFAULT FALSE;
 IF EXISTS (SELECT 1 FROM manager_pair_target b JOIN provider p ON p.id=b.provider_id
   WHERE b.message_id=NEW.message_id AND b.connection_id=NEW.connection_id AND p.provider_key='codex') THEN
   CALL team_pilot_require('codex');
   IF NOT EXISTS(SELECT 1 FROM manager_pair_review r WHERE r.message_id=NEW.message_id AND r.connection_id=NEW.connection_id
        AND r.export_sha256='0fede21970b822506b9a72aecf000abd7141dfbb903f7e60c2bdccdd370122fa'
        AND BINARY SHA2(r.export_text,256)=r.export_sha256) THEN
      SELECT enabled INTO allow_reviewed FROM reviewed_codex_pair_setting WHERE singleton=1 LOCK IN SHARE MODE;
      IF NOT (allow_reviewed <=> 1) OR NEW.task_assignment_id IS NOT NULL OR NEW.native_envelope IS NOT NULL
         OR NOT EXISTS (
           SELECT 1 FROM owner_manager_pair_candidate c
           WHERE c.message=NEW.message_id AND c.connection_id=NEW.connection_id AND c.provider='codex'
             AND c.mode='subscription' AND BINARY c.method=BINARY 'chatgpt_device'
             AND BINARY c.export_sha256=BINARY SHA2(c.preview,256)
             AND c.deadline>UTC_TIMESTAMP(6)
         ) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='reviewed_pair_unavailable'; END IF;
   END IF;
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
DELIMITER ;

-- Operational activation state only. Registration grants no model or external account access.
INSERT INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id) VALUES
 ('p4_owner_chat_intake','','T3','audit_chain','owner relationship, consent and source digest','0059'),
 ('p4_chat_session','','T3','while_active','personal terminal identity and binding','0059'),
 ('p4_chat_session','lease_sha','T4','while_active','restricted lease verification material','0059'),
 ('p4_chat_session','account_pin','T4','while_active','restricted personal account verification material','0059'),
 ('p4_chat_receipt','','T3','audit_chain','worker receipt with content fingerprint and personal response','0059'),
 ('p4_chat_receipt','lease_sha','T4','audit_chain','restricted bound lease verification material','0059'),
 ('p4_chat_receipt','receipt_sha','T4','audit_chain','restricted issuance verification material','0059'),
 ('reviewed_codex_pair_setting','','T1','installation','locally enabled reviewed Codex transport','0059')
ON DUPLICATE KEY UPDATE table_name=VALUES(table_name);
