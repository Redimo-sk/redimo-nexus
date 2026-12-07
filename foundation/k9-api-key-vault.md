# K9: API-key accounts in the Nexus vault

The owner connects a provider account by entering its API key once in the console wizard. The key is stored only
in the Nexus vault (OpenBao, KV v2 mount `nexus/`). The database keeps only an opaque reference
`bao:<cluster>:nxv-<provider>:<provider>:<method>:<account>` and the KV version. A provider worker under its own
nologin UID loads the value at run time, once per call, and gives it only to the native adapter. Several accounts of
one provider, every provider with a `<provider>_vault_api` method (flow `vault_worker_api`), the L0+ managers and the
other agents use the same path: they get a readiness connection, never a key. The value never appears in logs, the
OpenBao audit (HMAC only), the database outside OpenBao, process arguments, error messages, API answers or messages.

## Components

| File | Runs as | Role |
|---|---|---|
| `k9_console.py` | `nexus-console` (inside `nexus.py`) | route `POST /api-key-account`: passes the body to the broker socket, drops the key, maps codes to HTTP |
| `k9_broker.py` (`redimo-nexus-k9.service`) | `nexus-k9` | accounts, generations, idempotent requests, OpenBao writes (CAS), tickets and one-use reader tokens |
| `k9_lease_files.py` (`redimo-nexus-k9-lease-files.service`) | root | writes or deletes one lease file (a reader token, never a key) 0600 for the worker in `/run/redimo-nexus-vault-leases` (0711) |
| `k9_runtime.py` (`redimo-nexus-k9-worker@<provider>`) | `nxv-<provider>` | redeems a ticket, reads the key once through `local_vault.read_lease`, runs `/etc/redimo-nexus/k9-adapters/<method>` |
| `k9_client.py` | `nexus-console` | `work(connection_id, generation, model, prompt)` for the dispatch of provider calls |
| `k9_vault.py`, `k9-admin.py` | broker / root | policies, per-method reader roles, broker token (`provision`), socket ACL (`grant-socket`) |
| `k9-api-key-binding.sql` (unit 0066) | MariaDB | `k9_account`, `k9_connection`, `k9_request`, `k9_consent`, view `k9_work_scope`, role `nexus_k9` |
| `install-k9.sh` | root | accounts, units, credential drop-in, adapters, MariaDB login `'nexus-k9'@localhost` |

Every socket server checks the peer UID (console: `nexus-console`; readers: the worker UIDs; workers and the lease
helper: the broker). A ticket lives 30 s; a lease file is deleted as soon as the worker consumed it or after 10 s.

## Route `POST /api-key-account`

Body JSON, at most 32000 bytes. Answers are JSON without key, reference or path.

| action | required | optional | answer |
|---|---|---|---|
| `list` | | `provider` | `{"accounts": [view, ...]}` |
| `status` | `account_id` | | view |
| `store` | `provider`, `access_method`, `label`, `credential`, `request_id`, `api_consent`, `consent_version`, `consent_lang` | `model` | `{"account_id","state":"key_saved","key_saved_at","generation":1}` |
| `rotate` | `account_id`, `credential`, `expected_generation`, `request_id`, `api_consent`, `consent_version`, `consent_lang` | `model` | same with `generation+1` |
| `verify` | `account_id`, `expected_generation`, `request_id` | `model` | `{"account_id","state":"verifying"}` |
| `result` | `request_id` | | final answer of that request or `{"state":"unknown"}` |
| `remove` | `account_id`, `expected_generation`, `request_id` | `confirm` | `{"account_id","state":"removed"}` |

A view has `account_id, provider, access_method, label, state, state_changed_at, key_saved_at, generation` and,
when known, `reason, access_granted_at, verified_at`. States: `key_saved, verifying, ready, failed, removed`;
while the vault is sealed or unreachable `list` and `status` show `vault_locked` or `vault_unavailable`.
Errors: 400 `invalid_request`, `unsupported_method`, `consent_required` (`api_consent` true, `consent_version` and `consent_lang` present),
`label_invalid` (the label must not contain the key); 404 `not_found`; 409 `conflict` (stale generation),
`busy`; 423 `vault_locked`; 424 `vault_unavailable`. A repeated `request_id` with the same fields (the key is not
part of the comparison) returns the recorded answer and never stores, rotates or verifies twice.

Consent (route contract with Konzola, RSaK): the click on "Pripojiť" under the consent sentence sends `api_consent:
true`, `consent_version` (`^[a-z0-9][a-z0-9.-]{0,39}$`, the version of the sentence shown, e.g. `k9-pripojit-2`) and
`consent_lang` (`^[a-z]{2,3}(-[A-Z]{2})?$`, e.g. `sk`) with `store` and `rotate`; a missing part is 400
`consent_required`, a malformed one 400 `invalid_request`. The browser never names the user or the time: nexus.py
passes the owner principal of the session (`AUDIT_ACTOR`, `unix:<uid>:<name>`) to `k9_console.handle(body,
actor=...)`, which refuses a body with its own `actor` (400 `invalid_request`) and a request without a principal (403).
The broker writes one `k9_consent` row per accepted request in the transaction of the request record:
`request_id, account_id, action, generation, provider, access_method, actor, consent_version, consent_lang,
consented_at` (UTC). Never a key or any part of it; a repeated `request_id` adds nothing; a refused request
(conflict, busy, sealed vault) leaves no row. The broker may insert and read the table, never change or delete it.
Retention (data_class profile `audit_chain` until then) and the sentence are confirmed by the lawyer before the
public release.

`verify` failure reasons: `provider_rejected_key`, `model_unavailable`, `vault_locked`, `vault_unavailable`, and
`provider_unreachable` for every other outcome (timeout, invalid output, a failing or missing adapter, a worker that
did not redeem the ticket, an interrupted verification). `work` (`k9_client.work`) answers `{"text": ...}` or
`{"error": code}` with `not_found, conflict, busy, invalid_request, vault_locked, vault_unavailable, unavailable` or
an adapter code `provider_rejected_key, provider_unreachable, model_unavailable, provider_timeout,
provider_invalid_output, provider_failed`.

## Adapter runtime contract (W2-W5)

`/etc/redimo-nexus/k9-adapters/<method>`, root-owned, not writable by others, run by the worker with argv
`[adapter, action, model]` (`probe` 60 s, `work` 300 s), in a new session, cwd `/`, environment `PATH, LANG, HOME`
plus `NEXUS_K9_REQUEST_FILE` (0600 JSON `{"prompt","model","connection_id"}`) and the key in the variable of
`k9-methods.json` (or one stdin line when it is null). Exactly one JSON line on stdout: `{"text": ...}` or
`{"error": code}` with a code above. stderr is discarded; an output that contains the key is replaced by
`provider_invalid_output`. Never print the key, the request or a provider error body (providers echo keys).

## OpenBao layout

* KV v2 `nexus/` with `cas_required` and `max_versions 3`; a rotation writes the next version with CAS and then
  destroys the replaced versions; a removal destroys every version and deletes the metadata.
* Reader role `k9-reader-<method>` per method: only its own policy, `token_num_uses 1`, `token_explicit_max_ttl
  900`, not renewable, not orphan, `token_no_default_policy`, `allowed_entity_aliases ["*-*-*-*-*"]`. The policy
  reads exactly `nexus/data/nxv-<provider>/<provider>/<method>/{{identity.entity.aliases.<token accessor>.name}}`.
* Broker policy `k9-broker`: create/update data, read/delete metadata, destroy, within its method bases;
  `auth/token/create/k9-reader-<method>` with only the parameter `entity_alias` (no `policies` parameter at all);
  `auth/token/renew-self`. No read of a value, no revoke, no lookup, no `sys/`.
* Broker token: periodic orphan, period 168 h, renewed every hour (at most a third of its remaining time).
  `k9-admin.py provision` (root, administrator token on stdin) writes the policies and roles, creates a new broker
  token and revokes only earlier K9 broker tokens.

The integration test proves the conditions of unit 0066: (a) no reader of another account, method, mount or token
API, no widening policy, parameter or alias (aliases with glob characters are refused by OpenBao with 400);
(b) the broker revokes nothing, provisioning revokes only the earlier broker token and its children; (c) the 168 h
period, renewal and expiry; (d) one role per method.

## Operations

* Installation: `install-k9.sh <mariadb socket>` (product) or `--ecosystem` (VM 119). The broker starts when its
  credential exists: product `/etc/redimo-nexus/credentials/k9-broker-token.cred` (systemd-creds, TPM2 if present)
  from the vault owner step; ecosystem `/run/redimo-nexus-k9-cred/k9-broker-token`, delivered from the .230 vault
  after every restart (Infra step together with the TLS key). Without a credential the broker exits 78 with
  `credential k9-broker-token is missing or invalid` and no value.
* After a reboot OpenBao starts sealed: every action answers `vault_locked` until the vault is unsealed; then
  everything works without entering a key again.
* An OpenBao restart recreates its socket without the ACL. `PartOf=redimo-nexus-vault.service` restarts the
  broker with it; `ExecStartPre grant-socket` waits for the socket and grants the broker and the workers again.
* A broker start ends interrupted verifications as `failed`/`provider_unreachable`, deletes stale lease files,
  destroys replaced versions left by a stop and finishes interrupted removals and abandoned stores (older than 1 h).
* Rotating the broker credential: run `provision` again and deliver the new credential; the old token stops at once.

## Tests

* `python3 -m unittest tools/test_k9_unit.py` (no OpenBao, no MariaDB).
* `bash tools/test-k9-integration.sh /usr/local/bin/bao` as root in a disposable container without network:
  real OpenBao 2.7.3, MariaDB with the registered schema, real UIDs, synthetic canary keys, a mock provider
  that echoes a wrong key in its 401 body. It checks scenarios 1-10 and the conditions (a)-(d), samples every
  process argv during the run and scans the service logs, the HTTP answers, a full MariaDB dump, the OpenBao audit
  and every file of the container for the canaries.

## Clicks for the user

Connecting a key: open the provider in the wizard, paste the key, one click "Uložiť a overiť" (store and verify in
one step) - 2 clicks and a paste. Rotation: the same in the account row; removal: 2 clicks (remove, confirm).
What prevents fewer clicks: the provider cannot be derived safely from the key alone (formats overlap), so the
user picks it; after a VM restart the vault must be unsealed (the ceremony of the vault owner, not of the user);
a manager uses the account only when its provider has the personal slot in the owner's first thread.

## Residual risk

A compromised broker can mint a reader for any account of its own methods. It already sees every new key when it
is stored, so this adds no new key; the exposure stays within its method bases, one use, 15 minutes and the audit.

## Remaining work

* Catalogue methods `<provider>_vault_api` (0063 3f0747f0, ec750f00); hooks in `tools/pending-migrations/k9-hooks/`.
* `SHA256SUMS` and `tools/public-foundation-files.txt` with the new K9 files (Integrator).
* Product: the vault owner step calls `k9-admin.py provision --store-credential ...`; ecosystem: the Infra step
  stores the credential in the .230 vault and delivers it to `/run/redimo-nexus-k9-cred/`.
