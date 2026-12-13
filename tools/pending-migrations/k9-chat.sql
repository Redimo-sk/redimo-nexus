-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- 2001342 and 2001471. Migration 0097. No backfill on install.
-- The K9 chat route of contract 2001341: one selection per owner message and recipient agent, the owner's chat consent
-- read for it, and the gate the K9 broker checks when it admits and when it leases a work call. Never a key, a prompt
-- or an answer (P4). Unit 0095 (Z1b) owns owner_api_chat_consent and api_chat_consent_wording; this unit only reads
-- them, at run time, through k9_chat_wording_current and k9_chat_consent_revision. Nothing here may run before every
-- unit is installed (the functions name tables of unit 0095, wherever its Z1b part lands).
-- This part: the selection table, the consent read and the broker gate. The select, claim, finish, pending and sweep
-- procedures and the owner's consent write, release and card view follow in this unit.
-- Freshness of the decision (contract 2001341 point 5a): the broker's transaction has read the account and its scope
-- before the gate, so the gate reads what decides with locking reads and holds it to the commit: the selection
-- (exclusive at the admission, which marks it; shared at the lease), the owner's rule (the merged view of unit 0096),
-- the account's highest chat consent revision with the gap above it (a new revision waits) and its open wording. A
-- revocation, a new grant, a closed wording or a withdrawn rule committed after an earlier consistent read of the same
-- transaction is seen; one attempted later waits for the commit. The place (the views of unit 0095) is read as in
-- k9_chat_consent_revision. No change of the isolation level, no new grant.
-- Lock order: the readiness rows of the rule (the broker reads unit 0096 with a lock before it calls the gate, which
-- reads them again), the selection, the consent, the wording. The gate never locks the account or binding rows: the
-- K9 writers lock those first and the readiness rows after them (k9_readiness_report), so a lock on them after the
-- readiness rows could deadlock. A writer of the tables of this unit takes its locks in the same order: a selection
-- found by a plain read is locked after the readiness rows of its connection and checked again. A lock wait or a
-- deadlock is no answer of the gate: the broker ends the call as unavailable, not as api_not_allowed.
USE nexus;

CREATE TABLE IF NOT EXISTS k9_chat_target (
 id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY CHECK(id REGEXP '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'),
 message_id BIGINT UNSIGNED NOT NULL REFERENCES owner_message(id),
 provider_id BIGINT UNSIGNED NOT NULL REFERENCES provider(id),
 agent_id BIGINT UNSIGNED NOT NULL REFERENCES agent(id),
 seat_id BIGINT UNSIGNED NULL REFERENCES seat(id),
 connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL,
 connection_generation BIGINT UNSIGNED NULL,
 account_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL REFERENCES k9_account(account_id),
 account_generation INT UNSIGNED NULL,
 method VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL,
 model VARCHAR(120) CHARACTER SET ascii COLLATE ascii_bin NULL,
 consent_version VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin NULL,
 consent_revision INT UNSIGNED NULL CHECK(consent_revision IS NULL OR consent_revision>=1),
 state ENUM('reserved','denied','calling','answered','failed','unknown','discarded_after_revoke') NOT NULL,
 code VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin NULL CHECK(code IS NULL OR code REGEXP '^[a-z][a-z0-9_]{0,39}$'),
 reserved_at DATETIME(3) NOT NULL DEFAULT UTC_TIMESTAMP(3),
 claimed_at DATETIME(3) NULL,
 work_admitted_at DATETIME(3) NULL,
 finished_at DATETIME(3) NULL,
 reply_message_id BIGINT UNSIGNED NULL,
 UNIQUE KEY k9_chat_target_recipient (message_id,agent_id),
 KEY k9_chat_target_pending (state,reserved_at,id),
 KEY k9_chat_target_account (account_id,state),
 -- Only a denied selection may lack its target; every other one names it in full, with the consent revision it was
 -- selected with: the claim and every later step bind that number, never only the wording.
 CONSTRAINT k9_chat_target_complete CHECK(state='denied' OR (seat_id IS NOT NULL AND connection_id IS NOT NULL
   AND connection_generation IS NOT NULL AND account_id IS NOT NULL AND account_generation IS NOT NULL
   AND method IS NOT NULL AND model IS NOT NULL AND consent_version IS NOT NULL AND consent_revision IS NOT NULL)),
 -- A claimed selection carries its claim time; a work admission needs a claim.
 CONSTRAINT k9_chat_target_claimed CHECK(state IN ('reserved','denied') OR claimed_at IS NOT NULL),
 CONSTRAINT k9_chat_target_admitted CHECK(work_admitted_at IS NULL OR claimed_at IS NOT NULL)
) ENGINE=InnoDB;

DELIMITER //
-- Contract 2001341 point 8.1 and O1: 1 when (version, lang, sha) is the open chat consent wording of the method, the
-- one row with valid_from <= now and valid_to IS NULL, compared byte for byte. The only reader of the wording source;
-- a different source changes this body, never a signature. No grant.
CREATE OR REPLACE FUNCTION k9_chat_wording_current(
 p_method VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin, p_version VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin,
 p_lang VARCHAR(8) CHARACTER SET ascii COLLATE ascii_bin, p_sha CHAR(64) CHARACTER SET ascii COLLATE ascii_bin)
RETURNS TINYINT(1) READS SQL DATA SQL SECURITY DEFINER
RETURN EXISTS (SELECT 1 FROM api_chat_consent_wording w
               WHERE BINARY w.access_method=BINARY p_method AND BINARY w.consent_version=BINARY p_version
                 AND BINARY w.consent_lang=BINARY p_lang AND BINARY w.consent_sha256=BINARY p_sha
                 AND w.valid_from<=UTC_TIMESTAMP(3) AND w.valid_to IS NULL)//

-- Contract 2001341 point 8.5: the account's highest consent revision when it is granted, its wording is open and it
-- matches the account's current API place (instance, owner, provider, method); otherwise 0. The place is the row of
-- k9_api_slot_current, or for xAI of k9_xai_slot_current, whose owner is the owner of its agent. No grant.
CREATE OR REPLACE FUNCTION k9_chat_consent_revision(p_account CHAR(36) CHARACTER SET ascii COLLATE ascii_bin)
RETURNS INT UNSIGNED READS SQL DATA SQL SECURITY DEFINER
RETURN COALESCE((SELECT c.revision FROM owner_api_chat_consent c
                 WHERE c.account_id=p_account AND c.state='granted'
                   AND c.revision=(SELECT MAX(m.revision) FROM owner_api_chat_consent m WHERE m.account_id=p_account)
                   AND k9_chat_wording_current(c.access_method,c.consent_version,c.consent_lang,c.consent_sha256)=1
                   AND (EXISTS (SELECT 1 FROM k9_api_slot_current s WHERE s.account_id=c.account_id
                                AND BINARY s.instance_uuid=BINARY c.instance_uuid AND s.owner_id=c.owner_id
                                AND BINARY s.provider_key=BINARY c.provider_key
                                AND BINARY s.access_method=BINARY c.access_method)
                        OR EXISTS (SELECT 1 FROM k9_xai_slot_current x JOIN agent a ON a.id=x.agent_id
                                   WHERE x.account_id=c.account_id AND BINARY x.instance_uuid=BINARY c.instance_uuid
                                   AND a.owner_person_id=c.owner_id AND BINARY x.provider_key=BINARY c.provider_key
                                   AND BINARY x.access_method=BINARY c.access_method))
                 LIMIT 1),0)//

-- Contract 2001341 point 5a, freshness: 1 when k9_chat_consent_revision(p_account) is p_rev as committed. The
-- account's highest revision is read with a lock that also holds the gap above it (a new revision of the account waits
-- for the commit of the calling transaction), and so is its wording; the place is read as in k9_chat_consent_revision.
-- The wording is found by its key (the columns are ascii_bin; BINARY only repeats the byte comparison), so the lock
-- holds that one row. Only k9_chat_work_gate calls it. No grant.
CREATE OR REPLACE FUNCTION k9_chat_consent_held(p_account CHAR(36) CHARACTER SET ascii COLLATE ascii_bin,
 p_rev INT UNSIGNED)
RETURNS TINYINT(1) READS SQL DATA SQL SECURITY DEFINER
BEGIN
  DECLARE v_rev INT UNSIGNED DEFAULT NULL;
  DECLARE v_state VARCHAR(16) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_instance CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_owner BIGINT UNSIGNED DEFAULT NULL;
  DECLARE v_provider VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_method VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_version VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_lang VARCHAR(8) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_sha CHAR(64) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_open TINYINT(1) DEFAULT 0;
  DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_open=v_open;
  IF p_account IS NULL OR p_rev IS NULL OR p_rev<1 THEN
    RETURN 0;
  END IF;
  SELECT c.revision,c.state,c.instance_uuid,c.owner_id,c.provider_key,c.access_method,c.consent_version,
         c.consent_lang,c.consent_sha256
    INTO v_rev,v_state,v_instance,v_owner,v_provider,v_method,v_version,v_lang,v_sha
    FROM owner_api_chat_consent c WHERE c.account_id=p_account ORDER BY c.revision DESC LIMIT 1 LOCK IN SHARE MODE;
  IF NOT (v_rev<=>p_rev AND v_state<=>'granted') THEN
    RETURN 0;
  END IF;
  SELECT 1 INTO v_open FROM api_chat_consent_wording w
   WHERE w.access_method=v_method AND w.consent_version=v_version AND w.consent_lang=v_lang
     AND BINARY w.access_method=BINARY v_method AND BINARY w.consent_version=BINARY v_version
     AND BINARY w.consent_lang=BINARY v_lang AND BINARY w.consent_sha256=BINARY v_sha
     AND w.valid_from<=UTC_TIMESTAMP(3) AND w.valid_to IS NULL LOCK IN SHARE MODE;
  IF NOT (v_open<=>1) THEN
    RETURN 0;
  END IF;
  RETURN EXISTS (SELECT 1 FROM k9_api_slot_current s WHERE s.account_id=p_account
                   AND BINARY s.instance_uuid=BINARY v_instance AND s.owner_id=v_owner
                   AND BINARY s.provider_key=BINARY v_provider AND BINARY s.access_method=BINARY v_method)
      OR EXISTS (SELECT 1 FROM k9_xai_slot_current x JOIN agent a ON a.id=x.agent_id
                  WHERE x.account_id=p_account AND BINARY x.instance_uuid=BINARY v_instance
                    AND a.owner_person_id=v_owner AND BINARY x.provider_key=BINARY v_provider
                    AND BINARY x.access_method=BINARY v_method);
END//

-- Contract 2001341 point 5a: the claimed selection admits a work call of exactly this connection and generation (of
-- readiness_connection, BIGINT UNSIGNED) with the owner's current consent revision, while the owner's rule still
-- allows the API worker (effective api_allowed of unit 0096). p_leased=0 at the admission (not yet admitted), 1 at
-- the lease (admitted). Everything that decides is read as committed and held to the commit (see the head of this
-- file): the selection FOR UPDATE at the admission and LOCK IN SHARE MODE at the lease, the rule LOCK IN SHARE MODE,
-- the consent through k9_chat_consent_held.
CREATE OR REPLACE FUNCTION k9_chat_work_gate(
 p_sel CHAR(36) CHARACTER SET ascii COLLATE ascii_bin, p_cid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin,
 p_gen BIGINT UNSIGNED, p_rev INT UNSIGNED, p_leased TINYINT(1))
RETURNS TINYINT(1) READS SQL DATA SQL SECURITY DEFINER
BEGIN
  DECLARE v_state VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_cid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_gen BIGINT UNSIGNED DEFAULT NULL;
  DECLARE v_rev INT UNSIGNED DEFAULT NULL;
  DECLARE v_admitted TINYINT(1) DEFAULT NULL;
  DECLARE v_account CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_allowed TINYINT(1) DEFAULT NULL;
  DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_allowed=v_allowed;
  IF p_sel IS NULL OR p_cid IS NULL OR p_gen IS NULL OR p_rev IS NULL OR p_rev<1 OR p_leased IS NULL
     OR p_leased NOT IN (0,1) THEN
    RETURN 0;
  END IF;
  IF p_leased=0 THEN
    SELECT t.state,t.connection_id,t.connection_generation,t.consent_revision,t.work_admitted_at IS NOT NULL,
           t.account_id INTO v_state,v_cid,v_gen,v_rev,v_admitted,v_account
      FROM k9_chat_target t WHERE t.id=p_sel FOR UPDATE;
  ELSE
    SELECT t.state,t.connection_id,t.connection_generation,t.consent_revision,t.work_admitted_at IS NOT NULL,
           t.account_id INTO v_state,v_cid,v_gen,v_rev,v_admitted,v_account
      FROM k9_chat_target t WHERE t.id=p_sel LOCK IN SHARE MODE;
  END IF;
  IF NOT (v_state<=>'calling' AND v_cid<=>p_cid AND v_gen<=>p_gen AND v_rev<=>p_rev AND v_admitted<=>p_leased) THEN
    RETURN 0;
  END IF;
  SELECT r.api_allowed INTO v_allowed FROM k9_work_api_rule r WHERE r.connection_id=p_cid LOCK IN SHARE MODE;
  IF NOT (v_allowed<=>1) THEN
    RETURN 0;
  END IF;
  RETURN k9_chat_consent_held(v_account, p_rev);
END//

-- The admission: the gate (which holds the selection exclusively) and the mark in one, so the broker needs no right on
-- the table. A second admission of the same selection changes nothing and returns 0. The gate is read by SELECT ...
-- INTO, not in the condition of IF: there InnoDB runs the plain reads of the called functions as locking reads, so
-- the place (the views of unit 0095) would lock the account and binding rows after the readiness rows of the rule,
-- the reverse of the order of the K9 writers, and deadlock with k9_readiness_report. In a SELECT only the gate's own
-- locking reads lock.
CREATE OR REPLACE PROCEDURE k9_chat_work_admit(
 IN p_sel CHAR(36) CHARACTER SET ascii COLLATE ascii_bin, IN p_cid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin,
 IN p_gen BIGINT UNSIGNED, IN p_rev INT UNSIGNED, OUT p_ok TINYINT(1))
MODIFIES SQL DATA SQL SECURITY DEFINER
BEGIN
  DECLARE v_ok TINYINT(1) DEFAULT NULL;
  SET p_ok=0;
  SELECT k9_chat_work_gate(p_sel,p_cid,p_gen,p_rev,0) INTO v_ok;
  IF v_ok<=>1 THEN
    UPDATE k9_chat_target SET work_admitted_at=UTC_TIMESTAMP(3)
     WHERE id=p_sel AND state='calling' AND work_admitted_at IS NULL AND connection_id=p_cid
       AND connection_generation=p_gen AND consent_revision=p_rev;
    SET p_ok=(ROW_COUNT()=1);
  END IF;
END//
DELIMITER ;
GRANT EXECUTE ON FUNCTION nexus.k9_chat_work_gate TO nexus_k9;
GRANT EXECUTE ON PROCEDURE nexus.k9_chat_work_admit TO nexus_k9;
INSERT INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id)
SELECT 'k9_chat_target','','T3','audit_chain','K9 chat selection of one owner message and recipient agent: target, consent revision, state and times. No prompt, answer or credential.','0097'
WHERE NOT EXISTS (SELECT 1 FROM data_class WHERE table_name='k9_chat_target' AND column_name='');
