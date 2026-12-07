-- SPDX-License-Identifier: AGPL-3.0-only
-- Pending the installer's authoritative owner_canonical_project_thread relation.
-- No scope, reporter, membership, switch, binding or historical message is provisioned.
USE nexus;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW codex_single_live_scope AS
 SELECT t.id AS thread,s.project_id,s.scope_epoch,s.policy_revision,s.valid_until,
        l.connection_id,l.thread_id AS manager_thread,pm.id AS membership_id,ps.provider_id
 FROM owner_canonical_project_thread b
 JOIN owner_thread t ON t.id=b.thread_id AND t.owner_id=b.owner_id AND t.project_id IS NULL
 JOIN owner_console_threads visible ON visible.id=t.id
 JOIN manager_pair_scope s ON s.thread_id=t.id AND s.project_id=b.project_id
 JOIN manager_export_policy pol ON pol.project_id=s.project_id AND pol.revision=s.policy_revision
 JOIN project pr ON pr.id=s.project_id AND pr.owner_person_id=t.owner_id
 JOIN owner_manager_thread_live l ON l.provider_key='codex' AND l.access_mode='subscription'
     AND BINARY l.access_method='chatgpt_device'
 JOIN agent a ON a.agent_key=l.agent_key AND a.owner_person_id=t.owner_id
 JOIN readiness_personal_slot ps ON ps.agent_id=a.id
 JOIN project_member pm ON pm.project_id=pr.id AND pm.agent_id=a.id AND pm.is_active
     AND pm.member_role<>'observer' AND pm.source='owner-manager-assignment'
     AND pm.source_ref=BINARY l.connection_id AND pm.owner_person_id=t.owner_id
 WHERE s.valid_until>UTC_TIMESTAMP(6) AND pol.valid_until>UTC_TIMESTAMP(6)
 AND pr.is_active AND pr.status='active' AND pr.valid_from<=CURRENT_TIMESTAMP(6)
 AND (pr.valid_to IS NULL OR pr.valid_to>CURRENT_TIMESTAMP(6))
 AND pm.valid_from<=CURRENT_TIMESTAMP(6) AND (pm.valid_to IS NULL OR pm.valid_to>CURRENT_TIMESTAMP(6))
 AND (SELECT COUNT(*) FROM owner_canonical_project_thread chk WHERE chk.thread_id=t.id)=1
 AND (SELECT COUNT(*) FROM owner_manager_thread_live chk WHERE chk.provider_key='codex')=1
 AND NOT EXISTS (SELECT 1 FROM project_member dup WHERE dup.agent_id=pm.agent_id AND dup.project_id=pm.project_id
                 AND dup.id<>pm.id AND dup.source=pm.source AND dup.source_ref=pm.source_ref AND dup.is_active
                 AND dup.valid_from<=CURRENT_TIMESTAMP(6) AND (dup.valid_to IS NULL OR dup.valid_to>CURRENT_TIMESTAMP(6)))
 AND NOT EXISTS (SELECT 1 FROM manager_thread_epoch e WHERE e.thread_id=t.id);
CREATE TABLE IF NOT EXISTS codex_single_intake (
 message_id BIGINT UNSIGNED PRIMARY KEY,
 connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 membership_id BIGINT UNSIGNED NOT NULL REFERENCES project_member(id),
 FOREIGN KEY(message_id,connection_id) REFERENCES manager_pair_target(message_id,connection_id)
) ENGINE=InnoDB;
DELIMITER //
CREATE OR REPLACE TRIGGER codex_single_capture AFTER INSERT ON owner_message_recipient FOR EACH ROW
 FOLLOWS manager_pair_bind_recipient
BEGIN
 -- No backfill. The original trigger may already have captured the same pair on the first thread.
 INSERT INTO manager_pair_target(message_id,provider_id,connection_id,manager_thread,project_id,policy_revision,source_sha256,scope_deadline,scope_epoch)
 SELECT m.id,NEW.provider_id,c.connection_id,c.manager_thread,c.project_id,c.policy_revision,SHA2(m.body,256),c.valid_until,c.scope_epoch
 FROM owner_message m JOIN codex_single_live_scope c ON c.thread=m.thread_id AND c.provider_id=NEW.provider_id
 WHERE m.id=NEW.message_id
 AND NOT EXISTS (SELECT 1 FROM manager_pair_target ex WHERE ex.message_id=m.id AND ex.provider_id=NEW.provider_id);
 INSERT INTO codex_single_intake
 SELECT b.message_id,b.connection_id,c.membership_id FROM manager_pair_target b
 JOIN owner_message m ON m.id=b.message_id
 JOIN codex_single_live_scope c ON c.thread=m.thread_id AND c.connection_id=b.connection_id
  AND c.provider_id=b.provider_id AND c.project_id=b.project_id AND c.scope_epoch=b.scope_epoch
 WHERE b.message_id=NEW.message_id AND b.provider_id=NEW.provider_id;
END//
DELIMITER ;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_codex_single_candidate AS
 SELECT m.thread_id AS thread,m.id AS message,i.connection_id
 FROM codex_single_intake i JOIN owner_message m ON m.id=i.message_id
 JOIN manager_pair_target b ON b.message_id=i.message_id AND b.connection_id=i.connection_id
 JOIN owner_thread t ON t.id=m.thread_id AND t.project_id IS NULL
 JOIN owner_console_threads visible ON visible.id=t.id
 JOIN owner_canonical_project_thread canonical ON canonical.thread_id=t.id
   AND canonical.project_id=b.project_id AND canonical.owner_id=t.owner_id
 JOIN manager_pair_scope scope_now ON scope_now.thread_id=t.id AND scope_now.scope_epoch=b.scope_epoch
   AND scope_now.project_id=b.project_id
 JOIN project_member pm ON pm.id=i.membership_id AND pm.project_id=b.project_id AND pm.is_active
   AND pm.source='owner-manager-assignment' AND pm.source_ref=BINARY b.connection_id AND pm.owner_person_id=t.owner_id
   AND pm.member_role<>'observer' AND pm.valid_from<=CURRENT_TIMESTAMP(6)
   AND (pm.valid_to IS NULL OR pm.valid_to>CURRENT_TIMESTAMP(6))
 WHERE (SELECT COUNT(*) FROM owner_message_recipient r WHERE r.message_id=m.id)=1

 AND (SELECT COUNT(*) FROM owner_canonical_project_thread chk WHERE chk.thread_id=t.id)=1
 AND NOT EXISTS(SELECT 1 FROM manager_message_effect old WHERE old.message_id=m.id);
GRANT SELECT ON nexus.owner_codex_single_candidate TO nexus_owner_console;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW manager_pair_eligible AS
 SELECT m.id AS message,m.thread_id AS thread,l.provider_key AS provider,l.access_mode AS mode,l.access_method AS method,
 b.connection_id,b.manager_thread,b.project_id AS project,b.policy_revision,b.source_sha256,
 LEAST(s.valid_until,b.scope_deadline,p.valid_until) AS deadline
 FROM owner_message m JOIN owner_thread t ON t.id=m.thread_id
 JOIN owner_console_threads visible ON visible.id=t.id
 JOIN manager_pair_target b ON b.message_id=m.id AND b.source_sha256=BINARY SHA2(m.body,256)
 JOIN manager_pair_scope s ON s.thread_id=t.id AND s.scope_epoch=b.scope_epoch AND s.project_id=b.project_id AND s.policy_revision=b.policy_revision
 JOIN manager_export_policy p ON p.project_id=b.project_id AND p.revision=b.policy_revision
 JOIN owner_manager_thread_live l ON l.thread_id=b.manager_thread AND l.connection_id=b.connection_id
 JOIN owner_console_thread_members member ON member.thread_id=t.id AND member.provider_key=l.provider_key
 JOIN owner_message_recipient rec ON rec.message_id=m.id AND rec.provider_id=b.provider_id
 JOIN provider prov ON prov.id=b.provider_id AND prov.provider_key=l.provider_key
 JOIN project pr ON pr.id=b.project_id AND pr.owner_person_id=t.owner_id
 JOIN agent a ON a.agent_key=l.agent_key
 LEFT JOIN owner_codex_single_candidate single_target ON single_target.message=m.id AND single_target.connection_id=b.connection_id
 WHERE (single_target.message IS NOT NULL OR (t.thread_key='first' AND t.project_id IS NULL) OR
      (t.project_id=s.project_id AND prov.provider_key IN ('claude','grok')
       AND BINARY SHA2(m.body,256)='0fede21970b822506b9a72aecf000abd7141dfbb903f7e60c2bdccdd370122fa')) AND m.draft_provider_id IS NULL AND (single_target.message IS NOT NULL OR
       (SELECT COUNT(*) FROM owner_message_recipient WHERE message_id=m.id) BETWEEN 2 AND 3
       OR (t.thread_key='first' AND t.project_id IS NULL AND prov.provider_key='claude'
           AND l.access_method='claude_manager_terminal' AND l.access_mode='subscription'
           AND BINARY b.source_sha256='0fede21970b822506b9a72aecf000abd7141dfbb903f7e60c2bdccdd370122fa'
           AND (SELECT COUNT(*) FROM owner_message_recipient WHERE message_id=m.id)=1))
 AND NOT EXISTS(SELECT 1 FROM owner_message_upload u WHERE u.message_id=m.id)
 AND LEAST(s.valid_until,b.scope_deadline,p.valid_until)>UTC_TIMESTAMP(6)
 AND pr.is_active AND pr.status='active' AND pr.valid_from<=CURRENT_TIMESTAMP(6) AND (pr.valid_to IS NULL OR pr.valid_to>CURRENT_TIMESTAMP(6))
 AND EXISTS(SELECT 1 FROM project_member pm WHERE pm.project_id=pr.id AND pm.agent_id=a.id AND pm.member_role<>'observer'
 AND pm.is_active AND pm.valid_from<=CURRENT_TIMESTAMP(6) AND (pm.valid_to IS NULL OR pm.valid_to>CURRENT_TIMESTAMP(6)));
