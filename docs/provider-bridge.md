# Connecting provider applications to the message bridge

A link delivers manually addressed owner messages to one provider connection and returns the
application's answer through the ordinary message bridge (`addressed_message_bridge.py`, tools
`bridge_read`, `bridge_ack`, `bridge_reply`). A connection is provider + sign-in method + account
ordinal + manager level. Nothing judges whose or what kind of account is signed in.

```python
from bridge_link import BridgeStdio
from provider_application import Connection, ProviderApplication
from provider_bridge import ProviderLink
from provider_bridge_catalog import PROVIDERS

bridge = BridgeStdio(
    [python, "-I", ".../addressed_message_bridge.py", "--connection-id", connection_id],
    env={"NEXUS_LEASE_SESSION": session_id, "PATH": "/usr/bin:/bin", "PYTHONPATH": foundation},
    session_id=session_id, connection_id=connection_id,
)
register_peer(bridge.peer)          # the registrar inserts bridge_live_peer (see the bridge contract)
connection = Connection(connection_id, "grok", login_method, account_number, manager_level)
application = ProviderApplication(PROVIDERS["grok"], connection, owner_state,
                                  get_api_key=read_key_from_vault)
ProviderLink(bridge, application).run(shutdown_event)
```

The core and the launcher supply:

- the work session (`NEXUS_LEASE_SESSION`) and the connection UUID it was approved for;
- registration of the bridge process: `BridgeStdio` reads `bridge_peer <DB id> <incarnation>` from
  the child's private stderr and exposes it as `bridge.peer`; the registrar verifies and inserts it;
- the owner's state directory on persistent storage (not `/run`, not `/dev/shm`), the same after
  a restart;
- in API mode `read_key_from_vault(connection)`, returning the key from the Nexus vault for the
  current call only; the key goes to the application's process environment only, never to
  arguments, logs, state or answers.

One step: `bridge_read` (one message and the cursor `<session>:<ordinal>`) → `bridge_ack` → run the
application → `bridge_reply` → store the cursor. The cursor is stored only after the reply was
accepted. The answer is kept in `provider-bridge/<connection_id>/state.json` (0600) before it is
sent, so a retry after an outage sends the same text and never causes `bridge_reply_conflict`. If
the bridge already holds a different reply, the link keeps it, logs `reply_conflict` and moves on.
A new session starts at `"0"` (the bridge does not hand old messages to a new session). An
application failure is returned as a fixed code (`provider_failed`, `provider_timeout`,
`provider_output_too_large`, `provider_invalid_output` …), never as its output. Steps of one
connection run under the profile lock, so two workers never run the application twice for one
message. On `bridge_channel` (the bridge process ended) `run()` raises and the launcher starts a
new approved session.

Profiles live in `providers/<provider>/<ordinal>/<method>/` with mode 0700. Owner-approved
installation uses the existing catalogue (`provider_prepare.request_install("grok")`). Subscription
sign-in `application.login(on_output)` passes the application's prompt to the owner's UI; the
application output is never logged. `application.check_login()` checks access with a short request
(it may use quota).

Add further descriptions to `PROVIDERS` after verifying the installed application version. The argv
template never carries the message: it uses `{prompt_file}` (the message in a 0600 file in the private
turn directory) or sets `prompt_stdin` (the message on standard input); `{prompt}` is refused with
`provider_prompt_in_argv`. A resume template may also use `{provider_session_id}`.

Tests without network and database:

```
python3 -B tools/test_bridge_link.py        # bridge contract: in memory and over stdio
python3 -B tools/test_provider_bridge.py    # the link with a synthetic Grok application
```

The message text never appears in the process list: `/proc` on VM 119 has no `hidepid` (checked
7 Dec 2026), so argv must not carry it. Grok CLI reads it with `--prompt-file` (checked live with
1.0.77), Mistral Vibe reads it from stdin with `-p` and no text.
