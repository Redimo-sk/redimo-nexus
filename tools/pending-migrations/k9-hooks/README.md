# K9 hooks into files owned by other threads

K9 (API-key accounts in the Nexus vault) touches no existing file except `foundation/schema-migrations.json`
(registration of unit 0066). Every change K9 needs in a file owned by another thread is a patch here. Each patch
was checked with `patch -p1 --dry-run` against d8201d3093df52e765bc6a7a3c73b49befdde8a3 from the repository root.

| Patch | File | Owner | What | Why |
|---|---|---|---|---|
| `a-nexus-api-key-account-route.patch` | `foundation/nexus.py` | Codex (core), composed by the Integrator | `POST /api-key-account` for the signed-in owner (`access`, `store`, `permitted()`), body at most 32000 bytes, calls `k9_console.handle(body, actor=AUDIT_ACTOR.get())` (the session's owner principal for the consent record of store and rotate) and returns its status and JSON | The console wizard (Konzola, ade02d9) talks only to this route; `k9_console` passes the key to the broker socket and drops it, and never answers it |
| `b-setup-ubuntu-install-k9.patch` | `foundation/setup-ubuntu.sh` | Codex (installer), composed by the Integrator | one line after `install-task-core.sh`: `bash "$target/install-k9.sh" "$socket"` | `install-k9.sh` (new K9 file) creates `nexus-k9`, `nexus-k9-workers`, `nxv-<provider>`, installs the units, the credential drop-in, the adapters and the MariaDB login `'nexus-k9'@localhost` with the role `nexus_k9` of 0066; it must run after the owner database |
| `c-adapter-sample-mistral.patch` | new `foundation/k9-adapter-mistral_vault_api` | Grok Boti a poskytovatelia | a sample adapter of the K9 runtime contract W2-W5 for `mistral_vault_api` | Shows the contract on a real provider; the real adapters stay with their owner. `install-k9.sh` installs every `k9-adapter-<method>` as `/etc/redimo-nexus/k9-adapters/<method>` (root, 0755) |
| `c-native-sample-mistral.patch` | `foundation/mistral_native.py` | Grok Boti a poskytovatelia | `vault_turn(connection_id, generation, model, prompt)`: one turn of a `mistral_vault_api` account through `k9_client.work`; `ProviderError(code)` with the K9 code | Shows how a `*_native.py` module calls K9; the other modules follow it. The dispatch passes the selected readiness connection and its generation and never holds a key; on `conflict` or `not_found` it reads the selection again instead of retrying |

(b) runs `install-k9.sh` without a flag. An installation keeps its credential mode in
`/etc/redimo-nexus/k9-credential-mode`: VM 119 gets `install-k9.sh <socket> --ecosystem` once and stays ecosystem
through every later setup run; a product installation stays product.

Not needed: onboarding (`foundation/onboarding.py`). K9 binds a verified account to the provider's readiness
connection itself (`readiness_personal_transition` through the role `nexus_k9`), so onboarding needs no change.

Still outside K9 (also in `foundation/k9-api-key-vault.md`, "Remaining work"):

* the catalogue methods `<provider>_vault_api` (flow `vault_worker_api`) come with 0063 (3f0747f0) and ec750f00;
  until they are in `provider-access.json`, the route answers `unsupported_method` and no worker is installed;
* `SHA256SUMS` and `tools/public-foundation-files.txt` must list the new K9 files (Integrator);
* product installations: the vault owner step runs `k9-admin.py provision --store-credential
  /etc/redimo-nexus/credentials/k9-broker-token.cred` with the administrator token on stdin (owner of
  `vault-admin.py`); the ecosystem installation (VM 119) gets the credential from the .230 vault (Infra, Nasadzovanie).

## Verify

From the repository root on a clean checkout of the base:

    for p in tools/pending-migrations/k9-hooks/*.patch; do patch -p1 --dry-run < "$p"; done

After applying (a), a signed-in owner's `POST /api-key-account` with `{"action":"list"}` answers 200
`{"accounts": [...]}`, or 424 `{"error":"vault_unavailable"}` when the broker is not running. The integration test
`tools/test-k9-integration.sh` drives `k9_console.handle` exactly as the route does (fixture `--console`).
After applying (b), `bash foundation/setup-ubuntu.sh` installs K9; `systemctl status redimo-nexus-k9.service` shows
exit 78 until the broker credential exists. After applying (c), `python3 -m py_compile foundation/k9-adapter-mistral_vault_api`
passes; the adapter runs only under `nxv-mistral` through the worker. `python3 -m py_compile foundation/mistral_native.py` passes;
`mistral_native.vault_turn(...)` returns the text of `k9_client.work` or raises `ProviderError` with its code
(checked with a stub `k9_client`); without a running broker it raises `ProviderError("unavailable")`.
