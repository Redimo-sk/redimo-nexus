-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Optional companion following the terminal-account and public-pickup units.
-- No role or account is provisioned. Old receipts have no provable collecting lease.
USE nexus;
CREATE TABLE IF NOT EXISTS manager_pickup_reader (
 task_id BIGINT UNSIGNED PRIMARY KEY REFERENCES manager_public_pickup(task_id),
 lease_uuid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES mcp_launch_lease(lease_uuid)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS manager_pickup_reply (
 task_id BIGINT UNSIGNED PRIMARY KEY REFERENCES manager_pickup_reader(task_id),
 reply TEXT CHARACTER SET utf8mb4 NOT NULL,
 recorded_at DATETIME(6) NOT NULL DEFAULT UTC_TIMESTAMP(6)
) ENGINE=InnoDB;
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
       AND BINARY SHA2(m.body,256)='0fede21970b822506b9a72aecf000abd7141dfbb903f7e60c2bdccdd370122fa')) AND m.draft_provider_id IS NULL AND (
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

DELIMITER //
CREATE OR REPLACE PROCEDURE agent_public_pickup(IN lease_id CHAR(36),IN tid BIGINT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 DECLARE locked_lease CHAR(36);
 DECLARE material TEXT CHARACTER SET utf8mb4;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 SET SESSION timestamp=DEFAULT;
 SELECT lease_uuid INTO locked_lease FROM mcp_launch_lease WHERE lease_uuid=BINARY lease_id FOR UPDATE;
 CALL mcp_lease_check(lease_id,me,trust);
 SELECT v.preview INTO material FROM owner_public_pickup_candidate v JOIN manager_public_pickup p
 ON p.task_id=v.task_id AND p.approval=BINARY v.approval AND p.connection_id=v.connection_id
 JOIN task_agent_binding caller ON caller.agent_id=v.agent_id AND caller.login_name=BINARY SUBSTRING_INDEX(USER(),'@',1)
 JOIN mcp_launch_lease lease ON lease.lease_uuid=locked_lease AND lease.connection_id=v.connection_id AND lease.agent_id=v.agent_id
 JOIN manager_pair_target destination ON destination.message_id=v.message AND destination.connection_id=v.connection_id
    AND destination.manager_thread=lease.thread_id
 WHERE v.task_id=tid AND (mcp_thread_live(me,v.thread) OR EXISTS(
   SELECT 1 FROM manager_first_pickup_lease l WHERE l.lease_uuid=locked_lease AND l.agent_id=me
   AND l.thread=v.thread AND l.project=v.project AND l.connection_id=v.connection_id AND l.manager_thread=lease.thread_id))
 AND v.agent_id=me AND p.collected_at IS NULL AND caller.valid_from<=UTC_TIMESTAMP(6)
 AND (caller.valid_to IS NULL OR caller.valid_to>UTC_TIMESTAMP(6)) FOR UPDATE;
 IF material IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='pickup_unavailable'; END IF;
 UPDATE manager_public_pickup SET collected_at=UTC_TIMESTAMP(6) WHERE task_id=tid AND collected_at IS NULL;
 IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='pickup_unavailable'; END IF;
 INSERT INTO manager_pickup_reader(task_id,lease_uuid) VALUES(tid,locked_lease);
 COMMIT;
 SELECT tid AS task_id,material AS export_text,SHA2(material,256) AS export_sha256;
END//

CREATE OR REPLACE PROCEDURE agent_reply_public(IN lease_id CHAR(36),IN tid BIGINT UNSIGNED,IN answer TEXT CHARACTER SET utf8mb4)
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 DECLARE locked_lease CHAR(36);
 DECLARE eligible BIGINT UNSIGNED;
 DECLARE prior TEXT CHARACTER SET utf8mb4;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 SET SESSION timestamp=DEFAULT;
 SELECT lease_uuid INTO locked_lease FROM mcp_launch_lease WHERE lease_uuid=BINARY lease_id FOR UPDATE;
 CALL mcp_lease_check(lease_id,me,trust);
 CALL team_pilot_require('claude');
 SELECT reader.task_id INTO eligible FROM manager_pickup_reader reader
 JOIN manager_public_pickup p ON p.task_id=reader.task_id AND p.collected_at IS NOT NULL
 JOIN owner_public_pickup_candidate c ON c.task_id=p.task_id AND c.message=p.message_id
    AND c.connection_id=p.connection_id AND c.approval=BINARY p.approval AND c.provider='claude'
 JOIN mcp_launch_lease l ON l.lease_uuid=reader.lease_uuid AND l.agent_id=c.agent_id AND l.connection_id=c.connection_id
 JOIN manager_pair_target b ON b.message_id=c.message AND b.connection_id=c.connection_id AND b.manager_thread=l.thread_id
 WHERE reader.task_id=tid AND reader.lease_uuid=BINARY locked_lease AND c.agent_id=me
 AND (mcp_thread_live(me,c.thread) OR EXISTS(SELECT 1 FROM manager_first_pickup_lease f
     WHERE f.lease_uuid=locked_lease AND f.thread=c.thread AND f.project=c.project AND f.agent_id=me))
 FOR UPDATE;
 IF eligible IS NULL OR answer IS NULL OR CHAR_LENGTH(answer) NOT BETWEEN 1 AND 4000 OR answer NOT REGEXP '[^[:space:]]'
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='reply_unavailable'; END IF;
 SELECT reply INTO prior FROM manager_pickup_reply WHERE task_id=eligible FOR UPDATE;
 IF prior IS NULL THEN
   INSERT INTO manager_pickup_reply(task_id,reply) VALUES(eligible,answer);
 ELSEIF BINARY prior<>BINARY answer THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='reply_conflict';
 END IF;
 COMMIT;
 SELECT tid AS task_id,'answered' AS state;
END//
DELIMITER ;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_public_pickup_reply AS
 SELECT m.thread_id AS thread,m.id AS message,p.task_id,p.connection_id,r.reply
 FROM manager_pickup_reply r JOIN manager_public_pickup p ON p.task_id=r.task_id
 JOIN owner_console_messages m ON m.id=p.message_id;
GRANT SELECT ON nexus.owner_public_pickup_reply TO nexus_owner_console;
