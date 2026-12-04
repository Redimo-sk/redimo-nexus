# Task book core service

*Slovensky: [sk/sluzba-jadra.md](sk/sluzba-jadra.md)*

The task book ([task-book.md](task-book.md)) has one process that acts on its own: the core
service `foundation/task_core_service.py`, unit `redimo-nexus-task-core.service`. It runs the
first-plan processor, the outbox dispatcher and the lease sweep. Nothing else calls them.

## Identity

- OS account and group `nexus-task-core`, no other group (not the console's `nexus-owners`).
- MariaDB login `'nexus-task-core'@'localhost' IDENTIFIED VIA unix_socket` with the role
  `nexus_task_core` as its only grant and default role. No password, key or token exists.
- The service refuses to run as UID 0. The unit has no `EnvironmentFile`.
- The unit runs on the socket the installer checked: the installer writes `ExecStart` with that
  socket, accepts only a path of letters, digits, `.`, `_`, `/` and `-`, and checks the running
  unit's `ExecStart` afterwards.
- `Requires=mariadb.service` stops the core when MariaDB is stopped through systemd, and
  `Restart=on-failure` does not apply to that stop. `WantedBy=mariadb.service` (the
  `mariadb.service.wants` link made by `systemctl enable`) starts the core again with every later
  start of MariaDB, also after maintenance in which only MariaDB was started. The installer uses
  `systemctl reenable`, so an earlier installation gets this link too.
  `tools/test-task-core-unit.sh` checks it with systemd as PID 1 in a disposable container.
- `foundation/install-task-core.sh SOCKET` creates the account, the login and the unit and starts
  it; it is idempotent and refuses an existing login with any other grant or authentication.
  An account that already exists must have a non-zero UID, only its own group (never `sudo`,
  `adm` or `wheel`), the shell `/usr/sbin/nologin` or `/bin/false`, a locked password
  (`passwd -S` reports `L`) and a home that does not exist or is a root directory it cannot
  write to. The grants of an existing login are read completely first; if that read fails or is
  empty, the step stops before any `GRANT`. On every refusal nothing is changed.
  `setup-ubuntu.sh` calls it once the database and schema are ready.

## Cycle

Every 5 s, and at once again after a full dispatch batch of 20 rows. Each step is its own
procedure call and transaction; a failed step is logged and the next step still runs.

1. `CoreTasks.reconcile_plans()` (`task_plan_reconcile`): mirror the onboarding queue, then
   reconcile every first plan.
2. `Dispatcher.run_once()`: `task_outbox_claim` (60 s lease per row), wake through the adapter of
   the row's channel, `task_outbox_report`. This is the only external effect of the task book.
3. `Dispatcher.sweep()` (`task_core_sweep`): expired task leases.

## Wake adapters

`foundation/task_wake_adapters.py` holds the only registry, `ADAPTERS` (channel → `WakeAdapter`).
It is empty in this release. A row for a channel without an adapter is reported as
`error/no_adapter` and the database decides the retry. A binding without `wake_channel` wakes
nothing: the agent takes the task from its inbox. An adapter must be idempotent per
`idempotency_key`, must not read task content, must return `delivered` only after the target
confirmed and must finish well within the row's lease (45 s).

## Running, stopping, failures

- One instance: `SELECT GET_LOCK('nexus_task_core',0)` on a connection of its own; without the lock
  the process logs `already_running` and exits 0. The server frees the lock when the connection
  ends, also after a crash.
- SIGTERM: the wake → report pair in progress finishes, no further wake starts and the process
  exits 0. Rows of the batch that were leased but not woken are reported as
  `error/shutdown_not_sent`; the database schedules their next attempt. `TimeoutStopSec=75`
  covers the 60 s lease and the 45 s adapter limit; a killed process leaves rows that return
  through `lock_expired` → `unknown` → one repeat with the same key.
- Lost database connection: both connections close and the service retries after 1, 2, 4 … 60 s.
- `--once` runs one cycle (tests). `--socket` defaults to `/run/mysqld/mysqld.sock`.
- The log carries fixed codes and counts only, for example
  `task_core cycle plans=1 woken=1 delivered=1 unsent=0 sweep=0`. It never carries task or message
  text, account data or the text of a database error.

## Updates

`redimo-nexus-update` only verifies and records a signed release announcement; it neither switches
`/opt/redimo-nexus/current` nor restarts services, so it does not affect this service. A future
release switch must restart `redimo-nexus-task-core.service` as well.

## Tests

`tools/test-manager-bootstrap.sh task-core` (`tools/test_task_core.py`) runs the unit's `ExecStart`
without systemd under the service account. It checks the installation, the first plan and a chat
task reaching the book and the agent without a manual step, idempotency, a second instance,
SIGTERM during a batch, a database restart, the rights of the core and console logins and the
unit directives. The fake adapter is registered only by the test wrapper
`tools/task_core_fake_wake.py`.
