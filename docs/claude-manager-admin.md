# Claude manager terminal: administrator steps

*Slovensky: [sk/claude-manazer-spravca.md](sk/claude-manazer-spravca.md)*

This page lists what the owner does in the console and what the installation administrator still
does on the node to give one Claude manager a Unix seat, a project role and a work session. The
administrator part is limited to one Unix account, one selected Claude connection and the threads
of one project. Nobody collects another person's account, password, token or key: the person signs
in only in the official Claude Code application under their own Unix account, with their Claude
subscription. This terminal never takes an API key. An owner who prefers the Anthropic Console
API picks it as the connection method in the first conversation and enters their own key there;
that choice needs no administrator step on the node.

## In the console (owner, no database access)

1. Open the manager terminal (port 8444) and start Claude Code. Sign in with the Claude account
   that has the subscription. The terminal reports the sign-in, and Nexus records the selected
   connection generation (`readiness_personal_transition`, `readiness_local_report`).
2. Choose Claude as a manager in the first conversation. This opens the manager thread
   (`owner_manager_thread`).
3. In the organization register, add the manager to the project
   (`POST /project-membership`, `owner_edit_project_manager`). This is the project role.

## On the node (administrator, local socket as root)

The console cannot do these steps yet. Run them once per seat, in one transaction where possible.
`<login>` is the Unix account that runs Claude Code, `<cid>` the selected connection from step 1,
`<project>` the project from step 3.

1. Database login without a password: `CREATE USER IF NOT EXISTS '<login>'@'localhost' IDENTIFIED VIA unix_socket`.
2. Grants: the statements of `nexus_mcp.manager_grant_statements('<login>')`, and `EXECUTE` on
   `mcp_terminal_offer`, `mcp_terminal_confirm_offer`, `mcp_terminal_confirm`,
   `mcp_terminal_launch_scope` and `mcp_terminal_resume_scope`. No table, view, role or
   `agent_task_*` procedure. Only when the owner enables the public pickup for this seat, also
   `EXECUTE` on `agent_public_pickup` and `agent_reply_public` for the same login.
3. Identity of the agent of `<cid>` (`readiness_connection.agent_id`): trust level `D2`, one
   `task_agent_binding` row for `<login>`, and `task_agent_scope` rows only for the threads of
   `<project>`.
4. Nomination: one `mcp_terminal_account` row (`<cid>`, `<login>`, no account pin) with a bounded
   `valid_until`.

Steps 1 to 4 are one command, as root on the node (idempotent; it prints one JSON line and never
handles an account pin, password, token or key):

```
python3 -I -B tools/claude-manager-seat.py grant --login <login> --connection <cid> --project <project> --valid-until 'YYYY-MM-DD HH:MM:SS'
python3 -I -B tools/claude-manager-seat.py revoke --login <login> --connection <cid>
```

- `grant` takes the threads only from a project to which the owner added this connection in the
  console (`project_member`, source `owner-manager-assignment`); otherwise it refuses
  `agent_not_project_member`. The agent's scope becomes exactly the threads of that project; older
  scope rows on other threads are removed in the same transaction.
- Every run holds the database lock `nexus.claude_manager_seat`. The row transaction re-reads the
  nomination holder with a locking read and refuses when another login holds it; a second
  concurrent `grant` for the same connection fails and leaves no login, grant or binding.
- An existing database login is used only when it belongs to this seat (`localhost`, `unix_socket`,
  no privilege except `EXECUTE` on the seat routines); otherwise `login_not_owned_by_seat`.
- CREATE USER and GRANT commit implicitly in MariaDB. When any step fails (login, any GRANT, the
  grant check, the rows), the script removes the grants it added and a login it created, reads the
  result back and reports `cleanup_incomplete` when anything is left. The grants are compared with
  the expected set before the rows are written; success is printed only after that.
- `revoke` changes nothing unless the nomination (`<cid>`, `<login>`) exists. It drops the database
  login only when the login holds no privilege outside this seat; otherwise it revokes the seat
  routines, keeps the login and reports `kept_login`.

`tools/test_claude_manager_seat.py` and `tools/test_claude_manager_seat_k2.py` check it in a
disposable database.

## In the terminal (the seat holder)

The launcher of the manager terminal (`claude_manager_scope.py`) shows the nomination
(`mcp_terminal_offer`). Confirming it records the observed account pin
(`mcp_terminal_confirm_offer`). Each start then takes a launch lease
(`mcp_terminal_launch_scope`) that the local MCP server attaches. This is the work session.

## Revoking

Set `valid_until` of the nomination to the current time, end the `task_agent_binding` row, remove
the project membership in the console and drop the database login. A new sign-in creates a new
generation that needs a new nomination.

## Evidence

`tools/test-manager-bootstrap.sh first-team-http` runs these steps in a private MariaDB
(`tools/test_first_terminal_address.py`) and checks the confirmation, the lease, expiry, rotation
and the refusal of an ambiguous lease.
