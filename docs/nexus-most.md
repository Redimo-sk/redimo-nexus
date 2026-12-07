<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# Claude Code as a Nexus manager: `nexus-most`

`nexus-most` connects an official Claude Code CLI (any account the user signed in with; nothing
checks whose account it is) to the addressed message bridge (`addressed_message_bridge.py`,
unit 0064). The same profile works for any MCP client with session hooks.

## One command, two roles

| Call | Started by | What it does |
|---|---|---|
| `nexus-most mcp` | Claude Code, as the MCP server `nexus-bridge` | Starts the bridge as its child with `--connection-id` from the profile, reads the child's `bridge_peer <db> <incarnation>` line, hands it to the configured registrar (stdin: peer line, session, connection; exit 0 = request accepted, a signal only), then relays MCP lines unchanged. It also polls `bridge_read` itself (own request ids, never forwarded) and folds `bridge_read`, `bridge_ack` and `bridge_reply` results into a state file. |
| `nexus-most hook SessionStart` | Claude Code hook | Tells the model the session, connection and any waiting message with the exact calls to make. |
| `nexus-most hook UserPromptSubmit` | Claude Code hook | Same, only when a message waits. |
| `nexus-most hook Stop` | Claude Code hook | Blocks the end of the turn while an approved message has no reply (`decision: block`); never blocks when `stop_hook_active` is set. |

There is one bridge process per work session: `bridge_live_peer` keys the live channel by
`session_id`, so the hooks never open a bridge of their own; they only read the state file.

## Configuration (nothing fixed in code)

- `NEXUS_LEASE_SESSION` of the launch: the work session (UUID).
- `NEXUS_MOST_PROFILE`: path to the profile JSON (see `foundation/nexus-most.profile.example.json`):
  `connection_id`, `bridge_command`, `bridge_env`, `register_command`, `state_dir`,
  `poll_seconds`, `timeout_seconds`. With several accounts, each account has its own profile
  and connection; every hook line and every reply carries that connection id.
- `NEXUS_MOST_PYTHON`: interpreter for the `nexus-most` wrapper (default `python3`).
- Claude Code settings: `foundation/nexus-most.claude-settings.json` (MCP server and the three hooks).

The state directory must belong to the running account with mode 0700 and must not be under
`/run` or `/dev/shm`; the file holds ids and cursors only (0600), never message text. A broken
profile never blocks the client: hooks exit 0 without output and write a fixed code to stderr.

## Registrar

The exit status of `register_command` and everything the hooks print are signals, not evidence.
Neither proves that this bridge process belongs to this session. The proof comes only from the
launcher or registrar that started and still owns both original processes (or from a channel
authenticated by such a parent and agreed in advance). Status shown to people, such as "working",
must come from that owner and expire on its own; a hook only asks for it.

The registrar is the independent authority of the bridge contract: it checks the Unix socket
principal and the owner of the lock `nexus.bridge.<incarnation>` and calls `bridge_register_local`
(unit 0064, `tools/pending-migrations/local-bridge-registrar.md`). Only the registrar registers;
neither `nexus-most`, its hooks nor the model ever do. Until a reviewed handoff of the original
process handles is approved, the registrar is unavailable in operation.

`nexus-most` reports this and does not work around it:

- `register_command` is `null`, missing, not found or not executable, or it exits with 75
  (EX_TEMPFAIL): state `unavailable`, code `bridge_registrar_unavailable`; the bridge is not started
  (or is stopped) and `nexus-most mcp` exits with 78.
- Any other non-zero exit: state `refused`, code `bridge_registration_refused`.
- In both states `SessionStart` and `UserPromptSubmit` add one fixed line (no message text, no
  bridge call to try) and `Stop` never blocks.

## Tests

- `python3 -B tools/test_nexus_most.py`: relay and hooks against the bridge stand-in (no database).
- `tools/test_provider_bridge_live.py`: the provider link against the real bridge and MariaDB
  (root, `test-manager-bootstrap.sh <prefix> provider-bridge-live`; the registrar is simulated only
  in that isolated database, exactly as for `addressed-message-bridge`).
