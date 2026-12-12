# Mistral keys and monthly allowances

A single Mistral subscription can include two separate monthly allowances. The provider key type for the selected connection matters. Standard Studio keys are for API usage and Vibe keys are for Vibe Code. The Studio Playground is a Vibe-allowance surface. The product name Studio, a CLI name, an email address, the key label or its visible suffix do not establish which allowance a particular connection consumes.

On an already authorized binding, the runtime supplies `Binding.key_type` from provider-attested metadata for the exact workspace credential and generation. Use the existing credential metadata or an explicit provider-issued key type in the selected onboarding flow. A user label alone is insufficient. Neither the key value nor its identifier belongs in the projection. If the installed host has no authorized type source, leave the type unset. No inference probe, broader key inventory, plan change, or fallback to another credential is required.

| Verified key type | Monthly budget field | Overage setting |
| --- | --- | --- |
| Studio | `api_budget` | `payg_enabled` |
| Vibe | `vibe_budget` | `vibe_payg_enabled` |
| Mistral Code (legacy), absent or unrecognized | Unknown until the provider confirms the applicable allowance | Unknown |

Mapping a quota never grants permission to use a key on a different product. For an organization budget, require a bound Dashboard client with the existing usage permission and evidence of the included allowance and visible members. Keys in one workspace can represent different allowances. Keep the two pool identifiers distinct and never assign pooled consumption to a person. Spending caps on a key, throughput limits per model or user, organization-wide monthly allowances, and prepaid credits are independent measurements. The organization plan and its PAYG settings govern eligibility. A key type alone proves neither paid membership nor permission for overage.

The supplied subscription view describes the first day of each calendar month as the reset for the two included allowances, independently of subscription renewal. Display an exact timestamp only when the scoped source supplies it with its time zone. A reset is never a scheduled debit. The supplied key inventory independently distinguishes key type, workspace, principal, expiration, and connector access scope. Never store account values or the screenshots in the shared knowledge branch.

Provider references: [key types and scope](https://docs.mistral.ai/admin/identity-access/api-keys), [Vibe Code credentials and usage](https://docs.mistral.ai/vibe/code/cli/api-keys-profiles), [organization subscriptions](https://docs.mistral.ai/admin/billing-usage/subscriptions).
