-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- 2001357. Migration 0095. No backfill on install.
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

-- K9 owns both transactions. Approval is separate from consent and append-only.
CREATE TABLE IF NOT EXISTS k9_identity_approval (
 approval_request_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY REFERENCES k9_request(request_id),
 consent_request_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES k9_consent(request_id),
 account_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES k9_account(account_id),
 account_generation INT UNSIGNED NOT NULL CHECK(account_generation>0),
 provider VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin NOT NULL CHECK(provider='grok'),
 access_method VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL CHECK(access_method='xai_vault_api'),
 instance_uuid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 owner_id BIGINT UNSIGNED NOT NULL REFERENCES person(id),
 actor VARCHAR(120) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 sentence_version VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin NOT NULL CHECK(sentence_version REGEXP '^[a-z0-9][a-z0-9.-]{0,39}$'),
 sentence_lang VARCHAR(6) CHARACTER SET ascii COLLATE ascii_bin NOT NULL CHECK(sentence_lang REGEXP '^[a-z]{2,3}(-[A-Z]{2})?$'),
 sentence_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL CHECK(sentence_sha256 REGEXP '^[0-9a-f]{64}$'),
 approved_at DATETIME(3) NOT NULL,
 KEY (account_id,account_generation)
) ENGINE=InnoDB;

-- An external 0077 identity is not ours to recycle or retire. Record only our own issues.
CREATE TABLE IF NOT EXISTS k9_xai_issued (
 account_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 account_generation INT UNSIGNED NOT NULL,
 approval_request_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE REFERENCES k9_identity_approval(approval_request_id),
 connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE REFERENCES readiness_connection(connection_id),
 identity_id BIGINT UNSIGNED NOT NULL REFERENCES identity(id),
 agent_id BIGINT UNSIGNED NOT NULL REFERENCES agent(id),
 subscription_id BIGINT UNSIGNED NOT NULL REFERENCES subscription(id),
 seat_id BIGINT UNSIGNED NOT NULL REFERENCES seat(id),
 app_id BIGINT UNSIGNED NOT NULL REFERENCES app_client(id),
 PRIMARY KEY(account_id,account_generation),
 FOREIGN KEY (account_id,account_generation) REFERENCES xai_k9_account_binding(account_id,account_generation)
) ENGINE=InnoDB;

-- This structural guard is also usable after removal, when 0077 no longer selects the account.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW k9_xai_owned AS
SELECT z.*,i.instance_uuid,ap.owner_id,ap.consent_request_id
FROM k9_xai_issued z
JOIN k9_identity_approval ap ON ap.approval_request_id=z.approval_request_id
 AND ap.account_id=z.account_id AND ap.account_generation=z.account_generation
JOIN instance_identity i ON i.singleton=1 AND i.instance_uuid=ap.instance_uuid
JOIN k9_account k ON k.account_id=z.account_id AND k.provider='grok' AND k.access_method='xai_vault_api'
JOIN xai_k9_account_binding xb ON xb.account_id=z.account_id AND xb.account_generation=z.account_generation
 AND xb.identity_id=z.identity_id AND xb.connection_id=z.connection_id AND xb.consent_request_id=ap.consent_request_id
JOIN readiness_connection rc ON rc.connection_id=z.connection_id AND rc.generation=xb.connection_generation
 AND rc.agent_id=z.agent_id AND rc.app_id=z.app_id AND rc.seat_id=z.seat_id
 AND rc.access_mode='api' AND rc.access_method='xai_vault_api'
JOIN identity ident ON ident.id=z.identity_id AND ident.source='k9_api_slot' AND ident.owner_person_id=ap.owner_id
 AND ident.agent_id=z.agent_id AND ident.auth_method='vault_helper' AND BINARY ident.secret_ref=BINARY k.secret_ref
 AND BINARY ident.approved_by=BINARY ap.actor AND ident.approved_at=ap.approved_at
 AND ident.gateway='none' AND ident.trust_level_code='D4'
JOIN agent a ON a.id=z.agent_id AND a.seat_id=z.seat_id AND a.agent_kind='worker'
 AND a.owner_person_id=ap.owner_id AND a.source='k9_api_slot'
JOIN app_client app ON app.id=z.app_id AND app.agent_id=z.agent_id AND app.owner_person_id=ap.owner_id
 AND app.source='k9_api_slot' AND app.product=k.access_method AND BINARY app.os_user=BINARY z.account_id
 AND (app.signed_in_seat_id IS NULL OR app.signed_in_seat_id=z.seat_id)
JOIN seat s ON s.id=z.seat_id AND s.subscription_id=z.subscription_id AND s.product=k.access_method
 AND s.owner_person_id=ap.owner_id AND s.source='k9_api_slot'
JOIN subscription sub ON sub.id=s.subscription_id AND sub.provider_id=s.provider_id AND sub.owner_person_id=ap.owner_id
 AND sub.source='k9_api_slot' AND sub.billing_kind='usage'
JOIN provider p ON p.id=s.provider_id AND BINARY p.provider_key=BINARY k.provider
JOIN device d ON d.id=app.device_id AND d.id=a.primary_device_id AND d.id=s.primary_device_id
 AND d.source='k9_api_slot' AND d.owner_person_id=ap.owner_id AND BINARY d.device_key=BINARY CONCAT('k9-api-',i.instance_uuid)
WHERE NOT EXISTS (SELECT 1 FROM owner_manager_identity m WHERE m.agent_id=a.id)
 AND NOT EXISTS (SELECT 1 FROM readiness_personal_slot ps WHERE ps.agent_id=a.id OR ps.app_id=app.id)
 AND NOT EXISTS (SELECT 1 FROM readiness_personal_seat ps WHERE ps.seat_id=s.id)
 AND NOT EXISTS (SELECT 1 FROM k9_connection b JOIN readiness_connection prev ON prev.connection_id=b.connection_id
  WHERE b.account_id<>z.account_id AND (prev.agent_id=a.id OR prev.app_id=app.id OR prev.seat_id=s.id));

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
 AND cc.consent_sha256 IS NOT NULL
LEFT JOIN k9_xai_issued own ON own.account_id=k.account_id AND own.account_generation=k.generation
LEFT JOIN k9_xai_owned z ON z.account_id=k.account_id AND z.account_generation=k.generation
 AND z.connection_id=x.connection_id AND z.owner_id=o.owner_id AND z.instance_uuid=i.instance_uuid
WHERE (a.source<>'k9_api_slot' AND own.account_id IS NULL) OR z.agent_id IS NOT NULL;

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
           ELSE a.source<>'k9_api_slot' END,1,0) AS is_active,
       rc.agent_id AS agent_id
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
-- Internal check. Never grant this procedure to a client. Only the broker can attest the actual
-- confirmation sentence. The server independently checks its request, consent and local owner.
CREATE OR REPLACE PROCEDURE k9_xai_slot_check(
 IN acct CHAR(36) CHARACTER SET ascii COLLATE ascii_bin, IN gen INT UNSIGNED,
 IN consent_rid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin, IN approval_rid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin,
 OUT inst CHAR(36) CHARACTER SET ascii COLLATE ascii_bin, OUT oid BIGINT UNSIGNED,
 OUT holder VARCHAR(190) CHARACTER SET ascii COLLATE ascii_bin, OUT pending BOOL)
SQL SECURITY DEFINER READS SQL DATA
BEGIN
 DECLARE setup_lock,latest_decision TINYINT;
 SELECT singleton INTO setup_lock FROM owner_setup_lock WHERE singleton=1 FOR UPDATE;
 SELECT i.instance_uuid,o.owner_id,cc.actor,ar.phase='pending' INTO inst,oid,holder,pending
 FROM instance_identity i
 JOIN risk_console_binding o ON BINARY o.instance_id=BINARY i.instance_uuid
 JOIN risk_console_latest ok ON BINARY ok.principal=BINARY o.principal AND ok.accepted=1
 JOIN k9_consent cc ON cc.request_id=consent_rid AND cc.account_id=acct AND cc.generation=gen
  AND cc.provider='grok' AND cc.access_method='xai_vault_api' AND BINARY cc.actor=BINARY o.principal
  AND cc.consent_sha256 IS NOT NULL AND cc.action=IF(gen=1,'store','rotate')
 JOIN k9_request rq ON rq.request_id=cc.request_id AND rq.account_id=acct AND rq.action=cc.action
 JOIN k9_request ar ON ar.request_id=approval_rid AND ar.account_id=acct
 WHERE i.singleton=1 AND (ar.action='connect' OR ar.request_id=cc.request_id)
  AND ((ar.phase='pending' AND ar.finished_at IS NULL AND ar.response IS NULL)
    OR (ar.phase='done' AND ar.finished_at IS NOT NULL AND JSON_VALID(ar.response)
      AND BINARY JSON_VALUE(ar.response,'$.account_id')=BINARY acct
      AND JSON_TYPE(JSON_EXTRACT(ar.response,'$.generation'))='INTEGER' AND JSON_VALUE(ar.response,'$.generation')=gen))
  AND ((rq.phase='pending' AND rq.request_id=approval_rid AND rq.finished_at IS NULL AND rq.response IS NULL)
    OR (rq.phase='done' AND rq.finished_at IS NOT NULL AND JSON_VALID(rq.response)
      AND BINARY JSON_VALUE(rq.response,'$.account_id')=BINARY acct
      AND BINARY JSON_VALUE(rq.response,'$.state')=BINARY 'key_saved'
      AND JSON_TYPE(JSON_EXTRACT(rq.response,'$.generation'))='INTEGER' AND JSON_VALUE(rq.response,'$.generation')=gen))
 FOR UPDATE;
 SELECT d.accepted INTO latest_decision FROM risk_owner_decision d
 WHERE d.instance_id=inst AND d.owner_id=oid ORDER BY d.seq DESC LIMIT 1 FOR UPDATE;
 IF setup_lock IS NULL OR inst IS NULL OR oid IS NULL OR holder IS NULL OR CHAR_LENGTH(holder)>120
  OR COALESCE(latest_decision,0)<>1 OR EXISTS(
   SELECT 1 FROM k9_consent cc JOIN k9_request rq ON rq.request_id=cc.request_id
    WHERE cc.account_id=acct AND cc.generation=gen AND cc.request_id<>consent_rid AND rq.phase='done'
    -- A rejected model comparison ends the request without establishing gen.
    -- Only the two terminal rotation refusals are exempt. Ambiguous records still block.
    AND NOT COALESCE(gen>1 AND cc.action='rotate' AND rq.action=cc.action AND rq.account_id=acct
     AND rq.finished_at IS NOT NULL AND JSON_VALID(rq.response)
     AND JSON_TYPE(rq.response)='OBJECT' AND (
      (BINARY JSON_VALUE(rq.response,'$.error')=BINARY 'conflict' AND JSON_LENGTH(rq.response)=1)
      OR (BINARY JSON_VALUE(rq.response,'$.error')=BINARY 'stale_model' AND JSON_LENGTH(rq.response)=2
       AND BINARY JSON_VALUE(rq.response,'$.record.account_id')=BINARY acct
       AND JSON_TYPE(JSON_EXTRACT(rq.response,'$.record.account_generation'))='INTEGER'
       AND JSON_VALUE(rq.response,'$.record.account_generation')=gen-1)),0)
   FOR UPDATE)
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_consent_required'; END IF;
END//

CREATE OR REPLACE PROCEDURE k9_xai_slot_approve(
 IN acct CHAR(36) CHARACTER SET ascii COLLATE ascii_bin, IN gen INT UNSIGNED,
 IN consent_rid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin, IN approval_rid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin,
 IN actor_arg VARCHAR(190) CHARACTER SET ascii COLLATE ascii_bin, IN version_arg VARCHAR(190) CHARACTER SET ascii COLLATE ascii_bin,
 IN lang_arg VARCHAR(190) CHARACTER SET ascii COLLATE ascii_bin, IN digest_arg VARCHAR(190) CHARACTER SET ascii COLLATE ascii_bin)
SQL SECURITY DEFINER MODIFIES SQL DATA
BEGIN
 DECLARE inst CHAR(36) CHARACTER SET ascii COLLATE ascii_bin;
 DECLARE holder VARCHAR(190) CHARACTER SET ascii COLLATE ascii_bin;
 DECLARE oid BIGINT UNSIGNED;
 DECLARE pending,eligible BOOL;
 IF (@@autocommit AND NOT @@in_transaction) OR gen IS NULL OR gen=0
  OR version_arg IS NULL OR version_arg NOT REGEXP '^[a-z0-9][a-z0-9.-]{0,39}$' OR version_arg REGEXP '[^a-z0-9.-]'
  OR lang_arg IS NULL OR lang_arg NOT REGEXP '^[a-z]{2,3}(-[A-Z]{2})?$' OR lang_arg REGEXP '[^a-zA-Z-]'
  OR digest_arg IS NULL OR CHAR_LENGTH(digest_arg)<>64 OR digest_arg REGEXP '[^0-9a-f]'
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_invalid_request'; END IF;
 SELECT 1 INTO eligible FROM k9_account k WHERE k.account_id=acct AND k.provider='grok'
  AND k.access_method='xai_vault_api' AND k.worker='nxv-grok' AND k.removed_at IS NULL
  AND ((approval_rid=consent_rid AND
        ((gen=1 AND k.generation=1 AND k.state='storing' AND k.kv_version=0 AND k.key_saved_at IS NULL)
         OR (gen>1 AND k.generation=gen-1 AND k.state IN ('key_saved','ready','failed') AND k.kv_version>0 AND k.key_saved_at IS NOT NULL)))
   OR (approval_rid<>consent_rid AND k.generation=gen AND k.state IN ('key_saved','ready','failed')
        AND k.kv_version>0 AND k.key_saved_at IS NOT NULL))
 FOR UPDATE;
 IF eligible IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_account_changed'; END IF;
 CALL k9_xai_slot_check(acct,gen,consent_rid,approval_rid,inst,oid,holder,pending);
 IF pending<>1 OR actor_arg IS NULL OR BINARY actor_arg<>BINARY holder
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_consent_required'; END IF;
 IF approval_rid<>consent_rid AND EXISTS(SELECT 1 FROM k9_connection b WHERE b.account_id=acct AND
  (b.state='active' OR b.account_generation>=gen) FOR UPDATE)
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_existing_binding'; END IF;
 IF EXISTS(SELECT 1 FROM k9_identity_approval ap WHERE ap.approval_request_id=approval_rid FOR UPDATE) THEN
  IF NOT EXISTS(SELECT 1 FROM k9_identity_approval ap WHERE ap.approval_request_id=approval_rid
   AND ap.account_id=acct AND ap.account_generation=gen AND ap.consent_request_id=consent_rid
   AND ap.instance_uuid=inst AND ap.owner_id=oid AND BINARY ap.actor=BINARY holder
   AND BINARY ap.sentence_version=BINARY version_arg AND BINARY ap.sentence_lang=BINARY lang_arg
   AND BINARY ap.sentence_sha256=BINARY digest_arg FOR UPDATE)
  THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_consent_required'; END IF;
 ELSE
  INSERT INTO k9_identity_approval(approval_request_id,consent_request_id,account_id,account_generation,
      provider,access_method,instance_uuid,owner_id,actor,sentence_version,sentence_lang,sentence_sha256,approved_at)
  VALUES(approval_rid,consent_rid,acct,gen,'grok','xai_vault_api',inst,oid,holder,version_arg,lang_arg,digest_arg,UTC_TIMESTAMP(3));
 END IF;
 SELECT 1 AS approved;
END//

CREATE OR REPLACE PROCEDURE k9_xai_slot_issue(
 IN acct CHAR(36) CHARACTER SET ascii COLLATE ascii_bin, IN gen INT UNSIGNED,
 IN consent_rid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin, IN approval_rid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin,
 IN proposed CHAR(36) CHARACTER SET ascii COLLATE ascii_bin)
SQL SECURITY DEFINER MODIFIES SQL DATA
issue_body: BEGIN
 DECLARE inst,cid,old_cid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin;
 DECLARE holder VARCHAR(190) CHARACTER SET ascii COLLATE ascii_bin;
 DECLARE ref_arg VARCHAR(255) CHARACTER SET ascii COLLATE ascii_bin;
 DECLARE method VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin DEFAULT 'xai_vault_api';
 DECLARE prov VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin DEFAULT 'grok';
 DECLARE oid,pid,aid,app_ref,sid,dev,sub_id,iid,cgen BIGINT UNSIGNED;
 DECLARE prior INT UNSIGNED;
 DECLARE pending BOOL;
 DECLARE approval_time DATETIME(3);
 IF (@@autocommit AND NOT @@in_transaction) OR gen IS NULL OR gen=0 OR proposed IS NULL
  OR proposed NOT REGEXP '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_invalid_request'; END IF;
 SELECT k.secret_ref INTO ref_arg FROM k9_account k WHERE k.account_id=acct AND k.generation=gen
  AND k.provider=prov AND k.access_method=method AND k.worker='nxv-grok' AND k.removed_at IS NULL
  AND k.kv_version>0 AND k.key_saved_at IS NOT NULL AND k.state IN ('key_saved','ready','failed') FOR UPDATE;
 IF ref_arg IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_account_changed'; END IF;
 IF approval_rid IS NULL OR NOT EXISTS(SELECT 1 FROM k9_identity_approval ap WHERE ap.approval_request_id=approval_rid
  AND ap.consent_request_id=consent_rid AND ap.account_id=acct AND ap.account_generation=gen FOR UPDATE) THEN
  SELECT 0 AS issued,NULL AS connection_id;
  LEAVE issue_body;
 END IF;
 CALL k9_xai_slot_check(acct,gen,consent_rid,approval_rid,inst,oid,holder,pending);
 SELECT ap.approved_at INTO approval_time FROM k9_identity_approval ap WHERE ap.approval_request_id=approval_rid
  AND ap.consent_request_id=consent_rid AND ap.account_id=acct AND ap.account_generation=gen
  AND ap.instance_uuid=inst AND ap.owner_id=oid AND BINARY ap.actor=BINARY holder FOR UPDATE;
 IF approval_time IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_instance_changed'; END IF;
 IF EXISTS(SELECT 1 FROM xai_k9_account_binding xb WHERE xb.account_id=acct AND xb.account_generation=gen FOR UPDATE) THEN
  SELECT z.connection_id INTO cid FROM k9_xai_owned z JOIN xai_k9_account_target x
   ON x.account_id=z.account_id AND x.connection_id=z.connection_id
   WHERE z.account_id=acct AND z.account_generation=gen AND z.approval_request_id=approval_rid
    AND z.consent_request_id=consent_rid AND z.owner_id=oid AND z.instance_uuid=inst FOR UPDATE;
  IF cid IS NULL OR EXISTS (SELECT 1 FROM k9_connection b WHERE b.account_id=acct AND
           (b.state='active' OR b.account_generation>=gen) AND
           (b.state<>'active' OR b.account_generation<>gen OR b.connection_id<>cid OR b.ended_at IS NOT NULL) FOR UPDATE)
  THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_existing_binding'; END IF;
  SELECT 1 AS issued,cid AS connection_id;
  LEAVE issue_body;
 END IF;
 -- A completed request can replay an existing issue, never create a new one.
 IF pending<>1 THEN SELECT 0 AS issued,NULL AS connection_id; LEAVE issue_body; END IF;
 IF EXISTS(SELECT 1 FROM k9_connection b WHERE b.account_id=acct AND (b.state='active' OR b.account_generation>=gen) FOR UPDATE)
    OR EXISTS(SELECT 1 FROM readiness_connection rc WHERE rc.connection_id=proposed FOR UPDATE)
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_existing_binding'; END IF;
 SELECT p.id INTO pid FROM provider p JOIN owner_thread t ON t.owner_id=oid AND t.thread_key='first'
 JOIN owner_console_thread_members m ON m.thread_id=t.id AND m.provider_key=p.provider_key
 WHERE p.provider_key=prov AND p.is_active AND p.valid_from<=CURRENT_TIMESTAMP(3)
  AND (p.valid_to IS NULL OR p.valid_to>CURRENT_TIMESTAMP(3)) LIMIT 1 FOR UPDATE;
 IF pid IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_unavailable'; END IF;
 SELECT z.account_generation INTO prior FROM k9_xai_issued z
  WHERE z.account_id=acct ORDER BY z.account_generation DESC LIMIT 1 FOR UPDATE;
 IF prior IS NULL THEN
  IF EXISTS (SELECT 1 FROM identity h WHERE BINARY h.secret_ref=BINARY ref_arg FOR UPDATE)
   OR EXISTS (SELECT 1 FROM xai_k9_account_binding xb WHERE xb.account_id=acct FOR UPDATE)
   OR EXISTS (SELECT 1 FROM k9_connection b WHERE b.account_id=acct FOR UPDATE)
  THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_existing_binding'; END IF;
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
  INSERT INTO identity(identity_key,agent_id,gateway,trust_level_code,auth_method,secret_ref,state,
   approved_by,approved_at,source,owner_person_id,created_by)
  VALUES(UUID(),aid,'none','D4','vault_helper',ref_arg,'active',holder,approval_time,'k9_api_slot',oid,'k9_api_slot');
  SET iid=LAST_INSERT_ID();
 ELSE
  -- The secret reference is unique. Reuse only the very same local account's worker and identity.
  SELECT z.agent_id,z.app_id,z.seat_id,z.subscription_id,z.identity_id,z.connection_id
    INTO aid,app_ref,sid,sub_id,iid,old_cid
   FROM k9_xai_owned z JOIN k9_connection b ON b.account_id=z.account_id AND b.connection_id=z.connection_id
    AND b.account_generation=z.account_generation AND b.state='superseded' AND b.ended_at IS NOT NULL
   JOIN readiness_selected sel ON sel.agent_id=z.agent_id AND sel.connection_id=z.connection_id
   JOIN identity h ON h.id=z.identity_id AND h.is_active AND h.state='active' AND h.valid_from<=CURRENT_TIMESTAMP(3)
    AND (h.valid_to IS NULL OR h.valid_to>CURRENT_TIMESTAMP(3)) AND (h.expires_at IS NULL OR h.expires_at>CURRENT_TIMESTAMP(3))
   WHERE z.account_id=acct AND z.account_generation=prior AND prior<gen AND z.instance_uuid=inst AND z.owner_id=oid FOR UPDATE;
  IF aid IS NULL OR EXISTS (SELECT 1 FROM k9_connection b WHERE b.account_id=acct AND b.account_generation>prior FOR UPDATE)
  THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_selection_changed'; END IF;
  UPDATE identity SET approved_by=holder,approved_at=approval_time,rotated_at=UTC_TIMESTAMP(3) WHERE id=iid;
  UPDATE app_client SET signed_in_seat_id=NULL,auth_state='signed_out' WHERE id=app_ref;
 END IF;
 INSERT INTO readiness_connection(connection_id,agent_id,seat_id,app_id,reporter,access_mode,access_method,required_windows,quota_policy)
 VALUES(proposed,aid,sid,app_ref,SUBSTRING_INDEX(USER(),'@',1),'api',method,'','official_api_unpublished');
 SELECT generation INTO cgen FROM readiness_connection WHERE connection_id=proposed FOR UPDATE;
 IF old_cid IS NULL THEN
  INSERT INTO readiness_selected(agent_id,connection_id) VALUES(aid,proposed);
 ELSE
  UPDATE readiness_selected SET connection_id=proposed WHERE agent_id=aid AND connection_id=old_cid;
  IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_selection_changed'; END IF;
 END IF;
 INSERT INTO xai_k9_account_binding(account_id,account_generation,identity_id,connection_id,connection_generation,consent_request_id)
 VALUES(acct,gen,iid,proposed,cgen,consent_rid);
 INSERT INTO k9_xai_issued(account_id,account_generation,approval_request_id,connection_id,identity_id,agent_id,subscription_id,seat_id,app_id)
 VALUES(acct,gen,approval_rid,proposed,iid,aid,sub_id,sid,app_ref);
 IF NOT EXISTS (SELECT 1 FROM xai_k9_account_target x JOIN k9_xai_owned z
   ON z.account_id=x.account_id AND z.connection_id=x.connection_id WHERE x.account_id=acct
    AND z.account_generation=gen AND x.connection_id=proposed AND x.generation=cgen FOR UPDATE)
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_unavailable'; END IF;
 SELECT 1 AS issued,proposed AS connection_id;
END//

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
  WHERE cc.account_id=acct AND cc.generation=gen AND cc.request_id<>consent_rid AND rq.phase='done'
    -- A rejected model comparison ends the request without establishing gen.
    -- Only the two terminal rotation refusals are exempt. Ambiguous records still block.
    AND NOT COALESCE(gen>1 AND cc.action='rotate' AND rq.action=cc.action AND rq.account_id=acct
     AND rq.finished_at IS NOT NULL AND JSON_VALID(rq.response)
     AND JSON_TYPE(rq.response)='OBJECT' AND (
      (BINARY JSON_VALUE(rq.response,'$.error')=BINARY 'conflict' AND JSON_LENGTH(rq.response)=1)
      OR (BINARY JSON_VALUE(rq.response,'$.error')=BINARY 'stale_model' AND JSON_LENGTH(rq.response)=2
       AND BINARY JSON_VALUE(rq.response,'$.record.account_id')=BINARY acct
       AND JSON_TYPE(JSON_EXTRACT(rq.response,'$.record.account_generation'))='INTEGER'
       AND JSON_VALUE(rq.response,'$.record.account_generation')=gen-1)),0)
   FOR UPDATE)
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
  -- Bind an existing 0077 target only. Issue is a separate, explicitly authorized operation.
  SELECT c.agent_id,c.connection_id,c.generation INTO aid,cid,cgen FROM xai_k9_account_target x
   JOIN xai_k9_account_binding xb ON xb.account_id=x.account_id AND xb.connection_id=x.connection_id
   JOIN readiness_connection c ON c.connection_id=x.connection_id AND c.generation=x.generation
   JOIN agent a ON a.id=c.agent_id AND a.owner_person_id=oid
   WHERE x.account_id=acct AND xb.account_generation=gen AND xb.consent_request_id=consent_id
    AND ((a.source<>'k9_api_slot' AND NOT EXISTS (SELECT 1 FROM k9_xai_issued own WHERE own.account_id=acct FOR UPDATE))
     OR EXISTS (SELECT 1 FROM k9_xai_owned z WHERE z.account_id=acct
     AND z.account_generation=gen AND z.connection_id=x.connection_id AND z.instance_uuid=inst AND z.owner_id=oid FOR UPDATE))
   FOR UPDATE;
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
    AND b.account_generation<gen AND x.agent_id=aid AND NOT EXISTS (SELECT 1 FROM k9_connection later
      WHERE later.account_id=acct AND later.account_generation>=b.account_generation AND later.connection_id<>old_cid FOR UPDATE) FOR UPDATE) THEN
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
release_body: BEGIN
 DECLARE aid,sid,app_ref BIGINT UNSIGNED;
 DECLARE retiring CHAR(36) CHARACTER SET ascii COLLATE ascii_bin;
 DECLARE setup_lock TINYINT;
 DECLARE owned_xai BOOL DEFAULT FALSE;
 DECLARE issue_gen INT UNSIGNED;
 DECLARE issue_cid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin;
 DECLARE iid,owned_sub BIGINT UNSIGNED;
 DECLARE shared_sub BOOL DEFAULT TRUE;
 DECLARE binding_gen INT UNSIGNED;
 DECLARE actual CHAR(36) CHARACTER SET ascii COLLATE ascii_bin;
 IF (@@autocommit AND NOT @@in_transaction) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_transaction_required'; END IF;
 SELECT k.account_id INTO retiring FROM k9_account k WHERE k.account_id=acct AND k.generation=gen
    AND k.state='removed' AND k.removed_at IS NOT NULL FOR UPDATE;
 SELECT singleton INTO setup_lock FROM owner_setup_lock WHERE singleton=1 FOR UPDATE;
 IF retiring IS NULL OR gen=0 OR setup_lock IS NULL OR EXISTS (SELECT 1 FROM k9_connection b WHERE b.account_id=acct
    AND (b.state='active' OR b.account_generation>gen OR b.ended_at IS NULL) FOR UPDATE)
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_release_conflict'; END IF;
 -- A committed issue can precede its K9 binding. Only the newest issuance may
 -- supply the missing target, never a caller's CID or an external 0077 row.
 IF cid IS NULL THEN
  SELECT z.account_generation,z.connection_id INTO issue_gen,issue_cid
   FROM k9_xai_issued z WHERE z.account_id=acct ORDER BY z.account_generation DESC LIMIT 1 FOR UPDATE;
  IF issue_gen IS NOT NULL AND NOT EXISTS (
   SELECT 1 FROM k9_connection b WHERE b.account_id=acct AND b.account_generation>=issue_gen FOR UPDATE) THEN
   IF issue_gen>gen OR EXISTS (SELECT 1 FROM xai_k9_account_binding xb
     WHERE xb.account_id=acct AND xb.account_generation>issue_gen FOR UPDATE)
    OR EXISTS (SELECT 1 FROM k9_connection b WHERE b.account_id=acct AND b.state<>'superseded' FOR UPDATE)
    OR EXISTS (SELECT 1 FROM k9_connection b WHERE b.connection_id=issue_cid FOR UPDATE)
   THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_release_conflict'; END IF;
   SET actual=issue_cid;
   SET binding_gen=issue_gen;
   SELECT z.agent_id,z.seat_id,z.app_id INTO aid,sid,app_ref FROM k9_xai_owned z
    WHERE z.account_id=acct AND z.account_generation=binding_gen AND z.connection_id=actual FOR UPDATE;
   IF aid IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_release_conflict'; END IF;
   SET owned_xai=TRUE;
  END IF;
 END IF;
 IF NOT owned_xai THEN
  IF cid IS NULL AND NOT EXISTS (SELECT 1 FROM k9_connection b WHERE b.account_id=acct FOR UPDATE) THEN
   -- A never-bound, already removed key has nothing to release. Check for orphaned objects
   -- first. An approval alone is audit history, not an issued object.
   IF EXISTS(SELECT 1 FROM k9_api_slot s WHERE s.account_id=acct FOR UPDATE)
    OR EXISTS(SELECT 1 FROM k9_xai_issued z WHERE z.account_id=acct FOR UPDATE)
    OR EXISTS(SELECT 1 FROM xai_k9_account_binding xb WHERE xb.account_id=acct FOR UPDATE)
    OR EXISTS(SELECT 1 FROM identity h JOIN k9_account k ON BINARY h.secret_ref=BINARY k.secret_ref
      WHERE k.account_id=acct FOR UPDATE)
    OR EXISTS(SELECT 1 FROM app_client a WHERE a.source='k9_api_slot' AND BINARY a.os_user=BINARY acct FOR UPDATE)
   THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_release_conflict'; END IF;
   SELECT 1 AS released;
   LEAVE release_body;
  END IF;
  IF cid IS NULL THEN
   -- No binding for the removed generation after one or more deferred rotations.
   -- Never guess a CID when any newer or competing binding exists.
   SELECT b.connection_id,b.account_generation INTO actual,binding_gen FROM k9_connection b
    WHERE b.account_id=acct ORDER BY b.account_generation DESC LIMIT 1 FOR UPDATE;
   IF actual IS NULL OR binding_gen>=gen OR EXISTS (SELECT 1 FROM k9_connection b WHERE b.account_id=acct
      AND b.account_generation=binding_gen AND (b.connection_id<>actual OR b.state<>'superseded') FOR UPDATE)
   THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_release_conflict'; END IF;
  ELSE
   SET actual=cid;
   SET binding_gen=gen;
  END IF;
  SELECT c.agent_id,c.seat_id,c.app_id INTO aid,sid,app_ref
  FROM k9_account k JOIN k9_connection b ON b.account_id=k.account_id AND b.account_generation=binding_gen
  JOIN readiness_connection c ON c.connection_id=b.connection_id AND c.access_mode='api' AND c.access_method=k.access_method
  JOIN seat st ON st.id=c.seat_id JOIN provider p ON p.id=st.provider_id AND BINARY p.provider_key=BINARY k.provider
  WHERE k.account_id=acct AND b.connection_id=actual AND b.state=IF(cid IS NULL,'superseded','removed')
   AND b.ended_at IS NOT NULL FOR UPDATE;
  IF aid IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_release_conflict'; END IF;
 END IF;
 IF EXISTS (SELECT 1 FROM k9_xai_issued z WHERE z.account_id=acct FOR UPDATE) THEN
  SELECT z.identity_id INTO iid FROM k9_xai_owned z LEFT JOIN readiness_selected sel ON sel.agent_id=z.agent_id
   WHERE z.account_id=acct AND z.account_generation=binding_gen AND z.connection_id=actual
    AND z.agent_id=aid AND z.seat_id=sid AND z.app_id=app_ref
    AND (sel.connection_id=actual OR sel.connection_id IS NULL) FOR UPDATE;
  IF iid IS NULL OR EXISTS(SELECT 1 FROM k9_xai_issued z WHERE z.account_id=acct AND z.account_generation>binding_gen FOR UPDATE)
  THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_release_conflict'; END IF;
  SET owned_xai=TRUE;
 END IF;
 IF owned_xai OR EXISTS (SELECT 1 FROM k9_api_slot s JOIN instance_identity i ON i.instance_uuid=s.instance_uuid
            JOIN agent a ON a.id=s.agent_id AND a.seat_id=s.seat_id AND a.owner_person_id=s.owner_id
             AND a.source='k9_api_slot' AND a.agent_kind='worker'
            JOIN app_client app ON app.id=s.app_id AND app.agent_id=s.agent_id AND app.owner_person_id=s.owner_id
             AND app.source='k9_api_slot' AND (app.signed_in_seat_id IS NULL OR app.signed_in_seat_id=s.seat_id)
            JOIN seat st ON st.id=s.seat_id AND st.subscription_id=s.subscription_id AND st.owner_person_id=s.owner_id
             AND st.source='k9_api_slot'
            JOIN subscription sub ON sub.id=s.subscription_id AND sub.owner_person_id=s.owner_id AND sub.source='k9_api_slot'
            LEFT JOIN readiness_selected sel ON sel.agent_id=s.agent_id
            WHERE s.account_id=acct AND s.connection_id=actual AND s.agent_id=aid AND s.seat_id=sid AND s.app_id=app_ref
             AND (sel.connection_id=actual OR sel.connection_id IS NULL)
             AND NOT EXISTS (SELECT 1 FROM owner_manager_identity m WHERE m.agent_id=a.id)
             AND NOT EXISTS (SELECT 1 FROM readiness_personal_slot ps WHERE ps.agent_id=a.id OR ps.app_id=app.id)
             AND NOT EXISTS (SELECT 1 FROM readiness_personal_seat ps WHERE ps.seat_id=st.id)
             AND NOT EXISTS (SELECT 1 FROM k9_connection b JOIN readiness_connection prev ON prev.connection_id=b.connection_id
               WHERE b.account_id<>s.account_id AND (prev.agent_id=a.id OR prev.app_id=app.id OR prev.seat_id=st.id))
            FOR UPDATE) THEN
  -- Lock the parent before checking siblings. Releasing this seat cannot cancel
  -- any other active seat sharing the subscription.
  SELECT sub.id INTO owned_sub FROM seat st JOIN subscription sub ON sub.id=st.subscription_id
    AND sub.owner_person_id=st.owner_person_id AND sub.source='k9_api_slot'
    WHERE st.id=sid AND st.source='k9_api_slot' FOR UPDATE;
  IF owned_sub IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_release_conflict'; END IF;
  SELECT EXISTS(SELECT 1 FROM seat other_seat WHERE other_seat.subscription_id=owned_sub
    AND other_seat.id<>sid AND other_seat.is_active<>0 FOR UPDATE) INTO shared_sub;
  DELETE FROM readiness_selected WHERE agent_id=aid AND connection_id=actual;
  IF owned_xai THEN
   UPDATE identity SET state='retired',is_active=0,valid_to=GREATEST(valid_from,LEAST(COALESCE(valid_to,UTC_TIMESTAMP(3)),UTC_TIMESTAMP(3))) WHERE id=iid;
  END IF;
  UPDATE app_client SET signed_in_seat_id=NULL,auth_state='signed_out',is_active=0 WHERE id=app_ref AND source='k9_api_slot';
  UPDATE agent SET status='retired',is_active=0 WHERE id=aid AND source='k9_api_slot';
  UPDATE seat SET status='retired',is_active=0 WHERE id=sid AND source='k9_api_slot';
  IF NOT shared_sub THEN
   UPDATE subscription SET is_active=0 WHERE id=owned_sub AND source='k9_api_slot';
  END IF;
 ELSEIF cid IS NOT NULL AND EXISTS (SELECT 1 FROM xai_k9_account_binding xb WHERE xb.account_id=acct AND xb.account_generation=gen AND xb.connection_id=actual FOR UPDATE) THEN
  -- The external issuer owns this identity. Only its removed K9 selection ends here.
  DELETE FROM readiness_selected WHERE agent_id=aid AND connection_id=actual;
 ELSE
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_slot_release_conflict';
 END IF;
 SELECT 1 AS released;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.k9_api_slot_bind TO nexus_k9;
GRANT EXECUTE ON PROCEDURE nexus.k9_api_slot_release TO nexus_k9;
GRANT EXECUTE ON PROCEDURE nexus.k9_xai_slot_approve TO nexus_k9;
GRANT EXECUTE ON PROCEDURE nexus.k9_xai_slot_issue TO nexus_k9;
GRANT SELECT ON nexus.owner_k9_api_slots TO nexus_owner_console;
INSERT INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id)
SELECT 'k9_api_slot','','T3','audit_chain','Local K9 account, worker, selected API connection and owner consent. No credential values.','0095'
WHERE NOT EXISTS (SELECT 1 FROM data_class WHERE table_name='k9_api_slot' AND column_name='');
INSERT INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id)
SELECT 'k9_identity_approval','','T3','audit_chain','Explicit xAI identity confirmation bound to local owner, request and consent. No credential values.','0095'
WHERE NOT EXISTS (SELECT 1 FROM data_class WHERE table_name='k9_identity_approval' AND column_name='');
INSERT INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id)
SELECT 'k9_xai_issued','','T3','audit_chain','Local xAI worker and identity issuance history. No credential values.','0095'
WHERE NOT EXISTS (SELECT 1 FROM data_class WHERE table_name='k9_xai_issued' AND column_name='');
