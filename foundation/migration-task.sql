-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
USE nexus;
CREATE TABLE owner_migration_attempt (
    request_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    thread_id INT UNSIGNED NOT NULL REFERENCES owner_thread(id),
    provider_id BIGINT UNSIGNED NOT NULL REFERENCES provider(id),
    attempt_no INT UNSIGNED NOT NULL,
    run_id CHAR(36) CHARACTER SET ascii NOT NULL,
    status ENUM('sending','answered','uncertain') NOT NULL,
    reply TEXT,
    submitted_at DATETIME(6) NOT NULL DEFAULT UTC_TIMESTAMP(6),
    UNIQUE KEY ordered_attempt (thread_id,provider_id,attempt_no)
) ENGINE=InnoDB;
INSERT INTO provider(provider_key,display_name,source,created_by) VALUES
('codex','Codex','foundation','installer'),('claude','Claude','foundation','installer'),
('grok','Grok','foundation','installer'),('qwen','Qwen','foundation','installer');
GRANT SELECT(id,provider_key,display_name) ON nexus.provider TO nexus_owner_console;
GRANT SELECT, INSERT, UPDATE(status,reply) ON nexus.owner_migration_attempt TO nexus_owner_console;
