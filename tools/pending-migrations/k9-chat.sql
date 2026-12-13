-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- 2001342 and 2001471. Migration 0097. No backfill on install.
-- The K9 chat route of contract 2001341: one selection per owner message and recipient agent, the owner's chat consent
-- read for it, and the gate the K9 broker checks when it admits and when it leases a work call. Never a key, a prompt
-- or an answer (P4). The Z1b unit of Codex owns owner_api_chat_consent and api_chat_consent_wording (its number is
-- given when the release is composed; unit 0095, the K9 API place, does not bring them); this unit reads them and
-- adds consent revisions only through its DEFINER procedures k9_chat_consent_write and k9_chat_consent_revoke.
-- The card views at the end name both tables when they are created, so the Z1b unit is installed before this
-- unit. Nothing here may run before every unit is installed.
-- This part: the selection table, the consent read, the broker gate, the owner's consent write, the system
-- revocation and the card views. The select, claim, finish, pending and sweep procedures follow in this unit.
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

-- Contract 2001341 point 8.2: 1 for a method whose chat consent needs the owner's confirmation of the business
-- purpose (today groq_vault_api only; the list changes only after a legal review). No grant.
CREATE OR REPLACE FUNCTION k9_chat_consent_purpose_needed(p_method VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin)
RETURNS TINYINT(1) DETERMINISTIC NO SQL SQL SECURITY DEFINER
RETURN p_method IS NOT NULL AND BINARY p_method=BINARY 'groq_vault_api'//

-- Contract 2001341 point 8.2 (Z3, Z4, Z12): the owner's chat consent of one account. Only owner_api_chat_set of unit
-- 0099 calls it, in its own transaction; no grant (it runs with the rights of its definer). The parameters keep the
-- positions of the contract (account, account generation, enabled, expected revision, wording version, language and
-- SHA-256, business purpose, actor; OUT revision and state); the p_ prefix only keeps them apart from the columns.
-- Freshness: whatever the caller's transaction read before, everything that decides is read here with a lock, so as
-- committed, and held to the commit: the account, the setup lock (as bind and release of unit 0095 take it after the
-- account), the account's k9_api_slot row, the place (the place views of unit 0095 with their subqueries, the
-- owner's latest risk decision and console principal), the account's consent rows with the gap above them and the
-- wording. A
-- change of any of them committed after the caller's snapshot is seen, one attempted later waits for the commit. The
-- caller takes no lock before this call. No IF condition reads a table: the reads that decide are the statements
-- below, in this order.
CREATE OR REPLACE PROCEDURE k9_chat_consent_write(
 IN p_account CHAR(36) CHARACTER SET ascii COLLATE ascii_bin, IN p_account_gen INT UNSIGNED, IN p_enabled TINYINT,
 IN p_expected_rev INT UNSIGNED, IN p_version VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin,
 IN p_lang VARCHAR(8) CHARACTER SET ascii COLLATE ascii_bin, IN p_sha CHAR(64) CHARACTER SET ascii COLLATE ascii_bin,
 IN p_purpose TINYINT, IN p_actor VARCHAR(190) CHARACTER SET ascii COLLATE ascii_bin,
 OUT p_new_rev INT UNSIGNED, OUT p_new_state VARCHAR(8) CHARACTER SET ascii COLLATE ascii_bin)
MODIFIES SQL DATA SQL SECURITY DEFINER
BEGIN
  DECLARE v_gen INT UNSIGNED DEFAULT NULL;
  DECLARE v_account_state VARCHAR(16) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_lock TINYINT DEFAULT NULL;
  DECLARE v_slot BIGINT DEFAULT NULL;
  DECLARE v_instance CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_instance_key CHAR(36) CHARACTER SET ascii DEFAULT NULL;
  DECLARE v_owner BIGINT UNSIGNED DEFAULT NULL;
  DECLARE v_provider VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_method VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_accepted TINYINT DEFAULT NULL;
  DECLARE v_principal VARCHAR(255) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_need TINYINT DEFAULT 0;
  DECLARE v_purpose TINYINT DEFAULT NULL;
  DECLARE v_state VARCHAR(8) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_open TINYINT DEFAULT 0;
  DECLARE v_top INT UNSIGNED DEFAULT 0;
  DECLARE v_top_state VARCHAR(8) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_top_version VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_top_lang VARCHAR(8) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_top_sha CHAR(64) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_top_instance CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_top_owner BIGINT UNSIGNED DEFAULT NULL;
  DECLARE v_top_provider VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_top_method VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_top_purpose TINYINT DEFAULT NULL;
  DECLARE v_top_actor VARCHAR(190) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_same_place TINYINT DEFAULT 0;
  DECLARE v_same_choice TINYINT DEFAULT 0;
  DECLARE v_xai TINYINT DEFAULT 0;
  DECLARE v_place TINYINT DEFAULT 0;
  DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_lock=v_lock;
  SET p_new_rev=NULL, p_new_state=NULL;
  IF @@autocommit AND NOT @@in_transaction THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_chat_consent_transaction_required';
  END IF;
  -- 1. Format. A final line feed is refused apart: REGEXP lets $ match before it.
  IF p_account IS NULL OR NOT p_account REGEXP '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
     OR p_enabled IS NULL OR p_enabled NOT IN (0,1) OR p_expected_rev IS NULL
     OR p_version IS NULL OR NOT p_version REGEXP '^[a-z0-9][a-z0-9.-]{0,39}$'
     OR p_lang IS NULL OR NOT p_lang REGEXP '^[a-z]{2,3}(-[A-Z]{2})?$'
     OR p_sha IS NULL OR NOT p_sha REGEXP '^[0-9a-f]{64}$'
     OR (p_purpose IS NOT NULL AND p_purpose NOT IN (0,1))
     OR p_actor IS NULL OR NOT p_actor REGEXP '^(unix:[0-9]{1,10}:|windows:S-1-)[!-~]{1,160}$'
     OR INSTR(CONCAT(p_account,p_version,p_lang,p_sha,p_actor),CHAR(10))>0 THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_chat_consent_invalid';
  END IF;
  -- 2. The account of this generation, not removed.
  SELECT k.generation,k.state INTO v_gen,v_account_state FROM k9_account k WHERE k.account_id=p_account FOR UPDATE;
  IF v_account_state IS NULL OR v_account_state='removed' OR NOT (v_gen<=>p_account_gen) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_chat_consent_account_changed';
  END IF;
  SELECT l.singleton INTO v_lock FROM owner_setup_lock l WHERE l.singleton=1 FOR UPDATE;
  SELECT COUNT(*) INTO v_slot FROM k9_api_slot s WHERE s.account_id=p_account FOR UPDATE;
  -- 3. The owner and the place: k9_api_slot_current, else k9_xai_slot_current with the owner of its agent; the
  -- owner's latest risk decision accepted; the actor is the console principal of that owner on this instance.
  -- SELECT ... LOCK IN SHARE MODE locks only the tables of its own query block and reads the subqueries of the views
  -- (their NOT EXISTS exclusions, the latest risk decision) from the snapshot of the transaction. So the place found
  -- is confirmed by a SET over the same view: InnoDB reads every table of a statement that is not a plain SELECT
  -- with a shared lock, the subqueries included. The views of unit 0095 stay the only definition of the place.
  SELECT s.instance_uuid,s.owner_id,s.provider_key,s.access_method INTO v_instance,v_owner,v_provider,v_method
    FROM k9_api_slot_current s WHERE s.account_id=p_account LOCK IN SHARE MODE;
  IF v_instance IS NULL THEN
    SET v_xai=1;
    SELECT x.instance_uuid,a.owner_person_id,x.provider_key,x.access_method INTO v_instance,v_owner,v_provider,v_method
      FROM k9_xai_slot_current x JOIN agent a ON a.id=x.agent_id WHERE x.account_id=p_account LOCK IN SHARE MODE;
  END IF;
  IF v_xai=0 THEN
    SET v_place=EXISTS(SELECT 1 FROM k9_api_slot_current s WHERE s.account_id=p_account
                         AND BINARY s.instance_uuid=BINARY v_instance AND s.owner_id=v_owner
                         AND BINARY s.provider_key=BINARY v_provider AND BINARY s.access_method=BINARY v_method);
  ELSE
    SET v_place=EXISTS(SELECT 1 FROM k9_xai_slot_current x JOIN agent a ON a.id=x.agent_id
                       WHERE x.account_id=p_account AND BINARY x.instance_uuid=BINARY v_instance
                         AND a.owner_person_id=v_owner AND BINARY x.provider_key=BINARY v_provider
                         AND BINARY x.access_method=BINARY v_method);
  END IF;
  SET v_instance_key=v_instance;
  SELECT d.accepted INTO v_accepted FROM risk_owner_decision d
   WHERE d.instance_id=v_instance_key AND d.owner_id=v_owner ORDER BY d.seq DESC LIMIT 1 LOCK IN SHARE MODE;
  SELECT b.principal INTO v_principal FROM risk_console_binding b
   WHERE b.instance_id=v_instance_key AND b.owner_id=v_owner LOCK IN SHARE MODE;
  IF v_instance IS NULL OR NOT (v_place<=>1) OR NOT (v_accepted<=>1) OR v_principal IS NULL
     OR NOT (BINARY v_principal<=>BINARY p_actor) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_chat_consent_not_owner';
  END IF;
  -- 4. The purpose as compared and written (Z4).
  SET v_need=k9_chat_consent_purpose_needed(v_method);
  SET v_purpose=IF(p_enabled=1 AND v_need=1,p_purpose,NULL);
  SET v_state=IF(p_enabled=1,'granted','revoked');
  -- The account's highest revision, locked with the gap above it, then the wording of the call.
  SELECT c.revision,c.state,c.consent_version,c.consent_lang,c.consent_sha256,c.instance_uuid,c.owner_id,
         c.provider_key,c.access_method,c.business_purpose_confirmed,c.actor
    INTO v_top,v_top_state,v_top_version,v_top_lang,v_top_sha,v_top_instance,v_top_owner,v_top_provider,
         v_top_method,v_top_purpose,v_top_actor
    FROM owner_api_chat_consent c WHERE c.account_id=p_account ORDER BY c.revision DESC LIMIT 1 FOR UPDATE;
  IF p_enabled=1 THEN
    SELECT 1 INTO v_open FROM api_chat_consent_wording w
     WHERE w.access_method=v_method AND w.consent_version=p_version AND w.consent_lang=p_lang
       AND BINARY w.access_method=BINARY v_method AND BINARY w.consent_version=BINARY p_version
       AND BINARY w.consent_lang=BINARY p_lang AND BINARY w.consent_sha256=BINARY p_sha
       AND w.valid_from<=UTC_TIMESTAMP(3) AND w.valid_to IS NULL LOCK IN SHARE MODE;
  END IF;
  -- 5. Enabling needs the open wording and, for a method with a purpose, its confirmation (Z12: on every call, also
  -- on a retry). Disabling checks the wording only for its form: a revocation never fails on an old text.
  IF p_enabled=1 AND NOT (v_open<=>1) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_chat_consent_wording_stale';
  END IF;
  IF p_enabled=1 AND v_need=1 AND NOT (v_purpose<=>1) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_chat_consent_purpose_required';
  END IF;
  SET v_same_place=(BINARY v_top_instance<=>BINARY v_instance AND v_top_owner<=>v_owner
                    AND BINARY v_top_provider<=>BINARY v_provider AND BINARY v_top_method<=>BINARY v_method);
  SET v_same_choice=(v_top_state<=>v_state AND BINARY v_top_version<=>BINARY p_version
                     AND BINARY v_top_lang<=>BINARY p_lang AND BINARY v_top_sha<=>BINARY p_sha);
  IF v_top>p_expected_rev THEN
    -- 6. A retry (Z3): the revision expected_rev+1 answers only while it is the highest and it is this very call.
    IF NOT (v_top=p_expected_rev+1 AND v_same_choice AND v_top_purpose<=>v_purpose
            AND BINARY v_top_actor<=>BINARY p_actor) THEN
      SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_chat_consent_revision_stale';
    END IF;
  ELSEIF v_top<>p_expected_rev THEN
    -- 7. CAS.
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_chat_consent_revision_stale';
  ELSEIF v_top=0 OR NOT (v_same_choice AND v_same_place) THEN
    -- 8. A new revision for a change of state, wording or place.
    INSERT INTO owner_api_chat_consent(instance_uuid,owner_id,account_id,provider_key,access_method,revision,state,
     consent_version,consent_lang,consent_sha256,business_purpose_confirmed,actor,decided_at)
    VALUES(v_instance,v_owner,p_account,v_provider,v_method,p_expected_rev+1,v_state,p_version,p_lang,p_sha,v_purpose,
     p_actor,UTC_TIMESTAMP(3));
    SET p_new_rev=p_expected_rev+1, p_new_state=v_state;
  END IF;
  IF p_new_rev IS NULL THEN
    -- 9. An answer without a write (step 6 or 8): granted only while it is effective (Z12), the highest revision
    -- granted with the open wording of this call (step 5) for the current place.
    IF v_top_state='granted' AND NOT v_same_place THEN
      SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_chat_consent_revision_stale';
    END IF;
    SET p_new_rev=v_top, p_new_state=v_top_state;
  END IF;
END//

-- Contract 2001341 point 8.3 (O2): the system revocation of the account's chat consent, by k9_api_slot_release of
-- unit 0095 ('release', in its transaction) and by the broker when it removes an account ('remove', also on a retry
-- without the release). A granted highest revision gets a revoked one with its wording and place, actor
-- nexus-k9:<reason>, no purpose; otherwise nothing is written and the highest revision (0 without one) answers. Neither
-- the owner nor the wording is checked: a revocation always passes. Locks as k9_chat_consent_write.
CREATE OR REPLACE PROCEDURE k9_chat_consent_revoke(
 IN p_account CHAR(36) CHARACTER SET ascii COLLATE ascii_bin, IN p_reason VARCHAR(16) CHARACTER SET ascii COLLATE ascii_bin,
 OUT p_new_rev INT UNSIGNED)
MODIFIES SQL DATA SQL SECURITY DEFINER
BEGIN
  DECLARE v_gen INT UNSIGNED DEFAULT NULL;
  DECLARE v_lock TINYINT DEFAULT NULL;
  DECLARE v_slot BIGINT DEFAULT NULL;
  DECLARE v_top INT UNSIGNED DEFAULT 0;
  DECLARE v_top_state VARCHAR(8) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_top_version VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_top_lang VARCHAR(8) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_top_sha CHAR(64) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_top_instance CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_top_owner BIGINT UNSIGNED DEFAULT NULL;
  DECLARE v_top_provider VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_top_method VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_lock=v_lock;
  SET p_new_rev=NULL;
  IF @@autocommit AND NOT @@in_transaction THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_chat_consent_transaction_required';
  END IF;
  IF p_account IS NULL OR NOT p_account REGEXP '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
     OR p_reason IS NULL OR p_reason NOT IN ('release','remove') THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_chat_consent_invalid';
  END IF;
  SELECT k.generation INTO v_gen FROM k9_account k WHERE k.account_id=p_account FOR UPDATE;
  SELECT l.singleton INTO v_lock FROM owner_setup_lock l WHERE l.singleton=1 FOR UPDATE;
  SELECT COUNT(*) INTO v_slot FROM k9_api_slot s WHERE s.account_id=p_account FOR UPDATE;
  SELECT c.revision,c.state,c.consent_version,c.consent_lang,c.consent_sha256,c.instance_uuid,c.owner_id,
         c.provider_key,c.access_method
    INTO v_top,v_top_state,v_top_version,v_top_lang,v_top_sha,v_top_instance,v_top_owner,v_top_provider,v_top_method
    FROM owner_api_chat_consent c WHERE c.account_id=p_account ORDER BY c.revision DESC LIMIT 1 FOR UPDATE;
  IF v_top_state<=>'granted' THEN
    INSERT INTO owner_api_chat_consent(instance_uuid,owner_id,account_id,provider_key,access_method,revision,state,
     consent_version,consent_lang,consent_sha256,business_purpose_confirmed,actor,decided_at)
    VALUES(v_top_instance,v_top_owner,p_account,v_top_provider,v_top_method,v_top+1,'revoked',v_top_version,
     v_top_lang,v_top_sha,NULL,CONCAT('nexus-k9:',p_reason),UTC_TIMESTAMP(3));
    SET p_new_rev=v_top+1;
  ELSE
    SET p_new_rev=v_top;
  END IF;
END//
DELIMITER ;
GRANT EXECUTE ON FUNCTION nexus.k9_chat_work_gate TO nexus_k9;
GRANT EXECUTE ON PROCEDURE nexus.k9_chat_work_admit TO nexus_k9;
-- Contract 2001341 point 8.4: the console card's view of the chat consent, one row per account with a current API
-- place (k9_api_slot_current, or k9_xai_slot_current with the owner of its agent: the rows of owner_k9_api_slots),
-- for the owner of the instance only, as those views. revision: the highest one, 0 without any. enabled: 1 only when
-- the highest revision is granted, matches the place (instance, owner, provider, method) and its wording is open.
-- wording_current: for a granted revision that matches the place, 1 when its wording is open and 0 when it was
-- replaced (the card asks again); otherwise NULL. So enabled=1 exactly when wording_current=1.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_api_chat_consent_state AS
SELECT s.account_id,s.provider_key,s.access_method,COALESCE(c.revision,0) AS revision,
       IF(c.state<=>'granted' AND BINARY c.instance_uuid=BINARY s.instance_uuid AND c.owner_id=s.owner_id
          AND BINARY c.provider_key=BINARY s.provider_key AND BINARY c.access_method=BINARY s.access_method
          AND k9_chat_wording_current(c.access_method,c.consent_version,c.consent_lang,c.consent_sha256)=1,1,0)
         AS enabled,
       c.consent_version,
       IF(c.state<=>'granted' AND BINARY c.instance_uuid=BINARY s.instance_uuid AND c.owner_id=s.owner_id
          AND BINARY c.provider_key=BINARY s.provider_key AND BINARY c.access_method=BINARY s.access_method,
          k9_chat_wording_current(c.access_method,c.consent_version,c.consent_lang,c.consent_sha256),NULL)
         AS wording_current
FROM (SELECT p.account_id,p.instance_uuid,p.owner_id,p.provider_key,p.access_method FROM k9_api_slot_current p
      UNION
      SELECT x.account_id,x.instance_uuid,a.owner_person_id,x.provider_key,x.access_method
        FROM k9_xai_slot_current x JOIN agent a ON a.id=x.agent_id) s
LEFT JOIN owner_api_chat_consent c ON c.account_id=s.account_id
 AND c.revision=(SELECT MAX(m.revision) FROM owner_api_chat_consent m WHERE m.account_id=s.account_id);

-- Contract 2001341 Z13 (O1a): the open chat consent wordings with their text for the console card, which shows the
-- text from here, computes its SHA-256 itself and sends nothing on a mismatch.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_api_chat_wording_current AS
SELECT w.access_method,w.consent_version,w.consent_lang,w.consent_sha256,w.consent_text
FROM api_chat_consent_wording w WHERE w.valid_from<=UTC_TIMESTAMP(3) AND w.valid_to IS NULL;
GRANT SELECT ON nexus.owner_api_chat_consent_state TO nexus_owner_console;
GRANT SELECT ON nexus.owner_api_chat_wording_current TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.k9_chat_consent_revoke TO nexus_k9;
INSERT INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id)
SELECT 'k9_chat_target','','T3','audit_chain','K9 chat selection of one owner message and recipient agent: target, consent revision, state and times. No prompt, answer or credential.','0097'
WHERE NOT EXISTS (SELECT 1 FROM data_class WHERE table_name='k9_chat_target' AND column_name='');
