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
| `k9-consent-text-sha.sql` (unit 0072) | MariaDB | `k9_consent.consent_sha256`: the SHA-256 of the consent sentence shown at the click |
| `install-k9.sh` | root | accounts, units (released without `@`, verified against `SHA256SUMS`), credential drop-in, adapters, MariaDB login `'nexus-k9'@localhost`; checks the mode file and the accounts before any change and reads the broker's credential back from systemd after the reload; `--units` (units only) before `apply` of an upgrade; `--remove` for a return |

Every socket server checks the peer UID (console: `nexus-console`; readers: the worker UIDs; workers and the lease
helper: the broker). A ticket lives 30 s; a lease file is deleted as soon as the worker consumed it or after 10 s.
Only the worker UID that holds a ticket's lease can consume it (another UID or an unknown ticket: `not_found`, nothing
deleted), and the broker answers `released` only after the lease helper confirmed that the file is gone (the helper
checks the directory after the unlink). Until then the lease stays: the worker does not use the key
(`vault_unavailable`), the account gets no new lease (`busy`), housekeeping retries the removal every second and the
journal shows `k9-broker: lease files not removed=<n>` (at most once a minute; counts only, no reference or path). A
broker start removes the lease files of an earlier process and logs `k9-broker: start lease files cleared=<n> not
removed=<m>`; a file it could not remove stays a lease of its account until housekeeping removed it.

## Route `POST /api-key-account`

Body JSON, at most 32000 bytes. Answers are JSON without key, reference or path.

| action | required | optional | answer |
|---|---|---|---|
| `consent_text` | | | `{"version","lang","text","sha256"}` (answers also while the vault is sealed) |
| `list` | | `provider` | `{"accounts": [view, ...]}` |
| `status` | `account_id` | | view |
| `store` | `provider`, `access_method`, `label`, `credential`, `request_id`, `api_consent`, `consent_version`, `consent_lang`, `consent_sha256` | `model` | `{"account_id","state":"key_saved","key_saved_at","generation":1}` |
| `rotate` | `account_id`, `credential`, `expected_generation`, `request_id`, `api_consent`, `consent_version`, `consent_lang`, `consent_sha256` | `model` | same with `generation+1` |
| `verify` | `account_id`, `expected_generation`, `request_id` | `model` | `{"account_id","state":"verifying"}` |
| `result` | `request_id` | | final answer of that request or `{"state":"unknown"}` |
| `remove` | `account_id`, `expected_generation`, `request_id` | `confirm` | `{"account_id","state":"removed"}` |

A view has `account_id, provider, access_method, label, state, state_changed_at, key_saved_at, generation` and,
when known, `reason, access_granted_at, verified_at`. States: `key_saved, verifying, ready, failed, removed`;
while the vault is sealed or unreachable `list` and `status` show `vault_locked` or `vault_unavailable`.
Errors: 400 `invalid_request`, `unsupported_method`, `consent_required` (`api_consent` true, `consent_version`,
`consent_lang` and `consent_sha256` present), `label_invalid` (the label must not contain the key); 404 `not_found`;
409 `conflict` (stale generation), `busy`, `consent_stale` (the consent names another sentence than the current
one); 423 `vault_locked`; 424 `vault_unavailable`. A repeated `request_id` with the same fields (the key is not
part of the comparison) returns the recorded answer and never stores, rotates or verifies twice.

Consent (route contract with Konzola, RSaK; Codex R7 24e4ac10, finding 5): the broker serves the sentence the wizard
shows right above "Pripojiť": `consent_text` answers `version` (`^[a-z0-9][a-z0-9.-]{0,39}$`, now `k9-pripojit-3`),
`lang` (`^[a-z]{2,3}(-[A-Z]{2})?$`, now `sk`), `text` and `sha256` (lowercase hex SHA-256 of the UTF-8 bytes of
`text`). The wizard shows exactly that text, and the click sends `api_consent: true`, `consent_version`,
`consent_lang` and `consent_sha256` back with `store` and `rotate`. A missing part is 400 `consent_required`, a
malformed one 400 `invalid_request`, and a well-formed one that is not the current sentence 409 `consent_stale`
(nothing stored, no consent recorded; the wizard fetches the sentence again and the owner clicks again). A version
names one wording for good: a new wording is a new version in `CONSENT_TEXTS` of `k9_broker.py`, and the unit test
pins the SHA-256 of every version. The current `k9-pripojit-3` has an empty `text` (architect, 8. 12.): the CEO
did not order the `k9-pripojit-2` sentence, so nothing is shown above "Pripojiť" and the click is the consent.
The browser never names the user or the time: nexus.py passes the owner principal
of the session (`AUDIT_ACTOR`, `unix:<uid>:<name>`) to `k9_console.handle(body, actor=...)`, which refuses a body
with its own `actor` (400 `invalid_request`) and a request without a principal (403). The broker writes one
`k9_consent` row per accepted request in the transaction of the request record: `request_id, account_id, action,
generation, provider, access_method, actor, consent_version, consent_lang, consent_sha256, consented_at` (UTC).
`consent_sha256` comes with unit 0072 and is nullable there (expand: a broker of the previous release, which never
stored a key, writes no value); this broker always writes it. Never a key or any part of it; a repeated `request_id`
adds nothing; a refused request (conflict, busy, sealed vault, consent_stale) leaves no row. The broker may insert and
read the table, never change or delete it. Retention (data_class profile `audit_chain` until then) and the sentence
are confirmed by the lawyer before the public release.

`verify` failure reasons: `provider_rejected_key`, `model_unavailable`, `vault_locked`, `vault_unavailable`, and
`provider_unreachable` for every other outcome (timeout, invalid output, a failing or missing adapter, a worker that
did not redeem the ticket, an interrupted verification). `vault_unavailable` is also the reason after OpenBao was
restored from a snapshot older than the account's last store or rotation: the older restored key is never leased and
the owner enters the key again (`rotate`, written over the restored version) or removes the account. It is also the
reason when a rotation wrote the new key to the vault but its database step failed, and when a verification fails
while the vault holds another version of the leaf than the database. `work`
(`k9_client.work`) answers `{"text": ...}` or
`{"error": code}` with `not_found, conflict, busy, invalid_request, vault_locked, vault_unavailable, unavailable` or
an adapter code `provider_rejected_key, provider_unreachable, model_unavailable, provider_timeout,
provider_invalid_output, provider_failed`.

## Adapter runtime contract (W2-W5)

`/etc/redimo-nexus/k9-adapters/<method>`, root-owned, not writable by others, run by the worker with argv
`[adapter, action, model]` (`probe` 60 s, `work` 300 s), in a new session, cwd `/`, environment `PATH, LANG, HOME`
plus `NEXUS_K9_REQUEST_FILE` (0600 JSON `{"prompt","model","connection_id"}`) and the key in the variable of
`k9-methods.json` (or one stdin line when it is null). Exactly one JSON line on stdout: `{"text": ...}` or
`{"error": code}` with a code above. stderr is discarded; an output that contains the key is replaced by
`provider_invalid_output`: the worker looks for the key in the raw bytes and again in the decoded text it would return,
so no JSON spelling of it (`\u` escapes of some or all characters, an escaped solidus) passes (Codex R7 24e4ac10,
finding 1). Never print the key, the request or a provider error body (providers echo keys).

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
  token and then revokes every earlier broker token and no other token. A token counts as a broker token when it
  carries the K9 mark (`meta` `k9` = `k9-broker`) or holds the policy `k9-broker` among its token or identity
  policies, so a broker-policy token without the mark (made by hand or by an earlier step) does not survive a
  provision either (Codex R7 24e4ac10, finding 2).

The integration test proves the conditions of unit 0066: (a) no reader of another account, method, mount or token
API, no widening policy, parameter or alias (aliases with glob characters are refused by OpenBao with 400);
(b) the broker revokes nothing, provisioning revokes only the earlier broker token and its children; (c) the 168 h
period, renewal and expiry; (d) one role per method.

Codex conditions before K9 is switched on (msg_15d9e80d, 7. 12. 2026):

1. Binding: with two accounts of one method the server issues a lease only for the account bound to the admitted
   call. The reader role accepts any account alias of its method, so the ACL template alone does not prove it; the
   broker decides from the database (`k9_work_scope`, the ticket, the worker UID) before any token exists, and a
   lease request names only its ticket (a request that also names an account, a reference or a connection is
   refused). The integration test counts the reader tokens in the OpenBao audit by alias HMAC: every admitted work
   or verification mints exactly one, for the bound account; changed UUIDs (superseded or another connection,
   generation, case, an account id used as connection, a forged ticket, a lease naming an account, a reference
   swapped to another account's leaf, a rebinding by a worker or the console) mint nothing and call no provider.
2. Recovery holder: K9 holds no recovery right. The delivered credential has only the broker token, its accessor
   and the cluster id; the broker and reader policies have no `sys/` path and no `sudo`; their tokens are refused
   seal, step-down, rotation, raft snapshot and peers, policies, audit, mounts, auth, orphan tokens, roles and
   identity; no K9 file calls unseal, rekey, root or recovery generation or snapshot endpoints. The ceremony of
   the first initialisation (Infra, VM 119) gives the unseal and recovery shares to the owner (PGP handoff) and
   keeps a copy that does not depend on .230 being up; the .230 vault may hold only the K9 broker credential,
   which is not a recovery right.
3. Recovery after an outage: restarts of the broker, the workers, the lease helper and OpenBao, a sealed start
   and a reboot with an empty /run are proven by the integration test (scenarios 5 and 10); the vault itself is
   restored from a raft snapshot across instances in test-local-vault. The integration test also restores the
   running OpenBao from a raft snapshot taken before a rotation and before a new account: the unchanged accounts
   verify and work with their stored keys, no key entered again; the rotated and the new account fail with
   `vault_unavailable`, the older restored key is never leased and no provider is called; the key entered again is
   written over the restored version with CAS and the older version is destroyed; an account whose leaf the
   restore lost is removed through the route. A restore loses only what owners changed after the snapshot, so the
   snapshot schedule of the ceremony (Infra) sets that window; the owner sees `failed` with `vault_unavailable`
   as soon as the broker has reconciled (Operations) and enters the key again. `tools/test-k9-restore.sh` restores
   cold copies of MariaDB and OpenBao, separately and together, and boots them in the order of VM 119.

## Operations

* Installation: `install-k9.sh <mariadb socket> --product` or `--ecosystem` (VM 119). Without a flag, as
  setup-ubuntu.sh runs it on every installation step, it keeps the mode in `/etc/redimo-nexus/k9-credential-mode`,
  so a later setup run never switches VM 119 back. The mode file holds exactly `ecosystem` or `product` and a
  newline; any other content (empty, another word or case, a space, a carriage return, a second line, a directory)
  and a credential drop-in without a mode file stop every run except `--remove` before any change, with one line
  that names the file and no service tool called (Codex R7 24e4ac10, finding 3). Product is the default only for a
  new installation (no mode file and no drop-in). After `daemon-reload` the script reads back over D-Bus which
  credential systemd itself holds for the broker (`busctl get-property org.freedesktop.systemd1 <unit>
  org.freedesktop.systemd1.Service LoadCredential LoadCredentialEncrypted`; `systemctl show` prints them as
  unprintable) and fails, before anything is enabled, unless it is exactly the credential of the mode; on success it
  prints `K9: systemd holds the <mode> credential of the broker.` (finding 4). Runbook C repeats the same read as an
  independent check after the step. The broker starts when its credential exists: product
  `/etc/redimo-nexus/credentials/k9-broker-token.cred` (systemd-creds, TPM2 if present) from the vault owner step;
  ecosystem `/run/redimo-nexus-k9-cred/k9-broker-token`, delivered from the .230 vault after every restart (Infra
  step together with the TLS key). When the credential exists, the script resets and restarts the broker; when the
  drop-in changed and the credential is not there yet, it stops a broker that still runs with the previous one. A
  start without the credential file ends before the broker runs with 243/CREDENTIALS (systemd 255 cannot load the
  source); an invalid credential makes the broker exit 78 with `credential k9-broker-token is missing or invalid`
  and no value. `RestartPreventExitStatus=78 243` keeps both from restarting in a loop; the delivery step starts the
  broker.
* Accounts: `nexus-k9` and `nxv-<provider>` are system accounts with the home `/nonexistent` (none is created), the
  shell `/usr/sbin/nologin`, their own primary group and no other group, no password and no sudo. The group
  `nexus-k9-workers` (of `readers.sock`) comes only from `SupplementaryGroups=` of the broker and worker units; a
  static membership left by an earlier release is taken away. An existing account with another home, shell or primary
  group, or in another group, stops the run before any change; a repeated run changes no account file.
* Units: `install-k9.sh` is the one step that installs the K9 units, and `install-k9.sh <mariadb socket> --remove`
  the one that removes them on a return to a release without K9 (units, enablement and drop-in go; accounts,
  adapters, the mode file and the MariaDB login stay). Release file names allow no `@`, so the worker template is
  released as `redimo-nexus-k9-worker.service` and `.socket` and installed under the fixed names
  `redimo-nexus-k9-worker@.service` and `.socket` (`INSTALLED_AS` in `nexus_upgrade.py`, hook d, so `plan
  --system-installed` checks the installed copies). Every unit must match its line in the release's `SHA256SUMS`,
  no target may be a link, a release name of the template must not be installed; `systemd-analyze verify` checks
  the installed units before `daemon-reload`, and a refusal puts the previous units back without a reload.
  `nexus_upgrade.py` never writes or removes system files, it only compares them. An upgrade that adds or changes
  K9 units (from a release without K9 it is class 3) runs three steps from the new release:
  `install-k9.sh <mariadb socket> --units` (accounts, the units verified and reloaded, nothing enabled; no mode
  file, drop-in, adapters or MariaDB, because the role `nexus_k9` exists only after `apply` has run unit 0066), then
  `apply --fenced --system-installed`, then `install-k9.sh <mariadb socket>` once more (`--ecosystem` for the first
  K9 release on VM 119, later without a flag, which keeps the mode; it adds the mode file, the drop-in, the adapters,
  the MariaDB login and the enablement). `plan --system-installed` shows
  the same check as `apply`. Its return paths leave the K9
  units installed: `rollback` does not look at system files, and a failed `apply` switches the release back without
  touching them. Every return to a release without K9 therefore runs `install-k9.sh <mariadb socket> --remove` of
  the release being left: before `apply` to the older release (otherwise `plan` and `apply` refuse with "dropped by
  the release, still installed"), and after a `rollback` or a failed `apply`. `--remove` stops the loaded K9 units
  and fails while any of them is still loaded after `daemon-reload`. A new installation (setup-ubuntu.sh, hook b)
  installs the same units with the same SHA-256.
* After a reboot OpenBao starts sealed: every action answers `vault_locked` until the vault is unsealed; then
  everything works without entering a key again.
* Reconcile: when the vault is ready at the broker start, and again each time it becomes ready after a sealed or
  unreachable period, the broker reconciles MariaDB with OpenBao without a restart. An account whose leaf has another
  current version than the database, or whose version is destroyed or deleted, waits as `failed`/`vault_unavailable`;
  replaced versions are destroyed; the leaf of a removed account that a restore brought back is destroyed. It writes
  one journal line `k9-broker: reconcile held=N destroyed=N skipped=N` (counts only); an account the vault refused
  is skipped and reconciled at the next transition or broker start.
* A rotation whose database step fails after the vault write leaves the account `failed`/`vault_unavailable`; the
  owner enters the key again.
* Restore of MariaDB and OpenBao together from an older copy (Infra, restore procedure): start MariaDB, start OpenBao
  (sealed), run `k9-admin.py after-restore` (root, MariaDB socket), then unseal. Both stores agree with each other,
  so nothing in them tells that keys rotated or removed after the copy are back; the step holds every account that
  is not removed as `failed`/`vault_unavailable` and prints counts only `{"held","accounts","vault"}`. Each owner
  then verifies (key unchanged since the copy), enters the key again or removes the account.
* Never restore MariaDB older than OpenBao. A leaf without an account row (an orphan of that order) is never
  leased, because no account and no reader token refers to it, but the broker cannot find it (no LIST, Codex
  condition); the vault owner lists `nexus/metadata/` with an administrator token and removes it.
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
* `bash tools/test-k9-restore.sh /usr/local/bin/bao` in the same kind of container: cold copies of MariaDB and
  OpenBao restored separately and together, the boot order of VM 119 with the broker started sealed, reconcile,
  `after-restore`, a rotation cut after the vault write, and the same canary scans. Output is metadata only.
* `bash tools/test-k9-install-mode.sh` as root in the same kind of container: `install-k9.sh` with stand-ins for
  systemctl, busctl and mariadb (modes, damaged mode files, the systemd read-back, accounts, units, `--units`,
  `--remove`).
* Scope: the integration test runs two of the 11 methods of `k9-methods.json` (`groq_vault_api`,
  `anthropic_vault_api`) with a mock provider and the example adapter, and proves the K9 path (vault, broker, lease,
  worker, binding, consent, restore) with synthetic keys. It does not prove the adapter of any real provider: each
  method gets its adapter (vlákno Grok Boti a poskytovatelia) and its own test before it is offered (Codex R7
  24e4ac10, finding 5).

## Clicks for the user

Connecting a key: open the provider in the wizard, paste the key, one click "Pripojiť" under the consent sentence
(store and verify in one step; the label is prefilled and editable, a single method is selected automatically) -
2 clicks and a paste. Rotation: the same in the account row; removal: 2 clicks (remove, confirm).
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
* Alerts are outside K9: Infra monitors `sys/seal-status` and the reconcile journal line (`held` above 0).
* The restore procedure of VM 119 (Infra) gets the `after-restore` step and the MariaDB-not-older-than-OpenBao rule.
