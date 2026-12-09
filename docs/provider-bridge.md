# Connecting provider applications to the message bridge

## Manual pickup by a locally authenticated Claude session

The trusted local launcher may use `bridge_link.registered_stdio(start, provider, worker)` when the companion registrar from `5848d28a` is installed as `local_bridge_registrar`. The inputs are its existing `ApprovedStart` and the two original `subprocess.Popen` objects. For the approved project 1 and thread 4 the launcher must obtain the authenticated owner, connection UUID, generation, lease session, holder and worker from the same local launch. Neither numeric scope nor a workstation identity authorizes a session.

The registrar takes the first stderr line and keeps its grant open. After registration the client initializes MCP over the same worker's unused binary stdin/stdout pipes. The launcher retains responsibility for later diagnostics and process shutdown. Leaving the context prevents further calls. An expired or withdrawn grant, dead child, invalid protocol or unresponsive worker stops progress. Re-establishing the channel requires the normal authenticated launch. There is no replay of a peer descriptor, fallback registration or automatic provider call.

Inside this context the caller may explicitly read one reviewed message, acknowledge it, and record a supplied reply. Each call goes through the worker's SQL authorization checks. For acceptance on the real deployment, compare (1) the exact current session, project, thread and connection, (2) the received message ID and (3) the original owner's `POST /manager-message` with `action=team_targets`: after ACK it must show a receipt for that connection and task, and after reply the saved answer to that same message. Reopen the thread to verify the history. This API does not produce a content approval, start a Claude process, or add Claude to the provider application catalogue.

## Registered Grok manager

Unit 0075 enables text-only owner messages addressed to Grok in a scoped console conversation.
The selected Grok connection must have an active seat and an owner-approved project assignment
bound to that connection. The holder needs an active `task_agent_binding` to the Grok agent, and
the agent needs `task_agent_scope` for the conversation. The owner's current risk consent and the
console's AI manager message switch must both be active.

After applying 0075, run `bridge-accounts.sh grok-registrar` and `bridge-accounts.sh worker <agent-id>`
as root. Add a Grok holder object to the existing root-owned `/etc/redimo-nexus/bridge-launcher.json`
`holders` list. Existing Claude entries use their original string format.

```json
{
  "name": "grok-holder",
  "provider": "grok",
  "connection": "aaaaaaaa-bbbb-4ccc-8ddd-000000000075",
  "thread": 4,
  "account": 1,
  "owner_state": "/home/grok-holder/.local/state/redimo-nexus"
}
```

Set `account` to the ordinal of the holder's existing profile. For `subscription/grok_device`, sign
in through the provider's device login in `providers/grok/<account>/subscription` under that
state directory. Grok API mode goes through K9, and bridge 0075 serves only `grok_device` subscriptions.

Install `redimo-nexus-grok-bridge-launcher.service` in the system unit directory, reload systemd,
and enable and start that service. It runs under a separate Unix and database registrar principal
with only the Grok context and registration procedures. The holder itself needs no database grant.
The bridge commits its one-time received ACK before calling `ProviderApplication.reply`. If the
turn or reply becomes uncertain, the message stays received and the bridge never dispatches it
again. The console displays a committed answer beside the original message. Service logs carry
status codes and metadata.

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

Under the profile lock, the link acknowledges receipt and persists the session and message ID in
`provider-bridge/<connection_id>/state.json` (0600) before calling the application. Only a
confirmed non-empty application reply goes to `bridge_reply`. If its acknowledgement is lost,
the link retries the saved reply without another application call. A provider failure leaves
the receipt at “received”. Missing results and ambiguous pending records from older versions
are held locally across restarts and session changes. Other messages may proceed. The original
message is never automatically retried while the outcome is unresolved.

Keep the connection's persistent state across upgrades. Stop the link before rollback and retain
the state if it contains held or pending operations. Older code cannot interpret the new records.

Profiles live in `providers/<provider>/<ordinal>/<method>/` with mode 0700. Owner-approved
installation uses the existing catalogue (`provider_prepare.request_install("grok")`). Subscription
sign-in `application.login(on_output)` passes the application's prompt to the owner's UI; the
application output is never logged. `application.check_login()` checks access with a short request
(it may use quota).

| Application | API key | Subscription | Profile under owner state | Message input | Verification still needed |
|---|---|---|---|---|---|
| Grok Build 1.0.98 | `api` via `XAI_API_KEY` | `subscription` via `login --device-auth` | `providers/grok/<ordinal>/<method>/.grok`, conversation state in `.grok-acp` | ACP `session/prompt` on the agent's stdin (`grok_acp`) | Confirm with a signed-in account that the agent profile leaves no tool in the session. |
| Qwen Code 0.29.2 | `api` via `OPENAI_API_KEY` on QwenCloud International Standard | Plus/Pro uses the CLI's loopback daemon flow, which the bridge does not expose. Token Plan and other regional routes are outside this entry. | `providers/qwen/<ordinal>/api/.qwen` | stdin; `-p` carries a fixed instruction | Confirm `qwen3.8-max` access on this API route and the JSON reply through the bridge. |
| DeepSeek Harness 0.2.2-rc.5 | `api` via `DEEPSEEK_API_KEY` | API access only | `providers/deepseek/<ordinal>/api/.dsh` | stdin via `-` | Confirm a single completed `deepseek-flash` turn with an empty outbound tool inventory through the bridge. |
| Kimi Code 2.8.1 (explicit ACP adapter) | Choose Moonshot API or a Kimi membership key separately. | Device login is outside this adapter. | Per-account lock and fresh private tmpfs for each turn | ACP JSON-RPC on stdin/stdout | Verify the deployment’s connection grants and actual owner selection. |
| Mistral Vibe 3.2.0 (excluded) | The CLI supports `MISTRAL_API_KEY`. | The native `--setup` wizard offers browser sign-in. | No bridge profile | stdin via `-p` without text in the native check | The restricted agent still advertised seven tools and performed a catalogue lookup. Verify an empty outbound tool inventory and a single text-only turn with no tool execution. |

### Grok over ACP (conversation memory)

Grok answers through `grok agent --no-leader --agent-profile <profile> stdio` (ACP v1, module
`grok_acp`, ported from the Grok Bot client of the ecosystem). One bridge connection keeps one Grok
session: its id is stored (0600) in `.grok-acp/` before the prompt, and the next message continues it
with `session/load`. A failed load starts a new session. Every read is bounded by the turn timeout and
the process group is killed at the end of the turn.

The answer path stays tool-free. The agent profile `nexus-answer.md` allows no tool, removes the
built-in tools of `grok_native.DENIED`, keeps MCP, skills and memory off and pins the model. The
client advertises no file system or terminal capability. It refuses every permission request and
answers other agent requests with -32601. A tool call or a permission request in the turn makes the
answer invalid (`provider_invalid_output`), so it never reaches the bridge. The headless `command`
stays the login and description reference; `run_turn` takes over the turn.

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

## Kimi Code ACP

Use `KimiAcpApplication(Selection(connection, generation, model), owner_state, resolve=resolve, is_current=is_current, runtime_root=runtime)` as the application of the existing `ProviderLink(bridge, application)`. The launcher supplies the authorized connection, generation, model and a canonical, holder-owned 0700 tmpfs directory. If no directory is supplied, the native adapter checks its existing service runtime. Each provider turn gets a fresh private HOME and working directory. Persistent bridge locks and cursors stay with their existing owners.

The chosen connection must have provider `kimi` and login `moonshot_api` (global usage billing). The membership key method is closed until its endpoint is verified. A generic login or device grant is rejected. The read-only resolver must return a `KeyGrant` for the exact selection from the authorized key service. The independent current-grant check must validate that same connection and generation before dispatch and result release. Never derive either callback from a provider name alone. No production key resolver or database grant is installed by this patch.

This adapter starts one pinned `kimi acp` process per turn. The client requests no tools or MCP servers. The tool allowlist and denylist in the ephemeral config jointly leave no tools available. Each message is a text block on stdio. Slash commands, resume, reverse requests, tool events, mismatched sessions and non-text output are rejected. An installation with an organization-managed Kimi policy requires separate qualification. The existing native device-login and first-assignment paths are unchanged.

Run `tools/test-official-kimi.sh /path/to/verified-kimi-2.8.1` on an isolated Linux test host. It checks the real client against a loopback TLS fixture inside a private network namespace. The ACP test exercises two simultaneous Moonshot API accounts, membership billing, exact Unicode input, revocation and an HTTP 401. It makes no requests to a provider service.
