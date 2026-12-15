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
-- Contents: the selection table and its journal, the consent read, the broker gate, the owner's consent write, the
-- system revocation, the card views, the selection at the owner's message (a trigger on owner_message_recipient), the
-- claim, finish, pending and sweep of the console's dispatcher, the chat history and the console membership of a
-- provider whose chat the owner enabled (the view of unit 0087 with one more branch). The provider's answer is kept
-- only in its selection for the owner's history; the journal and the audit never hold a prompt or an answer (P4).
-- Freshness of the decision (contract 2001341 point 5a): the broker's transaction has read the account and its scope
-- before the gate, so the gate reads what decides with locking reads and holds it to the commit: the selection
-- (exclusive at the admission, which marks it; shared at the lease), the owner's rule (the merged view of unit 0096),
-- the account's highest chat consent revision with the gap above it (a new revision waits) and its open wording. A
-- revocation, a new grant, a closed wording or a withdrawn rule committed after an earlier consistent read of the same
-- transaction is seen; one attempted later waits for the commit. The place (the views of unit 0095) is read as in
-- k9_chat_consent_revision. No change of the isolation level, no new grant.
-- Lock order of the gate: the readiness rows of the rule (the broker reads unit 0096 with a lock before it calls the
-- gate, which reads them again), the selection, the consent, the wording. The gate never locks the account or binding
-- rows: the K9 writers lock those first and the readiness rows after them (k9_readiness_report), so a lock on them
-- after the readiness rows could deadlock. The claim and the finish of the console's dispatcher (2001471 v2 point 6)
-- lock the selection, the account (shared; the first row every K9 writer locks), the consent, the wording and the
-- rule's readiness rows (shared, compatible with the gate's); the place is a consistent read after the account's lock.
-- The selection at the owner's message locks nothing it reads (k9_chat_select). The sweep locks only selections and
-- skips locked ones. A lock wait or a deadlock is no answer of the gate or the claim: the caller ends the call as
-- unavailable, not as api_not_allowed.
USE nexus;

CREATE TABLE IF NOT EXISTS k9_chat_target (
 id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY CHECK(id REGEXP '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'),
 message_id BIGINT UNSIGNED NOT NULL REFERENCES owner_message(id),
 provider_id BIGINT UNSIGNED NOT NULL REFERENCES provider(id),
 -- No foreign key on the agent, seat or account (K9's S2 to contract v4): the selection is inserted by a trigger
 -- while owner_store_message holds owner_setup_lock, and the check of such a key would take a shared lock on a row
 -- that the K9 writers lock before owner_setup_lock (k9_account). Those rows are never deleted (No-Delete) and the
 -- claim checks the account, the place and the consent again with locks.
 agent_id BIGINT UNSIGNED NULL,
 seat_id BIGINT UNSIGNED NULL,
 connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL,
 connection_generation BIGINT UNSIGNED NULL,
 account_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL,
 account_generation INT UNSIGNED NULL,
 method VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL,
 model VARCHAR(120) CHARACTER SET ascii COLLATE ascii_bin NULL,
 model_revision INT UNSIGNED NULL,
 consent_version VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin NULL,
 consent_revision INT UNSIGNED NULL CHECK(consent_revision IS NULL OR consent_revision>=1),
 state ENUM('reserved','denied','calling','answered','failed','unknown','discarded_after_revoke') NOT NULL,
 code VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin NULL CHECK(code IS NULL OR code REGEXP '^[a-z][a-z0-9_]{0,39}$'),
 reserved_at DATETIME(3) NOT NULL DEFAULT UTC_TIMESTAMP(3),
 claimed_at DATETIME(3) NULL,
 work_admitted_at DATETIME(3) NULL,
 finished_at DATETIME(3) NULL,
 answer TEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NULL,
 answered_at DATETIME(6) NULL,
 -- One selection per owner message and recipient provider, the key of owner_message_recipient (K9's S5).
 UNIQUE KEY k9_chat_target_recipient (message_id,provider_id),
 KEY k9_chat_target_pending (state,reserved_at,id),
 KEY k9_chat_target_calling (state,claimed_at,id),
 KEY k9_chat_target_account (account_id,state),
 -- Only a denied selection may lack its target; every other one names it in full, with the consent revision and the
 -- model revision it was selected with: the claim and every later step bind those numbers, never only the wording
 -- or the model's text.
 CONSTRAINT k9_chat_target_complete CHECK(state='denied' OR (agent_id IS NOT NULL AND seat_id IS NOT NULL
   AND connection_id IS NOT NULL AND connection_generation IS NOT NULL AND account_id IS NOT NULL
   AND account_generation IS NOT NULL AND method IS NOT NULL AND model IS NOT NULL AND model_revision IS NOT NULL
   AND consent_version IS NOT NULL AND consent_revision IS NOT NULL)),
 -- A claimed selection carries its claim time (an expired reservation was never claimed); a work admission needs a
 -- claim. A code exactly on denied, failed and unknown; an answer exactly on answered.
 CONSTRAINT k9_chat_target_claimed CHECK(state IN ('reserved','denied') OR claimed_at IS NOT NULL
   OR (state='failed' AND code<=>'selection_expired')),
 CONSTRAINT k9_chat_target_admitted CHECK(work_admitted_at IS NULL OR claimed_at IS NOT NULL),
 CONSTRAINT k9_chat_target_coded CHECK((state IN ('denied','failed','unknown'))=(code IS NOT NULL)),
 CONSTRAINT k9_chat_target_answer CHECK((state='answered')=(answer IS NOT NULL)
   AND (answer IS NULL)=(answered_at IS NULL))
) ENGINE=InnoDB;

-- The journal of 2001471 v2 point 5: one row per real transition of a selection and operation, never on a repeat
-- (a duplicate is an error, 1062). request_id only binds the row to the audit; nothing is decided from it.
CREATE TABLE IF NOT EXISTS k9_chat_event (
 id BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
 selection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES k9_chat_target(id),
 op ENUM('select','claim','admit','finish','sweep') CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 from_state ENUM('reserved','denied','calling','answered','failed','unknown','discarded_after_revoke')
   CHARACTER SET ascii COLLATE ascii_bin NULL,
 to_state ENUM('reserved','denied','calling','answered','failed','unknown','discarded_after_revoke')
   CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 code VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin NULL,
 request_id VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NULL,
 happened_at DATETIME(6) NOT NULL DEFAULT UTC_TIMESTAMP(6),
 UNIQUE KEY k9_chat_event_once (selection_id,op)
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
    IF p_ok THEN
      INSERT INTO k9_chat_event(selection_id,op,from_state,to_state,code,request_id)
      VALUES(p_sel,'admit','calling','calling',NULL,LEFT(@nexus_request_id,64));
    END IF;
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
SELECT 'k9_chat_target','','T3','audit_chain','K9 chat selection of one owner message and recipient provider: target, consent and model revisions, state, times and the provider answer shown in the owner history. No prompt or credential.','0097'
WHERE NOT EXISTS (SELECT 1 FROM data_class WHERE table_name='k9_chat_target' AND column_name='');
INSERT INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id)
SELECT 'k9_chat_event','','T3','audit_chain','K9 chat journal: one row per transition of a selection (operation, states, code, request id). No prompt, answer or credential.','0097'
WHERE NOT EXISTS (SELECT 1 FROM data_class WHERE table_name='k9_chat_event' AND column_name='');

-- The chat flow: contract 2001341 v4 points 5, 5.1, 5.1a, 5.1b and 5.5, the shapes of 2001471 v2 and K9's S1-S9.
DELIMITER //
-- The text rule of the dispatcher's _text (bridge_link.REPLY_MAX 12000): not NULL, at most 12000 characters without
-- trimming, no NUL, and at least one character outside the white space of Python's str.isspace (U+0009-000D,
-- U+001C-0020, U+0085, U+00A0, U+1680, U+2000-200A, U+2028, U+2029, U+202F, U+205F, U+3000), never TRIM. The class is
-- built from CHAR(... USING utf8mb4) byte sequences, so it does not depend on NO_BACKSLASH_ESCAPES. Reads no table.
CREATE OR REPLACE FUNCTION k9_chat_text_valid(p_text MEDIUMTEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_bin)
RETURNS TINYINT(1) DETERMINISTIC NO SQL SQL SECURITY DEFINER
RETURN p_text IS NOT NULL AND CHAR_LENGTH(p_text)<=12000
   AND LOCATE(CHAR(0 USING utf8mb4) COLLATE utf8mb4_bin,p_text)=0
   AND p_text REGEXP (CONCAT('[^',CHAR(9 USING utf8mb4),'-',CHAR(13 USING utf8mb4),CHAR(28 USING utf8mb4),'-',
       CHAR(32 USING utf8mb4),CHAR(0xC285 USING utf8mb4),CHAR(0xC2A0 USING utf8mb4),CHAR(0xE19A80 USING utf8mb4),
       CHAR(0xE28080 USING utf8mb4),'-',CHAR(0xE2808A USING utf8mb4),CHAR(0xE280A8 USING utf8mb4),
       CHAR(0xE280A9 USING utf8mb4),CHAR(0xE280AF USING utf8mb4),CHAR(0xE2819F USING utf8mb4),
       CHAR(0xE38080 USING utf8mb4),']') COLLATE utf8mb4_bin)//

-- K9's S1-S6: the selection of one owner message for one recipient provider. Only the trigger k9_chat_capture calls
-- it (no grant). It runs inside owner_store_message, which already holds owner_setup_lock, so it must wait for no row
-- that a K9 writer locks before owner_setup_lock (k9_account in k9_api_slot_bind, k9_api_slot_release,
-- k9_chat_consent_write and k9_chat_consent_revoke). Therefore: every read is a plain SELECT ... INTO, a consistent
-- read under REPEATABLE READ with the binary log off or in ROW format (IF (SELECT ...), SET v=(SELECT ...) and
-- INSERT ... SELECT would read with shared locks in a trigger, and so would every read with the binary log in MIXED
-- or STATEMENT format); no function that reads a table is called; only new rows of k9_chat_target and k9_chat_event
-- are written, whose foreign keys name only the owner message (locked by this transaction) and the provider. The
-- decision is provisional: k9_chat_claim checks everything again with locks after the commit. No transaction
-- statement and no result set (it runs in a trigger: MariaDB 1422 and 1415).
CREATE OR REPLACE PROCEDURE k9_chat_select(
 IN p_message BIGINT UNSIGNED, IN p_provider BIGINT UNSIGNED,
 IN p_model VARCHAR(120) CHARACTER SET ascii COLLATE ascii_bin, IN p_model_bad TINYINT(1),
 OUT p_selection CHAR(36) CHARACTER SET ascii COLLATE ascii_bin,
 OUT p_state VARCHAR(24) CHARACTER SET ascii COLLATE ascii_bin,
 OUT p_code VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin)
MODIFIES SQL DATA SQL SECURITY DEFINER
sel: BEGIN
  DECLARE v_thread INT UNSIGNED DEFAULT NULL;
  DECLARE v_draft BIGINT UNSIGNED DEFAULT NULL;
  DECLARE v_rid_ok TINYINT(1) DEFAULT NULL;
  DECLARE v_body MEDIUMTEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_bin DEFAULT NULL;
  DECLARE v_owner BIGINT UNSIGNED DEFAULT NULL;
  DECLARE v_first TINYINT(1) DEFAULT NULL;
  DECLARE v_pkey VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_instance CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_routes INT DEFAULT 0;
  DECLARE v_other INT DEFAULT 0;
  DECLARE v_n INT DEFAULT 0;
  DECLARE v_account CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_rev INT UNSIGNED DEFAULT NULL;
  DECLARE v_cstate VARCHAR(16) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_method VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_cversion VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_clang VARCHAR(8) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_csha CHAR(64) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_agen INT UNSIGNED DEFAULT NULL;
  DECLARE v_amodel VARCHAR(120) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_mrev INT UNSIGNED DEFAULT NULL;
  DECLARE v_alive TINYINT(1) DEFAULT NULL;
  DECLARE v_amethod VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_model VARCHAR(120) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_agent BIGINT UNSIGNED DEFAULT NULL;
  DECLARE v_seat BIGINT UNSIGNED DEFAULT NULL;
  DECLARE v_cid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_cgen BIGINT UNSIGNED DEFAULT NULL;
  DECLARE v_sgen INT UNSIGNED DEFAULT NULL;
  DECLARE v_allowed TINYINT(1) DEFAULT NULL;
  DECLARE v_code VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_sel CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_n=v_n;
  SET p_selection=NULL, p_state=NULL, p_code=NULL;
  SELECT m.thread_id,m.draft_provider_id,BINARY m.request_id=BINARY @nexus_k9_request,m.body
    INTO v_thread,v_draft,v_rid_ok,v_body FROM owner_message m WHERE m.id=p_message;
  SELECT t.owner_id,t.thread_key='first' AND t.project_id IS NULL INTO v_owner,v_first
    FROM owner_thread t WHERE t.id=v_thread;
  -- Contract v4 point 5.1: only this request of the console, never a draft; the first thread only (K9's S8).
  IF NOT (v_rid_ok<=>1) OR v_draft IS NOT NULL OR NOT (v_first<=>1) THEN
    LEAVE sel;
  END IF;
  SELECT p.provider_key INTO v_pkey FROM provider p WHERE p.id=p_provider;
  SELECT i.instance_uuid INTO v_instance FROM instance_identity i WHERE i.singleton=1;
  -- The route is on when the highest chat consent revision of an account of this owner, instance and provider is
  -- granted (K9's S3). Its wording and place are checked below: a replaced wording gives consent_missing, not silence.
  -- Two such accounts: account_ambiguous (contract v5); nobody else delivers the message, so it is not route_conflict.
  SELECT COUNT(*),MIN(c.account_id) INTO v_routes,v_account FROM owner_api_chat_consent c
   WHERE c.owner_id=v_owner AND BINARY c.provider_key=BINARY v_pkey AND BINARY c.instance_uuid=BINARY v_instance
     AND c.state='granted'
     AND c.revision=(SELECT MAX(r.revision) FROM owner_api_chat_consent r WHERE r.account_id=c.account_id);
  IF NOT (v_routes>=1) THEN
    LEAVE sel;
  END IF;
  SET v_sel=UUID();
  IF v_routes>1 THEN
    SET v_code='account_ambiguous', v_account=NULL;
  END IF;
  -- K9's S4: one route per recipient. Another route of the same message and provider makes this one route_conflict,
  -- whatever the order of the triggers (the claim looks again after the commit).
  IF v_code IS NULL THEN
    SELECT (SELECT COUNT(*) FROM manager_pair_target x WHERE x.message_id=p_message AND x.provider_id=p_provider)
          +(SELECT COUNT(*) FROM bridge_owner_input x WHERE x.message_id=p_message AND x.provider_id=p_provider)
          +(SELECT COUNT(*) FROM p4_owner_chat_intake x WHERE x.message_id=p_message AND x.provider_id=p_provider)
          +(SELECT COUNT(*) FROM bridge_grok_delivery d JOIN bridge_grok_launch a ON a.connection_id=d.connection_id
             AND a.thread_id=v_thread AND a.provider_id=p_provider WHERE d.message_id=p_message)
      INTO v_other;
    IF v_other>0 THEN
      SET v_code='route_conflict';
    END IF;
  END IF;
  IF v_code IS NULL THEN
    SELECT c.revision,c.state,c.access_method,c.consent_version,c.consent_lang,c.consent_sha256
      INTO v_rev,v_cstate,v_method,v_cversion,v_clang,v_csha
      FROM owner_api_chat_consent c WHERE c.account_id=v_account ORDER BY c.revision DESC LIMIT 1;
    SELECT k.generation,k.model,k.model_revision,k.state<>'removed' AND k.removed_at IS NULL,k.access_method
      INTO v_agen,v_amodel,v_mrev,v_alive,v_amethod FROM k9_account k WHERE k.account_id=v_account;
    IF NOT k9_chat_text_valid(v_body) THEN
      SET v_code='body_invalid';
    ELSEIF p_model_bad<=>1 THEN
      SET v_code='model_invalid';
    END IF;
  END IF;
  -- Contract v4 point 5.1: the owner's model of this message, else the account's; k9_protocol.MODEL.
  IF v_code IS NULL THEN
    SET v_model=COALESCE(p_model,v_amodel);
    IF v_model IS NULL OR NOT (BINARY v_model REGEXP '^[A-Za-z0-9._:/@-]{1,120}$') THEN
      SET v_code='model_invalid';
    END IF;
  END IF;
  IF v_code IS NULL AND NOT (v_alive<=>1 AND BINARY v_amethod<=>BINARY v_method) THEN
    SET v_code='slot_inactive';
  END IF;
  IF v_code IS NULL AND NOT (v_pkey<=>'grok' AND v_method<=>'xai_vault_api') THEN
    SELECT COUNT(*),MIN(s.agent_id),MIN(s.seat_id),MIN(s.connection_id),MIN(s.connection_generation),
           MIN(s.account_generation)
      INTO v_n,v_agent,v_seat,v_cid,v_cgen,v_sgen
      FROM k9_api_slot_current s WHERE s.account_id=v_account AND BINARY s.instance_uuid=BINARY v_instance
       AND s.owner_id=v_owner AND BINARY s.provider_key=BINARY v_pkey AND BINARY s.access_method=BINARY v_method;
    IF NOT (v_n=1 AND v_sgen<=>v_agen) THEN
      SET v_code='slot_inactive';
    END IF;
  ELSEIF v_code IS NULL THEN
    -- xAI (unit 0077): no target, no connection; the place also binds the consent's actor to the owner.
    SELECT COUNT(*) INTO v_n FROM xai_k9_account_target x WHERE x.account_id=v_account;
    IF v_n<>1 THEN
      SET v_code='xai_target_missing';
    ELSE
      SELECT COUNT(*),MIN(x.agent_id),MIN(x.connection_id),MIN(x.connection_generation),MIN(x.account_generation)
        INTO v_n,v_agent,v_cid,v_cgen,v_sgen
        FROM k9_xai_slot_current x JOIN agent a ON a.id=x.agent_id
       WHERE x.account_id=v_account AND BINARY x.instance_uuid=BINARY v_instance AND a.owner_person_id=v_owner
         AND BINARY x.provider_key=BINARY v_pkey AND BINARY x.access_method=BINARY v_method;
      SELECT c.seat_id INTO v_seat FROM readiness_connection c WHERE c.connection_id=v_cid AND c.generation=v_cgen;
      IF NOT (v_n=1 AND v_sgen<=>v_agen AND v_seat IS NOT NULL) THEN
        SET v_code='identity_mismatch';
      END IF;
    END IF;
  END IF;
  IF v_code IS NULL THEN
    SELECT COUNT(*) INTO v_n FROM api_chat_consent_wording w
     WHERE BINARY w.access_method=BINARY v_method AND BINARY w.consent_version=BINARY v_cversion
       AND BINARY w.consent_lang=BINARY v_clang AND BINARY w.consent_sha256=BINARY v_csha
       AND w.valid_from<=UTC_TIMESTAMP(3) AND w.valid_to IS NULL;
    IF NOT (v_n=1 AND v_cstate<=>'granted' AND v_rev>=1) THEN
      SET v_code='consent_missing';
    END IF;
  END IF;
  IF v_code IS NULL THEN
    SELECT MAX(r.api_allowed) INTO v_allowed FROM k9_work_api_rule r WHERE r.connection_id=v_cid;
    IF NOT (v_allowed<=>1) THEN
      SET v_code='api_not_allowed';
    END IF;
  END IF;
  IF v_code IS NULL THEN
    INSERT INTO k9_chat_target(id,message_id,provider_id,agent_id,seat_id,connection_id,connection_generation,
      account_id,account_generation,method,model,model_revision,consent_version,consent_revision,state)
    VALUES(v_sel,p_message,p_provider,v_agent,v_seat,v_cid,v_cgen,v_account,v_agen,v_method,v_model,v_mrev,
      v_cversion,v_rev,'reserved');
    SET p_state='reserved';
  ELSE
    INSERT INTO k9_chat_target(id,message_id,provider_id,agent_id,account_id,state,code)
    VALUES(v_sel,p_message,p_provider,v_agent,v_account,'denied',v_code);
    SET p_state='denied', p_code=v_code;
  END IF;
  INSERT INTO k9_chat_event(selection_id,op,from_state,to_state,code,request_id)
  VALUES(v_sel,'select',NULL,p_state,p_code,LEFT(@nexus_request_id,64));
  SET p_selection=v_sel;
END//

-- K9's S5: the selection that failed with an error. Only the trigger's handler calls it (no grant). If even this row
-- cannot be written (it exists already, or anything else), its error ends the owner's message: owner_store_message
-- rolls back, never a silent loss.
CREATE OR REPLACE PROCEDURE k9_chat_select_deny(IN p_message BIGINT UNSIGNED, IN p_provider BIGINT UNSIGNED)
MODIFIES SQL DATA SQL SECURITY DEFINER
BEGIN
  DECLARE v_sel CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT UUID();
  INSERT INTO k9_chat_target(id,message_id,provider_id,state,code)
  VALUES(v_sel,p_message,p_provider,'denied','select_failed');
  INSERT INTO k9_chat_event(selection_id,op,from_state,to_state,code,request_id)
  VALUES(v_sel,'select',NULL,'denied','select_failed',LEFT(@nexus_request_id,64));
END//

-- Contract v4 point 5.1 and K9's S4: the console sets @nexus_k9_request (the request id of this post) and
-- @nexus_k9_model (the owner's model or NULL) before it calls the post and clears both in its finally. Created
-- without FOLLOWS: at the creation of this unit it is the last trigger of owner_message_recipient, but nothing relies
-- on the order (the selection and the claim look at every other route of the message and provider). A repeated post
-- with the same request id inserts no recipient, so it selects nothing again.
CREATE OR REPLACE TRIGGER k9_chat_capture AFTER INSERT ON owner_message_recipient FOR EACH ROW
capture: BEGIN
  DECLARE v_model VARCHAR(120) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_model_bad TINYINT(1) DEFAULT 0;
  DECLARE v_sel CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_state VARCHAR(24) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_code VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  -- A transaction the engine already rolled back cannot be reported as saved.
  DECLARE EXIT HANDLER FOR 1213,1205,1317,1927,1969,SQLSTATE '40001' RESIGNAL;
  -- Any other error of the selection ends as denied/select_failed (never the empty handler of a bridge).
  DECLARE EXIT HANDLER FOR SQLEXCEPTION CALL k9_chat_select_deny(NEW.message_id,NEW.provider_id);
  IF @nexus_k9_request IS NULL OR NOT (@nexus_origin <=> 'console') THEN
    LEAVE capture;
  END IF;
  IF @nexus_k9_model IS NOT NULL THEN
    IF BINARY @nexus_k9_model REGEXP '^[A-Za-z0-9._:/@-]{1,120}$' THEN
      SET v_model=@nexus_k9_model;
    ELSE
      SET v_model_bad=1;
    END IF;
  END IF;
  CALL k9_chat_select(NEW.message_id,NEW.provider_id,v_model,v_model_bad,v_sel,v_state,v_code);
END//

-- 2001471 v2 point 2 steps 3a to 9 and point 3: the first unmet condition of contract point 2 for a selection, or NULL.
-- Called through SELECT ... INTO by the claim and the finish, which hold the selection exclusively. Lock order of
-- point 6: the account (shared), the place of unit 0095 (shared), the xAI target, the consent and its wording
-- (k9_chat_consent_held), the rule of unit 0096 (shared). p_claim=1 adds the attachments (v4 point 5.1b), the other
-- routes (K9's S4) and the model revision (requirement 4); the finish checks neither again. No grant.
CREATE OR REPLACE FUNCTION k9_chat_bound_code(
 p_message BIGINT UNSIGNED, p_provider BIGINT UNSIGNED, p_thread INT UNSIGNED,
 p_account CHAR(36) CHARACTER SET ascii COLLATE ascii_bin, p_agen INT UNSIGNED, p_mrev INT UNSIGNED,
 p_cid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin, p_cgen BIGINT UNSIGNED,
 p_method VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin, p_rev INT UNSIGNED, p_claim TINYINT(1))
RETURNS VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin READS SQL DATA SQL SECURITY DEFINER
BEGIN
  DECLARE v_n INT DEFAULT 0;
  DECLARE v_gen INT UNSIGNED DEFAULT NULL;
  DECLARE v_mrev INT UNSIGNED DEFAULT NULL;
  DECLARE v_alive TINYINT(1) DEFAULT NULL;
  DECLARE v_pkey VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_allowed TINYINT(1) DEFAULT NULL;
  DECLARE v_held TINYINT(1) DEFAULT NULL;
  DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_n=v_n;
  IF p_claim<=>1 THEN
    SELECT COUNT(*) INTO v_n FROM owner_message_upload u WHERE u.message_id=p_message;
    IF v_n>0 THEN
      RETURN 'attachments_unsupported';
    END IF;
    SELECT (SELECT COUNT(*) FROM manager_pair_target x WHERE x.message_id=p_message AND x.provider_id=p_provider)
          +(SELECT COUNT(*) FROM bridge_owner_input x WHERE x.message_id=p_message AND x.provider_id=p_provider)
          +(SELECT COUNT(*) FROM p4_owner_chat_intake x WHERE x.message_id=p_message AND x.provider_id=p_provider)
          +(SELECT COUNT(*) FROM bridge_grok_delivery d JOIN bridge_grok_launch a ON a.connection_id=d.connection_id
             AND a.thread_id=p_thread AND a.provider_id=p_provider WHERE d.message_id=p_message)
      INTO v_n;
    IF v_n>0 THEN
      RETURN 'route_conflict';
    END IF;
  END IF;
  SELECT k.generation,k.model_revision,k.state<>'removed' AND k.removed_at IS NULL INTO v_gen,v_mrev,v_alive
    FROM k9_account k WHERE k.account_id=p_account LOCK IN SHARE MODE;
  IF NOT (v_alive<=>1 AND v_gen<=>p_agen) THEN
    RETURN 'generation_changed';
  END IF;
  IF p_claim<=>1 AND NOT (v_mrev<=>p_mrev) THEN
    RETURN 'generation_changed';
  END IF;
  SELECT p.provider_key INTO v_pkey FROM provider p WHERE p.id=p_provider;
  -- The place is read as in k9_chat_consent_revision (a consistent read, taken after the account's shared lock: every
  -- writer of a place locks the account first); the broker's gate reads it again at the admission and the lease.
  IF NOT (v_pkey<=>'grok' AND p_method<=>'xai_vault_api') THEN
    SELECT COUNT(*) INTO v_n FROM k9_api_slot_current s
     WHERE s.account_id=p_account AND s.connection_id=p_cid AND s.connection_generation=p_cgen
       AND s.account_generation=p_agen AND BINARY s.access_method=BINARY p_method;
    IF v_n<>1 THEN
      RETURN 'slot_inactive';
    END IF;
  ELSE
    SELECT COUNT(*) INTO v_n FROM xai_k9_account_target x
     WHERE x.account_id=p_account AND x.connection_id=p_cid AND x.generation=p_cgen;
    IF v_n<>1 THEN
      RETURN 'xai_target_missing';
    END IF;
    SELECT COUNT(*) INTO v_n FROM k9_xai_slot_current x
     WHERE x.account_id=p_account AND x.connection_id=p_cid AND x.connection_generation=p_cgen
       AND x.account_generation=p_agen AND BINARY x.access_method=BINARY p_method;
    IF v_n<>1 THEN
      RETURN 'identity_mismatch';
    END IF;
  END IF;
  SELECT k9_chat_consent_held(p_account,p_rev) INTO v_held;
  IF NOT (v_held<=>1) THEN
    RETURN 'consent_missing';
  END IF;
  SELECT r.api_allowed INTO v_allowed FROM k9_work_api_rule r WHERE r.connection_id=p_cid LOCK IN SHARE MODE;
  IF NOT (v_allowed<=>1) THEN
    RETURN 'api_not_allowed';
  END IF;
  RETURN NULL;
END//

-- 2001471 v2 point 1: the live reservations, oldest first, at most p_limit (1..16). A plain read without locks: it
-- never waits for a claim, a finish or a sweep. T is read once; live means reserved_at > T - 900 s.
CREATE OR REPLACE PROCEDURE k9_chat_pending(IN p_limit INT)
READS SQL DATA SQL SECURITY DEFINER
BEGIN
  DECLARE v_now DATETIME(3) DEFAULT UTC_TIMESTAMP(3);
  IF @@autocommit AND NOT @@in_transaction THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_chat_transaction_required';
  END IF;
  IF p_limit IS NULL OR p_limit<1 OR p_limit>16 THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_chat_pending_limit';
  END IF;
  SELECT t.id AS selection_id FROM k9_chat_target t
   WHERE t.state='reserved' AND t.reserved_at>v_now-INTERVAL 900 SECOND
   ORDER BY t.reserved_at,t.id LIMIT p_limit;
END//

-- 2001471 v2 point 2 with contract v4 point 5.1b and K9's S4: exactly one row selection_id, state, code, method,
-- connection_id, connection_generation, model, consent_revision, prompt. selection_id is always the input; the
-- binding columns and the prompt only on calling. Every final refusal is written in the same transaction; not_found
-- and not_reserved change nothing. The commit is the caller's.
CREATE OR REPLACE PROCEDURE k9_chat_claim(IN p_selection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin)
MODIFIES SQL DATA SQL SECURITY DEFINER
BEGIN
  DECLARE v_now DATETIME(3) DEFAULT UTC_TIMESTAMP(3);
  DECLARE v_state VARCHAR(24) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_reserved DATETIME(3) DEFAULT NULL;
  DECLARE v_message BIGINT UNSIGNED DEFAULT NULL;
  DECLARE v_provider BIGINT UNSIGNED DEFAULT NULL;
  DECLARE v_thread INT UNSIGNED DEFAULT NULL;
  DECLARE v_account CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_agen INT UNSIGNED DEFAULT NULL;
  DECLARE v_mrev INT UNSIGNED DEFAULT NULL;
  DECLARE v_method VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_cid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_cgen BIGINT UNSIGNED DEFAULT NULL;
  DECLARE v_model VARCHAR(120) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_rev INT UNSIGNED DEFAULT NULL;
  DECLARE v_prompt MEDIUMTEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_bin DEFAULT NULL;
  DECLARE v_verdict VARCHAR(24) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_code VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_n INT DEFAULT 0;
  DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_n=v_n;
  IF @@autocommit AND NOT @@in_transaction THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_chat_transaction_required';
  END IF;
  SELECT t.state,t.reserved_at,t.message_id,t.provider_id,t.account_id,t.account_generation,t.model_revision,
         t.method,t.connection_id,t.connection_generation,t.model,t.consent_revision
    INTO v_state,v_reserved,v_message,v_provider,v_account,v_agen,v_mrev,v_method,v_cid,v_cgen,v_model,v_rev
    FROM k9_chat_target t WHERE t.id=p_selection_id FOR UPDATE;
  IF v_state IS NULL THEN
    SET v_verdict='denied', v_code='not_found';
  ELSEIF v_state<>'reserved' THEN
    SET v_verdict='denied', v_code='not_reserved';
  ELSEIF v_reserved<=v_now-INTERVAL 900 SECOND THEN
    UPDATE k9_chat_target SET state='failed',code='selection_expired',finished_at=v_now WHERE id=p_selection_id;
    INSERT INTO k9_chat_event(selection_id,op,from_state,to_state,code,request_id)
    VALUES(p_selection_id,'claim','reserved','failed','selection_expired',LEFT(@nexus_request_id,64));
    SET v_verdict='denied', v_code='not_reserved';
  ELSE
    SELECT m.thread_id,m.body INTO v_thread,v_prompt FROM owner_message m WHERE m.id=v_message;
    SELECT k9_chat_bound_code(v_message,v_provider,v_thread,v_account,v_agen,v_mrev,v_cid,v_cgen,v_method,v_rev,1)
      INTO v_code;
    IF v_code IS NULL THEN
      UPDATE k9_chat_target SET state='calling',claimed_at=v_now WHERE id=p_selection_id;
      SET v_verdict='calling';
    ELSE
      UPDATE k9_chat_target SET state='denied',code=v_code,finished_at=v_now WHERE id=p_selection_id;
      SET v_verdict='denied';
    END IF;
    INSERT INTO k9_chat_event(selection_id,op,from_state,to_state,code,request_id)
    VALUES(p_selection_id,'claim','reserved',v_verdict,v_code,LEFT(@nexus_request_id,64));
  END IF;
  IF NOT (v_verdict<=>'calling') THEN
    SET v_method=NULL, v_cid=NULL, v_cgen=NULL, v_model=NULL, v_rev=NULL, v_prompt=NULL;
  END IF;
  SELECT p_selection_id AS selection_id,v_verdict AS state,v_code AS code,v_method AS method,v_cid AS connection_id,
         v_cgen AS connection_generation,v_model AS model,v_rev AS consent_revision,v_prompt AS prompt;
END//

-- 2001471 v2 point 3: exactly one row selection_id, state, code, message_id. answered: p_code NULL and a text;
-- failed or unknown: a code and no text. Point 2 of the contract is checked again for an answer (without the model
-- revision): unmet, the answer is discarded (discarded_after_revoke). A repeat after a lost commit returns the first
-- result and writes nothing.
CREATE OR REPLACE PROCEDURE k9_chat_finish(IN p_selection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin,
 IN p_state VARCHAR(24) CHARACTER SET ascii COLLATE ascii_bin, IN p_code VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin,
 IN p_text MEDIUMTEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_bin)
MODIFIES SQL DATA SQL SECURITY DEFINER
BEGIN
  DECLARE v_now DATETIME(3) DEFAULT UTC_TIMESTAMP(3);
  DECLARE v_state VARCHAR(24) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_code VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_message BIGINT UNSIGNED DEFAULT NULL;
  DECLARE v_provider BIGINT UNSIGNED DEFAULT NULL;
  DECLARE v_thread INT UNSIGNED DEFAULT NULL;
  DECLARE v_account CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_agen INT UNSIGNED DEFAULT NULL;
  DECLARE v_method VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_cid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_cgen BIGINT UNSIGNED DEFAULT NULL;
  DECLARE v_rev INT UNSIGNED DEFAULT NULL;
  DECLARE v_answer TEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_bin DEFAULT NULL;
  DECLARE v_check VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE r_state VARCHAR(24) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE r_code VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE r_message BIGINT UNSIGNED DEFAULT NULL;
  DECLARE v_n INT DEFAULT 0;
  DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_n=v_n;
  IF @@autocommit AND NOT @@in_transaction THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_chat_transaction_required';
  END IF;
  IF NOT ((p_state<=>'answered' AND p_code IS NULL AND p_text IS NOT NULL)
          OR (p_state IN ('failed','unknown') AND p_code IS NOT NULL AND p_text IS NULL
              AND BINARY p_code REGEXP '^[a-z][a-z0-9_]{0,39}$')) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_chat_finish_invalid';
  END IF;
  SELECT t.state,t.code,t.message_id,t.provider_id,t.account_id,t.account_generation,t.method,t.connection_id,
         t.connection_generation,t.consent_revision,t.answer
    INTO v_state,v_code,v_message,v_provider,v_account,v_agen,v_method,v_cid,v_cgen,v_rev,v_answer
    FROM k9_chat_target t WHERE t.id=p_selection_id FOR UPDATE;
  IF v_state IS NULL THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_chat_not_found';
  END IF;
  IF v_state='calling' AND p_state='answered' THEN
    SELECT m.thread_id INTO v_thread FROM owner_message m WHERE m.id=v_message;
    SELECT k9_chat_bound_code(v_message,v_provider,v_thread,v_account,v_agen,NULL,v_cid,v_cgen,v_method,v_rev,0)
      INTO v_check;
    IF v_check IS NOT NULL THEN
      UPDATE k9_chat_target SET state='discarded_after_revoke',finished_at=v_now WHERE id=p_selection_id;
      SET r_state='discarded_after_revoke';
    ELSEIF NOT k9_chat_text_valid(p_text) THEN
      UPDATE k9_chat_target SET state='unknown',code='provider_invalid_output',finished_at=v_now
       WHERE id=p_selection_id;
      SET r_state='unknown', r_code='provider_invalid_output';
    ELSE
      UPDATE k9_chat_target SET state='answered',answer=p_text,answered_at=task_now(),finished_at=v_now
       WHERE id=p_selection_id;
      SET r_state='answered', r_message=v_message;
    END IF;
    INSERT INTO k9_chat_event(selection_id,op,from_state,to_state,code,request_id)
    VALUES(p_selection_id,'finish','calling',r_state,r_code,LEFT(@nexus_request_id,64));
  ELSEIF v_state='calling' THEN
    UPDATE k9_chat_target SET state=p_state,code=p_code,finished_at=v_now WHERE id=p_selection_id;
    INSERT INTO k9_chat_event(selection_id,op,from_state,to_state,code,request_id)
    VALUES(p_selection_id,'finish','calling',p_state,p_code,LEFT(@nexus_request_id,64));
    SET r_state=p_state, r_code=p_code;
  ELSEIF v_state='answered' AND p_state='answered' THEN
    IF NOT (BINARY v_answer<=>BINARY p_text) THEN
      SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_chat_reply_conflict';
    END IF;
    SET r_state='answered', r_message=v_message;
  ELSEIF v_state='discarded_after_revoke' AND p_state='answered' THEN
    SET r_state='discarded_after_revoke';
  ELSEIF v_state='unknown' AND v_code<=>'provider_invalid_output' AND p_state='answered'
         AND NOT k9_chat_text_valid(p_text) THEN
    SET r_state='unknown', r_code='provider_invalid_output';
  ELSEIF v_state IN ('failed','unknown') AND v_state=p_state AND BINARY v_code<=>BINARY p_code THEN
    SET r_state=v_state, r_code=v_code;
  ELSE
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_chat_not_calling';
  END IF;
  SELECT p_selection_id AS selection_id,r_state AS state,r_code AS code,r_message AS message_id;
END//

-- 2001471 v2 point 4: at most 64 expired reservations (reserved_at <= T - 900 s) to failed/selection_expired and at
-- most 64 calls older than 390 s (k9_protocol.TIMEOUT 330 s + 60 s) to unknown/unavailable; never a new call, never
-- back to reserved, work_admitted_at stays. FOR UPDATE SKIP LOCKED: a row a claim or a finish holds is left for the
-- next sweep. It reads no account, consent or rule. Exactly one row expired, unknown (INT, 0..64).
CREATE OR REPLACE PROCEDURE k9_chat_sweep()
MODIFIES SQL DATA SQL SECURITY DEFINER
BEGIN
  DECLARE v_now DATETIME(3) DEFAULT UTC_TIMESTAMP(3);
  DECLARE v_expired INT DEFAULT 0;
  DECLARE v_unknown INT DEFAULT 0;
  DECLARE v_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL;
  DECLARE v_done TINYINT(1) DEFAULT 0;
  DECLARE c_reserved CURSOR FOR SELECT t.id FROM k9_chat_target t
   WHERE t.state='reserved' AND t.reserved_at<=v_now-INTERVAL 900 SECOND ORDER BY t.reserved_at,t.id LIMIT 64
   FOR UPDATE SKIP LOCKED;
  DECLARE c_calling CURSOR FOR SELECT t.id FROM k9_chat_target t
   WHERE t.state='calling' AND t.claimed_at<=v_now-INTERVAL 390 SECOND ORDER BY t.claimed_at,t.id LIMIT 64
   FOR UPDATE SKIP LOCKED;
  DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_done=1;
  IF @@autocommit AND NOT @@in_transaction THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_chat_transaction_required';
  END IF;
  OPEN c_reserved;
  expire: LOOP
    FETCH c_reserved INTO v_id;
    IF v_done THEN
      LEAVE expire;
    END IF;
    UPDATE k9_chat_target SET state='failed',code='selection_expired',finished_at=v_now
     WHERE id=v_id AND state='reserved';
    IF ROW_COUNT()=1 THEN
      INSERT INTO k9_chat_event(selection_id,op,from_state,to_state,code,request_id)
      VALUES(v_id,'sweep','reserved','failed','selection_expired',LEFT(@nexus_request_id,64));
      SET v_expired=v_expired+1;
    END IF;
  END LOOP;
  CLOSE c_reserved;
  SET v_done=0;
  OPEN c_calling;
  lost: LOOP
    FETCH c_calling INTO v_id;
    IF v_done THEN
      LEAVE lost;
    END IF;
    UPDATE k9_chat_target SET state='unknown',code='unavailable',finished_at=v_now
     WHERE id=v_id AND state='calling';
    IF ROW_COUNT()=1 THEN
      INSERT INTO k9_chat_event(selection_id,op,from_state,to_state,code,request_id)
      VALUES(v_id,'sweep','calling','unknown','unavailable',LEFT(@nexus_request_id,64));
      SET v_unknown=v_unknown+1;
    END IF;
  END LOOP;
  CLOSE c_calling;
  SELECT v_expired AS expired,v_unknown AS unknown;
END//
DELIMITER ;

-- Contract v4 point 5.5 and K9's S9: the owner's chat history of the K9 route, with the columns of
-- owner_bridge_history and the code last. reply only on answered; task_id and digest are always NULL.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_k9_chat_history AS
SELECT m.thread_id AS thread,m.id AS message,p.provider_key AS provider,t.connection_id,
       CAST(NULL AS UNSIGNED INTEGER) AS task_id,CAST(NULL AS CHAR(64) CHARACTER SET ascii) AS digest,
       CAST(t.state AS CHAR(24) CHARACTER SET ascii) AS state,IF(t.state='answered',t.answer,NULL) AS reply,t.code
FROM k9_chat_target t JOIN owner_console_messages m ON m.id=t.message_id JOIN provider p ON p.id=t.provider_id;

-- Contract v4 point 5.1a and K9's S8: the view of unit 0087 unchanged, with one more branch. A provider whose chat
-- over an API key the owner enabled (highest consent revision granted, this instance) is a member of the owner's
-- first thread when no other branch makes it one, at most one row per thread and provider. The branch reads only
-- owner_api_chat_consent, owner_thread, owner_console_threads, instance_identity, provider and the tables of the
-- other branches: owner_store_message reads this view with LOCK IN SHARE MODE while it holds owner_setup_lock, and
-- the K9 writers lock k9_account (never read here) before owner_setup_lock and the consent rows after it. Not for
-- Grok (xAI): xai_k9_account_target (unit 0077) reads this view, so an xAI account stays bound to its own membership.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_thread_members AS
    SELECT t.id AS thread_id,p.provider_key,p.display_name,
           p.provider_key IN ('grok','codex') AND (SELECT COUNT(*) FROM bridge_grok_launch a
               WHERE a.thread_id=t.id AND a.provider_id=p.id)=1 AS grok_bridge_ready
    FROM owner_thread t JOIN owner_console_threads allowed ON allowed.id=t.id
    JOIN owner_setup_commits c ON c.revision=(SELECT MAX(revision) FROM owner_setup_commits)
    JOIN owner_setup_members m ON m.start_revision=c.start_revision
    JOIN provider p ON p.id=m.provider_id AND p.is_active=1
    WHERE (t.thread_key='first' AND t.project_id IS NULL) OR EXISTS (
        SELECT 1 FROM owner_project_manager_members pm WHERE pm.thread_id=t.id AND pm.provider_id=p.id
    )
 UNION ALL SELECT e.thread_id,e.provider_key,p.display_name,
           p.provider_key IN ('grok','codex') AND (SELECT COUNT(*) FROM bridge_grok_launch a
               WHERE a.thread_id=e.thread_id AND a.provider_id=p.id)=1
    FROM owner_manager_thread_live e JOIN provider p ON p.provider_key=e.provider_key
 UNION ALL SELECT n.thread,n.provider_key,n.display_name,
           n.provider_key IN ('grok','codex') AND (SELECT COUNT(*) FROM bridge_grok_launch a
               WHERE a.thread_id=n.thread AND a.provider_id=n.provider_id)=1
    FROM canonical_unique_manager n
 UNION ALL SELECT a.thread_id,p.provider_key,p.display_name,1
    FROM bridge_grok_launch a JOIN owner_thread t ON t.id=a.thread_id AND t.project_id IS NULL AND t.thread_key<>'first'
    JOIN owner_console_threads allowed ON allowed.id=t.id
    JOIN provider p ON p.id=a.provider_id AND p.is_active
    WHERE NOT EXISTS(SELECT 1 FROM canonical_unique_manager n WHERE n.thread=a.thread_id AND n.provider_id=a.provider_id)
      AND (SELECT COUNT(*) FROM bridge_grok_launch o WHERE o.thread_id=a.thread_id AND o.provider_id=a.provider_id)=1
 UNION ALL SELECT t.id,p.provider_key,p.display_name,0
    FROM owner_thread t JOIN owner_console_threads allowed ON allowed.id=t.id
    JOIN instance_identity i ON i.singleton=1
    JOIN provider p ON p.is_active=1 AND NOT (BINARY p.provider_key=BINARY 'grok')
    WHERE t.thread_key='first' AND t.project_id IS NULL
      AND EXISTS (SELECT 1 FROM owner_api_chat_consent k
                  WHERE k.owner_id=t.owner_id AND BINARY k.provider_key=BINARY p.provider_key
                    AND BINARY k.instance_uuid=BINARY i.instance_uuid AND k.state='granted'
                    AND NOT (BINARY k.access_method=BINARY 'xai_vault_api')
                    AND k.revision=(SELECT MAX(r.revision) FROM owner_api_chat_consent r WHERE r.account_id=k.account_id))
      AND NOT EXISTS (SELECT 1 FROM owner_setup_commits sc JOIN owner_setup_members sm ON sm.start_revision=sc.start_revision
                      WHERE sc.revision=(SELECT MAX(revision) FROM owner_setup_commits) AND sm.provider_id=p.id)
      AND NOT EXISTS (SELECT 1 FROM owner_manager_thread_live e WHERE e.thread_id=t.id AND e.provider_key=p.provider_key)
      AND NOT EXISTS (SELECT 1 FROM canonical_unique_manager n WHERE n.thread=t.id AND n.provider_key=p.provider_key);

-- 2001471 v2 point 0: the console's dispatcher (MariaOwnerStore, SET ROLE nexus_owner_console) calls the four
-- procedures and reads the history; the select, its denial and the check function have no grant.
GRANT EXECUTE ON PROCEDURE nexus.k9_chat_pending TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.k9_chat_claim TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.k9_chat_finish TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.k9_chat_sweep TO nexus_owner_console;
GRANT SELECT ON nexus.owner_k9_chat_history TO nexus_owner_console;
