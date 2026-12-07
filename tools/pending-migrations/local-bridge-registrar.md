# Registration of an addressed-message worker

This 0064 fragment implements registration for a live, attached Claude **project** session.
The normal Claude launcher verifies the first-party account, project nomination and current connection in
`claude_manager_scope.py`. The original MCP attaches its launch lease. An owner-chat fallback, pending
nomination, provider cookie, Codex sign-in report and Grok readiness report cannot satisfy this contract.

## Process boundary

The adapter exposes exactly its three original operations. The trusted local launcher must already own the
two original child handles, the provider under the nominated Unix account and its dedicated bridge adapter
under the separately provisioned Unix account named `nxbridge-<agent database id>`. The original launcher
provides the concerned owner, connection, generation, project and thread from its authenticated start.
It hands that context and its two **direct, still-live** subprocess handles to the registrar hook.
No PID, pipe, command or session submitted by an MCP client constitutes such a handoff.

`local_bridge_registrar.registered` does no spawning. It consumes its own bridge child's stderr pipe,
uses kernel pidfds for lifetime, and connects to the private MariaDB socket under the independent,
non-root `nexus-bridge-registrar` Unix account. That account has one EXECUTE privilege on
`bridge_register_local`. The distinct worker has exactly the three EXECUTE privileges on
`bridge_read`, `bridge_ack` and `bridge_reply`. Granting either account additional ordinary database
privileges invalidates this route. No service, Unix account or grant is installed by the fragment.

The stored procedure resolves an already active lease against the independently confirmed terminal project,
holder, owner's decision and bounds of the local scope. It obtains the connection number and incarnation
from the actual held database lock. The worker does not need a task-book actor binding. The registered
task holder remains the original Claude login. A private DB channel held by the registrar owns an
additional lock tied to the original account pin, scope, owner and generation. No grant outlives five
minutes. Closing the context or observing either child's exit drops that channel. This exit check is
asynchronous. The worker's own disconnect also releases its own lock. After DB restart the volatile
peer map and locks disappear. A fresh approved start requires a fresh lease. Dormant database metadata
does not confer permission. Removing or changing the nominated account or removing its confirmed
project retires an existing grant. Returning to the original account requires a new registration.

## Source integration

Install the private SQL fragment after the three bridge tables and before any calls to its routines.
For a source tree already defining fail-closed helper stubs, install these definitions after those stubs.

* In the worker's `bridge_require_session`, compare `g.login_name` against
  `bridge_local_holder(g.session_id,g.connection_id,g.thread_id,g.project_id)`. The return is the
  original local holder's name, or NULL. This function binds the caller to the worker's exact live
  database connection, incarnation and Unix login.
* After that same check in the same transaction, compare `t.lease_login` against
  `CONCAT(g.login_name,'@localhost')` in the message check. Keep its exact lease, epoch, attempt,
  content and assignment tests.
* For a trusted owner-side projection, `bridge_local_grant_live(sid,cid,th,project)` checks that the
  specific worker and issuer both remain live. It does not depend on the caller being that worker.
  A positive observation alone does not grant permission to publish any message.
* The baseline's three providers cannot use a synthetic approval writer in production. Registering a
  session does not decide which content may be exported.

## Operational availability

The current 24d78444 runtime has no installed handoff that supplies those two original process handles
under the registrar identity. Its ordinary manager terminal starts the vendor CLI under the personal
holder. It cannot instantiate another Unix identity or act as the independent registrar.
The fixture starts two known Unix children in its private root process, then drops its identity to
the registrar. **Do not move this fixture mechanism or grant elevated privileges to a production
terminal.** An existing trusted system gateway would have to provide a reviewed fixed activation or
an equivalent inherited local handoff for that deployment. Until then this route is unavailable.
The shared read/ack/reply SQL and the owner-side approval producer need independent integration.
No genuine personal authorization or provider call is part of the test.
