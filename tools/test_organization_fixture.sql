-- SPDX-License-Identifier: AGPL-3.0-only
USE nexus;
SET @o=(SELECT id FROM person WHERE person_key='foundation-owner');
INSERT INTO org_unit(unit_key,display_name,unit_kind,owner_person_id,source,created_by) VALUES ('fixture-main','Fixture main','department',@o,'fixture','fixture'),('fixture-hidden','Invisible unit','department',NULL,'fixture','fixture');
SET @u=(SELECT id FROM org_unit WHERE unit_key='fixture-main');
INSERT INTO org_unit(unit_key,display_name,unit_kind,parent_id,owner_person_id,source,created_by) VALUES ('fixture-child','Fixture child','department',@u,@o,'fixture','fixture');
SET @child=LAST_INSERT_ID();
INSERT INTO project(project_key,display_name,org_unit_id,owner_person_id,source,created_by) VALUES ('fixture-project','Fixture project',@child,@o,'fixture','fixture'),('fixture-foreign','Invisible project',NULL,NULL,'fixture','fixture');
SET @p=(SELECT id FROM project WHERE project_key='fixture-project');
INSERT INTO owner_thread(thread_key,title,owner_id,project_id) VALUES('fixture-chat','Fixture chat',@o,@p);
INSERT INTO agent(agent_key,display_name,agent_kind,model_family,owner_person_id,source,created_by) VALUES ('fixture-agent','Fixture agent','worker','other',@o,'fixture','fixture'),('fixture-no-owner','Invisible agent','worker','other',NULL,'fixture','fixture');
INSERT INTO project_member(project_id,agent_id,member_role,source,created_by) SELECT @p,id,'developer','fixture','fixture' FROM agent WHERE agent_key IN ('fixture-agent','fixture-no-owner');
