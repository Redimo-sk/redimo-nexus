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

-- Contract 2001341 point 5a: the claimed selection admits a work call of exactly this connection and generation (of
-- readiness_connection, BIGINT UNSIGNED) with the owner's current consent revision, while the owner's rule still
-- allows the API worker (effective api_allowed of unit 0096). p_leased=0 at the admission (not yet admitted), 1 at
-- the lease (admitted).
CREATE OR REPLACE FUNCTION k9_chat_work_gate(
 p_sel CHAR(36) CHARACTER SET ascii COLLATE ascii_bin, p_cid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin,
 p_gen BIGINT UNSIGNED, p_rev INT UNSIGNED, p_leased TINYINT(1))
RETURNS TINYINT(1) READS SQL DATA SQL SECURITY DEFINER
RETURN p_rev>=1 AND p_leased IN (0,1) AND EXISTS (
  SELECT 1 FROM k9_chat_target t JOIN k9_work_api_rule r ON r.connection_id=t.connection_id AND r.api_allowed=1
  WHERE t.id=p_sel AND t.state='calling' AND t.connection_id=p_cid AND t.connection_generation=p_gen
    AND t.consent_revision=p_rev AND (t.work_admitted_at IS NOT NULL)=(p_leased=1)
    AND k9_chat_consent_revision(t.account_id)=p_rev)//

-- The admission: the gate and the mark in one, so the broker needs no right on the table. A second admission of the
-- same selection changes nothing and returns 0.
CREATE OR REPLACE PROCEDURE k9_chat_work_admit(
 IN p_sel CHAR(36) CHARACTER SET ascii COLLATE ascii_bin, IN p_cid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin,
 IN p_gen BIGINT UNSIGNED, IN p_rev INT UNSIGNED, OUT p_ok TINYINT(1))
MODIFIES SQL DATA SQL SECURITY DEFINER
BEGIN
  SET p_ok=0;
  IF k9_chat_work_gate(p_sel,p_cid,p_gen,p_rev,0)=1 THEN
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
