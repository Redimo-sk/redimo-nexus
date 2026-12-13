-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- 2001341 Z1a, unit 0098. Release data: one api_worker rule per K9 vault API method (product = seat.product of
-- k9_api_slot_bind). Each rule points at the public API terms of its provider, read on source_checked_at.
-- A rule is only a precondition: it allows nothing by itself. seat.allowed_rule_id is written only by the owner's
-- consent path (Z1b, 0095); this unit never touches seat, never backfills and never changes an existing rule.
-- anthropic_vault_api and openai_vault_api stay inactive until their adapter ships in a release.
-- Gemini has no provider row and is not part of this unit (2001394).
-- Terms and conditions reviewed by the legal owner on 2026-12-13 (POSUDOK-Z1a-0098, lme 2262): approved, partly with
-- conditions of the public release (user-interface notices); summaries carry the restrictions, never a compliance claim.
-- Rerunnable: a method that already has a release rule is skipped; a missing provider inserts nothing.
USE nexus;
INSERT INTO provider_rule(provider_id,product,usage_mode,decision,source_url,source_checked_at,clause_summary,
                          source,source_ref,is_active,created_by)
SELECT p.id,r.method,'api_worker','allowed',r.url,'2026-12-13 08:45:00.000',r.summary,
       'release','2001341-Z1a',r.active,'nexus-release'
FROM (
 SELECT 'grok' AS provider_key,'xai_vault_api' AS method,1 AS active,
  'https://spacexsi.com/legal/terms-of-service-enterprise' AS url,
  'xAI Enterprise Terms of Service (SpaceX Super Intelligence), last updated 2026-10-27; xAI API for business customers.' AS summary
 UNION ALL SELECT 'qwen','qwen_vault_api',1,
  'https://terms.alicdn.com/legal-agreement/terms/common_platform_service/20260319165752650/20260319165752650.html',
  'Qwen Cloud Customer Agreement, updated 2026-08-27; services of www.qwencloud.com; business use only; EEA contracting party per billing address.'
 UNION ALL SELECT 'meta','meta_vault_api',1,
  'https://dev.meta.ai/legal/terms-of-service',
  'Meta Model API Terms (dev.meta.ai), last updated 2026-12-02; Standard Services only; Contributor Services may train on content - no personal data.'
 UNION ALL SELECT 'mistral','mistral_vault_api',1,
  'https://legal.mistral.ai/terms/commercial-terms-of-service/',
  'Mistral AI Commercial Terms of Service, effective 2026-09-25; API access for business customers.'
 UNION ALL SELECT 'deepseek','deepseek_vault_api',1,
  'https://cdn.deepseek.com/policies/en-US/deepseek-open-platform-terms-of-service.html',
  'DeepSeek Open Platform Terms of Service, released 2026-04-22, effective 2026-04-29; specific terms to the DeepSeek Terms of Use; no DPA offered, data go to China - no personal or confidential data.'
 UNION ALL SELECT 'kimi','kimi_vault_api',1,
  'https://platform.kimi.ai/docs/agreement/modeluse',
  'Moonshot AI (Kimi) Open Platform Terms of Service, last updated 2026-07-30; platform API key (api.moonshot.ai) only, never a Kimi Code membership key; one key per installation, never shared; content may be used to improve the service - no personal or confidential data.'
 UNION ALL SELECT 'groq','groq_vault_api',1,
  'https://console.groq.com/docs/legal/services-agreement',
  'Groq Services Agreement, last modified 2026-06-22; not for consumer use: only for an owner acting for a business purpose, confirmed at activation.'
 UNION ALL SELECT 'cerebras','cerebras_vault_api',1,
  'https://www.cerebras.ai/terms-of-service',
  'Cerebras Terms of Use, effective 2024-08-27; output ownership and use follow the license of the third-party model.'
 UNION ALL SELECT 'codex','openai_vault_api',0,
  'https://openai.com/policies/services-agreement/',
  'OpenAI Services Agreement, updated 2025-12-01, effective 2026-01-01; inactive until the adapter is in a release.'
 UNION ALL SELECT 'claude','anthropic_vault_api',0,
  'https://www.anthropic.com/legal/commercial-terms',
  'Anthropic Commercial Terms of Service, effective 2025-06-17; inactive until the adapter is in a release.'
) r
JOIN provider p ON BINARY p.provider_key=BINARY r.provider_key
WHERE NOT EXISTS (SELECT 1 FROM provider_rule x WHERE x.provider_id=p.id AND BINARY x.product=BINARY r.method
                   AND x.usage_mode='api_worker' AND x.source='release');
