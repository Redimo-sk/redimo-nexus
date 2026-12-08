# Connecting provider applications to the message bridge

## Manual pickup by a locally authenticated Claude session

The trusted local launcher may use `bridge_link.registered_stdio(start, provider, worker)` when the companion registrar from `5848d28a` is installed as `local_bridge_registrar`. The inputs are its existing `ApprovedStart` and the two original `subprocess.Popen` objects. For the approved project 1 and thread 4 the launcher must obtain the authenticated owner, connection UUID, generation, lease session, holder and worker from the same local launch. Neither numeric scope nor a workstation identity authorizes a session.

The registrar takes the first stderr line and keeps its grant open. After registration the client initializes MCP over the same worker's unused binary stdin/stdout pipes. The launcher retains responsibility for later diagnostics and process shutdown. Leaving the context prevents further calls. An expired or withdrawn grant, dead child, invalid protocol or unresponsive worker stops progress. Re-establishing the channel requires the normal authenticated launch. There is no replay of a peer descriptor, fallback registration or automatic provider call.

Inside this context the caller may explicitly read one reviewed message, acknowledge it, and record a supplied reply. Each call goes through the worker's SQL authorization checks. For acceptance on the real deployment, compare (1) the exact current session, project, thread and connection, (2) the received message ID and (3) the original owner's `POST /manager-message` with `action=team_targets`: after ACK it must show a receipt for that connection and task, and after reply the saved answer to that same message. Reopen the thread to verify the history. This API does not produce a content approval, start a Claude process, or add Claude to the provider application catalogue.

### Message state and the working mark (units 0068 and 0069)

The owner console reads `owner_bridge_state`. It has one row per message and recipient with the time of each step and these columns:

- `state`: `stored`, `delivered` (offered to the worker), `received` (acknowledged), `answered` or `failed`;
- `reason` for `failed`: `revoked`, `expired` or `session_ended`;
- `working`: the working mark.

The view carries no message text, reply or approval.

`working` is 1 only while the launcher's provider is actually working on one message that this launch acknowledged. The launcher wraps only the provider run in `link.working(message_id)` (`foundation/bridge_turn_activity.py`). Opening the channel, `bridge_read`, delivery and `bridge_ack` never set it.

During the run one thread holds a MariaDB user lock on its own connection of the existing `nexus-bridge-registrar` login. It uses no database and needs no new grant. It renews the lock once per 30 s bucket of the database clock.

The view `bridge_turn_activity` accepts the lock only when all of these hold:

- it comes from that local login;
- it is for the same session, connection and message;
- it is from one of the last three buckets.

A hung launcher therefore loses the mark within 90 s, and a closed connection loses it at once. Revocation, expiry, the answer, the end of the session, or the loss of the worker peer or the selected connection clear the mark without any write. A database failure only hides the mark and never stops the work.

Tests: `tools/test-bridge-turn-state.sh` (private throwaway MariaDB, any user).

## Separate provider application example

The example below assumes its own registration mechanism. Its `register_peer(bridge.peer)` line is not the authenticated Claude registrar API described above.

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

| Application | API key | Subscription | Profile under owner state | Message input | Verification still needed |
|---|---|---|---|---|---|
| Grok Build 1.0.98 | `api` via `XAI_API_KEY` | `subscription` via `login --device-auth` | `providers/grok/<ordinal>/<method>/.grok` | Private file via `--prompt-file` | The prompt-file check recorded here used 1.0.77. |
| Qwen Code 0.29.2 | `api` via `OPENAI_API_KEY` on QwenCloud International Standard | Plus/Pro uses the CLI's loopback daemon flow, which the bridge does not expose. Token Plan and other regional routes are outside this entry. | `providers/qwen/<ordinal>/api/.qwen` | stdin; `-p` carries a fixed instruction | Confirm `qwen3.8-max` access on this API route and the JSON reply through the bridge. |
| DeepSeek Harness 0.2.2-rc.5 | `api` via `DEEPSEEK_API_KEY` | API access only | `providers/deepseek/<ordinal>/api/.dsh` | stdin via `-` | Confirm a single completed `deepseek-flash` turn with an empty outbound tool inventory through the bridge. |
| Kimi Code 2.8.1 (excluded) | The native adapter reads `NEXUS_KIMI_KEY` for key-based access. | Native device login uses `login --region global`. | No bridge profile | Only `-p <text>` is verified for this version. | Verify stdin or a prompt-file option with the restricted one-step agent. Device login and turns must share the per-profile lock because the refresh token rotates. |
| Mistral Vibe 3.2.0 (excluded) | The CLI supports `MISTRAL_API_KEY`. | The native `--setup` wizard offers browser sign-in. | No bridge profile | stdin via `-p` without text in the native check | The restricted agent still advertised seven tools and performed a catalogue lookup. Verify an empty outbound tool inventory and a single text-only turn with no tool execution. |

Add further descriptions to `PROVIDERS` after verifying the installed application version. The argv
template never carries the message: it uses `{prompt_file}` (the message in a 0600 file in the private
turn directory) or sets `prompt_stdin` (the message on standard input); `{prompt}` is refused with
`provider_prompt_in_argv`. Use `{profile}` for paths to provider configuration and
`{provider_session_id}` in a resume template.

Tests without network and database:

```
python3 -B tools/test_bridge_link.py        # bridge contract: in memory and over stdio
python3 -B tools/test_provider_bridge.py    # the link with synthetic provider applications
```

The message text never appears in the process list: `/proc` on the reference node has no `hidepid` (checked
7 Dec 2026), so argv must not carry it.
