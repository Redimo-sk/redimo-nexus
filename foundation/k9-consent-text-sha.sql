-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- K9 (unit 0070): the consent record names the exact sentence the owner saw. The broker serves the sentence
-- (console action consent_text: version, language, text, SHA-256 of the UTF-8 text); the wizard shows that text and
-- sends back its version, language and SHA-256 with store and rotate. The broker records a consent only when the
-- three are its current sentence, else 409 consent_stale with no key stored.
-- Expand only: the column is nullable, so a writer of the previous release is not blocked. That release never
-- stored a key (K9 stays disabled until the R7 approval); the broker of this release always writes the column.
USE nexus;
ALTER TABLE k9_consent
  ADD COLUMN IF NOT EXISTS consent_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL AFTER consent_lang,
  ADD CONSTRAINT k9_consent_sha CHECK (consent_sha256 REGEXP '^[0-9a-f]{64}$');

INSERT INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id) VALUES
 ('k9_consent','consent_sha256','T2','audit_chain','SHA-256 of the consent sentence shown at the click','0070');
