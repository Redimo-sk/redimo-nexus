-- SPDX-License-Identifier: AGPL-3.0-only
-- Review only. Apply after the K1 metadata-only procedures and the disabled P3 unit.
-- Nothing grants an agent access by default. Exact public handbook only.
USE nexus;
CREATE TABLE IF NOT EXISTS manager_public_pickup (
 task_id BIGINT UNSIGNED PRIMARY KEY REFERENCES task(id),
 message_id BIGINT UNSIGNED NOT NULL,
 connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 approval CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 approved_at DATETIME(6) NOT NULL DEFAULT UTC_TIMESTAMP(6),
 collected_at DATETIME(6),
 UNIQUE(message_id,connection_id),
 FOREIGN KEY(message_id,connection_id) REFERENCES manager_pair_review(message_id,connection_id)
) ENGINE=InnoDB;

DELIMITER //
CREATE OR REPLACE TRIGGER reject_worker_pair_review BEFORE INSERT ON manager_pair_review FOR EACH ROW
BEGIN
 IF EXISTS(SELECT 1 FROM task_agent_binding b WHERE b.login_name=NEW.db_login AND
      b.valid_from<=UTC_TIMESTAMP(6) AND (b.valid_to IS NULL OR b.valid_to>UTC_TIMESTAMP(6))) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='export_reporter_out_of_scope';
 END IF;
 IF EXISTS(SELECT 1 FROM manager_pair_eligible e WHERE e.message=NEW.message_id AND e.connection_id=NEW.connection_id
    AND e.provider IN ('claude','grok')) AND NOT EXISTS(
    SELECT 1 FROM manager_pair_eligible e JOIN owner_public_handbook h ON h.revision=1 AND h.brief_sha256=e.source_sha256
    WHERE e.message=NEW.message_id AND e.connection_id=NEW.connection_id
    AND h.brief_sha256='0fede21970b822506b9a72aecf000abd7141dfbb903f7e60c2bdccdd370122fa'
    AND NEW.export_sha256=h.brief_sha256 AND BINARY SHA2(NEW.export_text,256)=h.brief_sha256
    AND BINARY NEW.export_text=BINARY CONCAT(h.guide,CHAR(10,10),h.migration_task)) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='public_brief_required';
 END IF;
END//
DELIMITER ;

-- A project scope is still needed for the real MCP lease. This view confers
-- no first-chat visibility or new grant and is private to the definer.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW manager_first_pickup_lease AS
 SELECT l.lease_uuid,l.agent_id,l.connection_id,l.thread_id AS manager_thread,first_chat.id AS thread,p.id AS project
 FROM mcp_launch_lease l
 JOIN task_agent_binding worker ON worker.agent_id=l.agent_id AND BINARY worker.login_name=BINARY l.login_name
 JOIN task_agent_scope scoped ON scoped.agent_id=l.agent_id
 JOIN owner_thread project_chat ON project_chat.id=scoped.thread_id AND project_chat.project_id IS NOT NULL
 JOIN project p ON p.id=project_chat.project_id AND p.owner_person_id=project_chat.owner_id
 JOIN owner_thread first_chat ON first_chat.thread_key='first' AND first_chat.project_id IS NULL
      AND first_chat.owner_id=project_chat.owner_id
 WHERE l.state='active' AND COALESCE(l.seen_at,l.attached_at,l.issued_at)>=task_now()-INTERVAL 8 HOUR
 AND worker.valid_from<=task_now() AND (worker.valid_to IS NULL OR worker.valid_to>task_now())
 AND mcp_thread_live(l.agent_id,project_chat.id)
 AND mcp_lease_live(l.agent_id,l.connection_id,l.thread_id,l.epoch);

CREATE OR REPLACE SQL SECURITY DEFINER VIEW manager_public_pickup_review AS
 SELECT t.id AS task_id,e.thread,e.message,e.provider,e.connection_id,c.agent_id,e.project,
        e.policy_revision,r.export_sha256,r.export_text AS preview,consent.digest AS terms,
        (mcp_thread_live(c.agent_id,e.thread) OR first_lease.lease_uuid IS NOT NULL) AS scope_ready,
        SHA2(JSON_ARRAY(IF(source_thread.thread_key='first',CONCAT('first-public-pickup-v1:',t.attempt_no),'public-pickup-v1'),t.id,e.message,e.connection_id,e.manager_thread,c.agent_id,
             b.scope_epoch,e.project,e.policy_revision,r.db_login,e.source_sha256,r.export_sha256,
             LEAST(e.deadline,r.valid_until),consent.seq,consent.digest),256) AS approval
 FROM manager_pair_eligible e
 JOIN owner_thread source_thread ON source_thread.id=e.thread
 JOIN manager_pair_target b ON b.message_id=e.message AND b.connection_id=e.connection_id
 JOIN manager_pair_review r ON r.message_id=e.message AND r.connection_id=e.connection_id
 JOIN manager_export_reporter_scope issuer ON issuer.db_login=r.db_login AND issuer.project_id=e.project
      AND issuer.connection_id=e.connection_id
 JOIN readiness_connection c ON c.connection_id=e.connection_id
 JOIN owner_readiness_scope live ON live.connection_id=c.connection_id AND live.thread_id=e.thread
      AND live.agent_id=c.agent_id AND live.identity_ok=1 AND live.authenticated=1 AND live.local_manager=1
      AND live.measured_at BETWEEN UTC_TIMESTAMP(3)-INTERVAL live.fresh_seconds SECOND AND UTC_TIMESTAMP(3)
      AND live.received_at BETWEEN UTC_TIMESTAMP(3)-INTERVAL live.fresh_seconds SECOND AND UTC_TIMESTAMP(3)
 JOIN task t ON t.message_id=e.message AND t.thread_id=e.thread AND t.recipient_provider_id=b.provider_id
      AND t.assigned_agent_id=c.agent_id
 JOIN task_agent_scope s ON s.agent_id=c.agent_id AND s.thread_id=t.thread_id
 LEFT JOIN manager_first_pickup_lease first_lease ON first_lease.thread=e.thread AND first_lease.project=e.project
      AND first_lease.agent_id=c.agent_id AND first_lease.connection_id=e.connection_id
      AND first_lease.manager_thread=e.manager_thread
 JOIN risk_console_latest consent ON consent.accepted=1
 JOIN owner_public_handbook h ON h.revision=1 AND h.brief_sha256=e.source_sha256
 WHERE e.provider='claude'
 AND (mcp_thread_live(c.agent_id,e.thread) OR
      (source_thread.thread_key='first' AND source_thread.project_id IS NULL AND mcp_member_live(c.agent_id,e.project)))
 AND t.state IN ('assigned','notified','claimed','in_progress')
 AND (SELECT COUNT(*) FROM owner_manager_thread_live same_provider WHERE same_provider.provider_key=e.provider)=1
 AND task_recipient_allows(t.id,c.agent_id)
 AND r.valid_until>UTC_TIMESTAMP(6) AND e.source_sha256='0fede21970b822506b9a72aecf000abd7141dfbb903f7e60c2bdccdd370122fa'
 AND r.export_sha256=e.source_sha256 AND BINARY SHA2(r.export_text,256)=r.export_sha256
 AND BINARY r.export_text=BINARY CONCAT(h.guide,CHAR(10,10),h.migration_task)
 AND NOT EXISTS(SELECT 1 FROM task_agent_binding issuer_binding WHERE issuer_binding.login_name=r.db_login
   AND issuer_binding.valid_from<=UTC_TIMESTAMP(6) AND (issuer_binding.valid_to IS NULL OR issuer_binding.valid_to>UTC_TIMESTAMP(6)))
 AND NOT EXISTS(SELECT 1 FROM manager_pair_effect x WHERE x.message_id=e.message AND x.connection_id=e.connection_id);

CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_public_pickup_candidate AS
 SELECT task_id,thread,message,provider,connection_id,agent_id,project,policy_revision,export_sha256,preview,terms,approval
 FROM manager_public_pickup_review WHERE scope_ready;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_public_pickup_missing_lease AS
 SELECT r.task_id,r.thread,r.message,r.connection_id,r.terms FROM manager_public_pickup_review r
 WHERE NOT r.scope_ready AND NOT EXISTS (
   SELECT 1 FROM manager_public_pickup used WHERE used.task_id=r.task_id AND used.collected_at IS NOT NULL);
GRANT SELECT ON nexus.owner_public_pickup_missing_lease TO nexus_owner_console;

DELIMITER //
CREATE OR REPLACE PROCEDURE owner_approve_public_pickup(IN tid BIGINT UNSIGNED,IN cid CHAR(36),
 IN shown CHAR(64),IN current_terms CHAR(64),IN confirmed BOOLEAN)
SQL SECURITY DEFINER
BEGIN
 DECLARE matches INT DEFAULT 0;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 IF NOT (confirmed <=> 1) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='pickup_unavailable'; END IF;
 SELECT COUNT(*) INTO matches FROM owner_public_pickup_candidate
 WHERE task_id=tid AND connection_id=BINARY cid AND approval=BINARY shown AND terms=BINARY current_terms FOR UPDATE;
 IF matches<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='pickup_unavailable'; END IF;
 INSERT INTO manager_public_pickup(task_id,message_id,connection_id,approval)
 SELECT task_id,message,connection_id,approval FROM owner_public_pickup_candidate WHERE task_id=tid AND approval=BINARY shown
 ON DUPLICATE KEY UPDATE task_id=manager_public_pickup.task_id;
 IF NOT EXISTS(SELECT 1 FROM manager_public_pickup WHERE task_id=tid AND connection_id=BINARY cid AND approval=BINARY shown) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='pickup_conflict';
 END IF;
 COMMIT;
END//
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
 COMMIT;
 SELECT tid AS task_id,material AS export_text,SHA2(material,256) AS export_sha256;
END//
DELIMITER ;
GRANT SELECT ON nexus.owner_public_pickup_candidate TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_approve_public_pickup TO nexus_owner_console;

-- A completed local pickup is historical metadata; an uncollected approval is current
-- only while the identical offer and its consent still hold. Neither branch exposes text.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_public_pickup_status AS
 SELECT c.thread,c.message,c.task_id,c.connection_id,c.terms,
        IF(p.task_id IS NULL,'pickup','approved_for_pickup') AS state
 FROM owner_public_pickup_candidate c
 LEFT JOIN manager_public_pickup p ON p.message_id=c.message AND p.connection_id=c.connection_id
 WHERE c.provider='claude' AND (p.task_id IS NULL OR
       (p.task_id=c.task_id AND p.approval=BINARY c.approval AND p.collected_at IS NULL))
 UNION ALL
 SELECT m.thread_id,p.message_id,p.task_id,p.connection_id,NULL,'picked_up'
 FROM manager_public_pickup p JOIN manager_pair_target b
   ON b.message_id=p.message_id AND b.connection_id=p.connection_id
 JOIN provider prov ON prov.id=b.provider_id AND prov.provider_key='claude'
 JOIN owner_console_messages m ON m.id=p.message_id
 WHERE p.collected_at IS NOT NULL;
GRANT SELECT ON nexus.owner_public_pickup_status TO nexus_owner_console;
