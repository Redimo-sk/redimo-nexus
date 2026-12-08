-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
USE nexus;
-- Unit 0078: owner_console_organization and owner_project_manager_choices without the UNION collation mix (HTTP 503 on
-- GET /organization, MariaDB 1271). Only the manager identifier is converted to utf8mb4_unicode_ci and revision is numeric.
-- Earlier units keep their bytes; existing grants on both views stay (CREATE OR REPLACE keeps them).
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_organization AS
 SELECT 'owner' AS kind,CAST(o.id AS CHAR) AS id,CAST(NULL AS CHAR(20)) AS parent,
        o.display_name AS label,CAST(NULL AS UNSIGNED) AS thread_id
 FROM person o WHERE o.person_key='foundation-owner' AND o.is_active=1
 UNION ALL SELECT 'unit',CAST(u.unit_id AS CHAR),CAST(parent.unit_id AS CHAR),u.display_name,NULL
 FROM owner_org_units u LEFT JOIN owner_org_units parent ON parent.unit_id=u.parent_id
 UNION ALL SELECT 'project',CAST(p.project_id AS CHAR),CAST(p.unit_id AS CHAR),p.display_name,p.thread_id
 FROM owner_org_projects p
 UNION ALL SELECT DISTINCT 'member',CAST(a.id AS CHAR),CAST(p.project_id AS CHAR),a.display_name,NULL
 FROM owner_org_projects p JOIN project_member m ON m.project_id=p.project_id
 JOIN agent a ON a.id=m.agent_id AND a.owner_person_id=p.owner_id
 WHERE (m.owner_person_id IS NULL OR m.owner_person_id=p.owner_id)
 AND m.is_active=1 AND m.valid_from<=CURRENT_TIMESTAMP(3) AND (m.valid_to IS NULL OR m.valid_to>CURRENT_TIMESTAMP(3))
 AND a.is_active=1 AND a.valid_from<=CURRENT_TIMESTAMP(3) AND (a.valid_to IS NULL OR a.valid_to>CURRENT_TIMESTAMP(3))
 UNION ALL SELECT 'manager',CONVERT(m.provider_key USING utf8mb4) COLLATE utf8mb4_unicode_ci,NULL,m.display_name,NULL FROM owner_console_thread_members m
 JOIN owner_console_threads t ON t.id=m.thread_id AND t.thread_key='first';
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_project_manager_choices AS
 SELECT p.id AS project_id, live.connection_id,live.provider_key,live.access_mode,live.access_method,
        a.display_name AS agent_name, a.id AS agent_id, 1 AS verified,
        CAST(COALESCE((SELECT MAX(m.id) FROM project_member m WHERE m.project_id=p.id AND m.agent_id=a.id
                  AND m.source='owner-manager-assignment'),0) AS UNSIGNED) AS revision,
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
