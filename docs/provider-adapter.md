# Provider adapter contract

*Slovensky: [sk/adapter-poskytovatelov.md](sk/adapter-poskytovatelov.md)*

`foundation/provider_adapter.py` puts one interface over the native provider modules of this
release. It only delegates. It does not install, sign in or keep a session of its own.
`l0_catalog.API_APPS`, `SUBSCRIPTION_APPS` and `METHOD_APPS` stay the registries, and
`provider_prepare` stays the only installer. Nothing in the foundation calls the adapter yet:
the places to connect are listed at the end.

`ProviderContract` is a `typing.Protocol` that names the eleven operations and
`capabilities()`. `ProviderAdapter` is its one implementation, and `adapter(key)` returns it for
each of the ten keys of `provider-access.json`.

```python
import provider_adapter as pa
grok = pa.adapter("grok")
pa.capabilities("grok")                      # what the code implements, for each mode
grok.install_status()                        # {"state": "not_installed", "native": "available"}
grok.request_install(install_consent=True)   # asks provider_prepare
grok.login_begin("grok_device")              # the challenge of grok_account.begin, unchanged
grok.login_status("grok_device")             # {"state": "login_pending", "ready": False, "native": "pending"}
grok.send(brief, "subscription")             # grok_account.plan(brief)
grok.limits("subscription")                  # {"status": "unknown", "reason": "no_native_measurement", ...}
```

## Modes

| Mode | Access methods of `provider-access.json` | What Nexus can do |
|---|---|---|
| `subscription`, `api` | `nexus_mode` has that value | everything the table below marks |
| `interactive` | no `nexus_mode`, flow `browser`, `device_code` or `api_key` | install the official application and report that it is installed. The owner signs in and works in their own terminal. `send` is not supported |
| none | flow `hosted_app`, `hosted_service` or `cloud_identity` | nothing. These methods are guides and every operation refuses them with `guide_only_method` |

## Operations

| Operation | Delegates to | Result |
|---|---|---|
| `application(method=None)` | `l0_catalog.application` | `{"title", "installed", "modes"}` |
| `install_status(method=None)` | `provider_prepare.status` | `{"state", "native"}` |
| `request_install(method=None, *, install_consent)` | `provider_prepare.request_install` | `{"state", "native"}`. Refused unless `install_consent is True`. An installed application is not requested again |
| `login_begin(method)` | `begin()` of `codex_adapter`, `grok_account`, `qwen_subscription`, `meta_subscription`, `kimi_native` | the module's challenge, unchanged |
| `login_status(method, *, confirmed=None)` | `login_state()`, `status()` or `ready()` | `{"state", "ready", "native"}` and `account_verified` when the module reports it |
| `probe(mode, method=None, *, credential, model, api_consent)` | `connect`, `connect_api` or `finish` | `{"state": "ready", "ready": True, "native": None}`. This is the consented, possibly billed model check that connects a key method. An account sign-in has no model probe |
| `send(prompt, mode, method=None)` | `plan` | the module's answer, unchanged. Only the release's public first assignment is accepted, see below |
| `reset_thread()` | nothing | always `unsupported_operation`: each `plan` is one isolated turn |
| `limits(mode="subscription", *, seat_id=None, connection_generation=None)` | `provider_observations.collect` | the reading with `status` `observed`, `unavailable` or `unknown`, and a `reason` |
| `disconnect(mode, method=None)` | `disconnect` | `{"state": "installed", "ready": False, "native": None}` |
| `uninstall()` | nothing | always `unsupported_operation`: the installer has no removal request |

A missing `method` follows the owner console's rule. Qwen defaults to `qwen_account` for
`subscription` and to `qwen_cloud_intl_standard` for `api`. Otherwise the only method of the
mode is taken. With several methods the call is refused with `select_access_method`.

`send` accepts the text `onboarding.BRIEF` or a text that `manager_bootstrap.is_public_brief`
confirms, and nothing else. The modules of Grok, Kimi, Qwen, DeepSeek, Cerebras, Groq MCP and
Mistral Agents apply this limit themselves. `plan` of Codex, Claude and Meta takes any text, and
there the console applies the limit before the call (`Onboarding.deliver`). The adapter applies
it for all ten keys before any module is called.

## What the code supports today

`application`, `install_status` and `request_install` are supported in every row below.
`reset_thread` and `uninstall` are supported nowhere. A provider and mode that is not listed
supports nothing.

| Provider | Mode | Methods | `login_begin` | `login_status` | `probe` | `send` | `disconnect` | `limits` |
|---|---|---|---|---|---|---|---|---|
| codex | subscription | `chatgpt_device` | yes | yes | no | yes | yes | measured |
| codex | api | `openai_api` | no | yes | yes | yes | yes | unknown |
| claude | api | `anthropic_api` | no | yes | yes | yes | yes | unknown |
| claude | interactive | `claude_personal` | no | no | no | no | no | unknown |
| grok | subscription | `grok_device` | yes | yes | no | yes | yes | unknown |
| grok | api | `xai_api` | no | yes | yes | yes | yes | unknown |
| grok | interactive | `grok_browser` | no | no | no | no | no | unknown |
| qwen | subscription | `qwen_account`, `qwen_cloud_intl_token`, `qwen_cloud_cn_token` | `qwen_account` | yes | token methods | yes | yes | unknown |
| qwen | api | `qwen_cloud_intl_standard`, `qwen_cloud_cn_standard` | no | yes | yes | yes | yes | unknown |
| meta | subscription | `meta_device` | yes | yes | no | yes | yes | measured |
| meta | api | `meta_api` | no | yes | yes | yes | yes | unknown |
| kimi | subscription | `kimi_device`, `kimi_membership_key` | `kimi_device` | yes | `kimi_membership_key` | yes | yes | unknown |
| kimi | api | `moonshot_api` | no | yes | yes | yes | yes | unknown |
| deepseek | api | `deepseek_headless_api` | no | yes | yes | yes | yes | unknown |
| cerebras | api | `cerebras_sdk_api` | no | yes | yes | yes | yes | unknown |
| groq | api | `groq_mcp_api` | no | yes | yes | yes | yes | unknown |
| groq | interactive | `groq_reference_tui` | no | no | no | no | no | unknown |
| mistral | api | `mistral_agents_api` | no | yes | yes | yes | yes | unknown |
| mistral | interactive | `mistral_account`, `mistral_api` | no | no | no | no | no | unknown |

The `api` rows of groq and mistral exist only in a release that packages `groq-chat` and
`mistral-chat`. Without them these two providers are `interactive` only.
`capabilities()` describes the code of the release. Whether an application is installed and
signed in on this node is answered by `install_status` and `login_status`.

## States

| Source | Native value | Adapter state |
|---|---|---|
| the application is verified on disk | none | `installed` |
| `provider_prepare.status`, `request_install` | `available` | `not_installed` |
| | `pending` | `install_pending` |
| | `failed` | `failed` |
| | `unavailable` | `unavailable` |
| `login_state` of `codex_adapter`, `grok_account`, `kimi_native`, `qwen_subscription`, `meta_subscription` | `idle` | `installed` |
| | `pending` | `login_pending` |
| | `ready` | `ready` |
| | `failed` | `failed` |
| | `expired` | `expired` |
| | `unverified` (Meta: signed in, paid allowance not confirmed) | `unverified` |
| `codex_adapter.login_state()` is `ready` and the caller passes `confirmed=False` | none | `reconnect_required` |
| the application is missing or does not offer the mode | none | `unavailable` |
| a key method, from `ready()` | true, false | `ready`, `installed` |
| any other value | | `unknown` |

## Errors

Every error is an `AdapterError` with a fixed `code`. `detail` is a fixed lower-case token of the
delegate, for example `grok_call_failed`, or `None`. Free text of a module, paths and account
data never enter the error.

| Code | When |
|---|---|
| `unknown_provider` | the key has no adapter |
| `unsupported_operation` | the release has no implementation for this provider and mode |
| `invalid_request` | unknown mode or method, missing consent, credential or model, or a value the module refused before any call |
| `application_unavailable` | the application is not installed or does not offer the mode |
| `task_not_allowed` | `send` got anything but the public first assignment |
| `not_connected` | `send` failed and the session is no longer ready |
| `already_connected` | `login_begin` failed and the account is ready |
| `login_failed` | `login_begin` failed otherwise |
| `provider_call_failed` | any other failure of the delegate |
| `catalogue_mismatch` | `check_catalogue()` found a provider without an adapter or a method with an unknown flow |

The Grok and Cerebras modules raise fixed codes, Groq MCP and Mistral Agents partly, the others
free text. The adapter therefore decides between `not_connected` and `provider_call_failed` by
reading readiness once after a failure.

## Limits and the Grok subscription

`limits()` delegates to `provider_observations.collect`. It measures a Codex subscription and a
Meta subscription. Everything else returns `status: "unknown"`, `reason: "no_native_measurement"`
and `source: "external_monitor_required"`.

A Grok subscription therefore cannot pass the dispatch gate today, as read from the code:
- `readiness_personal_transition` gives every personal seat except a Codex subscription the
  required window `credits` (`foundation/agent-readiness.sql:285`). Meta gets its own windows from
  the trigger in `foundation/meta-readiness-windows.sql:16`.
- The console role can write native windows only for Codex (`agent-readiness.sql:309-318`) and
  Meta (`meta-readiness-windows.sql:27`).
- With no reported window `agent_readiness._decision` ends in `quota_unknown`
  (`foundation/agent_readiness.py:111-113`) and the manager is not dispatchable.

Three things are needed. None is built here and the gate is unchanged.
1. A native reading without a model turn. The official application has `grok usage --json`. It
   needs the application's background service, and its output has to be recorded with a real
   account before it is parsed.
2. A seat policy for `grok_device` that names the windows this reading reports, and a write route
   for the console role, as Meta has. Both belong to the owner of the schema.
3. `provider_observations.collect` (line 42) and `AgentDispatch.refresh`
   (`foundation/agent_dispatch.py:194`) extended beyond Codex and Meta. `capabilities()` then
   reports `limits` for Grok and the test table `measured` gets a third row.

## Where the foundation connects it

`foundation/provider_prepare.py`
- `APPS` (17-31) stays the only installer list. The adapter's install targets are the ten keys and
  the `METHOD_APPS` targets `groq-chat` and `mistral-chat`. The test asserts each is in `APPS`.
- `status()` (59-76) and `request_install()` (79-92) are the two calls behind `install_status` and
  `request_install`. They need no change.
- `_install()` verifies with `<module>.<check>()` (127, 148-150). Keep it. The adapter imports
  every native module and should not run in the root worker.
- `serve()` (153-185) accepts one fixed request. `uninstall` needs a second one there. Until then
  the adapter reports it unsupported.

`foundation/agent_dispatch.py`
- `PROBED_API_METHODS` (25-29) states which key method is a model probe. The adapter states the
  same as `probe` in `capabilities()`. The test asserts they agree.
- `AgentDispatch.confirm()` (159-166) decides whether a connect was a model probe (`api_probe`,
  `qwen_probe`, line 164). The same fact is: the method's flow is `api_key`.
- `AgentDispatch.refresh()` (176-227): line 191 `ready(provider, session.mode, session.method)`
  equals `adapter(provider).login_status(session.method)["ready"]`. Lines 194-195 name Codex and
  Meta and call `collect`. That is `capabilities(provider)[mode]["operations"]["limits"]` and
  `adapter(provider).limits(mode, seat_id=..., connection_generation=...)`.
- `AgentDispatch.maintain()` (229-277, call at 277) and `require()` (280-295, call at 286) use the
  same `ready` callback.

`foundation/onboarding.py` holds the chains the adapter repeats line for line
- `Onboarding.ready` (128-146): `ProviderAdapter._ready`.
- `invoke`: prepare (160-174) is `request_install`, status (196-206) is `login_status`, disconnect
  (218-230) is `disconnect`, login (231-236) is `login_begin`, connect (237-250) is `probe`.
- `deliver` (389-403) is `send`.

`foundation/manager_message.py:106` sends an owner-approved export through `codex_adapter.plan`
directly. `send` does not cover it, see the decisions.

## Tests

```
python3 -B tools/test_provider_adapter.py
```

20 tests without an account, a network or an installed application. The native functions are
replaced, nothing is executed. They check, for all ten keys:
- the registry equals the access catalogue, and a new key, an unknown flow or a route without a
  method is refused by `check_catalogue()`;
- `capabilities()` equals `l0_catalog.application()`, `l0_catalog.catalogue()` and the
  `subscription_mode` flags of `provider-catalog.sql`;
- every login state the five stateful modules assign is mapped;
- readiness equals `Onboarding.ready` for every route;
- `login_begin`, `probe`, `send` and `disconnect` call exactly the module and arguments the console calls;
- `send` refuses every other text before any module is called;
- unsupported operations raise `UnsupportedOperation` and touch no module;
- `limits` reads only where a reading exists;
- importing the module leaves the registries, the functions and the answers of `l0_catalog` unchanged;
- the signatures of `ProviderContract` equal those of `ProviderAdapter`, and the table "What the code
  supports today" in both languages equals `capabilities()`.

## Decisions for the owner of the foundation

1. **Model probe after an account sign-in.** There is none. Readiness of a subscription comes from
   `login_status`. A probe would spend the plan's allowance.
2. **Messages to managers.** `send` keeps the first-assignment limit. Another provider can take an
   approved export only through a second entry with its own proof of approval.
3. **Disconnect without the application.** `disconnect` refuses when the application is missing,
   as the console does. A vanished application then keeps its local session until restart.
4. **Cloud identity methods.** Bedrock, Foundry and Claude Platform on AWS are guides here, not
   `interactive`.
5. **Fixed codes in the modules.** With them the readiness reading after a failed `send` is not needed.
6. **`PROBED_API_METHODS`.** It can stay a table or be derived from the catalogue.
7. **Console states.** `public_roster` has its own names (`unbound`, `busy`, `stale`). They describe
   dispatch, not the application, and are not mapped here.
