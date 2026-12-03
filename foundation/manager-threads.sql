-- SPDX-License-Identifier: AGPL-3.0-only
-- Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
USE nexus;
CREATE TABLE IF NOT EXISTS manager_thread_epoch (
 thread_id INT UNSIGNED PRIMARY KEY REFERENCES owner_thread(id),
 connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES readiness_connection(connection_id),
 epoch INT UNSIGNED NOT NULL,
 predecessor INT UNSIGNED UNIQUE REFERENCES owner_thread(id),
 reset_request CHAR(36) CHARACTER SET ascii COLLATE ascii_bin UNIQUE,
 UNIQUE(connection_id,epoch)
) ENGINE=InnoDB;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_manager_thread_live AS
 SELECT e.thread_id,e.connection_id,e.epoch,a.agent_key,p.provider_key,c.access_mode,c.access_method
 FROM manager_thread_epoch e JOIN owner_console_threads visible ON visible.id=e.thread_id
 JOIN readiness_selected sel ON sel.connection_id=e.connection_id
 JOIN readiness_connection c ON c.connection_id=sel.connection_id AND c.agent_id=sel.agent_id
 JOIN agent a ON a.id=c.agent_id AND a.seat_id=c.seat_id AND a.is_active=1
 JOIN readiness_personal_slot ps ON ps.agent_id=a.id AND ps.app_id=c.app_id
 JOIN provider p ON p.id=ps.provider_id AND p.is_active=1
 JOIN app_client app ON app.id=c.app_id AND app.auth_state='signed_in' AND app.signed_in_seat_id=c.seat_id
 JOIN readiness_report r ON r.connection_id=c.connection_id AND r.authenticated=1
 JOIN owner_setup_commits cfg ON cfg.revision=(SELECT MAX(revision) FROM owner_setup_commits)
 JOIN owner_setup_members member ON member.start_revision=cfg.start_revision AND member.provider_id=p.id
 WHERE NOT EXISTS(SELECT 1 FROM manager_thread_epoch newer WHERE newer.predecessor=e.thread_id);
DELIMITER //
CREATE OR REPLACE PROCEDURE owner_manager_thread(IN pname VARCHAR(40), IN mode_name VARCHAR(16), IN method_name VARCHAR(64),
 IN cid CHAR(36),IN expected INT UNSIGNED,IN rid CHAR(36))
SQL SECURITY DEFINER
BEGIN
 DECLARE dest,old_dest,previous INT UNSIGNED;
 DECLARE n INT UNSIGNED DEFAULT 0;
 DECLARE own BIGINT UNSIGNED;
 DECLARE label_name VARCHAR(120);
 DECLARE gate TINYINT;
 -- Called in the same transaction as the authenticated measurement or the owner's reset.
 IF @@autocommit=1 AND @@in_transaction=0 THEN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='manager_thread_transaction_required';
 END IF;
 SELECT singleton INTO gate FROM owner_setup_lock WHERE singleton=1 FOR UPDATE;
 CALL readiness_personal_check(pname,mode_name,method_name,cid);
 SELECT t.owner_id,p.display_name INTO own,label_name FROM owner_thread t
 JOIN provider p ON p.provider_key=pname
 JOIN readiness_personal_slot ps ON ps.provider_id=p.id
 JOIN readiness_selected s ON s.connection_id=cid AND s.agent_id=ps.agent_id
 JOIN readiness_connection c ON c.connection_id=s.connection_id AND c.app_id=ps.app_id
 JOIN app_client app ON app.id=c.app_id AND app.auth_state='signed_in' AND app.signed_in_seat_id=c.seat_id
 JOIN readiness_report r ON r.connection_id=cid AND r.authenticated=1 AND r.measured_at>=c.bound_at
 WHERE t.thread_key='first' AND r.measured_at>=UTC_TIMESTAMP(3)-INTERVAL c.fresh_seconds SECOND FOR UPDATE;
 IF own IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='manager_connection_inactive'; END IF;
 SELECT thread_id,epoch INTO dest,n FROM manager_thread_epoch WHERE connection_id=cid ORDER BY epoch DESC LIMIT 1 FOR UPDATE;
 IF expected IS NOT NULL THEN
  -- Lock the same thread used by the normal message procedure, before changing its epoch.
  SELECT id INTO old_dest FROM owner_thread WHERE id=expected AND owner_id=own FOR UPDATE;
  SELECT thread_id,predecessor INTO previous,old_dest FROM manager_thread_epoch WHERE reset_request=rid AND connection_id=cid FOR UPDATE;
  IF previous IS NOT NULL THEN
   IF old_dest<>expected THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='manager_thread_changed'; END IF;
   SET dest=previous;
  ELSE
   IF dest IS NULL OR dest<>expected OR rid IS NULL OR rid NOT REGEXP '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='manager_thread_changed'; END IF;
   SET dest=NULL;
  END IF;
 END IF;
 IF dest IS NULL THEN
  INSERT INTO owner_thread(thread_key,owner_id,title,detail)
  VALUES(CONCAT('mgr-',UUID()),own,CONCAT(label_name,' · ',n+1),'Osobné pracovné vlákno manažéra L0+.');
  SET dest=LAST_INSERT_ID();
  INSERT INTO manager_thread_epoch VALUES(dest,cid,n+1,expected,rid);
 END IF;
 SELECT dest AS thread_id;
END//
CREATE OR REPLACE TRIGGER manager_thread_accepts_message BEFORE INSERT ON owner_message FOR EACH ROW
BEGIN
 IF EXISTS(SELECT 1 FROM manager_thread_epoch WHERE thread_id=NEW.thread_id)
 AND NOT EXISTS(SELECT 1 FROM owner_manager_thread_live WHERE thread_id=NEW.thread_id FOR UPDATE)
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='manager_thread_archived'; END IF;
END//
DELIMITER ;
GRANT SELECT ON nexus.owner_manager_thread_live TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_manager_thread TO nexus_owner_console;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_thread_members AS
    SELECT t.id AS thread_id,p.provider_key,p.display_name
    FROM owner_thread t JOIN owner_console_threads allowed ON allowed.id=t.id
    JOIN owner_setup_commits c ON c.revision=(SELECT MAX(revision) FROM owner_setup_commits)
    JOIN owner_setup_members m ON m.start_revision=c.start_revision
    JOIN provider p ON p.id=m.provider_id AND p.is_active=1
    WHERE (t.thread_key='first' AND t.project_id IS NULL) OR EXISTS (
        SELECT 1 FROM owner_project_manager_members pm WHERE pm.thread_id=t.id AND pm.provider_id=p.id
    )
 UNION ALL SELECT e.thread_id,e.provider_key,p.display_name FROM owner_manager_thread_live e JOIN provider p ON p.provider_key=e.provider_key;
