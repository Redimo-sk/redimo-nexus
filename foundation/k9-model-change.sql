-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- K9 (unit 0092): the model of an API-key account can be changed on the agent card (Buzz part 3, contract K3
-- version 4 point 4 and addendum D1). model_revision counts every change of k9_account.model. confirmed_model is
-- the effective model the owner last confirmed ('' = a confirmed unknown model, NULL = nothing confirmed), written
-- together with its origin and the sha256 of the k9-methods.json the broker computed it from. k9_model_change is the
-- idempotency record and the audit of model_apply: the broker only adds rows, never a key or anything derived from
-- one. k9_work_scope also names the agent of the connection, so list and status give the exact target
-- (agent_id, connection_id, generation) of a model change. Nothing is deleted or narrowed; the previous release
-- writes k9_account with an explicit column list and reads the new columns nowhere.
USE nexus;
ALTER TABLE k9_account ADD COLUMN IF NOT EXISTS model_revision INT UNSIGNED NOT NULL DEFAULT 1 AFTER model;
ALTER TABLE k9_account ADD COLUMN IF NOT EXISTS confirmed_model VARCHAR(120) CHARACTER SET ascii COLLATE ascii_bin NULL
    AFTER model_revision;
ALTER TABLE k9_account ADD COLUMN IF NOT EXISTS confirmed_origin ENUM('owner','migrated') CHARACTER SET ascii
    COLLATE ascii_bin NULL AFTER confirmed_model;
ALTER TABLE k9_account ADD COLUMN IF NOT EXISTS confirmed_source CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL
    AFTER confirmed_origin;

CREATE TABLE IF NOT EXISTS k9_model_change (
    request_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    fingerprint CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    actor VARCHAR(190) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    agent_id BIGINT UNSIGNED NOT NULL,
    connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    connection_generation BIGINT UNSIGNED NOT NULL,
    account_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    account_generation INT UNSIGNED NOT NULL,
    from_model VARCHAR(120) CHARACTER SET ascii COLLATE ascii_bin NULL,
    to_model VARCHAR(120) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    from_revision INT UNSIGNED NOT NULL,
    to_revision INT UNSIGNED NOT NULL,
    response TEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
    created_at DATETIME(3) NOT NULL,
    KEY k9_model_change_account (account_id, created_at),
    CONSTRAINT k9_model_change_owner FOREIGN KEY (account_id) REFERENCES k9_account(account_id),
    CONSTRAINT k9_model_change_uuid CHECK (request_id REGEXP '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'),
    CONSTRAINT k9_model_change_actor CHECK (actor REGEXP '^(unix:[0-9]{1,10}:|windows:S-1-)[!-~]{1,160}$'),
    CONSTRAINT k9_model_change_revision CHECK (to_revision = from_revision + 1)
) ENGINE=InnoDB;

-- The same rows and columns as unit 0066, in the same order, and the agent of the connection at the end (D1).
CREATE OR REPLACE SQL SECURITY DEFINER VIEW k9_work_scope AS
 SELECT b.connection_id, b.account_id, b.account_generation, b.state AS binding_state,
        rc.generation AS connection_generation, rc.access_mode, rc.access_method, p.provider_key,
        IF(sel.connection_id IS NULL, 0, 1) AS is_current,
        IF(a.is_active = 1 AND a.seat_id = rc.seat_id AND s.is_active = 1 AND p.is_active = 1, 1, 0) AS is_active,
        rc.agent_id AS agent_id
 FROM k9_connection b
 JOIN readiness_connection rc ON rc.connection_id = b.connection_id
 JOIN seat s ON s.id = rc.seat_id
 JOIN provider p ON p.id = s.provider_id
 JOIN agent a ON a.id = rc.agent_id
 LEFT JOIN readiness_selected sel ON sel.agent_id = rc.agent_id AND sel.connection_id = rc.connection_id;

GRANT SELECT, INSERT ON nexus.k9_model_change TO nexus_k9;

-- Accounts of release 5 (R394/1 point 3): only a pinned account had a determined model then (verify without a model
-- sent row['model']). It gets that model as confirmed, origin 'migrated' and the sha256 of foundation/k9-methods.json
-- of release 5. An account without a pinned model keeps NULL: its adapter chose the model, which nobody saw, so the
-- migration does not confirm one for the owner. Repeatable: only rows with nothing confirmed; model, model_revision,
-- generation and state are not touched.
UPDATE k9_account SET confirmed_model = model, confirmed_origin = 'migrated',
       confirmed_source = '282a0a395f0bf58afb883b7a3a2a83695bdf5f2fae08eb8ec275e403c792907c'
 WHERE model IS NOT NULL AND confirmed_model IS NULL;

INSERT IGNORE INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id) VALUES
 ('k9_account','model_revision','T2','while_active','revision of the model setting, raised by every change of model','0092'),
 ('k9_account','confirmed_model','T2','while_active','effective model the owner last confirmed; empty = confirmed unknown model','0092'),
 ('k9_account','confirmed_origin','T2','while_active','who confirmed the model: owner or migration','0092'),
 ('k9_account','confirmed_source','T2','while_active','sha256 of the model catalogue the confirmed model was computed from','0092'),
 ('k9_model_change','','T3','audit_chain','owner model changes of K9 accounts and their stored answers; never a key; retention confirmed by the lawyer with k9_consent','0092'),
 ('k9_model_change','request_id','T2','audit_chain','console request UUID of the change','0092'),
 ('k9_model_change','fingerprint','T2','audit_chain','SHA-256 of the request fields','0092'),
 ('k9_model_change','actor','T3','audit_chain','identifies a person or an account','0092'),
 ('k9_model_change','agent_id','T2','audit_chain','agent of the target connection','0092'),
 ('k9_model_change','connection_id','T2','audit_chain','target readiness connection','0092'),
 ('k9_model_change','connection_generation','T2','audit_chain','generation of the target connection','0092'),
 ('k9_model_change','account_id','T2','audit_chain','K9 account','0092'),
 ('k9_model_change','account_generation','T2','audit_chain','key generation of the account at the change','0092'),
 ('k9_model_change','from_model','T2','audit_chain','model before the change; NULL = not pinned','0092'),
 ('k9_model_change','to_model','T2','audit_chain','model after the change','0092'),
 ('k9_model_change','from_revision','T2','audit_chain','model revision before the change','0092'),
 ('k9_model_change','to_revision','T2','audit_chain','model revision after the change','0092'),
 ('k9_model_change','response','T3','audit_chain','stored safe answer for result and retries','0092'),
 ('k9_model_change','created_at','T2','audit_chain','time of the change','0092');
