-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- 2001357. Number the unit at integration (NNNN). No backfill on install.
-- One local worker per API account, never a personal manager. K9 owns the transaction.
USE nexus;
CREATE TABLE IF NOT EXISTS k9_api_slot (
 account_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY REFERENCES k9_account(account_id),
 instance_uuid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 owner_id BIGINT UNSIGNED NOT NULL REFERENCES person(id),
 agent_id BIGINT UNSIGNED NOT NULL UNIQUE REFERENCES agent(id),
 subscription_id BIGINT UNSIGNED NOT NULL UNIQUE REFERENCES subscription(id),
 seat_id BIGINT UNSIGNED NOT NULL UNIQUE REFERENCES seat(id),
 app_id BIGINT UNSIGNED NOT NULL UNIQUE REFERENCES app_client(id),
 connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE REFERENCES k9_connection(connection_id),
 consent_request_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE REFERENCES k9_consent(request_id)
) ENGINE=InnoDB;

-- Only current local, consenting assignments. No grants on this internal view.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW k9_api_slot_current AS
SELECT s.account_id,s.instance_uuid,s.owner_id,s.agent_id,s.app_id,s.seat_id,s.connection_id,
       k.provider AS provider_key,k.access_method,k.generation AS account_generation,
       c.generation AS connection_generation,k.state,k.verified_at
FROM k9_api_slot s
JOIN instance_identity i ON i.singleton=1 AND i.instance_uuid=s.instance_uuid
JOIN risk_console_binding o ON BINARY o.instance_id=BINARY i.instance_uuid AND o.owner_id=s.owner_id
JOIN risk_console_latest ok ON BINARY ok.principal=BINARY o.principal AND ok.accepted=1
JOIN k9_account k ON k.account_id=s.account_id AND k.state<>'removed' AND k.removed_at IS NULL
JOIN k9_connection b ON b.account_id=k.account_id AND b.connection_id=s.connection_id AND b.state='active'
 AND b.account_generation=k.generation AND b.ended_at IS NULL
JOIN k9_consent cc ON cc.request_id=s.consent_request_id AND cc.account_id=k.account_id
 AND cc.generation=k.generation AND cc.provider=k.provider AND cc.access_method=k.access_method
 AND BINARY cc.actor=BINARY o.principal AND cc.consent_sha256 IS NOT NULL
JOIN readiness_selected x ON x.agent_id=s.agent_id AND x.connection_id=s.connection_id
JOIN readiness_connection c ON c.connection_id=x.connection_id AND c.agent_id=s.agent_id
 AND c.seat_id=s.seat_id AND c.app_id=s.app_id AND c.access_mode='api' AND c.access_method=k.access_method
JOIN agent a ON a.id=s.agent_id AND a.seat_id=s.seat_id AND a.owner_person_id=s.owner_id
 AND a.agent_kind='worker' AND a.source='k9_api_slot' AND a.is_active AND a.status='active'
JOIN app_client app ON app.id=s.app_id AND app.agent_id=a.id AND app.owner_person_id=s.owner_id
 AND app.is_active AND BINARY app.product=BINARY c.access_method
 AND (app.signed_in_seat_id IS NULL OR app.signed_in_seat_id=s.seat_id)
JOIN seat st ON st.id=s.seat_id AND st.owner_person_id=s.owner_id AND st.status='active' AND st.is_active
 AND BINARY st.product=BINARY c.access_method
JOIN provider p ON p.id=st.provider_id AND BINARY p.provider_key=BINARY k.provider AND p.is_active
JOIN subscription sub ON sub.id=st.subscription_id AND sub.id=s.subscription_id AND sub.provider_id=p.id AND sub.owner_person_id=s.owner_id
 AND sub.billing_kind='usage' AND sub.is_active AND sub.payment_status NOT IN ('failed','cancelled','overdue')
JOIN device d ON d.id=app.device_id AND d.id=a.primary_device_id AND d.id=st.primary_device_id
 AND d.owner_person_id=s.owner_id AND d.is_active AND d.status='active' AND d.user_consent IN ('granted','not_needed')
WHERE a.valid_from<=CURRENT_TIMESTAMP(3) AND (a.valid_to IS NULL OR a.valid_to>CURRENT_TIMESTAMP(3))
 AND app.valid_from<=CURRENT_TIMESTAMP(3) AND (app.valid_to IS NULL OR app.valid_to>CURRENT_TIMESTAMP(3))
 AND st.valid_from<=CURRENT_TIMESTAMP(3) AND (st.valid_to IS NULL OR st.valid_to>CURRENT_TIMESTAMP(3))
 AND p.valid_from<=CURRENT_TIMESTAMP(3) AND (p.valid_to IS NULL OR p.valid_to>CURRENT_TIMESTAMP(3))
 AND sub.valid_from<=CURRENT_TIMESTAMP(3) AND (sub.valid_to IS NULL OR sub.valid_to>CURRENT_TIMESTAMP(3))
 AND d.valid_from<=CURRENT_TIMESTAMP(3) AND (d.valid_to IS NULL OR d.valid_to>CURRENT_TIMESTAMP(3))
 AND NOT EXISTS (SELECT 1 FROM readiness_personal_slot ps WHERE ps.agent_id=a.id OR ps.app_id=app.id)
 AND NOT EXISTS (SELECT 1 FROM readiness_personal_seat ps WHERE ps.seat_id=st.id)
 AND NOT EXISTS (SELECT 1 FROM owner_manager_identity m WHERE m.agent_id=a.id);

CREATE OR REPLACE SQL SECURITY DEFINER VIEW k9_xai_slot_current AS
SELECT i.instance_uuid,k.provider AS provider_key,k.access_method,k.account_id,k.generation AS account_generation,
       c.agent_id,c.connection_id,c.generation AS connection_generation,k.state,k.verified_at
FROM xai_k9_account_target x JOIN k9_account k ON k.account_id=x.account_id
JOIN k9_connection b ON b.account_id=k.account_id AND b.connection_id=x.connection_id
 AND b.state='active' AND b.account_generation=k.generation AND b.ended_at IS NULL
JOIN readiness_connection c ON c.connection_id=x.connection_id AND c.generation=x.generation
JOIN agent a ON a.id=c.agent_id
JOIN instance_identity i ON i.singleton=1
JOIN risk_console_binding o ON BINARY o.instance_id=BINARY i.instance_uuid AND o.owner_id=a.owner_person_id
JOIN risk_console_latest ok ON BINARY ok.principal=BINARY o.principal AND ok.accepted=1
JOIN xai_k9_account_binding xb ON xb.account_id=k.account_id AND xb.connection_id=x.connection_id
JOIN k9_consent cc ON cc.request_id=xb.consent_request_id AND BINARY cc.actor=BINARY o.principal
 AND cc.consent_sha256 IS NOT NULL;

-- Keep the existing admission columns and legacy paths. A dedicated worker can never
-- be used via an unrelated binding, including a historical or reselected connection.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW k9_work_scope AS
SELECT b.connection_id,b.account_id,b.account_generation,b.state AS binding_state,
       rc.generation AS connection_generation,rc.access_mode,rc.access_method,p.provider_key,
       IF(sel.connection_id IS NULL,0,1) AS is_current,
       IF(a.is_active=1 AND a.seat_id=rc.seat_id AND s.is_active=1 AND p.is_active=1 AND
          CASE WHEN rc.access_method='xai_vault_api' THEN
             EXISTS (SELECT 1 FROM k9_xai_slot_current xa WHERE xa.account_id=b.account_id AND xa.connection_id=b.connection_id)
           WHEN slot.account_id IS NOT NULL THEN
             EXISTS (SELECT 1 FROM k9_api_slot_current approved WHERE approved.account_id=b.account_id AND approved.connection_id=b.connection_id)
           ELSE a.source<>'k9_api_slot' END,1,0) AS is_active
FROM k9_connection b JOIN readiness_connection rc ON rc.connection_id=b.connection_id
JOIN seat s ON s.id=rc.seat_id JOIN provider p ON p.id=s.provider_id JOIN agent a ON a.id=rc.agent_id
LEFT JOIN readiness_selected sel ON sel.agent_id=rc.agent_id AND sel.connection_id=rc.connection_id
LEFT JOIN k9_api_slot slot ON slot.account_id=b.account_id;

CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_k9_api_slots AS
SELECT instance_uuid,provider_key,access_method,account_id,account_generation,agent_id,
       connection_id,connection_generation,state,1 AS is_current,
       IF(state='ready' AND verified_at IS NOT NULL,1,0) AS is_active
FROM k9_api_slot_current
UNION ALL
SELECT instance_uuid,provider_key,access_method,account_id,account_generation,agent_id,
       connection_id,connection_generation,state,1,IF(state='ready' AND verified_at IS NOT NULL,1,0)
FROM k9_xai_slot_current;

DELIMITER //
CREATE OR REPLACE PROCEDURE k9_api_slot_bind(
 IN acct CHAR(36) CHARACTER SET ascii COLLATE ascii_bin, IN gen INT UNSIGNED,
 IN prov VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin, IN method VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin,
 IN cluster_uuid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin, IN proposed CHAR(36) CHARACTER SET ascii COLLATE ascii_bin,
 IN consent_rid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin)
SQL SECURITY DEFINER MODIFIES SQL DATA
bind_body: BEGIN
 DECLARE inst,consent_id,cid,old_cid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin;
 DECLARE account_state VARCHAR(16);
 DECLARE aid,app_ref,sid,pid,oid,dev,sub_id,cgen BIGINT UNSIGNED;
 DECLARE setup_lock,latest_decision TINYINT;
 DECLARE is_xai BOOL DEFAULT FALSE;
 IF (@@autocommit AND NOT @@in_transaction) OR gen IS NULL OR gen=0 OR proposed IS NULL
    OR proposed NOT REGEXP '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
    OR cluster_uuid IS NULL OR cluster_uuid NOT REGEXP '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_invalid_request'; END IF;
 -- K9 has already written the key and advanced THIS generation within its transaction.
 SELECT k.state INTO account_state FROM k9_account k WHERE k.account_id=acct AND k.generation=gen
  AND k.provider=prov AND k.access_method=method AND k.state IN ('key_saved','failed','ready')
  AND k.kv_version>0 AND k.key_saved_at IS NOT NULL AND k.removed_at IS NULL
  AND BINARY k.secret_ref=BINARY CONCAT_WS(':','bao',cluster_uuid,k.worker,prov,method,acct)
  AND ((prov='grok' AND method='xai_vault_api') OR
       (prov IN ('qwen','meta','mistral','deepseek','kimi','groq','cerebras','gemini') AND method=CONCAT(prov,'_vault_api')))
 FOR UPDATE;
 IF account_state IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_account_changed'; END IF;
 SELECT singleton INTO setup_lock FROM owner_setup_lock WHERE singleton=1 FOR UPDATE;
 SELECT i.instance_uuid,o.owner_id,p.id,cc.request_id INTO inst,oid,pid,consent_id
 FROM instance_identity i JOIN risk_console_binding o ON BINARY o.instance_id=BINARY i.instance_uuid
 JOIN risk_console_latest ok ON BINARY ok.principal=BINARY o.principal AND ok.accepted=1
 JOIN provider p ON BINARY p.provider_key=BINARY prov AND p.is_active AND p.valid_from<=CURRENT_TIMESTAMP(3)
  AND (p.valid_to IS NULL OR p.valid_to>CURRENT_TIMESTAMP(3))
 JOIN k9_consent cc ON cc.request_id=consent_rid AND cc.account_id=acct AND cc.provider=prov AND cc.access_method=method AND cc.generation=gen
  AND cc.consent_sha256 IS NOT NULL AND BINARY cc.actor=BINARY o.principal
  AND cc.action=IF(gen=1,'store','rotate')
 JOIN k9_request rq ON rq.request_id=cc.request_id AND rq.account_id=acct AND rq.action=cc.action
  AND ((rq.phase='pending' AND account_state='key_saved' AND rq.finished_at IS NULL AND rq.response IS NULL)
    OR (rq.phase='done' AND rq.finished_at IS NOT NULL AND JSON_VALID(rq.response)
      AND BINARY JSON_VALUE(rq.response,'$.account_id')=BINARY acct
      AND BINARY JSON_VALUE(rq.response,'$.state')=BINARY 'key_saved'
      AND JSON_TYPE(JSON_EXTRACT(rq.response,'$.generation'))='INTEGER' AND JSON_VALUE(rq.response,'$.generation')=gen))
 WHERE i.singleton=1 FOR UPDATE;
 -- An older snapshot may still report that risk was accepted. Lock the actual latest decision.
 SELECT d.accepted INTO latest_decision FROM risk_owner_decision d
 WHERE d.instance_id=inst AND d.owner_id=oid ORDER BY d.seq DESC LIMIT 1 FOR UPDATE;
 IF setup_lock IS NULL OR consent_id IS NULL OR COALESCE(latest_decision,0)<>1 OR EXISTS(
  SELECT 1 FROM k9_consent cc JOIN k9_request rq ON rq.request_id=cc.request_id
  WHERE cc.account_id=acct AND cc.generation=gen AND cc.request_id<>consent_rid AND rq.phase='done' FOR UPDATE)
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_consent_required'; END IF;
 SET is_xai=(prov='grok' AND method='xai_vault_api');
 SELECT b.connection_id INTO old_cid FROM k9_connection b WHERE b.account_id=acct AND b.state='active' FOR UPDATE;
 IF old_cid IS NOT NULL THEN
  -- Do not use the UNION used by the console. It can materialize an earlier snapshot.
  IF is_xai THEN
   SELECT r.agent_id,r.connection_id,r.connection_generation INTO aid,cid,cgen
    FROM k9_xai_slot_current r JOIN xai_k9_account_binding xb ON xb.connection_id=r.connection_id
    WHERE r.account_id=acct AND r.account_generation=gen AND r.connection_id=old_cid AND xb.consent_request_id=consent_rid FOR UPDATE;
  ELSE
   SELECT r.agent_id,r.connection_id,r.connection_generation INTO aid,cid,cgen
    FROM k9_api_slot_current r JOIN k9_api_slot s ON s.connection_id=r.connection_id
    WHERE r.account_id=acct AND r.account_generation=gen AND r.connection_id=old_cid AND s.consent_request_id=consent_rid FOR UPDATE;
  END IF;
  IF cid IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_existing_binding'; END IF;
  SELECT 1 AS bound,aid AS agent_id,cid AS connection_id,cgen AS connection_generation;
  LEAVE bind_body;
 END IF;
 IF EXISTS (SELECT 1 FROM k9_connection b WHERE b.account_id=acct AND b.account_generation>=gen FOR UPDATE)
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_retired_generation'; END IF;
 IF is_xai THEN
  -- Existing identity issuer only. Never mint an xAI identity or grant for the broker.
  SELECT c.agent_id,c.connection_id,c.generation INTO aid,cid,cgen FROM xai_k9_account_target x
   JOIN xai_k9_account_binding xb ON xb.account_id=x.account_id AND xb.connection_id=x.connection_id
   JOIN readiness_connection c ON c.connection_id=x.connection_id AND c.generation=x.generation
   JOIN agent a ON a.id=c.agent_id AND a.owner_person_id=oid
   WHERE x.account_id=acct AND xb.account_generation=gen AND xb.consent_request_id=consent_id FOR UPDATE;
  IF cid IS NULL THEN
   SELECT 0 AS bound,NULL AS agent_id,NULL AS connection_id,NULL AS connection_generation;
   LEAVE bind_body;
  END IF;
 ELSE
  SET cid=proposed;
  SELECT s.agent_id,s.seat_id,s.app_id,s.connection_id INTO aid,sid,app_ref,old_cid
    FROM k9_api_slot s WHERE s.account_id=acct AND s.instance_uuid=inst AND s.owner_id=oid FOR UPDATE;
  IF aid IS NULL THEN
   IF EXISTS (SELECT 1 FROM k9_api_slot s WHERE s.account_id=acct FOR UPDATE)
   THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_instance_changed'; END IF;
   -- This is a local service device. No manager, login, thread, project or task grant is created.
   SELECT id INTO dev FROM device WHERE device_key=CONCAT('k9-api-',inst) AND source='k9_api_slot'
    AND owner_person_id=oid AND is_active AND status='active' AND user_consent='not_needed' FOR UPDATE;
   IF dev IS NULL THEN
    INSERT INTO device(device_key,display_name,device_class,device_kind,status,agent_use,user_consent,source,owner_person_id,created_by)
    VALUES(CONCAT('k9-api-',inst),'K9 API','K1','server','active','worker','not_needed','k9_api_slot',oid,'k9_api_slot');
    SET dev=LAST_INSERT_ID();
   END IF;
   INSERT INTO subscription(subscription_key,provider_id,plan_name,account_label,billing_kind,payer_label,source,owner_person_id,created_by)
   VALUES(UUID(),pid,'API','K9','usage','Unverified','k9_api_slot',oid,'k9_api_slot');
   SET sub_id=LAST_INSERT_ID();
   INSERT INTO seat(seat_key,subscription_id,provider_id,product,status,primary_device_id,source,owner_person_id,created_by)
   VALUES(UUID(),sub_id,pid,method,'active',dev,'k9_api_slot',oid,'k9_api_slot');
   SET sid=LAST_INSERT_ID();
   INSERT INTO agent(agent_key,display_name,agent_kind,model_family,seat_id,primary_device_id,status,source,owner_person_id,created_by)
   VALUES(UUID(),CONCAT(prov,' API ',LEFT(acct,8)),'worker','other',sid,dev,'active','k9_api_slot',oid,'k9_api_slot');
   SET aid=LAST_INSERT_ID();
   INSERT INTO app_client(device_id,product,os_user,agent_id,owner_person_id,source,created_by)
   VALUES(dev,method,acct,aid,oid,'k9_api_slot','k9_api_slot');
   SET app_ref=LAST_INSERT_ID();
  ELSEIF NOT EXISTS (SELECT 1 FROM k9_connection b JOIN readiness_selected x ON x.connection_id=b.connection_id
    WHERE b.connection_id=old_cid AND b.account_id=acct AND b.state='superseded' AND b.ended_at IS NOT NULL
    AND b.account_generation=gen-1 AND x.agent_id=aid FOR UPDATE) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_selection_changed';
  END IF;
  INSERT INTO readiness_connection(connection_id,agent_id,seat_id,app_id,reporter,access_mode,access_method,required_windows,quota_policy)
  VALUES(cid,aid,sid,app_ref,SUBSTRING_INDEX(USER(),'@',1),'api',method,'','official_api_unpublished');
  SELECT generation INTO cgen FROM readiness_connection WHERE connection_id=cid;
  INSERT INTO readiness_selected VALUES(aid,cid) ON DUPLICATE KEY UPDATE connection_id=VALUES(connection_id);
 END IF;
 INSERT INTO k9_connection(connection_id,account_id,account_generation,state,bound_at)
 VALUES(cid,acct,gen,'active',UTC_TIMESTAMP(3));
 IF NOT is_xai THEN
  IF old_cid IS NULL THEN
   INSERT INTO k9_api_slot(account_id,instance_uuid,owner_id,agent_id,subscription_id,seat_id,app_id,connection_id,consent_request_id)
   VALUES(acct,inst,oid,aid,sub_id,sid,app_ref,cid,consent_id);
  ELSE
   UPDATE k9_api_slot SET connection_id=cid,consent_request_id=consent_id WHERE account_id=acct AND connection_id=old_cid;
  END IF;
 END IF;
 IF NOT is_xai AND NOT EXISTS (SELECT 1 FROM k9_api_slot_current r WHERE r.account_id=acct AND r.connection_id=cid AND r.agent_id=aid
                 AND r.account_generation=gen AND r.connection_generation=cgen FOR UPDATE)
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_unavailable'; END IF;
 -- Reattaching an unbound saved key never inherits its old verification.
 UPDATE k9_account SET state='key_saved',verified_at=NULL,reason=NULL,state_changed_at=UTC_TIMESTAMP(3)
 WHERE account_id=acct AND generation=gen AND state IN ('ready','failed');
 SELECT 1 AS bound,aid AS agent_id,cid AS connection_id,cgen AS connection_generation;
END//

CREATE OR REPLACE PROCEDURE k9_api_slot_release(
 IN acct CHAR(36) CHARACTER SET ascii COLLATE ascii_bin, IN gen INT UNSIGNED,
 IN cid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin)
SQL SECURITY DEFINER MODIFIES SQL DATA
BEGIN
 DECLARE aid,sid,app_ref BIGINT UNSIGNED;
 DECLARE retiring CHAR(36) CHARACTER SET ascii COLLATE ascii_bin;
 DECLARE setup_lock TINYINT;
 IF (@@autocommit AND NOT @@in_transaction) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_transaction_required'; END IF;
 SELECT k.account_id INTO retiring FROM k9_account k WHERE k.account_id=acct FOR UPDATE;
 SELECT singleton INTO setup_lock FROM owner_setup_lock WHERE singleton=1 FOR UPDATE;
 SELECT c.agent_id,c.seat_id,c.app_id INTO aid,sid,app_ref
 FROM k9_account k JOIN k9_connection b ON b.account_id=k.account_id AND b.account_generation=k.generation
 JOIN readiness_connection c ON c.connection_id=b.connection_id AND c.access_mode='api' AND c.access_method=k.access_method
 JOIN seat st ON st.id=c.seat_id JOIN provider p ON p.id=st.provider_id AND BINARY p.provider_key=BINARY k.provider
 WHERE k.account_id=acct AND k.generation=gen AND k.state='removed' AND k.removed_at IS NOT NULL
  AND b.connection_id=cid AND b.state='removed' AND b.ended_at IS NOT NULL FOR UPDATE;
 IF retiring IS NULL OR setup_lock IS NULL OR aid IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_release_conflict'; END IF;
 IF EXISTS (SELECT 1 FROM k9_api_slot s JOIN instance_identity i ON i.instance_uuid=s.instance_uuid
            JOIN agent a ON a.id=s.agent_id AND a.seat_id=s.seat_id AND a.owner_person_id=s.owner_id
             AND a.source='k9_api_slot' AND a.agent_kind='worker'
            JOIN app_client app ON app.id=s.app_id AND app.agent_id=s.agent_id AND app.owner_person_id=s.owner_id
             AND app.source='k9_api_slot' AND (app.signed_in_seat_id IS NULL OR app.signed_in_seat_id=s.seat_id)
            JOIN seat st ON st.id=s.seat_id AND st.subscription_id=s.subscription_id AND st.owner_person_id=s.owner_id
             AND st.source='k9_api_slot'
            JOIN subscription sub ON sub.id=s.subscription_id AND sub.owner_person_id=s.owner_id AND sub.source='k9_api_slot'
            LEFT JOIN readiness_selected sel ON sel.agent_id=s.agent_id
            WHERE s.account_id=acct AND s.connection_id=cid AND s.agent_id=aid AND s.seat_id=sid AND s.app_id=app_ref
             AND (sel.connection_id=cid OR sel.connection_id IS NULL) FOR UPDATE) THEN
  DELETE FROM readiness_selected WHERE agent_id=aid AND connection_id=cid;
  UPDATE app_client SET signed_in_seat_id=NULL,auth_state='signed_out',is_active=0 WHERE id=app_ref AND source='k9_api_slot';
  UPDATE agent SET status='retired',is_active=0 WHERE id=aid AND source='k9_api_slot';
  UPDATE seat SET status='retired',is_active=0 WHERE id=sid AND source='k9_api_slot';
  UPDATE subscription sub JOIN seat st ON st.subscription_id=sub.id SET sub.is_active=0 WHERE st.id=sid AND sub.source='k9_api_slot';
 ELSEIF EXISTS (SELECT 1 FROM xai_k9_account_binding xb WHERE xb.account_id=acct AND xb.account_generation=gen AND xb.connection_id=cid FOR UPDATE) THEN
  -- The external issuer owns this identity. Only its removed K9 selection ends here.
  DELETE FROM readiness_selected WHERE agent_id=aid AND connection_id=cid;
 ELSE
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_release_conflict';
 END IF;
 SELECT 1 AS released;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.k9_api_slot_bind TO nexus_k9;
GRANT EXECUTE ON PROCEDURE nexus.k9_api_slot_release TO nexus_k9;
GRANT SELECT ON nexus.owner_k9_api_slots TO nexus_owner_console;
INSERT INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id)
SELECT 'k9_api_slot','','T3','audit_chain','Local K9 account, worker, selected API connection and owner consent. No credential values.','NNNN'
WHERE NOT EXISTS (SELECT 1 FROM data_class WHERE table_name='k9_api_slot' AND column_name='');
