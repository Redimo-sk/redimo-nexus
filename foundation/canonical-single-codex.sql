-- SPDX-License-Identifier: AGPL-3.0-only
-- 0060 creates an empty source. Only the installer owns its eventual populated definition.
USE nexus;
CREATE ALGORITHM=TEMPTABLE SQL SECURITY DEFINER VIEW owner_canonical_project_thread AS
 SELECT t.id AS thread_id,p.id AS project_id,t.owner_id,p.id AS generation,s.scope_epoch
 FROM owner_thread t JOIN manager_pair_scope s ON s.thread_id=t.id JOIN project p ON p.id=s.project_id
 WHERE FALSE;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW canonical_nominated_manager AS
 SELECT t.id AS thread,b.project_id,b.generation,b.scope_epoch,pm.id AS membership_id,
        l.connection_id,l.thread_id AS manager_thread,l.provider_key,l.access_mode,l.access_method,
        p.id AS provider_id,p.display_name
 FROM owner_canonical_project_thread b
 JOIN owner_thread t ON t.id=b.thread_id AND t.owner_id=b.owner_id AND t.project_id IS NULL
 JOIN owner_console_threads visible ON visible.id=t.id
 JOIN project pr ON pr.id=b.project_id AND pr.owner_person_id=t.owner_id
 JOIN manager_pair_scope s ON s.thread_id=t.id AND s.project_id=pr.id AND s.scope_epoch=b.scope_epoch
 JOIN project_member pm ON pm.project_id=pr.id AND pm.owner_person_id=t.owner_id
 JOIN agent a ON a.id=pm.agent_id AND a.owner_person_id=t.owner_id
 JOIN owner_manager_thread_live l ON l.agent_key=a.agent_key AND BINARY pm.source_ref=l.connection_id
 JOIN owner_manager_identity ident ON ident.agent_id=a.id
 JOIN provider p ON p.id=ident.provider_id AND p.provider_key=l.provider_key AND p.is_active
 JOIN seat st ON st.id=a.seat_id AND st.provider_id=p.id
 WHERE b.generation>0 AND t.thread_key<>'first' AND NOT EXISTS(SELECT 1 FROM manager_thread_epoch e WHERE e.thread_id=t.id)
 AND (SELECT COUNT(*) FROM owner_canonical_project_thread other WHERE other.thread_id=t.id)=1
 AND pm.source='owner-manager-assignment' AND pm.member_role<>'observer'
 AND pm.is_active AND pm.valid_from<=CURRENT_TIMESTAMP(6) AND (pm.valid_to IS NULL OR pm.valid_to>CURRENT_TIMESTAMP(6))
 AND pr.is_active AND pr.status='active' AND pr.valid_from<=CURRENT_TIMESTAMP(6) AND (pr.valid_to IS NULL OR pr.valid_to>CURRENT_TIMESTAMP(6))
 AND a.is_active AND a.status='active' AND a.valid_from<=CURRENT_TIMESTAMP(6) AND (a.valid_to IS NULL OR a.valid_to>CURRENT_TIMESTAMP(6))
 AND st.is_active AND st.status='active' AND st.valid_from<=CURRENT_TIMESTAMP(6) AND (st.valid_to IS NULL OR st.valid_to>CURRENT_TIMESTAMP(6))
;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW canonical_unique_manager AS
 SELECT thread,provider_id,MAX(project_id) AS project_id,MAX(generation) AS generation,
        MAX(scope_epoch) AS scope_epoch,MAX(membership_id) AS membership_id,MAX(connection_id) AS connection_id,
        MAX(manager_thread) AS manager_thread,MAX(provider_key) AS provider_key,MAX(access_mode) AS access_mode,
        MAX(access_method) AS access_method,MAX(display_name) AS display_name
 FROM canonical_nominated_manager GROUP BY thread,provider_id HAVING COUNT(*)=1;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_thread_members AS
SELECT t.id AS thread_id,p.provider_key,p.display_name
    FROM owner_thread t JOIN owner_console_threads allowed ON allowed.id=t.id
    JOIN owner_setup_commits c ON c.revision=(SELECT MAX(revision) FROM owner_setup_commits)
    JOIN owner_setup_members m ON m.start_revision=c.start_revision
    JOIN provider p ON p.id=m.provider_id AND p.is_active=1
    WHERE (t.thread_key='first' AND t.project_id IS NULL) OR EXISTS (
        SELECT 1 FROM owner_project_manager_members pm WHERE pm.thread_id=t.id AND pm.provider_id=p.id
    )
 UNION ALL SELECT e.thread_id,e.provider_key,p.display_name FROM owner_manager_thread_live e JOIN provider p ON p.provider_key=e.provider_key
 UNION ALL SELECT thread,provider_key,display_name FROM canonical_unique_manager;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW codex_single_live_scope AS
 SELECT n.thread,n.project_id,n.scope_epoch,n.generation,s.policy_revision,s.valid_until,n.connection_id,n.manager_thread,n.membership_id,n.provider_id
 FROM canonical_unique_manager n JOIN manager_pair_scope s ON s.thread_id=n.thread AND s.scope_epoch=n.scope_epoch
 JOIN manager_export_policy pol ON pol.project_id=s.project_id AND pol.revision=s.policy_revision
 WHERE n.provider_key='codex' AND n.access_mode='subscription' AND BINARY n.access_method='chatgpt_device'
 AND LEAST(s.valid_until,pol.valid_until)>UTC_TIMESTAMP(6);
CREATE TABLE IF NOT EXISTS codex_single_intake (
 message_id BIGINT UNSIGNED PRIMARY KEY,
 connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 generation BIGINT UNSIGNED NOT NULL,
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
 SELECT b.message_id,b.connection_id,c.generation,c.membership_id FROM manager_pair_target b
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
   AND canonical.project_id=b.project_id AND canonical.owner_id=t.owner_id AND canonical.generation=i.generation AND canonical.scope_epoch=b.scope_epoch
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

INSERT INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id) VALUES
 ('codex_single_intake','','T3','while_active','personal account and nominated project membership for an addressed message','0060'),
 ('codex_single_intake','message_id','T3','while_active','reference to the addressed owner message','0060'),
 ('codex_single_intake','connection_id','T3','while_active','correlates an enrolled personal account across records','0060'),
 ('codex_single_intake','generation','T3','while_active','reference to the original immutable installer binding','0060'),
 ('codex_single_intake','membership_id','T3','while_active','reference to the personally nominated project membership','0060');
