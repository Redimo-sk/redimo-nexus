# K9 hooks into files owned by other threads

K9 (API-key accounts in the Nexus vault) touches no existing file except `foundation/schema-migrations.json`
(registration of unit 0066). Every change K9 needs in a file owned by another thread is a patch here. Patches (a)
to (c) were checked with `patch -p1 --dry-run` against d8201d3093df52e765bc6a7a3c73b49befdde8a3 from the repository
root; (d) against window C 0d9eab4b3597b279f9cf4839158efddf307f1425 (`INSTALLED_AS` is not in d8201d30).

| Patch | File | Owner | What | Why |
|---|---|---|---|---|
| `a-nexus-api-key-account-route.patch` | `foundation/nexus.py` | Codex (core), composed by the Integrator | `POST /api-key-account` for the signed-in owner (`access`, `store`, `permitted()`), body at most 32000 bytes, calls `k9_console.handle(body, actor=AUDIT_ACTOR.get())` (the session's owner principal for the consent record of store and rotate) and returns its status and JSON | The console wizard (Konzola, ade02d9) talks only to this route; `k9_console` passes the key to the broker socket and drops it, and never answers it |
| `b-setup-ubuntu-install-k9.patch` | `foundation/setup-ubuntu.sh` | Codex (installer), composed by the Integrator | one line after `install-task-core.sh`: `bash "$target/install-k9.sh" "$socket"` | `install-k9.sh` (new K9 file) creates `nexus-k9`, `nexus-k9-workers`, `nxv-<provider>`, installs the units, the credential drop-in, the adapters and the MariaDB login `'nexus-k9'@localhost` with the role `nexus_k9` of 0066; it must run after the owner database |
| `c-adapter-sample-mistral.patch` | new `foundation/k9-adapter-mistral_vault_api.py` | Grok Boti a poskytovatelia | a sample adapter of the K9 runtime contract W2-W5 for `mistral_vault_api` | Shows the contract on a real provider; the real adapters stay with their owner. `install-k9.sh` installs every `k9-adapter-<method>.py` as `/etc/redimo-nexus/k9-adapters/<method>` (root, 0755), without the suffix; any other `k9-adapter-*` file (no `.py`, another name, a link) stops it before a change |
| `c-native-sample-mistral.patch` | `foundation/mistral_native.py` | Grok Boti a poskytovatelia | `vault_turn(connection_id, generation, model, prompt)`: one turn of a `mistral_vault_api` account through `k9_client.work`; `ProviderError(code)` with the K9 code | Shows how a `*_native.py` module calls K9; the other modules follow it. The dispatch passes the selected readiness connection and its generation and never holds a key; on `conflict` or `not_found` it reads the selection again instead of retrying |

| `d-nexus-upgrade-installed-as.patch` | `foundation/nexus_upgrade.py` | composed by the Integrator (variant A, architect 8. 12. 2026) | two lines in `INSTALLED_AS`: `redimo-nexus-k9-worker.service` and `.socket` -> `etc/systemd/system/redimo-nexus-k9-worker@.service` and `.socket`; regexes and parsers unchanged | Release file names allow no `@`, so K9 releases the worker template without it (the pattern of `redimo-nexus-prepare-worker.service`); `install-k9.sh` installs it under the fixed `@` names and `plan --system-installed` then checks those copies. Without (d) the upgrade would look for `etc/systemd/system/redimo-nexus-k9-worker.service` |

(b) runs `install-k9.sh` without a flag. An installation keeps its credential mode in
`/etc/redimo-nexus/k9-credential-mode`: VM 119 gets `install-k9.sh <socket> --ecosystem` once and stays ecosystem
through every later setup run; a product installation stays product.

(d) and `install-k9.sh` (variant A): `install-k9.sh` is the one step that installs the K9 units and
`install-k9.sh <socket> --remove` (from the release being left) the one that removes them on a return to a release
without K9; no other package or script installs the K9 release files under their own names (Nasadzovanie's unit
packages leave them out). An upgrade runs `install-k9.sh <socket> --units` of the new release before
`apply --fenced --system-installed` (the units only: the role `nexus_k9` exists only after unit 0066) and
`install-k9.sh <socket>` once more after it (`--ecosystem` for the first K9 release on VM 119). `tools/public-foundation-files.txt` and `SHA256SUMS` list `redimo-nexus-k9-worker.service`
and `redimo-nexus-k9-worker.socket` instead of the two `@` names (Integrator).

Not needed: onboarding (`foundation/onboarding.py`). K9 binds a verified account to the provider's readiness
connection itself (`readiness_personal_transition` through the role `nexus_k9`), so onboarding needs no change.

Still outside K9 (also in `foundation/k9-api-key-vault.md`, "Remaining work"):

* the catalogue methods `<provider>_vault_api` (flow `vault_worker_api`) come with 0063 (3f0747f0) and ec750f00;
  until they are in `provider-access.json`, the route answers `unsupported_method` and no worker is installed;
* `SHA256SUMS` and `tools/public-foundation-files.txt` must list the new K9 files (Integrator);
* product installations: the vault owner step runs `k9-admin.py provision --first --store-credential
  /etc/redimo-nexus/credentials/k9-broker-token.cred` with the administrator token on stdin (owner of
  `vault-admin.py`), then `install-k9.sh` runs again; VM 119 takes the same product step.

## Verify

From the repository root on a clean checkout of the base:

    for p in tools/pending-migrations/k9-hooks/*.patch; do patch -p1 --dry-run < "$p"; done

After applying (a), a signed-in owner's `POST /api-key-account` with `{"action":"list"}` answers 200
`{"accounts": [...]}`, or 424 `{"error":"vault_unavailable"}` when the broker is not running. The integration test
`tools/test-k9-integration.sh` drives `k9_console.handle` exactly as the route does (fixture `--console`).
After applying (b), `bash foundation/setup-ubuntu.sh` installs K9; `systemctl status redimo-nexus-k9.service` shows the unit
inactive with its start skipped (`ConditionFileNotEmpty=`) and no exit status until the broker credential exists; 243
or 78 point at a damaged or refused credential (`foundation/k9-api-key-vault.md`, Operations). After applying (c), `python3 -m py_compile foundation/k9-adapter-mistral_vault_api.py`
passes; the adapter runs only under `nxv-mistral` through the worker. `python3 -m py_compile foundation/mistral_native.py` passes;
`mistral_native.vault_turn(...)` returns the text of `k9_client.work` or raises `ProviderError` with its code
(checked with a stub `k9_client`); without a running broker it raises `ProviderError("unavailable")`.
