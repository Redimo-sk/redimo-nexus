-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Extend the registered pair review only to the exact public pilot in an authorized project.
USE nexus;
DELIMITER //
CREATE OR REPLACE TRIGGER manager_pair_bind_recipient AFTER INSERT ON owner_message_recipient FOR EACH ROW
BEGIN
 INSERT INTO manager_pair_target
 SELECT m.id,NEW.provider_id,l.connection_id,l.thread_id,s.project_id,s.policy_revision,SHA2(m.body,256),s.valid_until,s.scope_epoch
 FROM owner_message m JOIN owner_thread t ON t.id=m.thread_id
 JOIN manager_pair_scope s ON s.thread_id=t.id AND s.valid_until>UTC_TIMESTAMP(6)
 JOIN manager_export_policy pol ON pol.project_id=s.project_id AND pol.revision=s.policy_revision AND pol.valid_until>UTC_TIMESTAMP(6)
 JOIN provider prov ON prov.id=NEW.provider_id
 JOIN owner_console_thread_members member ON member.thread_id=t.id AND member.provider_key=prov.provider_key
 JOIN owner_manager_thread_live l ON l.provider_key=member.provider_key
 JOIN project pr ON pr.id=s.project_id AND pr.owner_person_id=t.owner_id
 JOIN agent a ON a.agent_key=l.agent_key
 WHERE ((t.thread_key='first' AND t.project_id IS NULL) OR
      (t.project_id=s.project_id AND prov.provider_key IN ('claude','grok')
       AND BINARY SHA2(m.body,256)='0fede21970b822506b9a72aecf000abd7141dfbb903f7e60c2bdccdd370122fa')) AND (SELECT COUNT(*) FROM owner_manager_thread_live same_provider WHERE same_provider.provider_key=prov.provider_key)=1
 AND m.id=NEW.message_id AND pr.is_active AND pr.status='active' AND pr.valid_from<=CURRENT_TIMESTAMP(6)
 AND (pr.valid_to IS NULL OR pr.valid_to>CURRENT_TIMESTAMP(6))
 AND EXISTS (SELECT 1 FROM project_member pm WHERE pm.project_id=pr.id AND pm.agent_id=a.id AND pm.is_active
  AND pm.member_role<>'observer' AND pm.valid_from<=CURRENT_TIMESTAMP(6) AND (pm.valid_to IS NULL OR pm.valid_to>CURRENT_TIMESTAMP(6)));
END//
DELIMITER ;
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
 WHERE ((t.thread_key='first' AND t.project_id IS NULL) OR
      (t.project_id=s.project_id AND prov.provider_key IN ('claude','grok')
       AND BINARY SHA2(m.body,256)='0fede21970b822506b9a72aecf000abd7141dfbb903f7e60c2bdccdd370122fa')) AND m.draft_provider_id IS NULL AND (SELECT COUNT(*) FROM owner_message_recipient WHERE message_id=m.id) BETWEEN 2 AND 3
 AND NOT EXISTS(SELECT 1 FROM owner_message_upload u WHERE u.message_id=m.id)
 AND LEAST(s.valid_until,b.scope_deadline,p.valid_until)>UTC_TIMESTAMP(6)
 AND pr.is_active AND pr.status='active' AND pr.valid_from<=CURRENT_TIMESTAMP(6) AND (pr.valid_to IS NULL OR pr.valid_to>CURRENT_TIMESTAMP(6))
 AND EXISTS(SELECT 1 FROM project_member pm WHERE pm.project_id=pr.id AND pm.agent_id=a.id AND pm.member_role<>'observer'
 AND pm.is_active AND pm.valid_from<=CURRENT_TIMESTAMP(6) AND (pm.valid_to IS NULL OR pm.valid_to>CURRENT_TIMESTAMP(6)));
