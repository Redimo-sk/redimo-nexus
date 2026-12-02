-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
USE nexus;
CREATE TABLE IF NOT EXISTS l0_provider_slot (
    provider_id BIGINT UNSIGNED PRIMARY KEY REFERENCES provider(id),
    position SMALLINT UNSIGNED NOT NULL,
    selector_label VARCHAR(100) NOT NULL,
    console_url VARCHAR(250) NOT NULL,
    subscription_mode BOOLEAN NOT NULL DEFAULT FALSE
) ENGINE=InnoDB;
INSERT INTO provider(provider_key,display_name,source,created_by)
VALUES ('codex','Codex','foundation','installer') ON DUPLICATE KEY UPDATE id=id;
INSERT INTO l0_provider_slot(provider_id,position,selector_label,console_url,subscription_mode)
SELECT id,1,'Codex / OpenAI','https://platform.openai.com/api-keys',1 FROM provider WHERE provider_key='codex'
ON DUPLICATE KEY UPDATE position=VALUES(position),selector_label=VALUES(selector_label),
    console_url=VALUES(console_url),subscription_mode=VALUES(subscription_mode);
INSERT INTO provider(provider_key,display_name,source,created_by)
VALUES ('claude','Claude','foundation','installer') ON DUPLICATE KEY UPDATE id=id;
INSERT INTO l0_provider_slot(provider_id,position,selector_label,console_url,subscription_mode)
SELECT id,2,'Claude Code / Anthropic','https://platform.claude.com/settings/keys',0 FROM provider WHERE provider_key='claude'
ON DUPLICATE KEY UPDATE position=VALUES(position),selector_label=VALUES(selector_label),
    console_url=VALUES(console_url),subscription_mode=VALUES(subscription_mode);
INSERT INTO provider(provider_key,display_name,source,created_by)
VALUES ('grok','Grok','foundation','installer') ON DUPLICATE KEY UPDATE id=id;
INSERT INTO l0_provider_slot(provider_id,position,selector_label,console_url,subscription_mode)
SELECT id,3,'Grok Build / xAI','https://docs.grok.com/build/overview',0 FROM provider WHERE provider_key='grok'
ON DUPLICATE KEY UPDATE position=VALUES(position),selector_label=VALUES(selector_label),
    console_url=VALUES(console_url),subscription_mode=VALUES(subscription_mode);
INSERT INTO provider(provider_key,display_name,source,created_by)
VALUES ('qwen','Qwen','foundation','installer') ON DUPLICATE KEY UPDATE id=id;
INSERT INTO l0_provider_slot(provider_id,position,selector_label,console_url,subscription_mode)
SELECT id,4,'Qwen Code / Qwen','https://qwenlm.github.io/qwen-code-docs/',0 FROM provider WHERE provider_key='qwen'
ON DUPLICATE KEY UPDATE position=VALUES(position),selector_label=VALUES(selector_label),
    console_url=VALUES(console_url),subscription_mode=VALUES(subscription_mode);
INSERT INTO provider(provider_key,display_name,source,created_by)
VALUES ('meta','Meta','foundation','installer') ON DUPLICATE KEY UPDATE id=id;
INSERT INTO l0_provider_slot(provider_id,position,selector_label,console_url,subscription_mode)
SELECT id,5,'Muse Code / Meta','https://dev.meta.ai/docs/muse-code',0 FROM provider WHERE provider_key='meta'
ON DUPLICATE KEY UPDATE position=VALUES(position),selector_label=VALUES(selector_label),
    console_url=VALUES(console_url),subscription_mode=VALUES(subscription_mode);
INSERT INTO provider(provider_key,display_name,source,created_by)
VALUES ('mistral','Mistral','foundation','installer') ON DUPLICATE KEY UPDATE id=id;
INSERT INTO l0_provider_slot(provider_id,position,selector_label,console_url,subscription_mode)
SELECT id,6,'Mistral Vibe / Mistral AI','https://docs.mistral.ai/',0 FROM provider WHERE provider_key='mistral'
ON DUPLICATE KEY UPDATE position=VALUES(position),selector_label=VALUES(selector_label),
    console_url=VALUES(console_url),subscription_mode=VALUES(subscription_mode);
INSERT INTO provider(provider_key,display_name,source,created_by)
VALUES ('deepseek','DeepSeek','foundation','installer') ON DUPLICATE KEY UPDATE id=id;
INSERT INTO l0_provider_slot(provider_id,position,selector_label,console_url,subscription_mode)
SELECT id,7,'DeepSeek Harness / DeepSeek','https://github.com/deepseek-ai/deepseek-harness',0 FROM provider WHERE provider_key='deepseek'
ON DUPLICATE KEY UPDATE position=VALUES(position),selector_label=VALUES(selector_label),
    console_url=VALUES(console_url),subscription_mode=VALUES(subscription_mode);
INSERT INTO provider(provider_key,display_name,source,created_by)
VALUES ('kimi','Kimi','foundation','installer') ON DUPLICATE KEY UPDATE id=id;
INSERT INTO l0_provider_slot(provider_id,position,selector_label,console_url,subscription_mode)
SELECT id,8,'Kimi Code / Moonshot AI','https://platform.kimi.ai/',0 FROM provider WHERE provider_key='kimi'
ON DUPLICATE KEY UPDATE position=VALUES(position),selector_label=VALUES(selector_label),
    console_url=VALUES(console_url),subscription_mode=VALUES(subscription_mode);
INSERT INTO provider(provider_key,display_name,source,created_by)
VALUES ('groq','Groq','foundation','installer') ON DUPLICATE KEY UPDATE id=id;
INSERT INTO l0_provider_slot(provider_id,position,selector_label,console_url,subscription_mode)
SELECT id,9,'GroqCloud','https://console.groq.com/keys',0 FROM provider WHERE provider_key='groq'
ON DUPLICATE KEY UPDATE position=VALUES(position),selector_label=VALUES(selector_label),
    console_url=VALUES(console_url),subscription_mode=VALUES(subscription_mode);
INSERT INTO provider(provider_key,display_name,source,created_by)
VALUES ('cerebras','Cerebras','foundation','installer') ON DUPLICATE KEY UPDATE id=id;
INSERT INTO l0_provider_slot(provider_id,position,selector_label,console_url,subscription_mode)
SELECT id,10,'Cerebras Inference','https://cloud.cerebras.ai/',0 FROM provider WHERE provider_key='cerebras'
ON DUPLICATE KEY UPDATE position=VALUES(position),selector_label=VALUES(selector_label),
    console_url=VALUES(console_url),subscription_mode=VALUES(subscription_mode);
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_l0_catalog AS
SELECT p.provider_key,p.display_name,s.selector_label,s.console_url,s.subscription_mode,s.position
FROM l0_provider_slot s JOIN provider p ON p.id=s.provider_id WHERE p.is_active=1 AND LOWER(p.provider_key) NOT IN ('google','gemini','google-ai','vertex-ai');
GRANT SELECT ON nexus.owner_console_l0_catalog TO nexus_owner_console;

-- Proposed integrations have no provider id, account, credential or connectivity.
CREATE TABLE IF NOT EXISTS l0_provider_proposal (
    name_hash CHAR(64) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    documentation_url VARCHAR(512) CHARACTER SET ascii NOT NULL,
    submitted_at DATETIME(6) NOT NULL DEFAULT UTC_TIMESTAMP(6)
) ENGINE=InnoDB;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_provider_proposals AS
    SELECT name,documentation_url FROM l0_provider_proposal
    WHERE EXISTS (SELECT 1 FROM person WHERE person_key='foundation-owner' AND is_active=1);
DELIMITER //
CREATE OR REPLACE PROCEDURE owner_propose_l0_provider(IN fingerprint VARCHAR(65),IN label TEXT,IN docs TEXT)
SQL SECURITY DEFINER
BEGIN
    DECLARE active_owner BIGINT UNSIGNED DEFAULT NULL;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
    START TRANSACTION;
    SELECT id INTO active_owner FROM person WHERE person_key='foundation-owner' AND is_active=1 LOCK IN SHARE MODE;
    IF active_owner IS NULL THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='provider_proposal_forbidden';
    END IF;
    IF fingerprint IS NULL OR BINARY fingerprint NOT REGEXP '^[0-9a-f]{64}$' OR label IS NULL
       OR CHAR_LENGTH(label) NOT BETWEEN 2 AND 100 OR docs IS NULL OR LENGTH(docs)>512
       OR (docs<>'' AND docs NOT LIKE 'https://%')
       OR LOWER(CONCAT(label,' ',docs)) REGEXP 'google|gemini|vertex|deepmind|gemma' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
    END IF;
    INSERT INTO l0_provider_proposal(name_hash,name,documentation_url) VALUES(fingerprint,label,docs)
       ON DUPLICATE KEY UPDATE name_hash=name_hash;
    COMMIT;
END//
DELIMITER ;
GRANT SELECT ON nexus.owner_console_provider_proposals TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_propose_l0_provider TO nexus_owner_console;
