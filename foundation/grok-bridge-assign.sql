-- SPDX-License-Identifier: AGPL-3.0-only
-- Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- R2-P132: the Grok bridge binding is created by the product, not by a manual SQL step.
-- 1. bridge_grok_holder: the one Unix holder of the Grok bridge, written only by root at installation (or by the
--    release step for an existing installation). No role of the console or the registrar can read or write it
--    directly; the procedures below read it as definer. The launcher keeps the holder in /etc as well (its seccomp
--    filter is installed for that uid before any input is read), so the database never decides which uid it uses.
-- 2. owner_grok_bridge_bind(expected_cid): the console calls it right after a Grok grok_device selection exists.
--    Under owner_setup_lock it binds exactly the still-selected connection to the owner's system thread of the
--    project "REDIMO Nexus" (owner_canonical_project_thread), like the manual step 2-clen-a-vazby.sql did.
--    Nothing is deleted: memberships of the same agent for other connections end with valid_to.
-- 3. bridge_grok_context(holder, NULL, NULL): the launcher asks for the one current assignment of its holder.
--    With a connection and a thread the procedure answers exactly as before (same five columns).
USE nexus;

CREATE TABLE IF NOT EXISTS bridge_grok_holder (
 singleton TINYINT UNSIGNED PRIMARY KEY DEFAULT 1 CHECK (singleton=1),
 login_name VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
 CONSTRAINT bridge_grok_holder_key CHECK (login_name REGEXP '^[a-z_][a-z0-9_-]{0,31}-grok$')
) ENGINE=InnoDB;

DELIMITER //
CREATE OR REPLACE PROCEDURE owner_grok_bridge_bind(IN expected_cid CHAR(36))
SQL SECURITY DEFINER MODIFIES SQL DATA
guard: BEGIN
 DECLARE setup_lock TINYINT;
 DECLARE aid,proj,own,other BIGINT UNSIGNED DEFAULT NULL;
 DECLARE th INT UNSIGNED DEFAULT NULL;
 DECLARE cid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
 DECLARE holder VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 SET SESSION timestamp=DEFAULT; SET SESSION time_zone=DEFAULT;
 START TRANSACTION;
 -- Same lock order as readiness_personal_transition, readiness_selection_change and owner_grok_bridge_readiness.
 SELECT singleton INTO setup_lock FROM owner_setup_lock WHERE singleton=1 FOR UPDATE;
 SELECT c.agent_id,c.connection_id INTO aid,cid
 FROM readiness_selected s JOIN readiness_connection c ON c.connection_id=s.connection_id AND c.agent_id=s.agent_id
 JOIN readiness_personal_slot slot ON slot.agent_id=c.agent_id AND slot.app_id=c.app_id
 JOIN provider p ON p.id=slot.provider_id AND BINARY p.provider_key='grok'
 WHERE c.access_mode='subscription' AND BINARY c.access_method='grok_device'
 AND BINARY CONCAT(c.reporter,'@localhost')=BINARY USER()
 LIMIT 1 FOR UPDATE;
 IF expected_cid IS NULL OR cid IS NULL OR NOT (BINARY cid=BINARY expected_cid) THEN
   COMMIT; SELECT 'conflict' AS result; LEAVE guard;
 END IF;
 SELECT login_name INTO holder FROM bridge_grok_holder WHERE singleton=1;
 IF holder IS NULL THEN COMMIT; SELECT 'holder_missing' AS result; LEAVE guard; END IF;
 SELECT v.thread_id,p.id,p.owner_person_id INTO th,proj,own
 FROM agent a JOIN owner_canonical_project_thread v ON v.owner_id=a.owner_person_id
 JOIN owner_thread t ON t.id=v.thread_id AND t.owner_id=v.owner_id AND t.project_id IS NULL
 JOIN project p ON p.id=v.project_id AND p.owner_person_id=v.owner_id AND p.status='active' AND p.is_active
 WHERE a.id=aid LIMIT 1;
 IF th IS NULL THEN COMMIT; SELECT 'thread_missing' AS result; LEAVE guard; END IF;
 -- Membership in exactly the attributes bridge_grok_launch reads; former connections of this agent end.
 UPDATE project_member SET valid_to=task_now()
 WHERE project_id=proj AND agent_id=aid AND source='owner-manager-assignment' AND created_by='owner-console'
 AND BINARY source_ref<>BINARY cid AND is_active AND (valid_to IS NULL OR valid_to>task_now());
 IF NOT EXISTS(SELECT 1 FROM project_member WHERE project_id=proj AND agent_id=aid AND source='owner-manager-assignment'
     AND created_by='owner-console' AND BINARY source_ref=BINARY cid AND member_role<>'observer' AND is_active
     AND valid_from<=task_now() AND (valid_to IS NULL OR valid_to>task_now())) THEN
   INSERT INTO project_member(project_id,agent_id,member_role,source,source_ref,owner_person_id,is_active,valid_from,created_by)
   VALUES(proj,aid,'reviewer','owner-manager-assignment',cid,own,1,task_now(),'owner-console');
 END IF;
 SELECT agent_id INTO other FROM task_agent_binding WHERE BINARY login_name=BINARY holder FOR UPDATE;
 IF other IS NOT NULL AND other<>aid THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='login_bound_to_another_agent'; END IF;
 INSERT INTO task_agent_binding(login_name,agent_id,wake_channel,valid_from) VALUES(holder,aid,NULL,task_now())
  ON DUPLICATE KEY UPDATE valid_from=IF(valid_to IS NULL OR valid_to>task_now(),valid_from,task_now()),valid_to=NULL;
 INSERT IGNORE INTO task_agent_scope(agent_id,thread_id) VALUES(aid,th);
 IF (SELECT COUNT(*) FROM bridge_grok_launch WHERE BINARY login_name=BINARY holder AND BINARY connection_id=BINARY cid AND thread_id=th)<>1
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='launch_row_missing'; END IF;
 COMMIT;
 SELECT 'bound' AS result;
END//

-- The trusted Grok launcher passes this context to its original holder child on stdin.
-- With cid and th (pinned holder) the answer is unchanged. With both NULL (holder without a pinned connection) it
-- returns the holder's one current assignment including connection_id and thread_id; a holder that differs from
-- bridge_grok_holder ends with holder_mismatch, so the launcher can stop taking work and log it.
CREATE OR REPLACE PROCEDURE bridge_grok_context(IN holder VARCHAR(80),IN cid CHAR(36),IN th INT UNSIGNED)
SQL SECURITY DEFINER READS SQL DATA
BEGIN
 SET SESSION timestamp=DEFAULT; SET SESSION time_zone=DEFAULT;
 IF NOT (BINARY mcp_socket_login()<=>BINARY 'nexus-grok-bridge-registrar')
 OR NOT bridge_minimal_principal('nexus-grok-bridge-registrar')
 OR (cid IS NULL)<>(th IS NULL)
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bridge_unavailable'; END IF;
 IF cid IS NOT NULL THEN
   SELECT a.generation,a.owner_id,a.project_id,a.agent_id,a.access_mode
   FROM bridge_grok_launch a
   WHERE BINARY a.login_name=BINARY holder AND BINARY a.connection_id=BINARY cid AND a.thread_id=th
   LIMIT 2;
 ELSE
   IF EXISTS(SELECT 1 FROM bridge_grok_holder WHERE NOT (BINARY login_name<=>BINARY holder))
   OR NOT EXISTS(SELECT 1 FROM bridge_grok_holder)
   THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='holder_mismatch'; END IF;
   SELECT a.generation,a.owner_id,a.project_id,a.agent_id,a.access_mode,a.connection_id,a.thread_id
   FROM bridge_grok_launch a JOIN owner_canonical_project_thread v ON v.thread_id=a.thread_id AND v.project_id=a.project_id
   WHERE BINARY a.login_name=BINARY holder
   LIMIT 2;
 END IF;
END//
DELIMITER ;

GRANT EXECUTE ON PROCEDURE nexus.owner_grok_bridge_bind TO nexus_owner_console;

INSERT INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id)
SELECT 'bridge_grok_holder','','T2','while_active','installer record of the Unix holder of the Grok bridge','0086'
WHERE NOT EXISTS (SELECT 1 FROM data_class WHERE table_name='bridge_grok_holder' AND column_name='');
