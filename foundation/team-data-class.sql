-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Generated from schema metadata. Assign the actual migration unit before release.
USE nexus;
DELIMITER //
BEGIN NOT ATOMIC
 DECLARE unit CHAR(4);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; DROP TEMPORARY TABLE IF EXISTS k3_team_class_delta; RESIGNAL; END;
 IF '0055' NOT REGEXP '^[0-9]{4}$' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='unassigned classification unit'; END IF;
 SET unit='0055';
 DROP TEMPORARY TABLE IF EXISTS k3_team_class_delta;
 CREATE TEMPORARY TABLE k3_team_class_delta LIKE data_class;
 INSERT INTO k3_team_class_delta(table_name,column_name,class,retention_profile,purpose,unit_id)
 SELECT v.*,unit FROM (VALUES
  ('manager_pair_effect', '', 'T2', 'while_active', 'per-recipient execution receipt and replay protection'),
  ('manager_pair_effect', 'approval', 'T3', 'while_active', 'fingerprint of a specific personal approval'),
  ('manager_pair_effect', 'connection_id', 'T3', 'while_active', 'correlates an enrolled personal account across records'),
  ('manager_pair_effect', 'reply', 'T3', 'while_active', 'free text; may contain personal data'),
  ('manager_pair_review', '', 'T3', 'audit_chain', 'review of a specific manager message export'),
  ('manager_pair_review', 'connection_id', 'T3', 'audit_chain', 'correlates an enrolled personal account across records'),
  ('manager_pair_review', 'db_login', 'T3', 'audit_chain', 'login of the reviewer'),
  ('manager_pair_review', 'export_sha256', 'T3', 'audit_chain', 'fingerprint derived from reviewed message content'),
  ('manager_pair_review', 'export_text', 'T3', 'audit_chain', 'reviewed free text; may contain personal data'),
  ('manager_pair_scope', '', 'T2', 'while_active', 'project and policy scope of the conversation'),
  ('manager_pair_target', '', 'T2', 'while_active', 'routing of an addressed message to an enrolled manager'),
  ('manager_pair_target', 'connection_id', 'T3', 'while_active', 'correlates an enrolled personal account across records'),
  ('manager_pair_target', 'source_sha256', 'T3', 'while_active', 'fingerprint derived from the source message'),
  ('manager_pickup_reader', '', 'T3', 'audit_chain', 'collecting personal lease bound to the task receipt'),
  ('manager_pickup_reader', 'lease_uuid', 'T4', 'audit_chain', 'security-sensitive native lease handle'),
  ('manager_pickup_reply', '', 'T3', 'while_active', 'worker free-text reply and recording time for the collected task'),
  ('manager_pickup_reply', 'reply', 'T3', 'while_active', 'free text; may contain personal data'),
  ('manager_public_pickup', '', 'T3', 'audit_chain', 'personal approval and one-time pickup receipt'),
  ('manager_public_pickup', 'approval', 'T3', 'audit_chain', 'fingerprint of a specific personal approval'),
  ('manager_public_pickup', 'connection_id', 'T3', 'audit_chain', 'correlates an enrolled personal account across records'),
  ('mcp_launch_lease', '', 'T3', 'short_lived', 'time-limited native process attachment'),
  ('mcp_launch_lease', 'agent_id', 'T3', 'short_lived', 'links a personal session to its agent'),
  ('mcp_launch_lease', 'connection_id', 'T3', 'short_lived', 'correlates an enrolled personal account across records'),
  ('mcp_launch_lease', 'end_reason', 'T3', 'short_lived', 'text associated with the end of a personal session'),
  ('mcp_launch_lease', 'lease_uuid', 'T4', 'short_lived', 'security-sensitive native lease handle'),
  ('mcp_launch_lease', 'login_name', 'T3', 'short_lived', 'identifies a person or an account'),
  ('mcp_launch_lease', 'seat_id', 'T3', 'short_lived', 'links a personal session to its enrolled seat'),
  ('mcp_launch_lease', 'superseded_by', 'T4', 'short_lived', 'handle of the replacement native lease'),
  ('mcp_terminal_account', '', 'T3', 'while_active', 'personal terminal account nomination'),
  ('mcp_terminal_account', 'account_pin', 'T4', 'while_active', 'account verification material; restricted to the enrolled identity'),
  ('mcp_terminal_account', 'connection_id', 'T3', 'while_active', 'correlates an enrolled personal account across records'),
  ('mcp_terminal_account', 'login_name', 'T3', 'while_active', 'identifies a person or an account'),
  ('mcp_terminal_confirmed_project', '', 'T3', 'while_active', 'project personally confirmed for an enrolled account'),
  ('mcp_terminal_confirmed_project', 'connection_id', 'T3', 'while_active', 'correlates an enrolled personal account across records'),
  ('mcp_terminal_suspension', '', 'T3', 'short_lived', 'suspended account generation awaiting revalidation'),
  ('mcp_terminal_suspension', 'connection_id', 'T3', 'short_lived', 'correlates an enrolled personal account across records'),
  ('owner_message_primary_receipt', '', 'T2', 'while_active', 'message reference to the recorded primary-recipient revision'),
  ('owner_thread_primary_change', '', 'T3', 'audit_chain', 'owner choice or removal of the primary recipient at a conversation revision'),
  ('owner_thread_primary_change', 'connection_id', 'T3', 'audit_chain', 'correlates an enrolled personal account across records'),
  ('task_agent_presence', '', 'T3', 'short_lived', 'presence of an identified personal process'),
  ('task_agent_presence', 'agent_id', 'T3', 'short_lived', 'links a personal session to its agent'),
  ('task_agent_presence', 'login_name', 'T3', 'short_lived', 'identifies a person or an account'),
  ('task_agent_presence', 'session_id', 'T4', 'short_lived', 'handle of the live native lease behind presence'),
  ('team_pilot_setting', '', 'T1', 'installation', 'locally enabled pilot modes')
 ) AS v;
 START TRANSACTION;
 IF EXISTS (SELECT 1 FROM k3_team_class_delta d JOIN data_class a USING(table_name,column_name)
            WHERE BINARY a.class<>BINARY d.class OR BINARY a.retention_profile<>BINARY d.retention_profile
               OR BINARY a.purpose<>BINARY d.purpose OR BINARY a.unit_id<>BINARY d.unit_id) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='conflicting pre-existing classification';
 END IF;
 INSERT INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id)
 SELECT d.table_name,d.column_name,d.class,d.retention_profile,d.purpose,d.unit_id FROM k3_team_class_delta d
 WHERE NOT EXISTS (SELECT 1 FROM data_class a WHERE a.table_name=d.table_name AND a.column_name=d.column_name);
 DROP TEMPORARY TABLE k3_team_class_delta;
 COMMIT;
END//
DELIMITER ;
