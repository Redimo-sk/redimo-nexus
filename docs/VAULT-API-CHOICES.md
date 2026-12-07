# Selecting an API account for Codex or Claude

The account selector offers OpenAI API and Anthropic API alongside the existing subscription choices. Opening a choice explains API billing and whether Nexus can connect it. The selection is remembered in the current browser session. It does not create an account binding, register an agent, grant a worker access to a secret or authorize a billable action.

| Provider | Retired connection method | Explicit new catalogue choice |
| --- | --- | --- |
| Codex | `openai_api` | `openai_vault_api` |
| Claude | `anthropic_api` | `anthropic_vault_api` |

Both new methods currently return `ready=false` and `reason=vault_worker_unavailable` for an exact, owner-authorized status request. Their catalogue entries cannot prepare an application or accept a credential. Future capability should be advertised only after the actual worker and issuer are available. An old connection can still be removed by its original method and exact connection identifier. No migration of old credentials or approvals is performed.

## What must be integrated to connect

1. After an authenticated owner's explicit account and billing choice, the issuer must authorize the actual installation, account, provider, method and dedicated worker. Bind the approved identity reference to the real new connection UUID and registered generation.
2. The vault administrator must provide a least-privilege lease restricted to that worker, account and reference. The worker must check its own operating-system principal, verify the fresh binding and lease, and call the fixed adapter for the chosen provider. Nexus must receive only the generation-bound result. The browser and web-service process must never receive the key.
3. The worker and issuer must fence rotation, expiry and revocation against new uses. A repeated confirmation must not repeat a paid probe or dispatch. Keep permissions for message export, model selection, budget and task execution separate from a valid login.
4. Verify with two synthetic identities, distinct account references, wrong-worker and stale-generation denials, and a controlled failure between provider execution and acknowledgement. Retain the subscription paths and the existing explicit cleanup of retired records. No fleet secret or personal subscription is needed to exercise these boundaries.

The precise K9 review contract is `tools/pending-migrations/k9-api-reference-contract.md` at revision `d8201d30`. Its eligibility experiment uses a synthetic issuer. This catalogue change supplies no issuer, lease or native connection runtime.
