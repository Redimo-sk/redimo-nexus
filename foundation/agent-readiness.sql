-- SPDX-License-Identifier: AGPL-3.0-only
-- Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
USE nexus;
-- Administrator-owned binding; allocate a new UUID on reauthentication or policy change.
CREATE TABLE IF NOT EXISTS readiness_connection (
 connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
 generation BIGINT UNSIGNED NOT NULL AUTO_INCREMENT UNIQUE,
 bound_at DATETIME(3) NOT NULL DEFAULT UTC_TIMESTAMP(3),
 fresh_seconds SMALLINT UNSIGNED NOT NULL DEFAULT 120 CHECK(fresh_seconds BETWEEN 1 AND 120),
 agent_id BIGINT UNSIGNED NOT NULL REFERENCES agent(id),
 seat_id BIGINT UNSIGNED NOT NULL REFERENCES seat(id),
 app_id BIGINT UNSIGNED NOT NULL REFERENCES app_client(id),
 reporter VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 access_mode ENUM('api','subscription') NOT NULL,
 access_method VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 required_windows SET('five_hour','weekly','monthly','daily','credits') NOT NULL,
 quota_policy ENUM('numeric','official_api_unpublished') NOT NULL DEFAULT 'numeric',
 CHECK (connection_id REGEXP '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'),
 CHECK (reporter REGEXP '^[a-zA-Z0-9_-]+$' AND access_method REGEXP '^[a-zA-Z0-9._-]+$'),
 CHECK ((quota_policy='numeric' AND required_windows<>'') OR
        (quota_policy='official_api_unpublished' AND access_mode='api')),
 UNIQUE(agent_id,connection_id)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS readiness_selected (
 agent_id BIGINT UNSIGNED PRIMARY KEY, connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 FOREIGN KEY(agent_id,connection_id) REFERENCES readiness_connection(agent_id,connection_id)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS readiness_report (
 connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY REFERENCES readiness_connection(connection_id),
 measured_at DATETIME(3) NOT NULL, received_at DATETIME(3) NOT NULL,
 authenticated BOOLEAN NOT NULL, availability ENUM('ready','busy','offline') NOT NULL,
 evidence ENUM('official_app','official_api') NOT NULL, last_ack_at DATETIME(3), last_reply_at DATETIME(3)
) ENGINE=InnoDB;
CREATE ROLE IF NOT EXISTS nexus_readiness_reporter;
DELIMITER //
CREATE OR REPLACE TRIGGER readiness_connection_immutable BEFORE UPDATE ON readiness_connection
FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='create_new_connection'//
CREATE OR REPLACE TRIGGER readiness_only_new_generation BEFORE UPDATE ON readiness_selected
FOR EACH ROW BEGIN
 IF NEW.agent_id<>OLD.agent_id OR (NEW.connection_id<>OLD.connection_id AND
    (SELECT generation FROM readiness_connection WHERE connection_id=NEW.connection_id)
    <= (SELECT generation FROM readiness_connection WHERE connection_id=OLD.connection_id)) THEN
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='create_new_connection'; END IF;
END//
CREATE OR REPLACE PROCEDURE readiness_check_reporter(IN cid CHAR(36), IN observed DATETIME(3), OUT seat_ref BIGINT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 SET seat_ref=NULL;
 SELECT c.seat_id INTO seat_ref FROM readiness_selected s JOIN readiness_connection c
 ON c.connection_id=s.connection_id AND c.agent_id=s.agent_id
 JOIN agent a ON a.id=c.agent_id AND a.seat_id=c.seat_id
 JOIN app_client app ON app.id=c.app_id AND app.agent_id=a.id AND (app.signed_in_seat_id IS NULL OR app.signed_in_seat_id=c.seat_id)
 WHERE BINARY c.connection_id=BINARY cid AND BINARY USER()=BINARY CONCAT(c.reporter,'@localhost') AND observed>=c.bound_at FOR UPDATE;
 IF seat_ref IS NULL OR observed IS NULL OR observed>UTC_TIMESTAMP(3)
 OR observed<UTC_TIMESTAMP(3)-INTERVAL 120 SECOND THEN
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='readiness_source_denied'; END IF;
END//
CREATE OR REPLACE PROCEDURE readiness_put_window(IN cid CHAR(36),IN observed DATETIME(3),IN kind VARCHAR(20),
 IN used DECIMAL(5,1),IN remaining DECIMAL(14,2),IN reset_time DATETIME(3),IN source_type VARCHAR(30),
 IN no_window TINYINT,IN problem VARCHAR(60))
SQL SECURITY DEFINER
BEGIN
 DECLARE seat_ref BIGINT UNSIGNED;
 CALL readiness_check_reporter(cid,observed,seat_ref);
 IF kind IS NULL OR kind NOT IN ('five_hour','weekly','monthly','daily','credits') OR
 source_type IS NULL OR source_type NOT IN ('device_app','provider_portal') OR no_window IS NULL OR no_window NOT IN (0,1)
 OR (used IS NOT NULL AND used NOT BETWEEN 0 AND 100) OR (remaining IS NOT NULL AND remaining<0)
 OR (problem IS NOT NULL AND problem NOT REGEXP '^[a-zA-Z0-9_-]{1,60}$') THEN
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_window'; END IF;
 INSERT INTO seat_limit_window(seat_id,window_kind,used_pct,remaining_amount,resets_at,window_absent,
 measured_at,measure_method,source,error_code) VALUES(seat_ref,kind,used,remaining,reset_time,no_window,observed,CONCAT('readiness:',cid),source_type,problem);
END//
CREATE OR REPLACE PROCEDURE readiness_put_report(IN cid CHAR(36),IN observed DATETIME(3), IN auth TINYINT,
 IN capacity VARCHAR(16),IN proof VARCHAR(16),IN ack DATETIME(3),IN reply DATETIME(3))
SQL SECURITY DEFINER
BEGIN
 DECLARE seat_ref BIGINT UNSIGNED;
 DECLARE previous,bound_since DATETIME(3);
 CALL readiness_check_reporter(cid,observed,seat_ref);
 SELECT bound_at INTO bound_since FROM readiness_connection WHERE connection_id=cid;
 SELECT measured_at INTO previous FROM readiness_report WHERE connection_id=cid FOR UPDATE;
 IF (previous IS NOT NULL AND previous>=observed) OR auth IS NULL OR auth NOT IN (0,1)
 OR capacity IS NULL OR capacity NOT IN ('ready','busy','offline') OR proof IS NULL OR proof NOT IN ('official_app','official_api')
 OR ack>observed OR reply>observed OR ack<bound_since OR reply<bound_since THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_readiness_report'; END IF;
 INSERT INTO readiness_report VALUES(cid,observed,UTC_TIMESTAMP(3),auth,capacity,proof,ack,reply)
 ON DUPLICATE KEY UPDATE measured_at=VALUES(measured_at),received_at=VALUES(received_at),authenticated=VALUES(authenticated),
 availability=VALUES(availability),evidence=VALUES(evidence),
 last_ack_at=COALESCE(GREATEST(last_ack_at,ack),last_ack_at,ack), last_reply_at=COALESCE(GREATEST(last_reply_at,reply),last_reply_at,reply);
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.readiness_put_window TO nexus_readiness_reporter;
GRANT EXECUTE ON PROCEDURE nexus.readiness_put_report TO nexus_readiness_reporter;

-- Only the owner's completed manager choice creates an installation-local identity.
-- Provider logins alone never create workers or claim an imported identity/seat.
CREATE TABLE IF NOT EXISTS readiness_personal_host (
 singleton TINYINT PRIMARY KEY CHECK(singleton=1), device_id BIGINT UNSIGNED NOT NULL UNIQUE REFERENCES device(id)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS readiness_personal_slot (
 provider_id BIGINT UNSIGNED PRIMARY KEY REFERENCES provider(id), agent_id BIGINT UNSIGNED NOT NULL UNIQUE REFERENCES agent(id),
 app_id BIGINT UNSIGNED NOT NULL UNIQUE REFERENCES app_client(id)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS readiness_personal_seat (
 provider_id BIGINT UNSIGNED NOT NULL REFERENCES readiness_personal_slot(provider_id),
 access_mode ENUM('subscription','api') NOT NULL, access_method VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 seat_id BIGINT UNSIGNED NOT NULL UNIQUE REFERENCES seat(id),
 required_windows SET('five_hour','weekly','monthly','daily','credits') NOT NULL,
 quota_policy ENUM('numeric','official_api_unpublished') NOT NULL DEFAULT 'numeric',
 PRIMARY KEY(provider_id,access_mode,access_method),
 CHECK ((quota_policy='numeric' AND required_windows<>'') OR (quota_policy='official_api_unpublished' AND access_mode='api'))
) ENGINE=InnoDB;

ALTER TABLE owner_migration_attempt
 ADD COLUMN IF NOT EXISTS connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL,
 ADD COLUMN IF NOT EXISTS reviewed_previous_request_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL,
 ADD COLUMN IF NOT EXISTS plan_cluster_uuid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL,
 ADD COLUMN IF NOT EXISTS plan_claimed BOOLEAN NOT NULL DEFAULT FALSE,
 ADD INDEX IF NOT EXISTS ix_readiness_sending(connection_id,status);

GRANT UPDATE(plan_claimed) ON nexus.owner_migration_attempt TO nexus_owner_console;
DELIMITER //
-- Older multi-node applications cannot reserve the qualified route or retry a
-- request left by an earlier executable. Their INSERT omits the cluster identity.
CREATE OR REPLACE TRIGGER qualify_cluster_plan BEFORE INSERT ON owner_migration_attempt
FOR EACH ROW
BEGIN
 IF NEW.plan_claimed OR
    (NEW.plan_cluster_uuid IS NOT NULL AND
       (NOT @@GLOBAL.wsrep_on OR NOT @@SESSION.wsrep_on OR NEW.attempt_no<>1
        OR NOT (NEW.access_method <=> 'mistral_agents_api') OR NOT (NEW.access_mode <=> 'api'))) OR
    (@@GLOBAL.wsrep_on AND NEW.access_method='mistral_agents_api' AND NEW.plan_cluster_uuid IS NULL)
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='cluster_dispatch_unavailable';
 END IF;
END//
CREATE OR REPLACE TRIGGER protect_cluster_plan BEFORE UPDATE ON owner_migration_attempt FOR EACH ROW
BEGIN
 IF NOT (NEW.plan_cluster_uuid <=> OLD.plan_cluster_uuid) OR
    (OLD.plan_claimed AND NOT NEW.plan_claimed) OR
    (NEW.plan_claimed AND OLD.plan_cluster_uuid IS NULL) THEN
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='immutable_cluster_plan';
 END IF;
END//
DELIMITER ;

-- Appending an enum keeps previous wire values and numeric indexes. Refuse an unknown future schema.
DELIMITER //
BEGIN NOT ATOMIC
 DECLARE prior_type TEXT;
 SELECT COLUMN_TYPE INTO prior_type FROM information_schema.COLUMNS
 WHERE TABLE_SCHEMA='nexus' AND TABLE_NAME='owner_migration_attempt' AND COLUMN_NAME='status';
 IF prior_type='enum(''sending'',''answered'',''uncertain'')' THEN
  ALTER TABLE owner_migration_attempt MODIFY COLUMN status ENUM('sending','answered','uncertain','not_sent') NOT NULL,
    ALGORITHM=INPLACE, LOCK=NONE;
 ELSEIF prior_type IS NULL OR prior_type<>'enum(''sending'',''answered'',''uncertain'',''not_sent'')' THEN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='unrecognized_attempt_status';
 END IF;
END//
DELIMITER ;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW readiness_inflight AS
SELECT connection_id,COUNT(*) AS busy_count,MIN(request_id) AS busy_request_id
FROM owner_migration_attempt WHERE connection_id IS NOT NULL AND status='sending' GROUP BY connection_id;

CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_readiness_scope AS
SELECT DISTINCT t.id AS thread_id,a.id AS agent_id,seat.id AS seat_id,a.agent_key,a.display_name,CASE WHEN d.owner_person_id=t.owner_id THEN d.display_name END AS device,seat.seat_key,p.provider_key,
 (ps.provider_id IS NOT NULL) AS local_manager,
 COALESCE(f.busy_count,0) AS busy_count,f.busy_request_id,c.connection_id,c.bound_at,c.fresh_seconds,c.access_method,c.access_mode,c.quota_policy,c.required_windows,
 EXISTS (SELECT 1 FROM provider_rule pr WHERE pr.id=seat.allowed_rule_id AND pr.provider_id=p.id
 AND pr.product=seat.product AND pr.decision='allowed' AND pr.usage_mode='api_worker' AND pr.is_active=1
 AND pr.valid_from<=CURRENT_TIMESTAMP(3) AND (pr.valid_to IS NULL OR pr.valid_to>CURRENT_TIMESTAMP(3))
 AND pr.source_url IS NOT NULL AND pr.source_checked_at IS NOT NULL) AS api_allowed,
 ((ps.provider_id IS NULL OR EXISTS (SELECT 1 FROM owner_console_thread_members chosen JOIN owner_thread ft ON ft.id=chosen.thread_id AND ft.thread_key='first' WHERE chosen.provider_key=p.provider_key))
 AND a.status='active' AND seat.status='active' AND seat.is_active=1
 AND seat.owner_person_id=t.owner_id AND seat.valid_from<=CURRENT_TIMESTAMP(3) AND (seat.valid_to IS NULL OR seat.valid_to>CURRENT_TIMESTAMP(3))
 AND sub.provider_id=seat.provider_id AND sub.is_active=1 AND sub.valid_from<=CURRENT_TIMESTAMP(3) AND (sub.valid_to IS NULL OR sub.valid_to>CURRENT_TIMESTAMP(3))
 AND (sub.owner_person_id IS NULL OR sub.owner_person_id=t.owner_id) AND sub.payment_status NOT IN ('failed','cancelled','overdue')
 AND p.is_active=1 AND p.valid_from<=CURRENT_TIMESTAMP(3) AND (p.valid_to IS NULL OR p.valid_to>CURRENT_TIMESTAMP(3))
 AND app.is_active=1 AND app.owner_person_id=t.owner_id AND app.agent_id=a.id AND app.signed_in_seat_id=seat.id AND app.auth_state='signed_in'
 AND app.valid_from<=CURRENT_TIMESTAMP(3) AND (app.valid_to IS NULL OR app.valid_to>CURRENT_TIMESTAMP(3))
 AND d.is_active=1 AND d.owner_person_id=t.owner_id AND d.status='active' AND d.user_consent IN ('granted','not_needed')
 AND d.valid_from<=CURRENT_TIMESTAMP(3) AND (d.valid_to IS NULL OR d.valid_to>CURRENT_TIMESTAMP(3))
 AND (a.primary_device_id IS NULL OR a.primary_device_id=d.id)
 AND (seat.primary_device_id IS NULL OR seat.primary_device_id=d.id)) AS identity_ok,
 r.measured_at,r.received_at,r.authenticated,r.availability,r.evidence,r.last_ack_at,r.last_reply_at
FROM owner_console_threads visible JOIN owner_thread t ON t.id=visible.id
JOIN agent a ON a.owner_person_id=t.owner_id AND a.is_active=1 AND a.valid_from<=CURRENT_TIMESTAMP(3) AND (a.valid_to IS NULL OR a.valid_to>CURRENT_TIMESTAMP(3))
LEFT JOIN readiness_personal_slot ps ON ps.agent_id=a.id
LEFT JOIN seat ON seat.id=a.seat_id AND seat.owner_person_id=t.owner_id
LEFT JOIN provider p ON p.id=seat.provider_id LEFT JOIN subscription sub ON sub.id=seat.subscription_id
LEFT JOIN readiness_selected sel ON sel.agent_id=a.id
LEFT JOIN readiness_connection c ON c.connection_id=sel.connection_id AND c.seat_id=seat.id
LEFT JOIN readiness_inflight f ON f.connection_id=c.connection_id
LEFT JOIN app_client app ON app.id=c.app_id LEFT JOIN device d ON d.id=COALESCE(app.device_id,a.primary_device_id)
LEFT JOIN readiness_report r ON r.connection_id=c.connection_id
WHERE (t.thread_key='first' AND t.project_id IS NULL) OR EXISTS(
 SELECT 1 FROM project_member pm JOIN project pr ON pr.id=pm.project_id
 WHERE pm.project_id=t.project_id AND pm.agent_id=a.id AND pm.is_active=1 AND pm.member_role<>'observer'
 AND pm.valid_from<=CURRENT_TIMESTAMP(3) AND (pm.valid_to IS NULL OR pm.valid_to>CURRENT_TIMESTAMP(3))
 AND pr.owner_person_id=t.owner_id AND pr.status='active' AND pr.valid_from<=CURRENT_TIMESTAMP(3) AND (pr.valid_to IS NULL OR pr.valid_to>CURRENT_TIMESTAMP(3)));
ALTER TABLE seat_limit_window ADD COLUMN IF NOT EXISTS native_at DATETIME(3) NULL;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_readiness_windows AS
SELECT sc.thread_id,sc.agent_key,sc.connection_id,w.window_kind,w.used_pct,w.remaining_amount,w.resets_at,
 w.window_absent,w.measured_at,w.native_at,w.source,w.error_code,
 (BINARY w.measure_method=BINARY CONCAT('readiness:',sc.connection_id)) AS bound_evidence
FROM owner_readiness_scope sc JOIN agent a ON a.id=sc.agent_id
JOIN seat_limit_window w ON w.seat_id=a.seat_id AND sc.connection_id IS NOT NULL AND w.measured_at>=sc.bound_at
WHERE NOT EXISTS (SELECT 1 FROM seat_limit_window later WHERE later.seat_id=w.seat_id AND later.window_kind=w.window_kind
 AND later.measured_at>w.measured_at);
GRANT SELECT ON nexus.owner_readiness_scope TO nexus_owner_console;
GRANT SELECT ON nexus.owner_readiness_windows TO nexus_owner_console;

CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_readiness_managers AS
SELECT m.thread_id,m.provider_key,sc.agent_key,COALESCE(sc.local_manager,0) AS local_manager
FROM owner_console_thread_members m JOIN provider p ON p.provider_key=m.provider_key
LEFT JOIN owner_manager_identity ident ON ident.provider_id=p.id
LEFT JOIN owner_readiness_scope sc ON sc.thread_id=m.thread_id AND sc.agent_id=ident.agent_id AND (sc.provider_key=m.provider_key OR sc.provider_key IS NULL);
GRANT SELECT ON nexus.owner_readiness_managers TO nexus_owner_console;

DELIMITER //
CREATE OR REPLACE PROCEDURE readiness_bind_selected_managers()
SQL SECURITY DEFINER
bind_body: BEGIN
 DECLARE finished BOOL DEFAULT FALSE;
 DECLARE owner_ref,host_ref,provider_ref,agent_ref,app_ref BIGINT UNSIGNED;
 DECLARE setup_lock TINYINT;
 DECLARE name_label VARCHAR(120);
 DECLARE chosen CURSOR FOR SELECT p.id,p.display_name FROM owner_console_thread_members m
 JOIN owner_thread t ON t.id=m.thread_id AND t.thread_key='first' JOIN provider p ON p.provider_key=m.provider_key
 WHERE NOT EXISTS (SELECT 1 FROM owner_manager_identity x WHERE x.provider_id=p.id)
 AND NOT EXISTS (SELECT 1 FROM readiness_personal_slot x WHERE x.provider_id=p.id);
 DECLARE CONTINUE HANDLER FOR NOT FOUND SET finished=TRUE;
 SELECT singleton INTO setup_lock FROM owner_setup_lock WHERE singleton=1 FOR UPDATE;
 IF EXISTS (SELECT 1 FROM owner_console_setup WHERE draft_target IS NOT NULL) THEN LEAVE bind_body; END IF;
 SELECT id INTO owner_ref FROM person WHERE person_key='foundation-owner' AND kind='owner' AND is_active=1;
 IF owner_ref IS NULL OR setup_lock IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='personal_owner_required'; END IF;
 OPEN chosen;
 manager_loop: LOOP
  FETCH chosen INTO provider_ref,name_label;
  IF finished THEN LEAVE manager_loop; END IF;
  SET host_ref=(SELECT device_id FROM readiness_personal_host WHERE singleton=1);
  IF host_ref IS NULL THEN
   INSERT INTO device(device_key,display_name,device_class,device_kind,status,agent_use,user_consent,source,owner_person_id,created_by)
   VALUES(UUID(),'Lokálny uzol','K1','server','active','seat','granted','owner_manager_setup',owner_ref,'owner_manager_setup');
   SET host_ref=LAST_INSERT_ID(); INSERT INTO readiness_personal_host VALUES(1,host_ref);
  END IF;
  INSERT INTO agent(agent_key,display_name,agent_kind,model_family,primary_device_id,status,source,owner_person_id,created_by)
  VALUES(UUID(),name_label,'lead','other',host_ref,'active','owner_manager_setup',owner_ref,'owner_manager_setup');
  SET agent_ref=LAST_INSERT_ID();
  INSERT INTO app_client(device_id,product,os_user,agent_id,auth_state,owner_person_id,source,created_by)
  VALUES(host_ref,CONCAT('manager-',provider_ref),'',agent_ref,'unknown',owner_ref,'owner_manager_setup','owner_manager_setup');
  SET app_ref=LAST_INSERT_ID();
  INSERT INTO owner_manager_identity VALUES(provider_ref,agent_ref);
  INSERT INTO readiness_personal_slot VALUES(provider_ref,agent_ref,app_ref);
 END LOOP;
 CLOSE chosen;
END//
CREATE OR REPLACE PROCEDURE readiness_personal_transition(IN pkey VARCHAR(40), IN mode_key VARCHAR(16),
 IN method_key VARCHAR(64),IN cid CHAR(36))
SQL SECURITY DEFINER
transition_body: BEGIN
 DECLARE slot_id,aid,app_ref,sid,sub_id,owner_ref,dev_id BIGINT UNSIGNED;
 DECLARE counter_lock TINYINT;
 SELECT singleton INTO counter_lock FROM owner_setup_lock WHERE singleton=1 FOR UPDATE;
 SELECT p.id,ps.agent_id,ps.app_id,t.owner_id,a.primary_device_id INTO slot_id,aid,app_ref,owner_ref,dev_id
 FROM owner_thread t JOIN person own ON own.id=t.owner_id AND own.person_key='foundation-owner' AND own.is_active=1
 JOIN provider p ON BINARY p.provider_key=BINARY pkey JOIN readiness_personal_slot ps ON ps.provider_id=p.id
 JOIN owner_manager_identity identity_map ON identity_map.provider_id=p.id AND identity_map.agent_id=ps.agent_id
 JOIN agent a ON a.id=ps.agent_id AND a.owner_person_id=t.owner_id AND a.is_active=1
 WHERE t.thread_key='first' AND (cid IS NULL OR EXISTS (SELECT 1 FROM owner_console_thread_members m WHERE m.thread_id=t.id AND m.provider_key=p.provider_key)) FOR UPDATE;
 IF slot_id IS NULL THEN SELECT 0 AS bound; LEAVE transition_body; END IF;
 IF cid IS NOT NULL AND (mode_key IS NULL OR mode_key NOT IN ('api','subscription') OR method_key IS NULL
 OR method_key NOT REGEXP '^[A-Za-z0-9._-]{1,64}$' OR EXISTS(SELECT 1 FROM readiness_connection WHERE connection_id=cid))
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='new_personal_connection_required'; END IF;
 DELETE FROM readiness_selected WHERE agent_id=aid;
 UPDATE app_client SET signed_in_seat_id=NULL,auth_state='unknown' WHERE id=app_ref;
 UPDATE agent SET seat_id=NULL WHERE id=aid;
 IF cid IS NULL THEN SELECT 0 AS bound; LEAVE transition_body; END IF;
 SET sid=(SELECT seat_id FROM readiness_personal_seat WHERE provider_id=slot_id AND access_mode=mode_key AND access_method=method_key);
 IF sid IS NULL THEN
  INSERT INTO subscription(subscription_key,provider_id,plan_name,account_label,billing_kind,payer_label,source,owner_person_id,created_by)
  VALUES(UUID(),slot_id,'Neoverené','Lokálne miesto',IF(mode_key='api','usage','subscription'),'Neoverené','owner_manager_setup',owner_ref,'owner_manager_setup');
  SET sub_id=LAST_INSERT_ID();
  INSERT INTO seat(seat_key,subscription_id,provider_id,product,status,primary_device_id,source,owner_person_id,created_by)
  VALUES(UUID(),sub_id,slot_id,method_key,'active',dev_id,'owner_manager_setup',owner_ref,'owner_manager_setup');
  SET sid=LAST_INSERT_ID();
  INSERT INTO readiness_personal_seat VALUES(slot_id,mode_key,method_key,sid,IF(mode_key='subscription' AND (pkey='codex' OR (pkey='meta' AND method_key='meta_device')),'five_hour,weekly','credits'),'numeric');
 END IF;
 UPDATE agent SET seat_id=sid WHERE id=aid;
 INSERT INTO readiness_connection(connection_id,agent_id,seat_id,app_id,reporter,access_mode,access_method,required_windows,quota_policy)
 SELECT cid,aid,sid,app_ref,SUBSTRING_INDEX(USER(),'@',1),mode_key,method_key,ps.required_windows,ps.quota_policy
 FROM readiness_personal_seat ps WHERE ps.seat_id=sid;
 INSERT INTO readiness_selected VALUES(aid,cid);
 SELECT 1 AS bound;
END//
CREATE OR REPLACE PROCEDURE readiness_personal_check(IN pkey VARCHAR(40),IN mode_key VARCHAR(16),IN method_key VARCHAR(64),IN cid CHAR(36))
SQL SECURITY DEFINER
BEGIN
 DECLARE found_app BIGINT UNSIGNED;
 SELECT app.id INTO found_app FROM owner_console_thread_members m JOIN owner_thread t ON t.id=m.thread_id AND t.thread_key='first'
 JOIN provider p ON p.provider_key=m.provider_key JOIN readiness_personal_slot ps ON ps.provider_id=p.id
 JOIN owner_manager_identity im ON im.provider_id=ps.provider_id AND im.agent_id=ps.agent_id
 JOIN readiness_selected sel ON sel.agent_id=ps.agent_id
 JOIN readiness_connection c ON c.connection_id=sel.connection_id AND c.app_id=ps.app_id
 JOIN app_client app ON app.id=ps.app_id AND app.agent_id=ps.agent_id AND app.owner_person_id=t.owner_id
 JOIN readiness_personal_seat seat_map ON seat_map.seat_id=c.seat_id AND seat_map.provider_id=p.id
 WHERE BINARY m.provider_key=BINARY pkey AND BINARY c.connection_id=BINARY cid AND c.access_mode=mode_key
 AND BINARY c.access_method=BINARY method_key AND BINARY CONCAT(c.reporter,'@localhost')=BINARY USER() FOR UPDATE;
 IF found_app IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='not_personal_manager_connection'; END IF;
END//
CREATE OR REPLACE PROCEDURE readiness_local_window(IN pkey VARCHAR(40),IN mode_key VARCHAR(16),IN method_key VARCHAR(64),
 IN cid CHAR(36),IN observed DATETIME(3),IN kind VARCHAR(20),IN used DECIMAL(5,1),IN remaining DECIMAL(14,2),IN reset_time DATETIME(3),
 IN source_type VARCHAR(30),IN no_window TINYINT,IN problem VARCHAR(60))
SQL SECURITY DEFINER
BEGIN
 CALL readiness_personal_check(pkey,mode_key,method_key,cid);
 IF pkey<>'codex' OR mode_key<>'subscription' OR kind NOT IN ('five_hour','weekly') OR source_type<>'device_app'
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='native_window_source_unavailable'; END IF;
 CALL readiness_put_window(cid,observed,kind,used,remaining,reset_time,source_type,no_window,problem);
END//
-- This narrow native source accepts only the subscription's two usage percentages.
CREATE OR REPLACE PROCEDURE readiness_meta_window(IN cid CHAR(36),IN observed DATETIME(3),
 IN native_stamp DATETIME(3),IN kind VARCHAR(20),IN used DECIMAL(5,1),IN reset_time DATETIME(3))
SQL SECURITY DEFINER
meta_read: BEGIN
 DECLARE bound_since,previous_stamp,previous_reset DATETIME(3);
 DECLARE previous_used DECIMAL(5,1);
 DECLARE seat_ref BIGINT UNSIGNED;
 CALL readiness_personal_check('meta','subscription','meta_device',cid);
 CALL readiness_check_reporter(cid,observed,seat_ref);
 SELECT bound_at INTO bound_since FROM readiness_connection WHERE connection_id=cid;
 IF kind IS NULL OR kind NOT IN ('five_hour','weekly') OR used NOT BETWEEN 0 AND 100
 OR native_stamp IS NULL OR reset_time IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_meta_window'; END IF;
 IF native_stamp>=bound_since AND native_stamp BETWEEN observed-INTERVAL 120 SECOND AND observed
 AND reset_time>observed THEN
  SELECT w.native_at,w.used_pct,w.resets_at INTO previous_stamp,previous_used,previous_reset
  FROM seat_limit_window w WHERE w.seat_id=seat_ref AND w.window_kind=kind AND w.measured_at>=bound_since
   AND w.measure_method=CONCAT('readiness:',cid) AND w.native_at IS NOT NULL
  ORDER BY w.measured_at DESC LIMIT 1;
  IF previous_stamp>native_stamp OR (previous_stamp=native_stamp AND
   (NOT (previous_used <=> used) OR previous_reset<>reset_time))
  THEN LEAVE meta_read; END IF;
  INSERT INTO seat_limit_window(seat_id,window_kind,used_pct,resets_at,window_absent,
   measured_at,native_at,measure_method,source,error_code)
  VALUES(seat_ref,kind,used,reset_time,0,observed,native_stamp,CONCAT('readiness:',cid),
   'device_app',IF(used IS NULL,'native_over_quota',NULL));
 END IF;
END//
CREATE OR REPLACE PROCEDURE readiness_local_report(IN pkey VARCHAR(40),IN mode_key VARCHAR(16),IN method_key VARCHAR(64),
 IN cid CHAR(36),IN observed DATETIME(3),IN auth TINYINT,IN capacity VARCHAR(16),IN proof VARCHAR(16),
 IN ack DATETIME(3),IN reply DATETIME(3))
SQL SECURITY DEFINER
BEGIN
 CALL readiness_personal_check(pkey,mode_key,method_key,cid);
 IF (mode_key='api' AND proof<>'official_api') OR (mode_key='subscription' AND proof<>'official_app')
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_native_evidence'; END IF;
 CALL readiness_put_report(cid,observed,auth,capacity,proof,ack,reply);
 UPDATE app_client app JOIN readiness_connection c ON c.app_id=app.id
 SET app.auth_state=IF(auth=1,'signed_in','signed_out'),app.signed_in_seat_id=IF(auth=1,c.seat_id,NULL),app.last_reported_at=observed
 WHERE c.connection_id=cid;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.readiness_bind_selected_managers TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.readiness_personal_transition TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.readiness_local_window TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.readiness_meta_window TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.readiness_local_report TO nexus_owner_console;

-- Optional delegated read-only access. Entries and SQL-role grants are administrative;
-- selecting an L0 slot never grants it the owner's SQL account or workspace role.
CREATE ROLE IF NOT EXISTS nexus_readiness_reader;
CREATE TABLE IF NOT EXISTS readiness_l0_grant (
 login_name VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 viewer_agent_id BIGINT UNSIGNED NOT NULL REFERENCES agent(id),
 thread_id INT UNSIGNED NOT NULL REFERENCES owner_thread(id),
 valid_from DATETIME(3) NOT NULL DEFAULT UTC_TIMESTAMP(3), valid_to DATETIME(3) NULL,
 PRIMARY KEY(login_name,viewer_agent_id,thread_id),
 CHECK(login_name REGEXP '^[a-zA-Z0-9_-]+$' AND (valid_to IS NULL OR valid_to>valid_from))
) ENGINE=InnoDB;

CREATE OR REPLACE SQL SECURITY DEFINER VIEW l0_readiness_threads AS
SELECT DISTINCT g.thread_id FROM readiness_l0_grant g JOIN owner_manager_identity ident ON ident.agent_id=g.viewer_agent_id
JOIN provider p ON p.id=ident.provider_id JOIN owner_console_thread_members m ON m.provider_key=p.provider_key AND m.thread_id=g.thread_id
JOIN owner_readiness_scope a ON a.agent_id=g.viewer_agent_id AND a.thread_id=g.thread_id
JOIN agent viewer ON viewer.id=g.viewer_agent_id AND viewer.status='active'
WHERE BINARY USER()=BINARY CONCAT(g.login_name,'@localhost') AND g.valid_from<=UTC_TIMESTAMP(3)
AND (g.valid_to IS NULL OR g.valid_to>UTC_TIMESTAMP(3));
CREATE OR REPLACE SQL SECURITY DEFINER VIEW l0_readiness_agents AS
SELECT a.thread_id,a.agent_key,a.display_name,a.device,a.seat_key,a.provider_key,a.access_mode,a.access_method,
 (a.busy_count>0) AS busy_count,a.bound_at,a.quota_policy,a.required_windows,a.fresh_seconds,a.api_allowed,a.identity_ok,a.measured_at,a.received_at,
 a.authenticated,a.availability,a.evidence,a.last_ack_at,a.last_reply_at,a.local_manager,
 (a.connection_id IS NOT NULL) AS bound
FROM owner_readiness_scope a JOIN l0_readiness_threads g ON g.thread_id=a.thread_id;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW l0_readiness_windows AS
SELECT w.thread_id,w.agent_key,w.window_kind,w.used_pct,w.remaining_amount,w.resets_at,
 w.window_absent,w.measured_at,w.native_at,w.source,w.error_code,w.bound_evidence
FROM owner_readiness_windows w JOIN l0_readiness_threads g ON g.thread_id=w.thread_id;
GRANT SELECT ON nexus.l0_readiness_threads TO nexus_readiness_reader;
GRANT SELECT ON nexus.l0_readiness_agents TO nexus_readiness_reader;
GRANT SELECT ON nexus.l0_readiness_windows TO nexus_readiness_reader;
