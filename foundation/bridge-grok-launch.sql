-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Unit 0075: registered Grok turns for explicitly addressed, text-only owner messages.
USE nexus;

ALTER TABLE bridge_work_session ADD COLUMN IF NOT EXISTS
 grok_issuer_lock VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL;

CREATE TABLE IF NOT EXISTS bridge_grok_delivery (
 message_id BIGINT UNSIGNED PRIMARY KEY REFERENCES owner_message(id),
 connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES readiness_connection(connection_id),
 route_key VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 consent_digest CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 source_sha CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 offered_session UUID NULL REFERENCES bridge_work_session(session_id),
 position_id BIGINT UNSIGNED NULL,
 acknowledged_at DATETIME(6) NULL,
 answered_at DATETIME(6) NULL,
 answer TEXT CHARACTER SET utf8mb4 NULL,
 UNIQUE KEY (offered_session,position_id),
 KEY (connection_id,route_key,acknowledged_at,message_id)
) ENGINE=InnoDB;

CREATE OR REPLACE SQL SECURITY DEFINER VIEW bridge_grok_launch AS
SELECT b.login_name,c.agent_id,c.connection_id,c.generation,p.id AS project_id,p.owner_person_id AS owner_id,
       t.id AS thread_id,v.generation AS canonical_generation,v.scope_epoch AS canonical_scope_epoch,
       c.access_mode,s.provider_id,own.principal,terms.digest AS consent_digest,
       CAST(LEAST(COALESCE(b.valid_to,'9999-12-31'),COALESCE(m.valid_to,'9999-12-31'),
             COALESCE(a.valid_to,'9999-12-31'),COALESCE(s.valid_to,'9999-12-31'),
             COALESCE(p.valid_to,'9999-12-31')) AS DATETIME(6)) AS end_by,
       CAST(CONCAT('nbg.',LEFT(SHA2(CONCAT_WS('/',c.connection_id,c.generation,
            CONVERT(c.access_mode USING ascii) COLLATE ascii_bin,c.access_method,
            b.login_name,b.valid_from,IFNULL(b.valid_to,''),p.owner_person_id,p.id,t.id,
            m.id,m.valid_from,IFNULL(m.valid_to,''),terms.seq,terms.digest,own.instance_id,
            IFNULL(v.generation,0),IFNULL(v.scope_epoch,'')),256),60)) AS CHAR(64) CHARACTER SET ascii) AS issuer_lock
FROM readiness_connection c
JOIN readiness_selected sel ON sel.connection_id=c.connection_id AND sel.agent_id=c.agent_id
JOIN seat s ON s.id=c.seat_id AND s.is_active AND s.status='active'
JOIN provider pr ON pr.id=s.provider_id AND pr.provider_key='grok' AND pr.is_active
JOIN agent a ON a.id=c.agent_id AND a.seat_id=s.id AND a.is_active AND a.status='active'
JOIN task_agent_binding b ON b.agent_id=a.id
JOIN project_member m ON m.agent_id=a.id AND m.source='owner-manager-assignment'
  AND m.created_by='owner-console' AND BINARY m.source_ref=BINARY c.connection_id
  AND m.member_role<>'observer' AND m.is_active
JOIN project p ON p.id=m.project_id AND p.owner_person_id=m.owner_person_id AND p.owner_person_id=a.owner_person_id
  AND p.owner_person_id=s.owner_person_id
  AND p.status='active' AND p.is_active
JOIN task_agent_scope sc ON sc.agent_id=a.id
JOIN owner_thread t ON t.id=sc.thread_id AND t.owner_id=p.owner_person_id
LEFT JOIN owner_canonical_project_thread v ON t.project_id IS NULL AND v.thread_id=t.id AND v.project_id=p.id AND v.owner_id=p.owner_person_id
JOIN risk_console_binding own ON own.owner_id=p.owner_person_id
JOIN risk_console_latest terms ON BINARY terms.principal=BINARY own.principal AND terms.accepted=1
WHERE ((c.access_mode='subscription' AND BINARY c.access_method='grok_device')
    OR (c.access_mode='api' AND BINARY c.access_method='xai_api'))
  AND (t.project_id=p.id OR v.generation IS NOT NULL)
  AND b.valid_from<=task_now() AND (b.valid_to IS NULL OR b.valid_to>task_now())
  AND m.valid_from<=task_now() AND (m.valid_to IS NULL OR m.valid_to>task_now())
  AND a.valid_from<=task_now() AND (a.valid_to IS NULL OR a.valid_to>task_now())
  AND s.valid_from<=task_now() AND (s.valid_to IS NULL OR s.valid_to>task_now())
  AND p.valid_from<=task_now() AND (p.valid_to IS NULL OR p.valid_to>task_now());

-- Keep the Claude launch view and the confirmed-lease context and registration intact.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW bridge_launch_source AS
SELECT sid,login_name,agent_id,connection_id,generation,project_id,owner_id,thread_id,
       canonical_generation,canonical_scope_epoch,end_by,
       CONVERT(issuer_lock USING ascii) COLLATE ascii_bin AS issuer_lock,'nexus-bridge-registrar' AS issuer_user
FROM bridge_claude_launch
UNION ALL
SELECT NULL,login_name,agent_id,connection_id,generation,project_id,owner_id,thread_id,
       canonical_generation,canonical_scope_epoch,end_by,
       issuer_lock COLLATE ascii_bin,'nexus-grok-bridge-registrar'
FROM bridge_grok_launch;

DELIMITER //
CREATE OR REPLACE FUNCTION bridge_minimal_principal(worker VARCHAR(80))
RETURNS BOOL NOT DETERMINISTIC READS SQL DATA SQL SECURITY DEFINER
RETURN EXISTS(SELECT 1 FROM mysql.global_priv u WHERE u.Host='localhost' AND BINARY u.User=BINARY worker
 AND JSON_VALUE(u.Priv,'$.plugin')='unix_socket' AND JSON_QUERY(u.Priv,'$.auth_or') IS NULL
 AND BINARY COALESCE(JSON_VALUE(u.Priv,'$.authentication_string'),'') IN (BINARY '',BINARY worker)
 AND COALESCE(JSON_VALUE(u.Priv,'$.account_locked'),0)=0 AND COALESCE(JSON_VALUE(u.Priv,'$.access'),0)=0)
 AND (SELECT COUNT(*) FROM mysql.global_priv WHERE BINARY User=BINARY worker)=1
 AND NOT EXISTS(SELECT 1 FROM mysql.db WHERE BINARY User=BINARY worker)
 AND NOT EXISTS(SELECT 1 FROM mysql.tables_priv WHERE BINARY User=BINARY worker)
 AND NOT EXISTS(SELECT 1 FROM mysql.columns_priv WHERE BINARY User=BINARY worker)
 AND NOT EXISTS(SELECT 1 FROM mysql.roles_mapping WHERE BINARY User=BINARY worker)
 AND NOT EXISTS(SELECT 1 FROM mysql.proxies_priv WHERE BINARY User=BINARY worker)
 AND NOT EXISTS(SELECT 1 FROM mysql.global_priv WHERE BINARY User=BINARY 'PUBLIC' AND COALESCE(JSON_VALUE(Priv,'$.access'),0)<>0)
 AND NOT EXISTS(SELECT 1 FROM mysql.db WHERE BINARY User=BINARY 'PUBLIC' AND (BINARY 'nexus' LIKE BINARY Db OR BINARY 'mysql' LIKE BINARY Db OR BINARY 'performance_schema' LIKE BINARY Db OR BINARY 'sys' LIKE BINARY Db))
 AND NOT EXISTS(SELECT 1 FROM mysql.tables_priv WHERE BINARY User=BINARY 'PUBLIC' AND LOWER(Db) IN ('nexus','mysql','performance_schema','sys'))
 AND NOT EXISTS(SELECT 1 FROM mysql.columns_priv WHERE BINARY User=BINARY 'PUBLIC' AND LOWER(Db) IN ('nexus','mysql','performance_schema','sys'))
 AND NOT EXISTS(SELECT 1 FROM mysql.procs_priv WHERE BINARY User=BINARY 'PUBLIC' AND LOWER(Db) IN ('nexus','mysql','performance_schema','sys'))
 AND NOT EXISTS(SELECT 1 FROM mysql.roles_mapping WHERE BINARY User=BINARY 'PUBLIC')
 AND NOT EXISTS(SELECT 1 FROM mysql.proxies_priv WHERE BINARY User=BINARY 'PUBLIC')
 AND (SELECT COUNT(*) FROM mysql.procs_priv WHERE BINARY User=BINARY worker)=CASE WHEN worker='nexus-bridge-registrar' THEN 1 WHEN BINARY worker='nexus-grok-bridge-registrar' THEN 2 ELSE 3 END
 AND (SELECT COUNT(*) FROM mysql.procs_priv WHERE BINARY User=BINARY worker AND Host='localhost'
      AND Db='nexus' AND Routine_type='PROCEDURE' AND Proc_priv='Execute'
      AND CASE
       WHEN worker='nexus-bridge-registrar' THEN Routine_name='bridge_register_local'
       WHEN BINARY worker='nexus-grok-bridge-registrar' THEN Routine_name IN ('bridge_grok_context','bridge_register_grok')
       ELSE Routine_name IN ('bridge_read','bridge_ack','bridge_reply') END)=CASE WHEN worker='nexus-bridge-registrar' THEN 1 WHEN BINARY worker='nexus-grok-bridge-registrar' THEN 2 ELSE 3 END//

CREATE OR REPLACE FUNCTION bridge_local_grant_live(sid_ UUID,cid_ CHAR(36),th_ INT UNSIGNED,proj_ BIGINT UNSIGNED)
RETURNS BOOL NOT DETERMINISTIC READS SQL DATA SQL SECURITY DEFINER
RETURN EXISTS(SELECT 1 FROM bridge_launch_source a JOIN bridge_work_session g ON g.session_id=sid_ AND g.connection_id=a.connection_id AND g.generation=a.generation
 AND g.agent_id=a.agent_id AND BINARY g.login_name=BINARY a.login_name AND g.project_id=a.project_id AND g.thread_id=a.thread_id
 AND (g.canonical_generation<=>a.canonical_generation) AND (g.canonical_scope_epoch<=>a.canonical_scope_epoch)
 AND g.ended_at IS NULL AND g.valid_until>task_now() JOIN information_schema.PROCESSLIST ip
 ON ip.ID=IS_USED_LOCK(a.issuer_lock) AND BINARY ip.USER=BINARY a.issuer_user AND ip.HOST='localhost' AND bridge_minimal_principal(a.issuer_user)
 JOIN bridge_live_peer bp ON bp.session_id=sid_ AND bp.issuer_connection_id=ip.ID
 AND IS_USED_LOCK(CONCAT('nexus.bridge.',CAST(bp.peer_incarnation AS CHAR)))=bp.peer_connection_id
 WHERE ((g.grok_issuer_lock IS NULL AND BINARY a.sid=BINARY CAST(sid_ AS CHAR))
     OR (a.sid IS NULL AND BINARY a.issuer_lock=BINARY g.grok_issuer_lock))
 AND BINARY a.connection_id=BINARY cid_ AND a.thread_id=th_ AND a.project_id=proj_
 -- During a SQL SECURITY DEFINER call MariaDB's PROCESSLIST can show the definer on this
 -- very connection. USER() still identifies its original unix_socket client. For every other
 -- connection require the independent worker process-list row as before.
 AND ((bp.peer_connection_id=CONNECTION_ID() AND BINARY mcp_socket_login()=BINARY CONCAT('nxbridge-',a.agent_id)) OR
      EXISTS(SELECT 1 FROM information_schema.PROCESSLIST workerp WHERE workerp.ID=bp.peer_connection_id AND BINARY workerp.USER=BINARY CONCAT('nxbridge-',a.agent_id) AND workerp.HOST='localhost'))
 AND bridge_minimal_principal(CONCAT('nxbridge-',a.agent_id)))//

CREATE OR REPLACE FUNCTION bridge_local_holder(sid_ UUID,cid_ CHAR(36),th_ INT UNSIGNED,proj_ BIGINT UNSIGNED)
RETURNS VARCHAR(80) CHARACTER SET ascii NOT DETERMINISTIC READS SQL DATA SQL SECURITY DEFINER
RETURN (SELECT a.login_name FROM bridge_launch_source a JOIN bridge_work_session g ON g.session_id=sid_ AND g.connection_id=a.connection_id AND g.generation=a.generation
 AND g.agent_id=a.agent_id AND BINARY g.login_name=BINARY a.login_name AND g.project_id=a.project_id AND g.thread_id=a.thread_id
 AND (g.canonical_generation<=>a.canonical_generation) AND (g.canonical_scope_epoch<=>a.canonical_scope_epoch)
 AND g.ended_at IS NULL AND g.valid_until>task_now() JOIN information_schema.PROCESSLIST ip
 ON ip.ID=IS_USED_LOCK(a.issuer_lock) AND BINARY ip.USER=BINARY a.issuer_user AND ip.HOST='localhost' AND bridge_minimal_principal(a.issuer_user)
 JOIN bridge_live_peer bp ON bp.session_id=sid_ AND bp.issuer_connection_id=ip.ID AND bp.peer_connection_id=CONNECTION_ID()
 AND IS_USED_LOCK(CONCAT('nexus.bridge.',CAST(bp.peer_incarnation AS CHAR)))=bp.peer_connection_id
 WHERE ((g.grok_issuer_lock IS NULL AND BINARY a.sid=BINARY CAST(sid_ AS CHAR))
     OR (a.sid IS NULL AND BINARY a.issuer_lock=BINARY g.grok_issuer_lock))
 AND BINARY a.connection_id=BINARY cid_ AND a.thread_id=th_ AND a.project_id=proj_
 AND BINARY mcp_socket_login()=BINARY CONCAT('nxbridge-',a.agent_id)
 AND bridge_minimal_principal(CONCAT('nxbridge-',a.agent_id)))//

-- The trusted Grok launcher passes this context to its original holder child on stdin.
CREATE OR REPLACE PROCEDURE bridge_grok_context(IN holder VARCHAR(80),IN cid CHAR(36),IN th INT UNSIGNED)
SQL SECURITY DEFINER READS SQL DATA
BEGIN
 SET SESSION timestamp=DEFAULT; SET SESSION time_zone=DEFAULT;
 IF NOT (BINARY mcp_socket_login()<=>BINARY 'nexus-grok-bridge-registrar')
 OR NOT bridge_minimal_principal('nexus-grok-bridge-registrar')
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bridge_unavailable'; END IF;
 SELECT a.generation,a.owner_id,a.project_id,a.agent_id,a.access_mode
 FROM bridge_grok_launch a
 WHERE BINARY a.login_name=BINARY holder AND BINARY a.connection_id=BINARY cid AND a.thread_id=th
 LIMIT 2;
END//

CREATE OR REPLACE PROCEDURE bridge_register_grok(
 IN s UUID,IN c CHAR(36),IN gen BIGINT UNSIGNED,IN own BIGINT UNSIGNED,IN proj BIGINT UNSIGNED,IN th INT UNSIGNED,
 IN holder VARCHAR(80),IN worker VARCHAR(80),IN peer BIGINT UNSIGNED,IN inc UUID)
SQL SECURITY DEFINER
routine: BEGIN
 DECLARE a BIGINT UNSIGNED; DECLARE cg BIGINT UNSIGNED; DECLARE ce CHAR(36);
 DECLARE until_ DATETIME(6); DECLARE key_ VARCHAR(64); DECLARE taken BOOL DEFAULT FALSE;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; IF taken THEN DO RELEASE_LOCK(key_); END IF; RESIGNAL; END;
 SET SESSION timestamp=DEFAULT; SET SESSION time_zone=DEFAULT;
 IF NOT (BINARY mcp_socket_login()<=>BINARY 'nexus-grok-bridge-registrar') OR worker IS NULL
 OR NOT bridge_minimal_principal('nexus-grok-bridge-registrar') OR holder IS NULL OR BINARY holder=BINARY worker OR holder IN ('root','nexus-grok-bridge-registrar') OR worker IN ('root','nexus-grok-bridge-registrar') OR BINARY holder='nexus-bridge-registrar' OR s IS NULL OR peer IS NULL OR inc IS NULL
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bridge_unavailable'; END IF;
 START TRANSACTION;
 SELECT src.agent_id,src.canonical_generation,src.canonical_scope_epoch,LEAST(src.end_by,task_now()+INTERVAL 5 MINUTE),src.issuer_lock
 INTO a,cg,ce,until_,key_ FROM bridge_grok_launch src
 JOIN information_schema.PROCESSLIST wp ON wp.ID=peer AND BINARY wp.USER=BINARY worker AND wp.HOST='localhost'
 WHERE BINARY src.connection_id=BINARY c AND src.owner_id=own
 AND src.thread_id=th AND src.project_id=proj AND src.generation=gen AND BINARY src.login_name=BINARY holder
 AND BINARY worker=BINARY CONCAT('nxbridge-',src.agent_id) AND bridge_minimal_principal(worker)
 AND IS_USED_LOCK(CONCAT('nexus.bridge.',CAST(inc AS CHAR)))=wp.ID FOR UPDATE;
 IF a IS NULL OR IS_USED_LOCK(key_) IS NOT NULL OR EXISTS (SELECT 1 FROM bridge_work_session WHERE session_id=s) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bridge_unavailable'; END IF;
 SET taken=GET_LOCK(key_,0);
 IF NOT (taken<=>1) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bridge_unavailable'; END IF;
 -- A fresh authorized launch may retire only this connection's former closed, expired,
 -- disconnected or superseded grant. Session UUIDs are never reused, including after a DB restart.
 UPDATE bridge_work_session g SET ended_at=task_now()
 WHERE g.connection_id=BINARY c AND g.session_id<>s AND g.ended_at IS NULL
 AND g.grok_issuer_lock IS NOT NULL
 AND (g.valid_until<=task_now() OR NOT EXISTS(SELECT 1 FROM bridge_grok_launch oldsrc JOIN information_schema.PROCESSLIST oldp
    ON oldp.ID=IS_USED_LOCK(oldsrc.issuer_lock) AND BINARY oldp.USER='nexus-grok-bridge-registrar' AND oldp.HOST='localhost'
    JOIN bridge_live_peer bp ON bp.session_id=g.session_id AND bp.issuer_connection_id=oldp.ID
    WHERE BINARY oldsrc.issuer_lock=BINARY g.grok_issuer_lock AND oldsrc.thread_id=g.thread_id AND oldsrc.project_id=g.project_id)
 OR NOT EXISTS(SELECT 1 FROM bridge_live_peer lp WHERE lp.session_id=g.session_id
    AND IS_USED_LOCK(CONCAT('nexus.bridge.',CAST(lp.peer_incarnation AS CHAR)))=lp.peer_connection_id));
 INSERT INTO bridge_work_session(session_id,login_name,agent_id,connection_id,generation,project_id,thread_id,canonical_generation,canonical_scope_epoch,valid_until,grok_issuer_lock)
 VALUES(s,holder,a,c,gen,proj,th,cg,ce,until_,key_);
 INSERT INTO bridge_live_peer(session_id,peer_connection_id,peer_incarnation,issuer_connection_id) VALUES(s,peer,inc,CONNECTION_ID());
 COMMIT;
END//


-- Capture only authenticated text-only posts with one exact Grok route. Replaying a
-- request UUID does not insert a new recipient, so it cannot enqueue another turn.
CREATE OR REPLACE TRIGGER bridge_capture_grok_input AFTER INSERT ON owner_message_recipient FOR EACH ROW
capture: BEGIN
 DECLARE EXIT HANDLER FOR 1213,1205,1317,1927,1969,SQLSTATE '40001' RESIGNAL;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN END;
 IF @nexus_grok_request IS NULL OR NOT (@nexus_origin<=>'console') THEN LEAVE capture; END IF;
 INSERT INTO bridge_grok_delivery(message_id,connection_id,route_key,consent_digest,source_sha)
 SELECT m.id,MIN(a.connection_id),MIN(a.issuer_lock),MIN(a.consent_digest),SHA2(m.body,256)
 FROM owner_message m JOIN bridge_grok_launch a ON a.thread_id=m.thread_id AND a.provider_id=NEW.provider_id
 WHERE m.id=NEW.message_id AND m.draft_provider_id IS NULL AND BINARY m.request_id=BINARY @nexus_grok_request
   AND BINARY a.principal=BINARY @nexus_actor
   AND (@nexus_grok_connection IS NULL OR BINARY a.connection_id=BINARY @nexus_grok_connection)
 GROUP BY m.id,SHA2(m.body,256) HAVING COUNT(*)=1;
END//
DELIMITER ;

CREATE OR REPLACE ALGORITHM=MERGE SQL SECURITY DEFINER VIEW bridge_grok_message AS
SELECT d.message_id,d.connection_id,d.route_key,d.offered_session,d.position_id,d.acknowledged_at,
       d.answered_at,d.answer,m.thread_id,m.body
FROM bridge_grok_delivery d JOIN owner_message m ON m.id=d.message_id AND m.draft_provider_id IS NULL
JOIN owner_message_recipient r ON r.message_id=m.id
JOIN provider p ON p.id=r.provider_id AND p.provider_key='grok' AND p.is_active
WHERE BINARY d.source_sha=BINARY SHA2(m.body,256)
AND NOT EXISTS(SELECT 1 FROM owner_message_upload u WHERE u.message_id=m.id);

DELIMITER //
-- Both procedures run within the worker transaction, with bridge_require_session's row lock.
CREATE OR REPLACE PROCEDURE bridge_grok_read(IN sid UUID,IN cid CHAR(36),IN after_pos BIGINT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE mid,seqno,high BIGINT UNSIGNED;
 DECLARE offered UUID;
 DECLARE material TEXT CHARACTER SET utf8mb4;
 DECLARE route VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin;
 DECLARE thr INT UNSIGNED;
 SELECT last_position,grok_issuer_lock,thread_id INTO high,route,thr FROM bridge_work_session WHERE session_id=sid;
 IF after_pos IS NULL OR after_pos>high OR (after_pos>0 AND NOT EXISTS(
    SELECT 1 FROM bridge_grok_delivery WHERE offered_session=sid AND position_id=after_pos))
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bridge_cursor_invalid'; END IF;
 -- Pick the oldest committed pending message. Its message ID need not be greater than
 -- the previous one, since a concurrent owner transaction may have committed later.
 SELECT d.message_id,d.body,d.offered_session,d.position_id INTO mid,material,offered,seqno
 FROM bridge_grok_message d WHERE d.connection_id=BINARY cid AND d.thread_id=thr AND d.route_key=route
 AND d.acknowledged_at IS NULL
 ORDER BY (d.offered_session<=>sid) DESC,d.message_id LIMIT 1 FOR UPDATE;
 IF mid IS NOT NULL AND NOT (offered<=>sid) THEN
   SET seqno=high+1;
   UPDATE bridge_work_session SET last_position=seqno WHERE session_id=sid;
   UPDATE bridge_grok_delivery SET offered_session=sid,position_id=seqno WHERE message_id=mid;
 END IF;
 COMMIT;
 SELECT mid AS message_id,seqno AS position_id,material AS text WHERE mid IS NOT NULL;
END//

CREATE OR REPLACE PROCEDURE bridge_grok_record_response(IN sid UUID,IN cid CHAR(36),
 IN mid BIGINT UNSIGNED,IN is_reply BOOL,IN reply_text TEXT CHARACTER SET utf8mb4)
SQL SECURITY DEFINER
BEGIN
 DECLARE seqno BIGINT UNSIGNED;
 DECLARE prior_answer TEXT CHARACTER SET utf8mb4;
 DECLARE ack,answered DATETIME(6);
 DECLARE receipt VARCHAR(20);
 SELECT d.position_id,d.acknowledged_at,d.answered_at,d.answer INTO seqno,ack,answered,prior_answer
 FROM bridge_grok_message d JOIN bridge_work_session g ON g.session_id=sid
   AND d.thread_id=g.thread_id AND d.route_key=BINARY g.grok_issuer_lock
 WHERE d.message_id=mid AND d.connection_id=BINARY cid AND d.offered_session=sid FOR UPDATE;
 IF seqno IS NULL OR (is_reply AND (ack IS NULL OR reply_text IS NULL OR CHAR_LENGTH(reply_text)>12000 OR CHAR_LENGTH(TRIM(reply_text))=0))
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bridge_unavailable'; END IF;
 IF is_reply THEN
   IF answered IS NULL THEN
     SET answered=task_now();
     UPDATE bridge_grok_delivery SET answer=reply_text,answered_at=answered WHERE message_id=mid;
   ELSEIF NOT (BINARY prior_answer<=>BINARY reply_text) THEN
     SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bridge_reply_conflict';
   END IF;
   SET receipt='answered';
 ELSEIF ack IS NULL THEN
   -- Commit the only dispatch authorization before returning it to the launcher.
   SET ack=task_now();
   UPDATE bridge_grok_delivery SET acknowledged_at=ack WHERE message_id=mid;
   SET receipt='received';
 ELSE
   SET receipt='already_received';
 END IF;
 COMMIT;
 SELECT mid AS message_id,receipt AS state,IF(is_reply,answered,ack) AS recorded_at;
END//

-- Existing worker grants continue to call the same public procedures.
CREATE OR REPLACE PROCEDURE bridge_read(IN sid UUID, IN cid CHAR(36) CHARACTER SET ascii, IN after_pos BIGINT UNSIGNED)
SQL SECURITY DEFINER
route: BEGIN
 DECLARE mid,seqno,high BIGINT UNSIGNED;
 DECLARE material TEXT CHARACTER SET utf8mb4;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 SET SESSION timestamp=DEFAULT; SET SESSION time_zone=DEFAULT;
 START TRANSACTION;
 CALL bridge_require_session(sid,cid);
 IF EXISTS(SELECT 1 FROM bridge_work_session WHERE session_id=sid AND grok_issuer_lock IS NOT NULL) THEN
   CALL bridge_grok_read(sid,cid,after_pos);
   LEAVE route;
 END IF;
 SELECT last_position INTO high FROM bridge_work_session WHERE session_id=sid;
 IF after_pos IS NULL OR after_pos>high OR (after_pos>0 AND NOT EXISTS(
    SELECT 1 FROM bridge_manual_delivery WHERE session_id=sid AND position_id=after_pos AND offered_at IS NOT NULL))
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bridge_cursor_invalid'; END IF;
 SELECT message_id INTO mid FROM bridge_manual_delivery
 WHERE session_id=sid AND position_id>after_pos AND revoked_at IS NULL AND valid_until>task_now()
 ORDER BY position_id LIMIT 1 FOR UPDATE;
 IF mid IS NOT NULL THEN
   CALL bridge_require_message(sid,mid,seqno,material);
   UPDATE bridge_manual_delivery SET offered_at=COALESCE(offered_at,task_now()) WHERE session_id=sid AND position_id=seqno;
 END IF;
 COMMIT;
 SELECT mid AS message_id,seqno AS position_id,material AS text WHERE mid IS NOT NULL;
END//

CREATE OR REPLACE PROCEDURE bridge_record_response(IN sid UUID,IN cid CHAR(36) CHARACTER SET ascii,
 IN mid BIGINT UNSIGNED,IN is_reply BOOL,IN reply_text TEXT CHARACTER SET utf8mb4)
SQL SECURITY DEFINER
route: BEGIN
 DECLARE seqno BIGINT UNSIGNED;
 DECLARE material,prior_answer TEXT CHARACTER SET utf8mb4;
 DECLARE seen,ack,answered DATETIME(6);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 SET SESSION timestamp=DEFAULT; SET SESSION time_zone=DEFAULT;
 START TRANSACTION;
 CALL bridge_require_session(sid,cid);
 IF EXISTS(SELECT 1 FROM bridge_work_session WHERE session_id=sid AND grok_issuer_lock IS NOT NULL) THEN
   CALL bridge_grok_record_response(sid,cid,mid,is_reply,reply_text);
   LEAVE route;
 END IF;
 CALL bridge_require_message(sid,mid,seqno,material);
 SELECT offered_at,acknowledged_at,answered_at,answer INTO seen,ack,answered,prior_answer
 FROM bridge_manual_delivery WHERE session_id=sid AND position_id=seqno FOR UPDATE;
 IF seen IS NULL OR (is_reply AND (ack IS NULL OR reply_text IS NULL OR CHAR_LENGTH(reply_text)>12000 OR CHAR_LENGTH(TRIM(reply_text))=0))
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bridge_unavailable'; END IF;
 IF is_reply THEN
   IF answered IS NULL THEN
     SET answered=task_now();
     UPDATE bridge_manual_delivery SET answer=reply_text,answered_at=answered WHERE session_id=sid AND position_id=seqno;
   ELSEIF NOT (BINARY prior_answer<=>BINARY reply_text) THEN
     SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bridge_reply_conflict';
   END IF;
 ELSEIF ack IS NULL THEN
   SET ack=task_now();
   UPDATE bridge_manual_delivery SET acknowledged_at=ack WHERE session_id=sid AND position_id=seqno;
 END IF;
 COMMIT;
 SELECT mid AS message_id,IF(is_reply,'answered','received') AS state,IF(is_reply,answered,ack) AS recorded_at;
END//

DELIMITER ;

CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_bridge_history AS
 SELECT m.thread_id AS thread,m.id AS message,p.provider_key AS provider,g.connection_id,d.task_id,
 d.owner_decision AS digest,CASE WHEN d.answered_at IS NOT NULL THEN 'answered'
 WHEN d.acknowledged_at IS NOT NULL THEN 'bridge_received' ELSE 'bridge_queued' END AS state,d.answer AS reply
 FROM owner_console_messages m JOIN bridge_manual_delivery d ON d.message_id=m.id AND d.owner_decision IS NOT NULL
 JOIN bridge_work_session g ON g.session_id=d.session_id AND g.thread_id=m.thread_id
 JOIN manager_pair_target target ON target.message_id=m.id AND target.connection_id=g.connection_id
 JOIN provider p ON p.id=target.provider_id
 UNION ALL
 SELECT m.thread_id,m.id,'grok',d.connection_id,NULL,d.consent_digest,
        CASE WHEN d.answered_at IS NOT NULL THEN 'answered' WHEN d.acknowledged_at IS NOT NULL
             THEN 'bridge_received' ELSE 'bridge_queued' END,d.answer
 FROM owner_console_messages m JOIN bridge_grok_delivery d ON d.message_id=m.id;

-- The existing owner role sees one additional readiness bit on its existing roster view.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_thread_members AS
    SELECT t.id AS thread_id,p.provider_key,p.display_name,
           p.provider_key='grok' AND (SELECT COUNT(*) FROM bridge_grok_launch a
               WHERE a.thread_id=t.id AND a.provider_id=p.id)=1 AS grok_bridge_ready
    FROM owner_thread t JOIN owner_console_threads allowed ON allowed.id=t.id
    JOIN owner_setup_commits c ON c.revision=(SELECT MAX(revision) FROM owner_setup_commits)
    JOIN owner_setup_members m ON m.start_revision=c.start_revision
    JOIN provider p ON p.id=m.provider_id AND p.is_active=1
    WHERE (t.thread_key='first' AND t.project_id IS NULL) OR EXISTS (
        SELECT 1 FROM owner_project_manager_members pm WHERE pm.thread_id=t.id AND pm.provider_id=p.id
    );

INSERT INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id)
SELECT 'bridge_grok_delivery','','T3','while_active','Grok addressed message receipts and scoped reply content','0075'
WHERE NOT EXISTS (SELECT 1 FROM data_class WHERE table_name='bridge_grok_delivery' AND column_name='');
