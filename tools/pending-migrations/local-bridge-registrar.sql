-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Private 0064 integration fragment. No account or grant is issued by this file.
USE nexus;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW bridge_claude_launch AS
SELECT DISTINCT l.lease_uuid AS sid,l.login_name,l.agent_id,l.connection_id,l.generation,
       p.id AS project_id,p.owner_person_id AS owner_id,t.id AS thread_id,
       v.generation AS canonical_generation,v.scope_epoch AS canonical_scope_epoch,
       LEAST(n.valid_until,COALESCE(l.seen_at,l.attached_at)+INTERVAL 8 HOUR) AS end_by,
       CONCAT('nbr.',LEFT(SHA2(CONCAT_WS('/',l.lease_uuid,p.owner_person_id,p.id,t.id,l.connection_id,
                     l.generation,l.epoch,n.account_pin,IFNULL(v.generation,0),IFNULL(v.scope_epoch,'')),256),60)) AS issuer_lock
FROM mcp_launch_lease l
JOIN mcp_terminal_account n ON n.connection_id=l.connection_id AND n.login_name=l.login_name
JOIN mcp_terminal_confirmed_project x ON x.connection_id=l.connection_id AND x.epoch=l.epoch AND x.manager_thread=l.thread_id
JOIN readiness_connection c ON c.connection_id=l.connection_id AND c.generation=l.generation
  AND c.seat_id=l.seat_id AND c.agent_id=l.agent_id
JOIN task_agent_binding b ON b.agent_id=l.agent_id AND b.login_name=l.login_name
JOIN project p ON p.id=x.project_id AND p.status='active' AND p.is_active
JOIN risk_console_binding own ON own.owner_id=p.owner_person_id
JOIN project_member m ON m.project_id=p.id AND m.agent_id=l.agent_id AND m.owner_person_id=p.owner_person_id
  AND m.source='owner-manager-assignment' AND m.created_by='owner-console' AND BINARY m.source_ref=BINARY c.connection_id
  AND m.member_role<>'observer' AND m.is_active
JOIN task_agent_scope sc ON sc.agent_id=l.agent_id
JOIN owner_thread t ON t.id=sc.thread_id AND t.owner_id=p.owner_person_id
LEFT JOIN owner_canonical_project_thread v ON t.project_id IS NULL AND v.thread_id=t.id AND v.project_id=p.id AND v.owner_id=p.owner_person_id
WHERE l.state='active' AND l.attached_at IS NOT NULL AND COALESCE(l.seen_at,l.attached_at) BETWEEN task_now()-INTERVAL 8 HOUR AND task_now()
  AND n.account_pin IS NOT NULL AND n.valid_until>task_now() AND l.ended_at IS NULL
  AND b.valid_from<=task_now() AND (b.valid_to IS NULL OR b.valid_to>task_now())
  AND m.valid_from<=SYSDATE(3) AND (m.valid_to IS NULL OR m.valid_to>SYSDATE(3))
  AND (t.project_id=p.id OR v.generation IS NOT NULL)
  AND mcp_lease_live(l.agent_id,l.connection_id,l.thread_id,l.epoch)
  AND NOT EXISTS(SELECT 1 FROM mcp_terminal_suspension z WHERE z.connection_id=l.connection_id)
  AND EXISTS(SELECT 1 FROM risk_console_latest WHERE accepted=1);

DELIMITER //
-- The private issuer keeps the DB connection open. Its closure invalidates every tool call even if
-- explicit retirement failed. Another Unix login acquiring the same lock cannot resurrect a grant.
-- Only directly provisioned bridge logins with precisely three procedure privileges qualify.
-- A return to a formerly nominated identity or project cannot revive the old receiver.
CREATE OR REPLACE TRIGGER bridge_account_retire AFTER UPDATE ON mcp_terminal_account FOR EACH ROW
BEGIN
 IF NOT (BINARY OLD.account_pin <=> BINARY NEW.account_pin) OR BINARY OLD.login_name<>BINARY NEW.login_name
    OR BINARY OLD.connection_id<>BINARY NEW.connection_id THEN
  UPDATE bridge_work_session SET ended_at=task_now() WHERE connection_id=OLD.connection_id AND ended_at IS NULL;
 ELSEIF NEW.valid_until<OLD.valid_until THEN
  UPDATE bridge_work_session SET ended_at=task_now()
   WHERE connection_id=OLD.connection_id AND ended_at IS NULL AND valid_until>NEW.valid_until;
 END IF;
END//
CREATE OR REPLACE TRIGGER bridge_account_removed AFTER DELETE ON mcp_terminal_account FOR EACH ROW
UPDATE bridge_work_session SET ended_at=task_now() WHERE connection_id=OLD.connection_id AND ended_at IS NULL//
CREATE OR REPLACE TRIGGER bridge_project_unconfirmed AFTER DELETE ON mcp_terminal_confirmed_project FOR EACH ROW
UPDATE bridge_work_session SET ended_at=task_now()
 WHERE connection_id=OLD.connection_id AND project_id=OLD.project_id AND ended_at IS NULL//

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
 AND (SELECT COUNT(*) FROM mysql.procs_priv WHERE BINARY User=BINARY worker)=IF(worker='nexus-bridge-registrar',1,3)
 AND (SELECT COUNT(*) FROM mysql.procs_priv WHERE BINARY User=BINARY worker AND Host='localhost'
      AND Db='nexus' AND Routine_type='PROCEDURE' AND Proc_priv='Execute'
      AND IF(worker='nexus-bridge-registrar',Routine_name='bridge_register_local',
             Routine_name IN ('bridge_read','bridge_ack','bridge_reply')))=IF(worker='nexus-bridge-registrar',1,3)//

CREATE OR REPLACE FUNCTION bridge_local_grant_live(sid_ UUID,cid_ CHAR(36),th_ INT UNSIGNED,proj_ BIGINT UNSIGNED)
RETURNS BOOL NOT DETERMINISTIC READS SQL DATA SQL SECURITY DEFINER
RETURN EXISTS(SELECT 1 FROM bridge_claude_launch a JOIN bridge_work_session g ON g.session_id=sid_ AND g.connection_id=a.connection_id AND g.generation=a.generation
 AND g.agent_id=a.agent_id AND BINARY g.login_name=BINARY a.login_name AND g.project_id=a.project_id AND g.thread_id=a.thread_id
 AND (g.canonical_generation<=>a.canonical_generation) AND (g.canonical_scope_epoch<=>a.canonical_scope_epoch)
 AND g.ended_at IS NULL AND g.valid_until>task_now() JOIN information_schema.PROCESSLIST ip
 ON ip.ID=IS_USED_LOCK(a.issuer_lock) AND BINARY ip.USER='nexus-bridge-registrar' AND ip.HOST='localhost' AND bridge_minimal_principal('nexus-bridge-registrar')
 JOIN bridge_live_peer bp ON bp.session_id=sid_
 AND IS_USED_LOCK(CONCAT('nexus.bridge.',CAST(bp.peer_incarnation AS CHAR)))=bp.peer_connection_id
 WHERE BINARY a.sid=BINARY CAST(sid_ AS CHAR) AND BINARY a.connection_id=BINARY cid_ AND a.thread_id=th_ AND a.project_id=proj_
 -- During a SQL SECURITY DEFINER call MariaDB's PROCESSLIST can show the definer on this
 -- very connection. USER() still identifies its original unix_socket client. For every other
 -- connection require the independent worker process-list row as before.
 AND ((bp.peer_connection_id=CONNECTION_ID() AND BINARY mcp_socket_login()=BINARY CONCAT('nxbridge-',a.agent_id)) OR
      EXISTS(SELECT 1 FROM information_schema.PROCESSLIST workerp WHERE workerp.ID=bp.peer_connection_id AND BINARY workerp.USER=BINARY CONCAT('nxbridge-',a.agent_id) AND workerp.HOST='localhost'))
 AND bridge_minimal_principal(CONCAT('nxbridge-',a.agent_id)))//

CREATE OR REPLACE FUNCTION bridge_local_holder(sid_ UUID,cid_ CHAR(36),th_ INT UNSIGNED,proj_ BIGINT UNSIGNED)
RETURNS VARCHAR(80) CHARACTER SET ascii NOT DETERMINISTIC READS SQL DATA SQL SECURITY DEFINER
RETURN (SELECT a.login_name FROM bridge_claude_launch a JOIN bridge_work_session g ON g.session_id=sid_ AND g.connection_id=a.connection_id AND g.generation=a.generation
 AND g.agent_id=a.agent_id AND BINARY g.login_name=BINARY a.login_name AND g.project_id=a.project_id AND g.thread_id=a.thread_id
 AND (g.canonical_generation<=>a.canonical_generation) AND (g.canonical_scope_epoch<=>a.canonical_scope_epoch)
 AND g.ended_at IS NULL AND g.valid_until>task_now() JOIN information_schema.PROCESSLIST ip
 ON ip.ID=IS_USED_LOCK(a.issuer_lock) AND BINARY ip.USER='nexus-bridge-registrar' AND ip.HOST='localhost' AND bridge_minimal_principal('nexus-bridge-registrar')
 JOIN bridge_live_peer bp ON bp.session_id=sid_ AND bp.peer_connection_id=CONNECTION_ID()
 AND IS_USED_LOCK(CONCAT('nexus.bridge.',CAST(bp.peer_incarnation AS CHAR)))=bp.peer_connection_id
 WHERE BINARY a.sid=BINARY CAST(sid_ AS CHAR) AND BINARY a.connection_id=BINARY cid_ AND a.thread_id=th_ AND a.project_id=proj_
 AND BINARY mcp_socket_login()=BINARY CONCAT('nxbridge-',a.agent_id)
 AND bridge_minimal_principal(CONCAT('nxbridge-',a.agent_id)))//

CREATE OR REPLACE PROCEDURE bridge_register_local(
 IN s UUID,IN c CHAR(36),IN gen BIGINT UNSIGNED,IN own BIGINT UNSIGNED,IN proj BIGINT UNSIGNED,IN th INT UNSIGNED,
 IN holder VARCHAR(80),IN worker VARCHAR(80),IN peer BIGINT UNSIGNED,IN inc UUID)
SQL SECURITY DEFINER
routine: BEGIN
 DECLARE a BIGINT UNSIGNED; DECLARE cg BIGINT UNSIGNED; DECLARE ce CHAR(36);
 DECLARE until_ DATETIME(6); DECLARE key_ VARCHAR(64); DECLARE taken BOOL DEFAULT FALSE;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; IF taken THEN DO RELEASE_LOCK(key_); END IF; RESIGNAL; END;
 SET SESSION timestamp=DEFAULT; SET SESSION time_zone=DEFAULT;
 IF NOT (BINARY mcp_socket_login()<=>BINARY 'nexus-bridge-registrar') OR worker IS NULL
 OR NOT bridge_minimal_principal('nexus-bridge-registrar') OR holder IS NULL OR BINARY holder=BINARY worker OR holder IN ('root','nexus-bridge-registrar') OR worker IN ('root','nexus-bridge-registrar') OR peer IS NULL OR inc IS NULL
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bridge_unavailable'; END IF;
 START TRANSACTION;
 SELECT src.agent_id,src.canonical_generation,src.canonical_scope_epoch,LEAST(src.end_by,task_now()+INTERVAL 5 MINUTE),src.issuer_lock
 INTO a,cg,ce,until_,key_ FROM bridge_claude_launch src
 JOIN information_schema.PROCESSLIST wp ON wp.ID=peer AND BINARY wp.USER=BINARY worker AND wp.HOST='localhost'
 JOIN mysql.global_priv u ON u.Host='localhost' AND BINARY u.User=BINARY worker
 WHERE BINARY src.sid=BINARY CAST(s AS CHAR) AND BINARY src.connection_id=BINARY c AND src.owner_id=own
 AND src.thread_id=th AND src.project_id=proj AND src.generation=gen AND BINARY src.login_name=BINARY holder
 AND BINARY worker=BINARY CONCAT('nxbridge-',src.agent_id) AND bridge_minimal_principal(worker)
 AND JSON_VALUE(u.Priv,'$.plugin')='unix_socket' AND JSON_QUERY(u.Priv,'$.auth_or') IS NULL
 AND BINARY COALESCE(JSON_VALUE(u.Priv,'$.authentication_string'),'') IN (BINARY '',BINARY worker)
 AND COALESCE(JSON_VALUE(u.Priv,'$.account_locked'),0)=0
 AND IS_USED_LOCK(CONCAT('nexus.bridge.',CAST(inc AS CHAR)))=wp.ID FOR UPDATE;
 IF a IS NULL OR IS_USED_LOCK(key_) IS NOT NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bridge_unavailable'; END IF;
 SET taken=GET_LOCK(key_,0);
 IF NOT (taken<=>1) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='bridge_unavailable'; END IF;
 -- A fresh authorized launch may retire only this connection's former closed, expired,
 -- disconnected or superseded grant. Session UUIDs are never reused, including after a DB restart.
 UPDATE bridge_work_session g SET ended_at=task_now()
 WHERE g.connection_id=BINARY c AND g.session_id<>s AND g.ended_at IS NULL
 AND (g.valid_until<=task_now() OR NOT EXISTS(SELECT 1 FROM bridge_claude_launch oldsrc JOIN information_schema.PROCESSLIST oldp
    ON oldp.ID=IS_USED_LOCK(oldsrc.issuer_lock) AND BINARY oldp.USER='nexus-bridge-registrar' AND oldp.HOST='localhost'
    WHERE oldsrc.sid=BINARY CAST(g.session_id AS CHAR) AND oldsrc.thread_id=g.thread_id AND oldsrc.project_id=g.project_id)
 OR NOT EXISTS(SELECT 1 FROM bridge_live_peer lp WHERE lp.session_id=g.session_id
    AND IS_USED_LOCK(CONCAT('nexus.bridge.',CAST(lp.peer_incarnation AS CHAR)))=lp.peer_connection_id));
 INSERT INTO bridge_work_session(session_id,login_name,agent_id,connection_id,generation,project_id,thread_id,canonical_generation,canonical_scope_epoch,valid_until)
 VALUES(s,holder,a,c,gen,proj,th,cg,ce,until_);
 INSERT INTO bridge_live_peer VALUES(s,peer,inc);
 COMMIT;
END//
DELIMITER ;
