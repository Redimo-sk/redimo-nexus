-- SPDX-License-Identifier: AGPL-3.0-only
USE nexus;

CREATE TABLE IF NOT EXISTS k9_account_binding (
    account_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    instance_uuid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES instance_identity(instance_uuid),
    worker VARCHAR(48) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    provider VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    method VARCHAR(48) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    identity_id BIGINT UNSIGNED NOT NULL UNIQUE REFERENCES identity(id),
    owner_id BIGINT UNSIGNED NOT NULL REFERENCES person(id),
    connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE REFERENCES readiness_connection(connection_id),
    generation BIGINT UNSIGNED NOT NULL REFERENCES readiness_connection(generation),
    label VARCHAR(100) NOT NULL,
    state ENUM('stored','active','rotating','revoked') NOT NULL,
    kv_version INT UNSIGNED NOT NULL DEFAULT 0,
    request_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    created_at DATETIME(3) NOT NULL DEFAULT UTC_TIMESTAMP(3),
    updated_at DATETIME(3) NOT NULL DEFAULT UTC_TIMESTAMP(3) ON UPDATE UTC_TIMESTAMP(3),
    UNIQUE KEY k9_scope(instance_uuid,worker,provider,method,account_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS k9_request (
    request_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    account_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES k9_account_binding(account_id),
    operation ENUM('connect','rotate','remove') NOT NULL,
    connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL,
    expected_version INT UNSIGNED NOT NULL,
    phase ENUM('pending','probing','done') NOT NULL DEFAULT 'pending',
    result ENUM('ready','rejected','revoked','probe_unknown') NULL,
    version INT UNSIGNED NULL,
    created_at DATETIME(3) NOT NULL DEFAULT UTC_TIMESTAMP(3)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS k9_reader (
    account_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY REFERENCES k9_account_binding(account_id),
    lease_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    accessor VARCHAR(128) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    expires_at DATETIME(3) NOT NULL
) ENGINE=InnoDB;

-- This view admits selected, installation-owned scopes for every kind of agent.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW k9_selected_scope AS
SELECT c.connection_id,c.generation,c.agent_id,c.seat_id,c.app_id,c.access_mode,c.access_method,
       o.id AS owner_id,p.provider_key AS provider,ii.instance_uuid
FROM readiness_selected sel
JOIN readiness_connection c ON c.connection_id=sel.connection_id AND c.agent_id=sel.agent_id
JOIN owner_thread t ON t.thread_key='first'
JOIN person o ON o.id=t.owner_id AND o.person_key='foundation-owner' AND o.is_active
JOIN agent a ON a.id=c.agent_id AND a.seat_id=c.seat_id AND a.owner_person_id=o.id
JOIN app_client app ON app.id=c.app_id AND app.agent_id=a.id AND app.owner_person_id=o.id
    AND (app.signed_in_seat_id IS NULL OR app.signed_in_seat_id=c.seat_id)
JOIN device d ON d.id=app.device_id AND d.owner_person_id=o.id
JOIN seat s ON s.id=c.seat_id AND s.owner_person_id=o.id
JOIN provider p ON p.id=s.provider_id AND p.is_active
JOIN instance_identity ii ON ii.singleton=1
WHERE c.access_mode IN ('api','subscription') AND a.is_active AND app.is_active AND d.is_active AND s.is_active
AND a.valid_from<=CURRENT_TIMESTAMP(3) AND (a.valid_to IS NULL OR a.valid_to>CURRENT_TIMESTAMP(3))
AND app.valid_from<=CURRENT_TIMESTAMP(3) AND (app.valid_to IS NULL OR app.valid_to>CURRENT_TIMESTAMP(3))
AND s.valid_from<=CURRENT_TIMESTAMP(3) AND (s.valid_to IS NULL OR s.valid_to>CURRENT_TIMESTAMP(3));

CREATE OR REPLACE SQL SECURITY DEFINER VIEW k9_approved_binding AS
SELECT b.*,i.secret_ref FROM k9_account_binding b
JOIN k9_selected_scope c ON c.connection_id=b.connection_id AND c.generation=b.generation
    AND BINARY c.provider=b.provider AND c.access_method=b.method
    AND c.owner_id=b.owner_id AND c.instance_uuid=b.instance_uuid
JOIN identity i ON i.id=b.identity_id AND i.agent_id=c.agent_id AND i.owner_person_id=c.owner_id
WHERE i.source='k9' AND i.auth_method='vault_helper' AND i.is_active AND i.state='active'
AND i.approved_by IS NOT NULL AND i.approved_at<=CURRENT_TIMESTAMP(3)
AND i.valid_from<=CURRENT_TIMESTAMP(3) AND (i.expires_at IS NULL OR i.expires_at>CURRENT_TIMESTAMP(3))
AND (i.valid_to IS NULL OR i.valid_to>CURRENT_TIMESTAMP(3));

CREATE OR REPLACE SQL SECURITY DEFINER VIEW k9_owner_accounts AS
SELECT b.* FROM k9_account_binding b
JOIN owner_thread t ON t.thread_key='first' AND t.owner_id=b.owner_id
JOIN person o ON o.id=t.owner_id AND o.person_key='foundation-owner' AND o.is_active
JOIN instance_identity ii ON ii.singleton=1 AND ii.instance_uuid=b.instance_uuid;

DELIMITER //
CREATE OR REPLACE PROCEDURE k9_approve(IN cid CHAR(36), IN aid CHAR(36), IN instance_id CHAR(36),
    IN pkey VARCHAR(40), IN method_key VARCHAR(48), IN principal VARCHAR(48), IN ref VARCHAR(190),
    IN account_label VARCHAR(100), IN rid CHAR(36))
SQL SECURITY DEFINER
BEGIN
    DECLARE agent_id_value, owner_id_value, generation_value BIGINT UNSIGNED;
    SELECT agent_id,owner_id,generation INTO agent_id_value,owner_id_value,generation_value
    FROM k9_selected_scope WHERE connection_id=cid AND instance_uuid=instance_id
        AND BINARY provider=BINARY pkey AND BINARY access_method=BINARY method_key FOR UPDATE;
    IF agent_id_value IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_scope_denied'; END IF;
    INSERT INTO identity(identity_key,agent_id,gateway,trust_level_code,auth_method,secret_ref,state,
        approved_by,approved_at,source,owner_person_id,created_by)
    VALUES (CONCAT('k9:',aid),agent_id_value,'none','D4','vault_helper',ref,'active',
        CONCAT('person:',owner_id_value),CURRENT_TIMESTAMP(3),'k9',owner_id_value,'k9');
    INSERT INTO k9_account_binding(account_id,instance_uuid,worker,provider,method,identity_id,owner_id,
        connection_id,generation,label,state,request_id)
    VALUES (aid,instance_id,principal,pkey,method_key,LAST_INSERT_ID(),owner_id_value,
        cid,generation_value,account_label,'stored',rid);
END//

CREATE OR REPLACE PROCEDURE k9_roll_generation(IN aid CHAR(36), IN successor CHAR(36))
SQL SECURITY DEFINER
BEGIN
    DECLARE predecessor CHAR(36);
    DECLARE agent_id_value BIGINT UNSIGNED;
    SELECT b.connection_id,c.agent_id INTO predecessor,agent_id_value
    FROM k9_approved_binding b JOIN readiness_connection c ON c.connection_id=b.connection_id
    WHERE b.account_id=aid AND b.state='rotating' FOR UPDATE;
    IF predecessor IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_scope_denied'; END IF;
    INSERT INTO readiness_connection(connection_id,agent_id,seat_id,app_id,reporter,access_mode,
        access_method,required_windows,quota_policy,fresh_seconds)
    SELECT successor,agent_id,seat_id,app_id,reporter,access_mode,access_method,required_windows,quota_policy,fresh_seconds
    FROM readiness_connection WHERE connection_id=predecessor;
    UPDATE readiness_selected SET connection_id=successor
        WHERE agent_id=agent_id_value AND connection_id=predecessor;
    IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_scope_denied'; END IF;
    UPDATE k9_account_binding b JOIN readiness_connection c ON c.connection_id=successor
       SET b.connection_id=c.connection_id,b.generation=c.generation WHERE b.account_id=aid;
END//

CREATE OR REPLACE PROCEDURE k9_revoke_identity(IN aid CHAR(36))
SQL SECURITY DEFINER
BEGIN
    UPDATE identity i JOIN k9_owner_accounts b ON b.identity_id=i.id
        SET i.state='disabled',i.valid_to=CURRENT_TIMESTAMP(3)
        WHERE b.account_id=aid AND b.state='revoked' AND i.source='k9' AND i.state<>'disabled';
    DELETE s FROM readiness_selected s
        JOIN k9_owner_accounts b ON b.connection_id=s.connection_id
        WHERE b.account_id=aid AND b.state='revoked';
END//
DELIMITER ;

CREATE ROLE IF NOT EXISTS nexus_k9;
GRANT SELECT ON nexus.instance_identity TO nexus_k9;
GRANT SELECT ON nexus.k9_selected_scope TO nexus_k9;
GRANT SELECT ON nexus.k9_approved_binding TO nexus_k9;
GRANT SELECT ON nexus.k9_owner_accounts TO nexus_k9;
GRANT UPDATE (state,kv_version,request_id) ON nexus.k9_account_binding TO nexus_k9;
GRANT SELECT, INSERT, UPDATE ON nexus.k9_request TO nexus_k9;
GRANT SELECT, INSERT, DELETE ON nexus.k9_reader TO nexus_k9;
GRANT EXECUTE ON PROCEDURE nexus.k9_approve TO nexus_k9;
GRANT EXECUTE ON PROCEDURE nexus.k9_roll_generation TO nexus_k9;
GRANT EXECUTE ON PROCEDURE nexus.k9_revoke_identity TO nexus_k9;
GRANT EXECUTE ON PROCEDURE nexus.readiness_personal_transition TO nexus_k9;

-- The canonical reference remains exclusively in identity.secret_ref (T4, unit 0039).

-- The integrator substitutes the allocated four-digit unit ID when promoting this file.
INSERT INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id) VALUES
    ('k9_account_binding','','T1','while_active','connection and approved account binding','K9'),
    ('k9_account_binding','identity_id','T4','while_active','pointer to the approved T4 vault reference','K9'),
    ('k9_account_binding','owner_id','T3','while_active','reference to the approving owner','K9'),
    ('k9_account_binding','label','T3','while_active','owner-chosen account label','K9'),
    ('k9_request','','T1','while_active','durable account-operation receipts','K9'),
    ('k9_reader','','T4','while_active','short-lived vault revocation handles','K9')
ON DUPLICATE KEY UPDATE class=VALUES(class),retention_profile=VALUES(retention_profile),
    purpose=VALUES(purpose),unit_id=VALUES(unit_id);
