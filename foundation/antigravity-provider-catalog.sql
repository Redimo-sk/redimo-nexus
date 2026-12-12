-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Only add missing catalogue rows. Keep existing labels, activity and personal profiles.
USE nexus;
START TRANSACTION;
INSERT INTO provider(provider_key,display_name,source,created_by)
SELECT 'antigravity','Antigravity','foundation','installer'
FROM DUAL WHERE NOT EXISTS (SELECT 1 FROM provider WHERE provider_key='antigravity');

INSERT INTO l0_provider_slot(provider_id,position,selector_label,console_url,subscription_mode)
SELECT p.id,12,'Antigravity CLI / Google','https://antigravity.google/docs/install/?tab=cli#remote-ssh-oauth-flow',1
FROM provider p
WHERE p.provider_key='antigravity'
  AND NOT EXISTS (SELECT 1 FROM l0_provider_slot s WHERE s.provider_id=p.id);
COMMIT;
