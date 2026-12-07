-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
USE nexus;

INSERT INTO provider(provider_key,display_name,source,created_by)
VALUES ('gemini','Gemini','foundation','installer')
ON DUPLICATE KEY UPDATE id=id;
INSERT INTO l0_provider_slot(provider_id,position,selector_label,console_url,subscription_mode)
SELECT id,11,'Gemini CLI / Google','https://aistudio.google.com/apikey',1
FROM provider WHERE provider_key='gemini'
ON DUPLICATE KEY UPDATE position=VALUES(position),selector_label=VALUES(selector_label),
    console_url=VALUES(console_url),subscription_mode=VALUES(subscription_mode);

CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_l0_catalog AS
SELECT p.provider_key,p.display_name,s.selector_label,s.console_url,s.subscription_mode,s.position
FROM l0_provider_slot s JOIN provider p ON p.id=s.provider_id WHERE p.is_active=1;
GRANT SELECT ON nexus.owner_console_l0_catalog TO nexus_owner_console;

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
       OR (docs<>'' AND docs NOT LIKE 'https://%') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
    END IF;
    INSERT INTO l0_provider_proposal(name_hash,name,documentation_url) VALUES(fingerprint,label,docs)
       ON DUPLICATE KEY UPDATE name_hash=name_hash;
    COMMIT;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.owner_propose_l0_provider TO nexus_owner_console;
