-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- K9 (unit 0094, 2001318): the owner's explicit, operation-specific wallet grants. A grant lets K9 read the DeepSeek
-- wallet of one account through exactly one readiness connection; with wallet_scope the owner attests that the whole
-- wallet belongs to that connection. An API key, a successful probe or api_allowed is never a grant. No key, amount
-- or provider answer is stored here. A grant is valid only while it is not revoked, not expired, its account is
-- ready with the same credential generation and its connection is the current active binding with the same
-- generation (k9_broker.Broker.granted). Rows are not deleted (No-Delete): a grant ends revoked (revoked_at) or by
-- time (expires_at). Each grant and revocation appends one k9_grant_event row; the event counter enters the grant
-- revision, so the revision changes even when the set of valid grants returns to an earlier state.
USE nexus;
CREATE TABLE IF NOT EXISTS k9_grant (
    grant_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    operation ENUM('deepseek_balance') NOT NULL,
    account_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    account_generation INT UNSIGNED NOT NULL,
    connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    connection_generation BIGINT UNSIGNED NOT NULL,
    wallet_scope ENUM('connection_exclusive') NOT NULL,
    actor VARCHAR(190) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    granted_at DATETIME(3) NOT NULL,
    expires_at DATETIME(3) NOT NULL,
    revoked_at DATETIME(3) NULL,
    KEY k9_grant_account (account_id, operation, revoked_at),
    KEY k9_grant_connection (connection_id, revoked_at),
    CONSTRAINT k9_grant_time CHECK (expires_at > granted_at),
    CONSTRAINT k9_grant_actor CHECK (actor REGEXP '^(unix:[0-9]{1,10}:|windows:S-1-)[!-~]{1,160}$'),
    CONSTRAINT k9_grant_owner FOREIGN KEY (account_id) REFERENCES k9_account(account_id),
    CONSTRAINT k9_grant_readiness FOREIGN KEY (connection_id) REFERENCES readiness_connection(connection_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS k9_grant_event (
    event_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    grant_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    kind ENUM('granted','revoked') NOT NULL,
    actor VARCHAR(190) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    at DATETIME(3) NOT NULL,
    KEY k9_grant_event_grant (grant_id),
    CONSTRAINT k9_grant_event_actor CHECK (actor REGEXP '^(unix:[0-9]{1,10}:|windows:S-1-)[!-~]{1,160}$'),
    CONSTRAINT k9_grant_event_owner FOREIGN KEY (grant_id) REFERENCES k9_grant(grant_id)
) ENGINE=InnoDB;

GRANT SELECT, INSERT, UPDATE ON nexus.k9_grant TO nexus_k9;
GRANT SELECT, INSERT ON nexus.k9_grant_event TO nexus_k9;

INSERT IGNORE INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id) VALUES
 ('k9_grant','','T3','audit_chain','owner grant of one K9 operation (DeepSeek wallet read) for one connection; never a key or an amount; retention confirmed by the lawyer before release','0094'),
 ('k9_grant','grant_id','T2','audit_chain','console request UUID of the grant','0094'),
 ('k9_grant','operation','T2','audit_chain','granted K9 operation','0094'),
 ('k9_grant','account_id','T2','audit_chain','K9 account the grant covers','0094'),
 ('k9_grant','account_generation','T2','audit_chain','credential generation the grant covers','0094'),
 ('k9_grant','connection_id','T2','audit_chain','readiness connection the grant covers','0094'),
 ('k9_grant','connection_generation','T2','audit_chain','readiness generation the grant covers','0094'),
 ('k9_grant','wallet_scope','T2','audit_chain','owner attestation that the whole wallet belongs to the connection','0094'),
 ('k9_grant','actor','T3','audit_chain','identifies a person or an account','0094'),
 ('k9_grant','granted_at','T2','audit_chain','UTC time of the grant','0094'),
 ('k9_grant','expires_at','T2','audit_chain','UTC end of the grant','0094'),
 ('k9_grant','revoked_at','T2','audit_chain','UTC time of the revocation','0094'),
 ('k9_grant_event','','T3','audit_chain','grant and revocation events of K9 grants; never a key or an amount','0094'),
 ('k9_grant_event','event_id','T2','audit_chain','event counter of the grant revision','0094'),
 ('k9_grant_event','grant_id','T2','audit_chain','grant of the event','0094'),
 ('k9_grant_event','kind','T2','audit_chain','granted or revoked','0094'),
 ('k9_grant_event','actor','T3','audit_chain','identifies a person or an account','0094'),
 ('k9_grant_event','at','T2','audit_chain','UTC time of the event','0094');
