-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
USE nexus;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_project_manager_choices AS
 SELECT p.id AS project_id, live.connection_id,live.provider_key,live.access_mode,live.access_method,
        a.display_name AS agent_name, a.id AS agent_id, 1 AS verified,
        COALESCE((SELECT MAX(m.id) FROM project_member m WHERE m.project_id=p.id AND m.agent_id=a.id
                  AND m.source='owner-manager-assignment'),0) AS revision,
        EXISTS(SELECT 1 FROM project_member m WHERE m.project_id=p.id AND m.agent_id=a.id AND m.is_active
               AND m.source='owner-manager-assignment' AND m.source_ref=live.connection_id) AS assigned,
        EXISTS(SELECT 1 FROM project_member m WHERE m.project_id=p.id AND m.agent_id=a.id AND m.is_active
               AND m.source<>'owner-manager-assignment' AND m.valid_from<=CURRENT_TIMESTAMP(3)
               AND (m.valid_to IS NULL OR m.valid_to>CURRENT_TIMESTAMP(3))) AS external_member
 FROM owner_org_projects owned JOIN project p ON p.id=owned.project_id AND p.status='active'
 JOIN owner_manager_thread_live live JOIN agent a ON a.agent_key=live.agent_key AND a.owner_person_id=owned.owner_id
 UNION ALL
 SELECT p.project_id,c.connection_id,provider.provider_key,c.access_mode,c.access_method,a.display_name,a.id,0,m.id,1,0
 FROM owner_org_projects p JOIN project state ON state.id=p.project_id JOIN project_member m ON m.project_id=p.project_id AND m.source='owner-manager-assignment'
 AND m.is_active AND m.owner_person_id=p.owner_id
 JOIN readiness_connection c ON c.connection_id=m.source_ref AND c.agent_id=m.agent_id
 JOIN agent a ON a.id=m.agent_id JOIN seat s ON s.id=c.seat_id JOIN provider ON provider.id=s.provider_id
 WHERE state.status<>'active' OR NOT EXISTS(SELECT 1 FROM owner_manager_thread_live live WHERE live.connection_id=c.connection_id);
DELIMITER //
CREATE OR REPLACE PROCEDURE owner_edit_project_manager(IN proj BIGINT UNSIGNED,IN cid CHAR(36),IN revision_id BIGINT UNSIGNED,
 IN adding BOOL)
SQL SECURITY DEFINER
BEGIN
 DECLARE own,aid,last_id BIGINT UNSIGNED;
 DECLARE active_member,other_member BOOL;
 SELECT p.owner_person_id INTO own FROM project p JOIN owner_org_projects owned ON owned.project_id=p.id
 WHERE p.id=proj AND (NOT adding OR p.status='active') FOR UPDATE;
 IF own IS NULL OR adding IS NULL OR adding NOT IN (0,1) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='project_unavailable'; END IF;
 SELECT agent_id,revision,assigned,external_member INTO aid,last_id,active_member,other_member
 FROM owner_project_manager_choices WHERE project_id=proj AND connection_id=BINARY cid AND (NOT adding OR verified) FOR UPDATE;
 IF aid IS NULL OR revision_id IS NULL OR last_id<>revision_id OR (adding AND other_member)
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='project_membership_changed'; END IF;
 IF adding AND NOT active_member THEN
    INSERT INTO project_member(project_id,agent_id,member_role,source,source_ref,owner_person_id,created_by)
    VALUES(proj,aid,'reviewer','owner-manager-assignment',cid,own,'owner-console');
 ELSEIF NOT adding AND active_member THEN
    UPDATE project_member SET is_active=0,valid_to=CURRENT_TIMESTAMP(3) WHERE id=last_id AND source_ref=BINARY cid;
 END IF;
END//
CREATE OR REPLACE TRIGGER revoke_owner_project_manager_delete AFTER DELETE ON readiness_selected FOR EACH ROW
 UPDATE project_member SET is_active=0,valid_to=CURRENT_TIMESTAMP(3)
 WHERE agent_id=OLD.agent_id AND source='owner-manager-assignment' AND source_ref=OLD.connection_id AND is_active//
CREATE OR REPLACE TRIGGER revoke_owner_project_manager_rotate AFTER UPDATE ON readiness_selected FOR EACH ROW
BEGIN
 IF OLD.connection_id<>NEW.connection_id THEN
  UPDATE project_member SET is_active=0,valid_to=CURRENT_TIMESTAMP(3)
  WHERE agent_id=OLD.agent_id AND source='owner-manager-assignment' AND source_ref=OLD.connection_id AND is_active;
 END IF;
END//
DELIMITER ;
GRANT SELECT ON nexus.owner_project_manager_choices TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_edit_project_manager TO nexus_owner_console;
