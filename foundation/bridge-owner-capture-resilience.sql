-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
USE nexus;
-- Independent stop for future captures. Existing offers, approvals and receipts remain unchanged.
ALTER TABLE reviewed_codex_pair_setting ADD COLUMN IF NOT EXISTS capture_enabled BOOLEAN NOT NULL DEFAULT TRUE
 CHECK(capture_enabled IN (0,1));

-- Private source. No consumer gets SELECT or an additional capability. The trigger checks
-- both session markers separately. The source digest must match the stored message bytes.
CREATE OR REPLACE ALGORITHM=MERGE SQL SECURITY DEFINER VIEW bridge_owner_capture_candidate AS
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
CREATE OR REPLACE TRIGGER bridge_capture_owner_input AFTER INSERT ON owner_message_recipient FOR EACH ROW
 FOLLOWS codex_single_capture
capture: BEGIN
 -- A transaction already rolled back by the engine cannot be reported as saved.
 DECLARE EXIT HANDLER FOR 1213,1205,1317,1927,1969,SQLSTATE '40001' RESIGNAL;
 -- A bridge-only statement error must not roll back an otherwise valid local owner message.
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN END;
 IF @p4_direct_request IS NULL OR NOT (@nexus_origin <=> 'console') THEN LEAVE capture; END IF;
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
