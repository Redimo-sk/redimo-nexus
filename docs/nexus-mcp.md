# Local MCP server "nexus"

*Slovensky: [sk/nexus-mcp.md](sk/nexus-mcp.md)*

A manager takes work from the task book in its own interactive session of an official application.
The application starts `foundation/nexus_mcp.py` as a standard MCP server over stdio (JSON-RPC 2.0,
one message per line). The server uses only the standard library and the system PyMySQL.

## Identity without a secret

- The server runs under the manager's OS account and refuses UID 0.
- It connects to MariaDB over the local Unix socket as the login with the same name
  (`IDENTIFIED VIA unix_socket`). The configuration holds no password, token or vault reference.
- The environment carries only the non-secret launch lease UUID `NEXUS_LEASE_SESSION`. A lease
  taken by `claim` belongs to that session.
- The task book identity is the `task_agent_binding` row of the login. When its `valid_to` has
  passed, every tool returns `not_bound` and the server ends.

## Launch scope (Claude manager)

The personal Claude launcher of the manager (`claude_manager_scope.py` of the terminal gateway)
calls `mcp_claude_launch_scope(lease_uuid)` under the manager's own OS login over the Unix socket.
The lease UUID is a correlation value, never a credential.

- The procedure is `SQL SECURITY DEFINER`. Inside it `CURRENT_USER()` names the definer, so it
  derives the caller from `USER()` like the other task book procedures. The account must
  authenticate through `unix_socket` only, and the login must have a valid `task_agent_binding`.
- It resolves exactly one explicitly selected Claude seat (`readiness_selected` of the linked
  Claude manager identity and its `readiness_personal_slot`), its live generation (the
  `connection_id` UUID of `readiness_connection`) and the current epoch of the live manager thread
  (`owner_manager_thread_live`, `manager_thread_epoch`). The seat must be signed in and its report
  authenticated. The agent must be a live project member (below) with at least one thread scope.
  The owner's CLI notice plays no part.
- No match, an ambiguity (for example two live threads for the seat), an invalid or already used
  lease value, or any failure returns **no row**. Otherwise the lease is written atomically
  (`mcp_launch_lease`: login, agent, seat, generation, thread, epoch, times, state) and one row
  returns, in this order: integer protocol `1`, thread ID, generation UUID, epoch.
- The call gives no decision or voting right. L0 rights stay with `l0_decision_voter`.

The server takes the three fixed expectations:

```
nexus_mcp.py --socket <socket> --expect-thread N --expect-generation UUID --expect-epoch N
```

- Without `NEXUS_LEASE_SESSION` or without any of the three expectations the server writes
  `scope_required` and exits with code 2 before it reads a request. There is no generated fallback
  session.
- At start it calls `mcp_lease_attach`. The lease must belong to the same login and agent and
  equal the expectations exactly. A mismatch (`scope_mismatch`), an unknown, foreign, expired or
  superseded lease, or no grant ends the process with code 3 before `initialize` and `tools/list`.
- An issued lease must be attached within 120 s, otherwise it expires (orphaned launch). The same
  session may attach again (a restarted server process). An attached lease expires after 8 hours
  without a tool call.

### Scope on every operation

Every routine a tool calls takes the lease as its first argument and runs `mcp_lease_check`
first. The check needs: the lease is `active`, the same login and agent, the generation is still
the selected connection, it has exactly one live Claude manager thread with the leased thread and
epoch, and the agent still has a live project membership. The check runs for writes and reads
alike and on every wake-up of a waiting `next_event` (`mcp_wait_head`); filtering a listing is not
the protection.

| Change | Error | Lease state |
|---|---|---|
| a new sign-in (new generation) | `scope_revoked` | `revoked` |
| the owner resets the thread (new epoch) | `scope_revoked` | `revoked` |
| the project membership ends | `scope_revoked` | `revoked` |
| a newer launch of the same agent | `session_superseded` | `superseded` |
| the binding ends | `not_bound` | unchanged |

After one of these errors the tool call returns the error and the server ends (exit 3, stderr
`scope_ended:<code>`). A new session needs a new launch.

**One session per agent and seat (G2).** A new launch of the agent supersedes every older issued
or active lease of that agent. Its task leases stay with the old session: the new session gets
`lease_lost` for them until they expire.

### Project membership and assignment (M7)

- A thread is in the MCP scope of an agent only when it has a `task_agent_scope` row, belongs to a
  project, and the agent is a live member of that project: an active, valid `project_member` row,
  an active selected seat of the agent, and for a membership from the owner's manager choice the
  same connection it was made for (`project-manager-membership.sql`). A thread without a project
  is in no MCP scope.
- `inbox`, `read`, `next_event`, `claim` and the other task tools, `create` and
  `agents_available` use only such threads.
- `assign` and `create` with an assignee accept only an agent that is a live member of the task's
  project in this sense.

### Text for another model family (M8)

- `create` with an assignee of another model family returns `owner_approval_required` and creates
  nothing. `assign` of a task whose text an agent wrote to an agent of another family returns the
  same error. Tasks of the core or the owner are not affected.
- The text stays a local draft in the manager's own session until the owner sends it to the other
  family through the approved path as a primary message.
- A manager reads the title and description of a task only when it is not from a chat message and
  was not written by an agent of another family (`mcp_text_visible`). Otherwise the task arrives
  with identifiers only and `content_state: "awaiting_approved_export"`.

## Tools

| Tool | Routine (all check the lease) | Idempotency |
|---|---|---|
| `next_event` | `mcp_wait_head`, `mcp_next_event`, `mcp_presence_beat` | read; cursor |
| `inbox`, `read` | `mcp_task_inbox`, `mcp_task_read` | read |
| `claim`, `heartbeat`, `submit`, `release`, `ask_human`, `review` | `mcp_task_*` → `agent_task_*` (`task-book.sql`) | required `request_key` → `mcp:<key>` |
| `create` | `mcp_task_create` → `agent_task_create` | required `request_key` → `agent:mcp:<key>` |
| `assign` | `mcp_manager_assign` (manager only) | required `request_key` → `manager:mcp:<key>` |
| `agents_available` | `mcp_agents_available` | read |
| `propose`, `vote`, `proposal_read` | `mcp_l0_propose`, `mcp_l0_vote`, `mcp_proposal_read` | proposal key; natural vote key |

Every changing tool (`claim`, `heartbeat`, `submit`, `release`, `ask_human`, `review`, `create`,
`assign`, `propose`) requires `request_key` in its schema. A call without it is refused with
`-32602`. The server generates no fallback key, so a retry by the model with the same key is
idempotent. `vote` keeps its natural key (proposal, version, provider). The task lease of `claim`
uses the launch lease as its session.

`agents_available` lists live project members only and reports `availability` from the agent's
selected readiness report while it is fresh (`fresh_seconds`) and authenticated, otherwise
`stale`, `unauthenticated` or `unknown`. `free` is true only for a fresh `ready` and no task in
`claimed` or `in_progress`. An agent without a report (`unknown`) is never free.

A tool error is a result with `isError` and the body `{"error","retry","hint"}`. The text of a
MariaDB error is never returned.

## Content of chat tasks (M6)

`agent_task_inbox` and `agent_task_read` return the owner's message body and a title derived from
it. A manager login is not granted them. The `mcp_*` routines never read `owner_message.body` and
return a title or description only through `mcp_text_visible`. For a chat task the server returns
identifiers, state, version and `content_state: "awaiting_approved_export"`. There is no tool for
the content. A later pickup of approved content for a specific connection (a grant to the worker
identity) belongs to the foundation line; until then `CONTENT_PATH` in `nexus_mcp.py` stays
`withheld`.

## `next_event`

- Events: a task handed to the caller (`assigned`, `returned`), a review (`review_requested`) and
  an L0 proposal version to vote on. There is no owner message event. A manager learns of work
  only from `task`, `review` and `proposal` events. A task from the chat exists only after the owner
  has explicitly approved its delivery. No `mcp_*` routine, neither the view `mcp_event_head`
  nor `task_core_agent_presence` refers to `owner_message`.
- Cursor `v2.<task_event>.<l0 µs>.<l0 proposal>.<l0 version>`. The server keeps it per process; an
  event is returned once. A `v1` cursor (with a message part) is refused with `invalid_request`;
  call `next_event` without a cursor. A new session starts with an empty cursor.
- Wait: default 55 s, at most 100 s. This is below the application's automatic move of a tool call
  to the background (2 min), its idle limit for stdio servers (30 min) and the task lease (15 min).
- An empty wait calls `mcp_wait_head`: the lease check and the two high-water marks of
  `mcp_event_head` (task events, L0 proposal versions). The interval grows 0.2, 0.4, 0.8 and 1.5 s
  and stays at 1.5 s, so a hand-over or a revocation arrives within 2 s. Measured: 48 client
  statements per minute.
- `notifications/cancelled` ends the wait without a response. EOF on stdin, SIGTERM and SIGHUP
  end the process within 2 s.

## Presence (G3)

The session writes `task_agent_presence` (session = launch lease) at the start of a wait, every
30 s during it, and on any other tool call at most once per 30 s. The core role reads it with
`task_core_agent_presence()`.

## Launch and configuration

The scoped launcher (`claude_manager_scope.py`) passes the configuration inline:

```
claude --strict-mcp-config --mcp-config '<json>' --permission-mode default
```

The JSON is `manager_mcp_config.config(<server>, <socket>)` with the three expectations appended
to `args` and the lease in `env.NEXUS_LEASE_SESSION`. The native permission mode `default` is set
explicitly with no auto-allow list, so no mode of a parent session is inherited.

`foundation/manager_mcp_config.py` can still write `<CLAUDE_CONFIG_DIR>/nexus/mcp.json` (mode
0600, rewritten only on change), but that file alone has no expectations: a server started only
from it refuses with `scope_required`.

## Operational readiness

Report a manager as operationally ready only after its receipt, claim, fenced submission and
attribution were verified in the real task book. Neither the launch result nor a local sign-in
status sets it. A test of one CLI session is not a live takeover of an owner's assignment.

## Enrolling a manager (administrator, idempotent)

1. `CREATE USER IF NOT EXISTS '<login>'@'localhost' IDENTIFIED VIA unix_socket`.
2. The statements of `nexus_mcp.manager_grant_statements('<login>')`: `EXECUTE` on
   `mcp_claude_launch_scope` and on the 18 `mcp_*` routines of the tools, nothing else. No
   `agent_task_*` procedure, no table or view (the launcher reads no owner table) and no role.
3. Trust D2 for the manager agent, a `task_agent_binding` row without a wake channel,
   `task_agent_scope` rows for its project threads, and an `l0_decision_voter` row for L0.
4. The owner's own steps make the scope live: the Claude seat signed in (readiness), the manager
   thread, and the project membership of the manager.

## Migration unit

`foundation/task-book-mcp.sql` is the expand unit **0042** of `schema-migrations.json`. The number
is provisional until the merge. 0033 to 0041 are reserved for other units of the line (0033 the K1
protection unit, 0034 first-team-plan, 0035 to 0040 K3, 0041 the pair export). On a line that
already holds 0033 to 0041 the unit keeps the number 0042. It adds the tables
`task_agent_presence` and `mcp_launch_lease`, the view `mcp_event_head` and definer routines; it
changes nothing of an earlier unit.

## Test

```
docker run --rm --privileged -v "$PWD":/src:ro -w /src nexus-zaklad-test:noble \
  bash -c 'B=/usr bash tools/test-manager-bootstrap.sh nexus-mcp'
```

The launcher client `claude_manager_scope.py` (account pin, `--terminal-account`, lease passed in the
process environment as `NEXUS_LEASE_SESSION`, never in argv) is covered by `tools/test_manager_public_pickup.py`.

## Administrator enrollment for a local Claude terminal

The owner selects the manager and nominates the current subscription connection (`claude_manager_terminal`) for the intended project. Verify that the individual Ubuntu account has the corresponding MariaDB `unix_socket` login, current project membership, trust level and authorized thread. Record the expiring connection nomination in `mcp_terminal_account` with an initially empty `account_pin`. The user confirms the actual account in the official client.

Grant only routine-level `EXECUTE ON PROCEDURE nexus.<name>` to that exact localhost principal for the capabilities approved for it:

| Approved capability | Procedures |
| --- | --- |
| Confirm the account and obtain the scoped terminal session | `mcp_terminal_confirm`, `mcp_terminal_launch_scope`, `mcp_terminal_binding_matches` |
| Resume the personally confirmed session | `mcp_terminal_offer`, `mcp_terminal_confirm_offer`, `mcp_terminal_resume_scope` |
| Collect one personally approved public pilot task | `agent_public_pickup` |
| Record a reply for its collected task while the bound lease is valid | `agent_reply_public` |

Grant the reply procedure only to an individually enrolled worker already authorized for pickup. The pilot also requires personal approval of the preview for that message, project and connection. On withdrawal, revoke the corresponding routine grants from the same principal, suspend the connection and verify access under that login. Leave internal lease issuance, direct table access and owner-console privileges outside these grants.
