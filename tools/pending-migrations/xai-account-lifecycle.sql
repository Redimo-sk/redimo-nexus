-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
USE nexus;
-- Preserve an already-connected legacy account. The release executor must
-- hand it to its owner for an explicit identity-preserving upgrade first.
DELIMITER //
BEGIN NOT ATOMIC
 IF EXISTS (SELECT 1 FROM k9_account k JOIN k9_connection b ON b.account_id=k.account_id AND b.state='active'
            JOIN readiness_selected sel ON sel.connection_id=b.connection_id
            JOIN readiness_personal_slot ps ON ps.agent_id=sel.agent_id
            WHERE k.provider='grok' AND k.access_method='xai_vault_api' AND k.state<>'removed')
 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='xai_existing_personal_api_binding'; END IF;
END//
DELIMITER ;
-- Only an existing identity issuer may record the owner's explicit selection.
-- No write privilege on this table is granted to the broker or the console.
CREATE TABLE IF NOT EXISTS xai_k9_account_binding (
 account_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES k9_account(account_id),
 account_generation INT UNSIGNED NOT NULL CHECK(account_generation>0),
 identity_id BIGINT UNSIGNED NOT NULL REFERENCES identity(id),
 connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE REFERENCES readiness_connection(connection_id),
 connection_generation BIGINT UNSIGNED NOT NULL CHECK(connection_generation>0),
 consent_request_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE REFERENCES k9_consent(request_id),
 issued_at DATETIME(3) NOT NULL DEFAULT UTC_TIMESTAMP(3),
 PRIMARY KEY(account_id,account_generation)
) ENGINE=InnoDB;
-- A binding is issued by the identity owner. This view cannot create an
-- agent, change a selection, read a key, or grant access to a project.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW xai_k9_account_target AS
SELECT k.account_id, c.connection_id, c.generation
FROM k9_account k
JOIN xai_k9_account_binding grant_row ON grant_row.account_id=k.account_id AND grant_row.account_generation=k.generation
JOIN identity i ON i.id=grant_row.identity_id AND BINARY i.secret_ref=BINARY k.secret_ref
JOIN agent a ON a.id=i.agent_id AND a.owner_person_id=i.owner_person_id
JOIN readiness_selected sel ON sel.agent_id=a.id
JOIN readiness_connection c ON c.connection_id=sel.connection_id AND c.agent_id=a.id AND c.seat_id=a.seat_id
 AND c.connection_id=grant_row.connection_id AND c.generation=grant_row.connection_generation
JOIN seat s ON s.id=c.seat_id AND s.owner_person_id=a.owner_person_id
JOIN provider p ON p.id=s.provider_id AND BINARY p.provider_key='grok'
JOIN subscription sub ON sub.id=s.subscription_id AND sub.provider_id=p.id AND sub.owner_person_id=a.owner_person_id
JOIN app_client app ON app.id=c.app_id AND app.agent_id=a.id AND app.owner_person_id=a.owner_person_id
JOIN device d ON d.id=app.device_id AND d.owner_person_id=a.owner_person_id
JOIN owner_thread t ON t.owner_id=a.owner_person_id AND t.thread_key='first'
JOIN owner_console_thread_members m ON m.thread_id=t.id AND m.provider_key=p.provider_key
WHERE k.provider='grok' AND k.access_method='xai_vault_api' AND k.worker='nxv-grok' AND k.state<>'removed'
 AND i.auth_method='vault_helper' AND i.state='active' AND i.is_active AND i.approved_at<=CURRENT_TIMESTAMP(3)
 AND i.approved_by IS NOT NULL AND i.valid_from<=CURRENT_TIMESTAMP(3)
 AND (i.valid_to IS NULL OR i.valid_to>CURRENT_TIMESTAMP(3)) AND (i.expires_at IS NULL OR i.expires_at>CURRENT_TIMESTAMP(3))
 AND c.access_mode='api' AND c.access_method='xai_vault_api' AND s.product='xai_vault_api' AND sub.billing_kind='usage'
 AND a.status='active' AND a.is_active AND a.valid_from<=CURRENT_TIMESTAMP(3) AND (a.valid_to IS NULL OR a.valid_to>CURRENT_TIMESTAMP(3))
 AND p.is_active AND p.valid_from<=CURRENT_TIMESTAMP(3) AND (p.valid_to IS NULL OR p.valid_to>CURRENT_TIMESTAMP(3))
 AND s.is_active AND s.status='active' AND s.valid_from<=CURRENT_TIMESTAMP(3) AND (s.valid_to IS NULL OR s.valid_to>CURRENT_TIMESTAMP(3))
 AND sub.is_active AND sub.payment_status NOT IN ('failed','cancelled','overdue')
 AND sub.valid_from<=CURRENT_TIMESTAMP(3) AND (sub.valid_to IS NULL OR sub.valid_to>CURRENT_TIMESTAMP(3))
 AND app.is_active AND app.valid_from<=CURRENT_TIMESTAMP(3) AND (app.valid_to IS NULL OR app.valid_to>CURRENT_TIMESTAMP(3))
 AND (app.signed_in_seat_id IS NULL OR app.signed_in_seat_id=s.id)
 AND d.is_active AND d.status='active' AND d.user_consent IN ('granted','not_needed')
 AND d.valid_from<=CURRENT_TIMESTAMP(3) AND (d.valid_to IS NULL OR d.valid_to>CURRENT_TIMESTAMP(3))
 AND (s.primary_device_id IS NULL OR s.primary_device_id=d.id) AND (a.primary_device_id IS NULL OR a.primary_device_id=d.id)
 AND EXISTS (SELECT 1 FROM k9_consent cc WHERE cc.request_id=grant_row.consent_request_id AND cc.account_id=k.account_id AND cc.provider=k.provider
   AND cc.access_method=k.access_method AND cc.generation=k.generation)
 -- The device manager and its app and seats stay under their existing owner.
 AND NOT EXISTS (SELECT 1 FROM readiness_personal_slot ps WHERE ps.agent_id=a.id OR ps.app_id=app.id)
 AND NOT EXISTS (SELECT 1 FROM readiness_personal_seat ps WHERE ps.seat_id=s.id)
 -- An old selection or reused profile must never transfer history to a different account.
 AND NOT EXISTS (SELECT 1 FROM k9_connection old JOIN readiness_connection prev ON prev.connection_id=old.connection_id
   WHERE old.account_id<>k.account_id AND (prev.agent_id=a.id OR prev.app_id=app.id OR prev.seat_id=s.id))
 AND NOT EXISTS (SELECT 1 FROM identity other_id JOIN k9_account other_account ON BINARY other_account.secret_ref=BINARY other_id.secret_ref
   WHERE other_id.agent_id=a.id AND other_account.account_id<>k.account_id);
GRANT SELECT ON nexus.xai_k9_account_target TO nexus_k9;
INSERT INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id)
SELECT 'xai_k9_account_binding','','T3','audit_chain','Owner-issued xAI API account and connection generation consent, without credential values','@UNIT_ID@'
WHERE NOT EXISTS (SELECT 1 FROM data_class WHERE table_name='xai_k9_account_binding' AND column_name='');
