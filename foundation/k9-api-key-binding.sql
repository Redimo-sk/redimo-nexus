-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- K9 (unit 0066): API-key accounts whose value lives only in the Nexus OpenBao (KV v2, mount nexus/).
-- The database holds the opaque T4 reference bao:<cluster>:<worker>:<provider>:<method>:<account>, the KV
-- version and states. Never a key. Rows are not deleted: an account ends as 'removed', a binding of an
-- account to a readiness connection ends as 'superseded' (rotation) or 'removed'.
USE nexus;
CREATE TABLE IF NOT EXISTS k9_account (
    account_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    provider VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    access_method VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    worker VARCHAR(48) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    secret_ref VARCHAR(255) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    label VARCHAR(60) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
    model VARCHAR(120) CHARACTER SET ascii COLLATE ascii_bin NULL,
    state ENUM('storing','key_saved','verifying','ready','failed','removed') NOT NULL,
    reason ENUM('provider_rejected_key','provider_unreachable','model_unavailable','vault_locked','vault_unavailable') NULL,
    generation INT UNSIGNED NOT NULL DEFAULT 1,
    kv_version INT UNSIGNED NOT NULL DEFAULT 0,
    created_at DATETIME(3) NOT NULL,
    state_changed_at DATETIME(3) NOT NULL,
    key_saved_at DATETIME(3) NULL,
    access_granted_at DATETIME(3) NULL,
    verified_at DATETIME(3) NULL,
    removed_at DATETIME(3) NULL,
    UNIQUE KEY k9_account_ref (secret_ref),
    KEY k9_account_provider (provider, state),
    CONSTRAINT k9_account_uuid CHECK (account_id REGEXP '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'),
    CONSTRAINT k9_account_worker CHECK (BINARY worker = BINARY CONCAT('nxv-', provider)),
    CONSTRAINT k9_account_ref_form CHECK (secret_ref REGEXP '^bao:[0-9a-f-]{36}:' AND
        BINARY SUBSTRING_INDEX(secret_ref, ':', -4) = BINARY CONCAT_WS(':', worker, provider, access_method, account_id)),
    CONSTRAINT k9_account_label CHECK (CHAR_LENGTH(label) BETWEEN 1 AND 60)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS k9_connection (
    connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    account_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    account_generation INT UNSIGNED NOT NULL,
    state ENUM('active','superseded','removed') NOT NULL,
    bound_at DATETIME(3) NOT NULL,
    ended_at DATETIME(3) NULL,
    KEY k9_connection_account (account_id, state),
    CONSTRAINT k9_connection_readiness FOREIGN KEY (connection_id) REFERENCES readiness_connection(connection_id),
    CONSTRAINT k9_connection_owner FOREIGN KEY (account_id) REFERENCES k9_account(account_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS k9_request (
    request_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    action ENUM('store','rotate','verify','remove') NOT NULL,
    fingerprint CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    account_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL,
    phase ENUM('pending','running','done') NOT NULL,
    response TEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NULL,
    created_at DATETIME(3) NOT NULL,
    finished_at DATETIME(3) NULL,
    KEY k9_request_account (account_id),
    CONSTRAINT k9_request_uuid CHECK (request_id REGEXP '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')
) ENGINE=InnoDB;

-- Consent record (RSaK; route contract with Konzola): one row per accepted store or rotate request, written with
-- the request record. Who agreed (owner principal of the session), to which account and key generation, the version
-- and language of the sentence shown at the click and the UTC time. Never a key or any part of it. Append-only for
-- the broker (SELECT, INSERT). Retention and wording are confirmed by the lawyer before the public release.
CREATE TABLE IF NOT EXISTS k9_consent (
    request_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    account_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    action ENUM('store','rotate') NOT NULL,
    generation INT UNSIGNED NOT NULL,
    provider VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    access_method VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    actor VARCHAR(190) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    consent_version VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    consent_lang VARCHAR(6) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    consented_at DATETIME(3) NOT NULL,
    KEY k9_consent_account (account_id, consented_at),
    CONSTRAINT k9_consent_request FOREIGN KEY (request_id) REFERENCES k9_request(request_id),
    CONSTRAINT k9_consent_owner FOREIGN KEY (account_id) REFERENCES k9_account(account_id),
    CONSTRAINT k9_consent_version CHECK (consent_version REGEXP '^[a-z0-9][a-z0-9.-]{0,39}$'),
    CONSTRAINT k9_consent_lang CHECK (consent_lang REGEXP '^[a-z]{2,3}(-[A-Z]{2})?$'),
    CONSTRAINT k9_consent_actor CHECK (actor REGEXP '^(unix:[0-9]{1,10}:|windows:S-1-)[!-~]{1,160}$')
) ENGINE=InnoDB;

-- Work admission for the broker: the exact current readiness row behind a K9 binding (contract d8201d30).
CREATE OR REPLACE SQL SECURITY DEFINER VIEW k9_work_scope AS
 SELECT b.connection_id, b.account_id, b.account_generation, b.state AS binding_state,
        rc.generation AS connection_generation, rc.access_mode, rc.access_method, p.provider_key,
        IF(sel.connection_id IS NULL, 0, 1) AS is_current,
        IF(a.is_active = 1 AND a.seat_id = rc.seat_id AND s.is_active = 1 AND p.is_active = 1, 1, 0) AS is_active
 FROM k9_connection b
 JOIN readiness_connection rc ON rc.connection_id = b.connection_id
 JOIN seat s ON s.id = rc.seat_id
 JOIN provider p ON p.id = s.provider_id
 JOIN agent a ON a.id = rc.agent_id
 LEFT JOIN readiness_selected sel ON sel.agent_id = rc.agent_id AND sel.connection_id = rc.connection_id;

CREATE ROLE IF NOT EXISTS nexus_k9;
GRANT SELECT, INSERT, UPDATE ON nexus.k9_account TO nexus_k9;
GRANT SELECT, INSERT, UPDATE ON nexus.k9_connection TO nexus_k9;
GRANT SELECT, INSERT, UPDATE ON nexus.k9_request TO nexus_k9;
GRANT SELECT, INSERT ON nexus.k9_consent TO nexus_k9;
GRANT SELECT ON nexus.k9_work_scope TO nexus_k9;
GRANT EXECUTE ON PROCEDURE nexus.readiness_personal_transition TO nexus_k9;

INSERT INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id) VALUES
 ('k9_account','','T4','while_active','K9 API-key account: vault reference and states, never the key','0066'),
 ('k9_account','account_id','T2','while_active','account UUID issued by the broker','0066'),
 ('k9_account','provider','T2','while_active','catalogue provider','0066'),
 ('k9_account','access_method','T2','while_active','catalogue method with flow vault_worker_api','0066'),
 ('k9_account','worker','T2','while_active','worker principal nxv-<provider>','0066'),
 ('k9_account','secret_ref','T4','while_active','reference to the vault entry; never the secret','0066'),
 ('k9_account','label','T3','while_active','owner-chosen account name','0066'),
 ('k9_account','model','T2','while_active','optional model name for verification','0066'),
 ('k9_account','state','T2','while_active','account state','0066'),
 ('k9_account','reason','T2','while_active','safe reason of a failed state','0066'),
 ('k9_account','generation','T2','while_active','key generation of the account','0066'),
 ('k9_account','kv_version','T2','while_active','current KV version in the vault','0066'),
 ('k9_account','created_at','T2','while_active','creation time','0066'),
 ('k9_account','state_changed_at','T2','while_active','last state change','0066'),
 ('k9_account','key_saved_at','T2','while_active','time the value was stored in the vault','0066'),
 ('k9_account','access_granted_at','T2','while_active','time of the explicit binding to a new connection','0066'),
 ('k9_account','verified_at','T2','while_active','time of the last successful provider verification','0066'),
 ('k9_account','removed_at','T2','while_active','removal time','0066'),
 ('k9_connection','','T2','while_active','binding of a K9 account to one readiness connection','0066'),
 ('k9_connection','connection_id','T2','while_active','readiness connection','0066'),
 ('k9_connection','account_id','T2','while_active','K9 account','0066'),
 ('k9_connection','account_generation','T2','while_active','account generation of the binding','0066'),
 ('k9_connection','state','T2','while_active','binding state','0066'),
 ('k9_connection','bound_at','T2','while_active','binding time','0066'),
 ('k9_connection','ended_at','T2','while_active','end of the binding','0066'),
 ('k9_request','','T3','while_active','idempotent K9 console requests; stored answers never contain a key','0066'),
 ('k9_request','request_id','T2','while_active','client request UUID','0066'),
 ('k9_request','action','T2','while_active','console action','0066'),
 ('k9_request','fingerprint','T2','while_active','SHA-256 of the request fields without the key','0066'),
 ('k9_request','account_id','T2','while_active','K9 account','0066'),
 ('k9_request','phase','T2','while_active','request phase','0066'),
 ('k9_request','response','T3','while_active','stored safe answer for result and retries','0066'),
 ('k9_request','created_at','T2','while_active','request time','0066'),
 ('k9_request','finished_at','T2','while_active','completion time','0066'),
 ('k9_consent','','T3','audit_chain','owner consent to provider calls with an API key; never the key; retention confirmed by the lawyer before release','0066'),
 ('k9_consent','request_id','T2','audit_chain','console request UUID of the consent','0066'),
 ('k9_consent','account_id','T2','audit_chain','K9 account the consent covers','0066'),
 ('k9_consent','action','T2','audit_chain','store or rotate','0066'),
 ('k9_consent','generation','T2','audit_chain','key generation the consent covers','0066'),
 ('k9_consent','provider','T2','audit_chain','catalogue provider','0066'),
 ('k9_consent','access_method','T2','audit_chain','catalogue method with flow vault_worker_api','0066'),
 ('k9_consent','actor','T3','audit_chain','identifies a person or an account','0066'),
 ('k9_consent','consent_version','T2','audit_chain','version of the consent sentence shown at the click','0066'),
 ('k9_consent','consent_lang','T2','audit_chain','language of the consent sentence','0066'),
 ('k9_consent','consented_at','T2','audit_chain','UTC time of the consent','0066');
