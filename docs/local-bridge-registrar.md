# Local registration for an addressed-message worker

## Who may register

Unit 0070 follows the released 0064 bridge and 0067 launcher context. It requires a confirmed Claude project session, the current nomination, a valid owner decision, an attached project lease and a matching agent, account, connection generation, project and thread. It neither creates an account nor authorizes message content. The separate owner approval still controls each export. A sign-in report by itself cannot authorize a worker.

The independent local Unix account `nexus-bridge-registrar` has only EXECUTE on `bridge_register_local`. The dedicated Unix worker `nxbridge-<agent id>` has only EXECUTE on `bridge_read`, `bridge_ack` and `bridge_reply`. The existing checks require unique localhost accounts using unix_socket, no extra direct privileges, roles or proxy grants. Unit 0070 additionally rejects ambient PUBLIC global, role or proxy privileges and PUBLIC grants on Nexus or its authority schemas (mysql, performance_schema, sys). Default PUBLIC grants confined to unrelated test databases do not attest the issuer, grant access to Nexus data or require server-wide changes. This check is evaluated on use. Administrative changes to MariaDB grants occur outside the application's authority history.

## What the launcher and database verify

In the B1 launcher, `nexus_bridge_launcher` starts a fixed provider wrapper under the nominated Unix account and the addressed-message adapter under its separate Unix account. The registrar accepts only their original live direct subprocess handles, reads the kernel parent and UIDs, and watches both pidfds. It reads one descriptor from the worker's private pipe. The normal launcher discards all later diagnostics without storing their text.

The provider wrapper `bridge_provider_start.py` checks the signed-in profile and the confirmed project scope, holds the single-launch lock and starts the official CLI with the launch scope. It obtains context for its attached lease via 0067. The registrar's provider pidfd represents the wrapper. The database does not record an executable digest or an OS PID of the vendor process. The wrapper, its fixed commands and its controlled invocation are part of the trust boundary. Constructing an `ApprovedStart` value never authenticates the caller.

SQL checks the holder login against the live attached project lease. The worker must own the recorded worker lock on its original SQL connection. An independent issuer lock must be owned by the exact registrar connection recorded when registration succeeded. Both connections must have their expected local logins. The owner-side observer checks liveness and scope without becoming the worker. The worker-side function also requires the caller's own connection and login. Previously issued rows without an issuer connection cannot pass these checks. A lost session cannot reconnect itself. A fresh approved start obtains a new UUID.

The stored grant is capped by the original membership, holder, lease and account deadlines and a five-minute maximum. The worker procedures use the server clock. Changes to required project assignment, holder authorization, suspension, owner consent, current manager selection, roster and connection state retire affected live rows in the same transaction. Returning to the original assignment requires a fresh registration. Removal of an agent's thread scope conservatively retires that agent's active bridge grant. A repeated registration cannot renew a consumed session UUID. The active-grant uniqueness constraint from 0064 still applies per connection.

The registrar closes its SQL channel on exit, worker/provider termination, a disconnect readable on its idle SQL socket or the local monotonic deadline. The pidfd watcher acts asynchronously. The worker's own disconnect releases its lock immediately in MariaDB. Restarting MariaDB discards the volatile connection map and locks. Neither the provider nor a database agent gets permission to write grant tables.

## Reading a negative observation

During a SQL SECURITY DEFINER call, MariaDB can temporarily report the definer
in PROCESSLIST.USER even to a different connection. A failed check blocks use
of the grant. It cannot by itself prove that the original worker exited.
Check the current binding and the recorded delivery state before taking any
further action. Never replay a possibly delivered request on this signal.

## Upgrade and verification

Before activation, close new registrations and drain existing bridge sessions. Apply the registered unit through the schema runner. Its DDL is rerunnable. Trigger errors, lock conflicts and interruptions can reject an authority write because revocation must commit with that write. Do not copy previously issued grants forward. For a database restore, preserve later owner messages and use the project's controlled recovery procedure. No change to a user's password or to general database privileges is required.

In a disposable Ubuntu instance, `tools/test-local-bridge-registrar.sh` exercises the schema transition and the three worker calls with local synthetic identities. The real-launch-path fixture uses the B1 fixed process-spawn machinery and the real adapter with a synthetic holder that attaches its own lease. It covers neither vendor authentication nor a personally authorized provider session. Independent runtime acceptance must use the installed service and an explicitly authorized local project.
