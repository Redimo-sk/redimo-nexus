# Local MCP server "nexus"

*Slovensky: [sk/nexus-mcp.md](sk/nexus-mcp.md)*

A manager takes work from the task book in its own interactive session of an official application.
The application starts `foundation/nexus_mcp.py` as a standard MCP server over stdio (JSON-RPC 2.0,
one message per line). The server uses only the standard library and the system PyMySQL.

## Identity without a secret

- The server runs under the manager's OS account and refuses UID 0.
- It connects to MariaDB over the local Unix socket as the login with the same name
  (`IDENTIFIED VIA unix_socket`). The configuration holds no password, token or vault reference.
- The environment carries only the non-secret session UUID `NEXUS_LEASE_SESSION`. A lease taken
  by `claim` belongs to that session.
- The task book identity is the `task_agent_binding` row of the login. When its `valid_to` has
  passed, every tool returns `not_bound` at once.

## Tools

| Tool | Procedure | Idempotency |
|---|---|---|
| `next_event` | `mcp_event_head` (view), `mcp_next_event`, `mcp_presence_beat` | read; cursor |
| `inbox`, `read` | `mcp_task_inbox`, `mcp_task_read` | read |
| `claim`, `heartbeat`, `submit`, `release`, `ask_human`, `review` | `agent_task_*` (`task-book.sql`) | required `request_key` → `mcp:<key>` |
| `create` | `agent_task_create` | required `request_key` → `agent:mcp:<key>` |
| `assign` | `mcp_manager_assign` (manager only) | required `request_key` → `manager:mcp:<key>` |
| `agents_available` | `mcp_agents_available` | read |
| `propose`, `vote`, `proposal_read` | `l0_propose`, `l0_vote`, view `l0_manager_proposals` | proposal key; natural vote key |

Every changing tool (`claim`, `heartbeat`, `submit`, `release`, `ask_human`, `review`, `create`,
`assign`, `propose`) requires `request_key` in its schema. A call without it is refused with
`-32602`. The server generates no fallback key, so a retry by the model with the same key is
idempotent. `vote` keeps its natural key (proposal, version, provider).

`agents_available` reports `availability` from the agent's selected readiness report while it is
fresh (`fresh_seconds`) and authenticated, otherwise `stale`, `unauthenticated` or `unknown`.
`free` is true only for a fresh `ready` and no task in `claimed` or `in_progress`. An agent
without a report (`unknown`) is never free.

A tool error is a result with `isError` and the body `{"error","retry","hint"}`. The text of a
MariaDB error is never returned.

## Content of chat tasks

`agent_task_inbox` and `agent_task_read` return the owner's message body and a title derived from
it. A manager login is not granted them. The `mcp_*` procedures never read `owner_message.body`
and return a title or description only for a task with `message_id IS NULL`. For a chat task the
server returns identifiers, state, version and `content_state: "awaiting_approved_export"`. The
switch to an approved export path is the single constant `CONTENT_PATH` in `nexus_mcp.py`.

## `next_event`

- Events: a task handed to the caller (`assigned`, `returned`), a review (`review_requested`) and
  an L0 proposal version to vote on. There is no owner message event. A manager learns of work
  only from `task`, `review` and `proposal` events. A task from the chat exists only after the owner
  has explicitly approved its delivery. No `mcp_*` routine, neither the view `mcp_event_head`
  nor `task_core_agent_presence` refers to `owner_message`.
- Cursor `v2.<task_event>.<l0 µs>.<l0 proposal>.<l0 version>`. The server keeps it per process; an
  event is returned once. A `v1` cursor (with a message part) is refused with `invalid_request`;
  call `next_event` without a cursor.
- Wait: default 55 s, at most 100 s. This is below the application's automatic move of a tool call
  to the background (2 min), its idle limit for stdio servers (30 min) and the task lease (15 min).
- An empty wait reads the two high-water marks of `mcp_event_head` (task events, L0 proposal
  versions). The interval grows
  0.2, 0.4, 0.8 and 1.5 s and stays at 1.5 s, so a hand-over arrives within 2 s. Measured: 49
  queries per minute, each one index lookup.
- Every 30 s the waiting session writes `task_agent_presence`. The core role reads it with
  `task_core_agent_presence()`.
- `notifications/cancelled` ends the wait without a response. EOF on stdin, SIGTERM and SIGHUP
  end the process within 2 s.

## Configuration in the manager's profile

The session launcher runs `foundation/manager_mcp_config.py` as the manager. It writes
`<CLAUDE_CONFIG_DIR>/nexus/mcp.json` (mode 0600, rewritten only on change):

```json
{"mcpServers":{"nexus":{"type":"stdio","command":"/usr/bin/python3",
 "args":["-I","-B","/opt/redimo-nexus/current/nexus_mcp.py","--socket","/run/mysqld/mysqld.sock"],
 "env":{"NEXUS_LEASE_SESSION":"${NEXUS_LEASE_SESSION}"},"timeout":150000}}}
```

The launcher then starts the application with an explicit permission mode, so that no mode of a
parent session is inherited, and with the nexus tools only:

```
claude --session-id <UUID> --mcp-config <file> --strict-mcp-config \
  --permission-mode default --tools "" --allowedTools "mcp__nexus__*"
```

`NEXUS_LEASE_SESSION` is the same UUID as `--session-id`.

## Enrolling a manager (administrator, idempotent)

1. `CREATE USER IF NOT EXISTS '<login>'@'localhost' IDENTIFIED VIA unix_socket`.
2. The statements of `nexus_mcp.manager_grant_statements('<login>')`. They grant the `mcp_*`
   procedures, the `agent_task_*` write procedures the tools use, `SELECT` on `mcp_event_head` and
   the role `nexus_l0_manager` as the default role. They do not grant `agent_task_inbox`,
   `agent_task_read` or `agent_task_cancel`.
3. Trust D2 for the manager agent, a `task_agent_binding` row without a wake channel,
   `task_agent_scope` rows for its threads and an `l0_decision_voter` row.

## Migration unit

`foundation/task-book-mcp.sql` is the expand unit **0042** of `schema-migrations.json`. The number
is provisional until the merge. 0033 to 0041 are reserved for other units of the line (0033 the K1
protection unit, 0034 first-team-plan, 0035 to 0040 K3, 0041 the pair export). On a line that
already holds 0033 to 0041 the unit keeps the number 0042.

## Test

```
docker run --rm --privileged -v "$PWD":/src:ro -w /src nexus-zaklad-test:noble \
  bash -c 'B=/usr bash tools/test-manager-bootstrap.sh nexus-mcp'
```
