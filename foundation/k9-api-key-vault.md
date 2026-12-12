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
| `k9-consent-text-sha.sql` (unit 0074) | MariaDB | `k9_consent.consent_sha256`: the SHA-256 of the consent sentence shown at the click |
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

Route contract version 3 (row 2000930): version 2 with the model change of section Model change. It also has the wallet
actions of section Wallet grants (2001318). Version 2 (12. 12. 2026): version 1 with the read-only action `methods`. Body JSON, at most 32000
bytes. Answers are JSON without key, reference or path.

| action | required | optional | answer |
|---|---|---|---|
| `consent_text` | | | `{"version","lang","text","sha256"}` (answers also while the vault is sealed) |
| `methods` | | | `{"methods": [{"id","adapter"}, ...]}`: every vault method, `adapter` `true`, `false` or `null` (answers also while the vault is sealed) |
| `list` | | `provider` | `{"accounts": [view, ...]}` |
| `status` | `account_id` | | view |
| `store` | `provider`, `access_method`, `label`, `credential`, `request_id`, `api_consent`, `consent_version`, `consent_lang`, `consent_sha256` | `model`, `expected_model` | `{"account_id","state":"key_saved","key_saved_at","generation":1}` |
| `rotate` | `account_id`, `credential`, `expected_generation`, `request_id`, `api_consent`, `consent_version`, `consent_lang`, `consent_sha256` | `model`, `expected_model` | same with `generation+1` |
| `verify` | `account_id`, `expected_generation`, `request_id` | `model`, `expected_model` | `{"account_id","state":"verifying"}` |
| `model_preview` | `agent_id`, `connection_id`, `generation` | `model` | see Model change |
| `model_apply` | `agent_id`, `connection_id`, `generation`, `expected_revision`, `model`, `request_id` | | see Model change |
| `wallet_grant` | `connection_id`, `generation`, `expected_generation`, `wallet_scope`, `request_id` | `expires_in_days` | see Wallet grants |
| `wallet_revoke` | `connection_id` | | see Wallet grants |
| `wallet_status` | `connection_id` | | see Wallet grants |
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

Methods (route contract version 2; architect 12. 12. 2026 for the wizard of Konzola, 2000938): `methods` answers
every `vault_worker_api` method of the K9 table (the catalogue `provider-access.json` read with `k9-methods.json`,
the table `store` accepts), sorted by `id`, each as `{"id": "<method>", "adapter": true|false|null}`. The value
comes from the broker's one adapter check (`Broker.adapter_present`), which also guards `store`, `rotate` and
`verify`, never from a second list: `false` when the adapter file `/etc/redimo-nexus/k9-adapters/<method>` does not
exist, so `store`, `rotate` and `verify` of that method answer 400 `unsupported_method` before the vault, a worker
or a request, account or consent row (`rotate` since R6, 2000951: an account stored before the guard or whose
adapter was taken away keeps its key); `true` when the file exists (the worker still judges its type, mode and
owner); `null` when the check itself failed (the journal names the method and the errno or error class; `store`,
`rotate` and `verify` go on to the worker as before). The check runs at every request, so an adapter installed or
taken away shows at once.
`methods` reads neither the database nor the vault and answers also while the vault is sealed; it names no account,
reference, path or key. It takes the route of every other action: the owner check of `nexus.py` (owner UID or
`X-Nexus-Key`) before the body is read, the size limit, the audit principal, the peer check of the console socket
(`nexus-console` only) and its request slots. The wizard uses it to offer only methods this installation can
connect; the guard of `store`, `rotate` and `verify` stays as the second safeguard. A console or broker of version 1
answers `methods` with 400 `invalid_request`: the adapter state is then unknown.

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
`consent_sha256` comes with unit 0074 (`k9-consent-text-sha.sql`, register `schema-migrations.json`, data_class row
with unit_id `0074`): an expand unit, the column is nullable; the migrator runs it once (not rerunnable) and a later
start of the migrator does not run it again or change anything; consent rows written before it keep NULL (a broker
of the previous release, which never stored a key, writes no value); on a return to the previous application the
column stays (No-Delete) and that broker leaves it NULL. This broker always writes it. The test on a real MariaDB
is run by the owner in the workshop. Never a key or any part of it; a repeated `request_id`
adds nothing; a refused request (conflict, busy, sealed vault, consent_stale) leaves no row.
A `request_id` belongs to one actor, account, action and generation (Codex R7 07c0c52, F5): the comparison of a
repeated request covers every field but the key, among them `actor`, `account_id`, `expected_generation` and the
consent triple. The same actor repeating the same request gets the recorded answer and no second row; the same
`request_id` from another actor, or for another account, action or generation, is 409 `conflict` before any row is
written and before the vault is called. The actor comes only from the server session (`guard_owner` of nexus.py),
never from the body. Showing the text `consent_text` served and a new click after a 409 (`consent_stale`, or
`conflict` with a new `request_id`) belong to the wizard (owner: Konzola). The broker may insert and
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

`balance` (2001318) is an action of the console socket only, not of `k9_console.ACTIONS`: the browser never sends
it. `k9_client.deepseek_balance(connection_id, generation)` calls it for the DeepSeek row of the owner card, only
after `authorize_deepseek` of `k9_wallet` allowed that selection. Fields `connection_id` and `generation` (readiness
generation of the selection), nothing else. Only `deepseek_vault_api` (else 400 `unsupported_method`). It admits
the selection like `work` and needs the owner's valid wallet grant (section Wallet grants) in the transaction of the
admission and again after the read, else `consent_required`, and an answer read meanwhile is discarded; another
account, credential generation, key version or vault reference after the read is `conflict`. The ticket has the
purpose `balance`: the lease admits the selection again and must name the same account. The worker runs the adapter
action `balance` (at most 20 s, model '', no prompt): one GET /user/balance with the key of the account. Answer
`{"balance": {"is_available", "balance_infos"}}`, exactly those two fields of the provider's answer; anything else is
`{"error": "provider_invalid_output"}`, other errors as `work`. `k9_client.deepseek_balance` gives the caller the
`balance` object or `None`, never a code.

## Wallet grants (2001318, unit 0094)

The owner card reads a DeepSeek wallet (`balance`: one GET /user/balance, no prompt) only with the owner's explicit
grant for exactly that connection. An API key, a successful verification, `api_allowed` or a single visible account
is never a grant. Tables `k9_grant` and `k9_grant_event` (`k9-wallet-grant.sql`); rows are never deleted.

* `wallet_grant` (route `/api-key-account`; the console adds the actor): `connection_id`, `generation` (readiness
  generation of the selection), `expected_generation` (credential generation of the account), `wallet_scope`
  `connection_exclusive` (the owner attests that the whole wallet belongs to this connection), `request_id` and
  optional `expires_in_days` 1-366 (default 90). It admits the selection like `work` (active binding, ready account,
  current readiness row) and records the grant with a `granted` event. `conflict` for another credential generation
  and for not exactly one active binding of the account (shared or unclear wallet); `unsupported_method` for any
  method but `deepseek_vault_api`. Every valid grant of the account or on the connection is revoked and replaced:
  the one of the same connection, stale ones of a connection the account is no longer bound to (after a
  reassignment) and stale ones of an account bound to this connection before (a replaced key). The same
  `request_id` again answers its recorded grant, another connection, generation or actor with it is `conflict`.
  Answer `{"grant_id", "connection_id", "expires_at", "revoked"}`.
* `wallet_revoke` (route `/api-key-account`; actor added): `connection_id`. Revokes every unrevoked grant of the
  connection, each with a `revoked` event; needs no current binding. Answer `{"revoked": n}`.
* `wallet_status` (route `/api-key-account`; actor added): `connection_id`. The card's view of the grant: answer
  `{"grant": {"grant_id", "connection_id", "expires_at", "revoked": false} | null, "effective": bool}`, the newest
  valid grant on the connection and whether it is in effect for this owner now (the check of `wallet_check`). A
  grant that is not in effect (rotation, reassignment, replaced key, another owner) shows `effective: false`; the
  owner grants again or revokes. Nothing is written, no provider is asked and no wallet value is read.
* `wallet_check` and `wallet_revision` are console-socket actions of `k9_wallet` only, not in
  `k9_console.ACTIONS`. `wallet_check` answers `{"allowed": true}` only for an admitted selection with exactly one
  valid grant of this owner: not revoked, not expired, the same connection, readiness generation and credential
  generation, exclusive scope, exactly one active binding of the account and no other valid grant of the account or
  on the connection. `wallet_revision` answers the SHA-256 of the release (`SHA256SUMS`), the grant event counter and
  the owner's valid grants with whether each is in effect now; it changes on a grant, revocation, expiry, rotation,
  reassignment and a new release, also when a revocation and a new grant restore the same grants.
* `balance` requires the valid grant in the transaction of the admission and again after the read; otherwise
  `consent_required`, and an answer read meanwhile is discarded.
* `k9_wallet.hooks(store, uid, actor, owner)` gives nexus.py the two hooks of
  `owner_overview.private_vault_snapshot` for `/owner-limits` and `/owner-limits/scope`: `authorize_deepseek`
  re-reads the owner's current selection (`owner_limit_cards._bindings`) and asks `wallet_check` on every call;
  `grant_revision` mixes `wallet_revision` with the owner. When the broker does not answer, the revision is that of
  the unavailable authority, never a valid one: no wallet row, and the rest of the page works (no 403 for the route).
* The grant button of the card belongs to Konzola. Until it exists no grant is made and no wallet is read. Retention
  of both tables (data_class `audit_chain`) is confirmed by the lawyer before the public release, like `k9_consent`.

## Model change (contract K3 v4 and D1, release 6)

Route contract version 3 (row 2000930): version 2 with the model of an account and its change by the owner. Contract
`K9-KONTRAKT-ZMENA-MODELU-K3-v4.md` with addendum D1; measurement `tools/test-k9-model-change.sh` (C1-C5, M-1 to
M-13).

Model list. A method of `k9-methods.json` may carry `models`: items `{"id","label","source","read_at"}` and at most
one `"default": true`, nothing else (`k9_protocol.model_list`). Without the field the method keeps the behaviour of
release 5 (`catalog.state` `missing`). A list that breaks a rule is `invalid`: `store`, `rotate`, `verify`, `work`
and `model_apply` of that method answer 400 `unsupported_method` before the vault, a worker or a row; `list`,
`status`, `model_preview` and `remove` still answer. The release unit test (`test_k9_unit.py`,
`K3ShippedModelLists`) fails on a broken shipped list, on a shipped adapter without a model rule, on an id the
method's adapter rule does not accept, and on a method whose adapter refuses the empty model without a default
item (its account without a pinned model would send '' and fail the check; 2001375). A list of a method whose
adapter the release does not ship is not checked: the broker closes that method. The broker reads the file at
start: a new list is a new release and a broker restart.

Effective model E (`effective`): the pinned `model` of the account, else the default item of a valid list, else ''
(origin `adapter`: the adapter decides). Served model S (`served`): '' from the caller takes E; a pinned or default E
admits only itself (another model of the caller is 409 `conflict`); a null account of a valid list without a default
admits no model of the caller (`conflict`); only a method without a list takes the caller's model (origin `caller`),
as in release 5. No default model is written in code.

Confirmation. `confirmed_model` is the model the owner last confirmed (`confirmed_origin` `owner`, or `migrated` from
unit 0092 for an account of release 5 with a pinned model), `confirmed_source` the sha256 of the `k9-methods.json` it
was computed from. `store`, `rotate` and `verify` take an optional `expected_model`, the model the card showed. With
it, a pinned account whose E differs is 409 `conflict`, an unpinned one 409 `stale_model`; an equal value confirms E
in the same transaction. Without it a paid call (`verify`, `work`) of an unpinned account answers 409
`model_unconfirmed` while the confirmed model is NULL and 409 `stale_model` while it differs from E (for example after
a new default). A refusal writes no request, consent or account row, calls no worker and writes nothing to the vault.
The refusals `stale_model` and `model_unconfirmed` of `verify` carry `record`; `store` with `stale_model` has none
(there is no account yet). `work` never changes the confirmation.

View fields (`list`, `status` and `record`): `model`, `effective_model` `{"id","origin","listed"}`,
`confirmed_model`, `confirmed_origin`, `model_stale` (unpinned and confirmed ≠ E), `model_unconfirmed` (unpinned
and confirmed NULL), `catalog` `{"state","revision"}` (revision: the first 12 hex digits of the sha256 of the
canonical list), `revision` (the account's model revision) and, by D1, `target`
`{"agent_id","connection_id","generation"}` of the visible active binding of the account, else `null`. The target
is formed after the visibility filter of the binding: a hidden xai binding drops the joined target columns too, and
an account with more than one active binding is listed once, without `connection_id`, with `target: null`. `list`
and `status` do not judge the target; `model_preview` and `model_apply` do (`stale_target`, `busy`). The top-level
`generation` stays the account generation. Only `list` without a `provider` filter answers `"operations":
["model_preview","model_apply"]` next to `accounts`; a filtered `list` answers exactly `{"accounts": [...]}` as in
release 5 (D1.7). The card offers a model change only when the server names it, and K9 releases the operations in
the product only after the measurement passed.

`model_preview` answers `{"target","record","revision","models","selectable","model_change","changes"}` with no
lock and no write: `models` the list in file order, `selectable` the ids the owner may choose (a pinned listed model
drops out; a retired pinned model offers the whole list; a null account chooses from two or more items, and from a
single item only when it is not the default), `changes` the change a given `model` would make (outside the list
400 `model_unsupported`, the current model 400 `no_change`). `model_apply` makes one change and answers
`{"request_id","target","record","revision","changes"}`: the account's `model`, `model_revision` + 1 and the
confirmation (`owner`) change, its generation, key version and vault reference do not; one row in
`k9_model_change` keeps the actor, the target, the account generation, the old and new model and revision and the
answer. A repeated `request_id` with the same fields, concurrent or later, and `result` with it return the stored
receipt with `"replay": true` (the first answer has no `replay`, D1.6): a historical record of what was written,
under which target and revision, not the current state or a current authorisation. Nothing is written and the target
is not judged again; a target hidden now (an xai connection no longer in `xai_k9_account_target`, a removed account)
is left out: `target: null` and `agent_id`, `connection_id` and `generation` of `record` null. Other fields are 409
`request_mismatch`. Both operations judge the target at every call, each in its own transaction (`model_apply`
after the row lock); a preview is no authorisation for an apply, and `stale_target` and `busy` carry no record. Order: the account fence (at most 30 s, else 409 `busy`), the row lock (at most
10 s), then the target is judged again: the binding must be the active and current (selected) connection of the
agent with the same generations and the account in `key_saved`, `ready` or `failed`, else 409 `stale_target`
(`verifying`: 409 `busy`); another revision is 409 `stale_revision` with `record`, `revision`, `models` and
`selectable`. `rotate` holds the fence over both of its transactions, so an apply waits for it and then sees the new
binding (`stale_target`). Both operations need the owner principal of the session: the console adds `actor`, and
without a session it answers 403 `{}`.

Journal: one line per admitted `verify` or `work`, `k9-broker: admit action=<verify|work> account=<uuid>
model=<S|unknown> origin=<pinned|default|caller|adapter> catalog=<revision|->` and, for `verify`,
` request=<uuid>`; never a prompt, a key, anything derived from one or an answer.

Unit 0092 (provisional number: the Integrator assigns the final one at the end of the order) `k9-model-change.sql`,
expand and rerunnable: the columns `model_revision`, `confirmed_model`, `confirmed_origin` and `confirmed_source` of
`k9_account`, the table `k9_model_change` (the broker may insert and read it), `agent_id` at the end of the view
`k9_work_scope` and their data_class rows. An account of release 5 with a pinned model gets `confirmed_model = model`
with origin `migrated` and the sha256 of the release 5 `k9-methods.json`; one without a model stays NULL, so its first
paid call is `model_unconfirmed` until the owner confirms the model the card shows (`verify` with `expected_model`)
or chooses one (`model_apply`). A repeated run changes nothing.

Restart: a verification cut by a restart ends `failed` with `provider_unreachable` and with the model and origin it
was admitted with (kept with the running request); one admitted by a broker of release 5, which kept no model, ends
without them.

## Adapter runtime contract (W2-W5)

`/etc/redimo-nexus/k9-adapters/<method>` (released as `k9-adapter-<method>.py` with its line in `SHA256SUMS` and installed without the suffix by
`install-k9.sh` from a copy checked against that line; any other `k9-adapter-*` file, or one without its line, stops
the installer before a change), root-owned, not writable by
others, run by the worker with argv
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
  `k9-admin.py provision` (root, administrator token on stdin) first checks the vault: unsealed and, with
  `--expect-cluster-id ID`, exactly the cluster_id kept outside the vault and MariaDB being restored (the owner's independent
  installation record); `--first` only for the first
  provision of an installation and only while no broker token exists; exactly one of the two is required. Then it
  writes the policies and roles, creates a new broker token, revokes every earlier broker token it inventoried and no
  other token, and checks that the new token is the only broker token left. The inventory is bounded (Codex R7
  07c0c52, F2): it is the accessor list of the token store (`LIST auth/token/accessors`) and nothing else, and a
  listed token counts as a broker token when it carries the K9 mark (`meta` `k9` = `k9-broker`) or holds the policy
  named `k9-broker` among its token or identity policies, so a broker-policy token without the mark (made by hand or
  by an earlier step) does not survive a provision either (Codex R7 24e4ac10, finding 2). Equivalent rights under
  another policy name, through another auth method (an entity of another mount, a role or login that is not a token
  of the token store) or through a token that holds a policy granting the same paths are not inventoried and not
  revoked; the vault owner must not create such grants. Every listed token is looked up: only a token the second
  listing no longer holds counts as gone (a used reader token between the listing and its lookup); a failed lookup
  of a token still listed (403, 5xx, a timeout, an answer of another shape) or a failed listing stops the provision
  with `ProvisionStopped`, before any change at the first inventory and without a credential at the check after the
  revocation (run `auth/token/tidy`, remove the fault, then repeat); a partial inventory never ends as
  `broker_tokens=1`. Stderr gets the evidence line `k9-admin: provision cluster_id=ID revoked=N
  broker_tokens=1`; a provision that stops exits 1 with `K9 provision stopped: <reason>; no credential was issued.`
  (Codex, posudok 24.6 v2). The credential always carries the cluster_id: the broker refuses one without it (exit 78)
  and never takes the identity of the vault that answers.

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
   keeps a recovery record independent of the installation. The local broker has no recovery right.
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

* Installation and recovery of the local broker credential are described in [K9-PRODUCT-MIGRATION.md](K9-PRODUCT-MIGRATION.md).
  The release writes the product marker as soon as systemd holds the product credential (read back over D-Bus).
  An unexpected or historical configuration stops setup before it changes the host.
  The broker credential fails in three different ways, each with its own sign in `systemctl status
  redimo-nexus-k9.service` (R7 of 1ff6e37, finding N5):
  - Missing or empty (before `k9-admin.py provision`): systemd skips every start of the unit
    (`ConditionFileNotEmpty=`, `ConditionResult=no`, the unit stays inactive); there is no exit status, nothing
    restarts and the sockets stay active, also after a cold start. A client that connects to the `console` or
    `readers` socket before the provision does not start the broker either; on systemd 255 that socket then stops
    with `Result=trigger-limit-hit`. The condition is read only at a start, so removing the file does not stop a
    broker that is already running.
  - Present but systemd cannot load it (a damaged file): every start ends with status 243 (`CREDENTIALS`) in
    `ExecStartPre`, which `RestartPreventExitStatus=` does not cover; after 10 starts within 5 minutes the unit stays
    failed (start limit), and on systemd 255 the `console` and `readers` sockets fail with it
    (`Result=service-start-limit-hit`). Resetting the limit without fixing the file only starts the same failures
    again.
  - Loaded but refused by the broker (a document without a token or `cluster_id`): the main process exits 78 and is
    not restarted.

  The way back from each: before the first provision the installation owner runs `k9-admin.py provision --first`.
  Otherwise the owner first checks the storage and that systemd hands the credential to the service: a fault of the
  storage or of the environment is fixed without a new token, which would revoke the stored one. Only a credential
  confirmed lost, or a document or token confirmed invalid in this installation's vault, is replaced with
  `k9-admin.py provision --expect-cluster-id ID`; a damaged file may also be removed (the broker then waits as
  without a credential). Then the owner runs `install-k9.sh` again. The installer resets the start limits of the
  broker and of every socket, starts the sockets, restarts the broker when its credential is there, and succeeds only
  when systemd carried out the restart, a broker that ran before has a new main process, the broker keeps running
  (active, the same main process and no restart for six seconds) and every socket is active; otherwise it names the
  state of the broker and stops. Without a credential it says that the broker waits, or that a broker started
  earlier still runs with the credential it loaded then and will not start again until the credential is back.
  The installer records the mode as soon as systemd holds the credential; a socket or a broker that is not active
  stops the run with the mode recorded, and a plain rerun after the fix completes it. Under the product marker an
  ordinary update replaces a product drop-in of an earlier release that differs only in comments; any other drop-in
  stops the update.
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
  --system-installed` checks the installed copies). Every unit, the credential drop-in and every adapter must match its
  line in the release's `SHA256SUMS`, and a release name of the template must not be installed. Local state is not
  overwritten: each target must be absent or a regular `root:root` file with the mode it is installed with (0644,
  adapters 0755), and each directory of K9 absent or root's and writable by root only; a directory that exists is used
  as it is. Anything else stops the run before any change. Each file is copied under a temporary name beside its live
  name and checked again (content, owner `root:root` and mode), the checked copies are written to the disk, and only
  then are they renamed into place. `systemd-analyze verify` checks the installed units before `daemon-reload`. Until
  systemd holds the credential of the mode after the reload, any failure (a refusal, a failed rename, an adapter, the
  MariaDB login, the reload, the credential read over D-Bus) or a signal puts back every file the run replaced the
  same way, as checked copies renamed into place with the bytes, owner, group and mode each file had (bytes and
  metadata are compared, also where the bytes did not change). A file that was absent goes again only while it is the
  copy the run published, a directory the run made goes when it is empty, and systemd is reloaded once more when it
  had read the new units. If one cannot be put back, the previous copies are kept and the installer names their
  directory. The renames are one per file, not one transaction: after a crash of the host during them each live unit
  is a complete file of the previous or of the new release. Running `install-k9.sh` of the intended release again
  makes the set whole (the previous release for a return, `--remove` when there was no K9 before). Temporary files
  carry the identifier of their run, which the run records in `/var/lib/redimo-nexus-k9-runs` and takes away when none
  of its files is left; a later run removes only the files of recorded runs (the ones a crash left), and a file with a
  K9 prefix that no run recorded stays, with a note of how many there are (No-Delete).
  `nexus_upgrade.py` never writes or removes system files, it only compares them. An upgrade that adds or changes
  K9 units (from a release without K9 it is class 3) runs three steps from the new release:
  `install-k9.sh <mariadb socket> --units` (accounts, the units verified and reloaded, nothing enabled; no mode
  file, drop-in, adapters or MariaDB, because the role `nexus_k9` exists only after `apply` has run unit 0066), then
  `apply --fenced --system-installed`, then `install-k9.sh <mariadb socket>` once more (it adds the mode file, the drop-in, the adapters,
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
  one journal line `k9-broker: reconcile held=N destroyed=N skipped=N` (counts) and, before it, one line
  `k9-broker: reconcile skipped account=<UUID> code=<code>` for each account the vault refused (never a value). A
  skipped account gets no work (`vault_unavailable`) until a later reconcile covers it; the broker tries again every
  30 s and counts the reconcile as done only with `skipped=0`. Neither `held=0` nor a running broker proves that
  every account was checked; the restore procedure reads `skipped=0` (Codex, posudok 24.6 v2). The database row of a
  skipped account keeps its recorded state, but the owner never sees it as ready meanwhile (Codex R7 07c0c52, F6):
  `list` and `status` show `vault_unavailable` for it until a reconcile covers it (`verified_at` stays the time of
  the last verification, it is not a new one). The retry needs no other event: once the fault is gone the next 30 s
  retry reconciles the account, it gets work again and is shown as recorded.
* A rotation whose database step fails after the vault write leaves the account `failed`/`vault_unavailable`; the
  owner enters the key again.
* Restore of MariaDB and OpenBao together from an older copy (Infra, restore procedure). Both stores agree with each
  other, so nothing in them tells that keys rotated or removed after the copy are back. The order (Codex, posudok
  24.6 v2):
  1. Work stops; the K9 sockets and the broker stop before OpenBao (a waiting client would start OpenBao with the
     broker, `Requires=`, incident 4.1); MariaDB and OpenBao come back from the same copy.
  2. Start MariaDB, start OpenBao (sealed; the K9 units may run, every action answers `vault_locked`), run
     `k9-admin.py after-restore` (root, MariaDB socket). It holds every account that is not removed (`key_saved`,
     `ready`, `verifying`, `failed`) as `failed`/`vault_unavailable` and prints counts only
     `{"held","accounts","vault"}`. `"vault":"sealed"` confirms the order; any other value is an incident (work may
     have run between the unseal and the step). Unseal only after the step succeeded.
  3. Compare `cluster_id` of `sys/seal-status` with the record kept outside the restored pair (the owner's recovery record). On a mismatch the accounts stay held and the procedure stops: a new credential
     does not cure references to another cluster.
  4. `k9-admin.py provision --expect-cluster-id ID` after every restore of OpenBao from an older copy, also when the
     current credential still works: the copy may bring back broker tokens revoked after it. The evidence line must
     read `broker_tokens=1`. A restored broker token is valid while less than 168 h passed between its last
     successful issue or renewal recorded in the copy and its use after the restore; the age of the copy alone
     decides nothing, and the provision ends that token either way.
  5. Store the new encrypted credential locally (the provision default),
     `systemctl reset-failed` and `systemctl start` the broker; its journal must show `reconcile ... skipped=0`.
  6. Each owner decides per held account, against their own record outside the restored pair, before it is used
     again: verify (key unchanged and use still authorized after the copy), enter the key again, or remove. The
     decision is kept with the account UUID and generation, never a value. Without a decision the account stays
     held and nothing is sent to the provider; a key the owner withdrew after the copy is not tried at the provider
     in place of that decision.
* Never restore MariaDB older than OpenBao. A leaf without an account row (an orphan of that order) is never
  leased, because no account and no reader token refers to it, but the broker cannot find it (no LIST, Codex
  condition); the vault owner lists `nexus/metadata/` with an administrator token and removes it.
* An OpenBao restart recreates its socket without the ACL. `PartOf=redimo-nexus-vault.service` restarts the
  broker with it; `ExecStartPre grant-socket` waits for the socket and grants the broker and the workers again.
* Start order and readiness (incident 4.1, 8. 12. 2026: a controller that started the units one by one in
  alphabetical order started the broker before the vault, grant-socket waited for a socket that could not appear and
  the whole start failed). `Requires=` and `After=redimo-nexus-vault.service` make every start of the broker start
  OpenBao first. `grant-socket` then waits at most 60 s in all: for the socket, and after the grant for the active
  vault (`sys/health` 200). It fails the start only when the socket does not appear. A vault that is still sealed, not
  initialized or a standby at the end is no failure: the broker starts and answers `vault_locked` or
  `vault_unavailable` until housekeeping finds the vault ready. Its stdout line in the journal reads
  `{"granted":[...],"vault":"active"|"sealed"|"standby"|"unavailable","waited_s":S}`. With a sealed vault a blocking
  `systemctl start` or `restart` of the broker therefore takes about 60 s (below the default `TimeoutStartSec=` of
  90 s); a controller that unseals after starting the units starts the broker with `--no-block` or unseals first.
* The broker counts the vault ready only as the active node of its installation: `sys/health` 200 with
  `initialized`, not `sealed`, not `standby` and the `cluster_id` of its credential. 503 and 501 are `vault_locked`;
  429, 472 and 473 (a standby) and anything else are `vault_unavailable`. `sys/seal-status` is not enough: after an
  unseal OpenBao 2.7 first runs as a standby that serves reads but refuses writes with readonly storage, and the
  first `renew-self` of the broker failed there until the node took the HA lock (incident 4.1).
* Renewal of the broker token: hourly (`RENEW_EVERY`, or a third of the lease). After the vault answers ready the
  first three refused renewals are retried 1 s apart, later ones every 30 s; the count starts again whenever the vault
  is not ready. Whenever the vault is not ready the broker also marks the renewal due (under the lock of the renewal),
  so the first renewal after an unseal or a vault restart without a broker restart goes at once (2000924).
  Each renewal request writes one journal line, never a value: `k9-broker: vault renew attempt=N ok` or
  `k9-broker: vault renew attempt=N refused code=<code>`, where N counts the refusals in a row before it plus one.
* `Requires=` also means that a client waiting on a K9 socket starts OpenBao with the broker. Whoever stops OpenBao
  for maintenance (the restore below, a change of its data or binary) first stops the K9 sockets and the broker:
  `systemctl stop redimo-nexus-k9-console.socket redimo-nexus-k9-readers.socket redimo-nexus-k9.service`, and starts
  the sockets again once OpenBao runs.
* A broker start ends interrupted verifications as `failed`/`provider_unreachable`, deletes stale lease files,
  destroys replaced versions left by a stop and finishes interrupted removals and abandoned stores (older than 1 h).
  The same sweep runs every minute while the vault is ready. It reads each removal or store again under the
  account's fence and leaves it alone when it finished meanwhile, and a retried removal answers as the finished one
  did, so one removal reaches the vault once (2000965).
* Rotating the broker credential: `k9-admin.py provision --expect-cluster-id ID` and deliver the new credential; the
  old token stops at once.

## Tests

* `python3 -m unittest tools/test_k9_unit.py` (no OpenBao, no MariaDB).
* `bash tools/test-k9-integration.sh /usr/local/bin/bao` as root in a disposable container without network:
  real OpenBao 2.7.3, MariaDB with the registered schema, real UIDs, synthetic canary keys, a mock provider
  that echoes a wrong key in its 401 body. It checks scenarios 1-10 and the conditions (a)-(d), samples every
  process argv during the run and scans the service logs, the HTTP answers, a full MariaDB dump, the OpenBao audit
  and every file of the container for the canaries.
* `bash tools/test-k9-restore.sh /usr/local/bin/bao` in the same kind of container: cold copies of MariaDB and
  OpenBao restored separately and together, the boot order of VM 119 with the broker started sealed, reconcile,
  `after-restore`, a rotation cut after the vault write, the whole restore order (phase i: an account caught in
  verification held, identity, provision ending the restored broker token, `skipped=0`, the owner's decisions before
  any provider call) and the same canary scans. Output is metadata only.
* `bash tools/test-k9-install-mode.sh` as root in the same kind of container: `install-k9.sh` with stand-ins for
  systemctl, busctl and mariadb (modes, damaged mode files, the systemd read-back, accounts, units, `--units`,
  `--remove`).
* Scope: the integration test runs two of the 11 methods of `k9-methods.json` (`groq_vault_api`,
  `anthropic_vault_api`) with a mock provider and the example adapter, and proves the K9 path (vault, broker, lease,
  worker, binding, consent, restore) with synthetic keys. It does not prove the adapter of any real provider: each
  method gets its adapter (vlákno Grok Boti a poskytovatelia) and its own test before it is offered (Codex R7
  24e4ac10, finding 5).

## Clicks for the user

Connecting a key: open the provider in the wizard, paste the key, one click "Pripojiť" under the consent text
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
* The authorized local administrator provisions the broker for the installation. Credentials are only
  stored at the fixed local encrypted path. Provision is a distinct credential-rotation operation.
  For an existing historical source follow K9-PRODUCT-MIGRATION.md before enabling K9.
* Alerts are outside K9: Infra monitors `sys/seal-status` and the reconcile journal line (`held` or `skipped` above 0).
* The restore procedure of VM 119 (Infra) gets the order above (`after-restore`, identity, provision, `skipped=0`,
  owner decisions) and the MariaDB-not-older-than-OpenBao rule.
