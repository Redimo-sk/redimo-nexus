-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Run after migration-task.sql and provider-catalog.sql. Preserves grants, original keys and retry order.
USE nexus;
ALTER TABLE owner_migration_attempt
    ADD COLUMN IF NOT EXISTS access_mode ENUM('subscription','api') NULL,
    ADD COLUMN IF NOT EXISTS access_method VARCHAR(64) NULL,
    ADD COLUMN IF NOT EXISTS runtime_app VARCHAR(64) NULL;
-- Original release: Codex always used the ChatGPT device session, all other
-- supported slots used their API. Unrecognised third-party slots stay unknown.
UPDATE owner_migration_attempt a
JOIN provider p ON p.id=a.provider_id
SET a.access_mode=CASE WHEN p.provider_key='codex' THEN 'subscription' ELSE 'api' END
WHERE a.access_mode IS NULL AND EXISTS (SELECT 1 FROM l0_provider_slot s WHERE s.provider_id=p.id);

-- In-flight deployments using the old API-only runner cannot create a new unlabelled attempt.
DELIMITER //
CREATE OR REPLACE TRIGGER require_runtime_application BEFORE INSERT ON owner_migration_attempt
FOR EACH ROW
BEGIN
    IF NEW.runtime_app IS NULL OR CHAR_LENGTH(TRIM(NEW.runtime_app))=0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='official_application_required';
    END IF;
END//
DELIMITER ;
