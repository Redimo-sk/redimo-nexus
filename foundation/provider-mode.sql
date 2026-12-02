-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Run after migration-task.sql. Preserves grants, original keys and retry order.
USE nexus;
ALTER TABLE owner_migration_attempt
    ADD COLUMN IF NOT EXISTS access_mode ENUM('subscription','api') NULL;
-- Original release: Codex always used the ChatGPT device session, all other
-- supported slots used their API. Unrecognised third-party slots stay unknown.
UPDATE owner_migration_attempt a
JOIN provider p ON p.id=a.provider_id
SET a.access_mode=CASE WHEN p.provider_key='codex' THEN 'subscription' ELSE 'api' END
WHERE a.access_mode IS NULL AND p.provider_key IN ('codex','claude','grok','qwen');
