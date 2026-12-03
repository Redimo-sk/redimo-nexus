-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
USE nexus;
-- Reuse current owner identity and active project/thread boundaries. No new grants on base tables.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_org_units AS
 SELECT u.id AS unit_id,u.parent_id,u.display_name
 FROM org_unit u JOIN person o ON o.id=u.owner_person_id AND o.person_key='foundation-owner'
 WHERE o.is_active=1 AND u.is_active=1 AND u.valid_from<=CURRENT_TIMESTAMP(3)
 AND (u.valid_to IS NULL OR u.valid_to>CURRENT_TIMESTAMP(3));
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_org_projects AS
 SELECT p.id AS project_id,u.unit_id,p.display_name,t.id AS thread_id,o.id AS owner_id
 FROM project p JOIN person o ON o.id=p.owner_person_id AND o.person_key='foundation-owner' AND o.is_active=1
 LEFT JOIN owner_org_units u ON u.unit_id=p.org_unit_id
 LEFT JOIN owner_console_threads t ON t.project_key=p.project_key
 WHERE p.is_active=1 AND p.valid_from<=CURRENT_TIMESTAMP(3)
 AND (p.valid_to IS NULL OR p.valid_to>CURRENT_TIMESTAMP(3));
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
 UNION ALL SELECT 'manager',m.provider_key,NULL,m.display_name,NULL FROM owner_console_thread_members m
 JOIN owner_console_threads t ON t.id=m.thread_id AND t.thread_key='first';
GRANT SELECT ON nexus.owner_console_organization TO nexus_owner_console;
