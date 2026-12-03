# Task book

*Slovensky: [sk/kniha-uloh.md](sk/kniha-uloh.md)*

The task book turns owner messages and agent requests into tasks that a manager or agent
takes over, works on under a numbered lease and hands in with evidence. Schema and rules are
in `foundation/task-book.sql`, the clients in `foundation/task_book.py` and the outbox
dispatcher in `foundation/task_dispatcher.py`. MariaDB 10.11, Python standard library only.

## Tables

| Table | Purpose |
|---|---|
| `task` | the single current state of a task: origin (`owner`, `manager`, `agent`, `schedule`, `import`), thread, optional chat message, priority, required trust level, assignee, lease (`lease_session`, `lease_epoch`, `lease_expires_at`, `heartbeat_at`), attempts, review flags, `evidence_ref`, `row_version`, unique `idempotency_key` |
| `task_event` | append-only history, unique (`task_id`, `seq`), unique key per event, SHA-256 chain (`prev_hash`, `hash`, `task_event_digest`) |
| `task_request` | the stored result of every accepted request; a repeated key returns it unchanged |
| `task_assignment` | assignment history: attempt, numbered lease, identity, session, assigned, claimed, released, reason |
| `task_dependency` | `hard` and `soft` edges, cycle check on write |
| `task_outbox` | wake queue: `pending`, `in_flight`, `sent`, `delivered`, `unknown_result`, `failed`, `undeliverable`; key `ev:<event_id>:agent:<agent_id>`; payload holds numbers only (checked by a constraint) |
| `task_delivery` | one row per delivery attempt: `delivered`, `rejected`, `timeout`, `unknown`, `error` |
| `task_state_transition` | every permitted transition with the actor that may make it |
| `task_agent_binding`, `task_agent_scope` | which local SQL login is which agent, its wake channel and its threads |
| `task_mirror_event` | append-only first-plan mirror queue written by the onboarding triggers: thread, provider, `request_id`, attempt status, answer digest, new attempt or status change |
| `task_mirror_applied` | the processor's progress: one row per handled queue event (`mirrored`, `skipped`, `failed`) |
| `task_mirror_processor` | one row on which processors serialise |
| `task_mirror_failure` | append-only record of a first-plan queue write or mirror that failed: time, thread, provider, `request_id`, attempt status, error code |

## States

`new`, `ready`, `waiting_human`, `waiting_limit`, `assigned`, `notified`, `claimed`,
`in_progress`, `submitted`, `in_review`, `done`, `failed`, `unknown_result`, `cancelled`.
`done` and `cancelled` are final. The permitted changes are the rows of
`task_state_transition`; `task_move` refuses anything else with `invalid_transition`.

## One writer

Every change runs in one procedure transaction: validate, `SELECT … FOR UPDATE`, replay check of
the idempotency key, `row_version` check (`version_conflict`), lease check for agents
(`lease_lost`), transition check, update, chained event and outbox rows, `COMMIT`. On any error
the procedure rolls back, so a refused request leaves no event and no outbox row. Error codes:
`invalid_request`, `invalid_transition`, `version_conflict`, `lease_lost`, `evidence_required`,
`scope_unavailable`, `permission_denied`, `idempotency_conflict`, `request_conflict`,
`review_same_family`, `dependency_pending`, `dependency_cycle`, `delivery_stale`.

## Lease

A claim creates a lease of 15 minutes with a new `lease_epoch` and an assignment row. Heartbeat
and progress extend it; the first heartbeat moves `claimed` to `in_progress`. A write with an
old epoch, another session or after expiry fails with `lease_lost`. `task_core_sweep` handles
expired leases: `claimed` goes to `ready`; `in_progress` goes to `unknown_result` when the task
has side effects, otherwise to `ready` or `failed` by the remaining attempts. Of two concurrent
claims exactly one succeeds. Time is read from the server clock, not from the session.

## Evidence, review and unknown results

`submit` without `evidence_ref` fails with `evidence_required`. With `review_required` the task
goes to `in_review`; only an agent of another model family or the owner may approve. Return
sends it back to `assigned` for the same agent. `unknown_result` is reconciled by the owner to
`ready`, `submitted` (with evidence), `failed` or `waiting_human`; nothing is re-run blindly.

## Outbox and dispatcher

Assigning a task to an agent with a wake channel inserts an outbox row in the same
transaction. The dispatcher leases due rows with `FOR UPDATE SKIP LOCKED`, marks them
`in_flight` with `locked_until`, calls the channel's wake adapter with the task number only and
reports one delivery row per attempt. After a failed attempt the next one waits
`min(60 s × 2^attempts, 1 h)`, where `attempts` counts the attempts made so far (120, 240, 480,
960 s). After 5 attempts the row is `undeliverable` and the task returns to `ready`, or to
`waiting_human` when no attempt is left. An `unknown` outcome is repeated once with the same
key, then the row stays `unknown_result` and the agent can still find the task in its inbox.
A confirmed delivery moves the task from `assigned` to `notified` through the same writer.

## Named recipients

A chat message can be addressed to named providers: the rows of `owner_message_recipient`, or
the older `owner_message.draft_provider_id`. Such a message may reach only an agent of one of
those providers; access to the thread alone is not enough. The provider of an agent is its
manager identity (`owner_manager_identity`) or its seat; an agent with none, or with two
different ones, is no recipient.

- `owner_task_create` on an addressed message creates one task per named provider, in provider
  order, with `recipient_provider_id` set and the key `owner:<request_id>:<provider_id>`. No
  named recipient is skipped. The optional assignee must be an agent of one of them and gets
  that provider's task; the others stay `ready`. `OwnerTasks.create_tasks` returns all rows,
  `OwnerTasks.create` exactly one.
- A repeated `request_id` returns the same rows and writes nothing. The message row lock is
  taken before the first read, so two simultaneous repeats also create the tasks once.
- Every assignment path checks the rule in `task_assign_to`: owner (`owner_task_create`,
  `owner_task_assign`), core (`task_core_assign`, `task_core_create`), agent requests, and
  every new assignment after a release, an expired lease or an undeliverable wake. A return
  from review checks it again for the same agent. Claim, heartbeat, submit and release check it
  through `task_agent_lock`. A violation ends with `scope_unavailable` and writes nothing.
- Reading and reviewing (`agent_task_inbox`, `agent_task_read`, `agent_task_review`) are open
  to agents of any named recipient of the message, so a reviewer of another family must be a
  recipient as well; otherwise the owner reviews.
- A message without named recipients keeps the thread scope as before.

## Interfaces

- Agent (`agent_task_inbox`, `_read`, `_claim`, `_heartbeat` with optional progress, `_submit`,
  `_release` with `limit`, `failed` or `handoff`, `_ask_human`, `_review`, `_create`, `_cancel`):
  granted per SQL login with `task_book.grant_statements(login)`; the login also needs a
  binding and thread scopes. No role carries these rights.
- Owner console (`owner_task_create` from a chat message by `request_id`, `owner_task_assign`,
  `owner_task_decide`, view `owner_console_task_book`): granted to `nexus_owner_console`, own
  threads only.
- Core (`task_core_create`, `_step`, `_assign`, `_add_dependency`, `_sweep`,
  `task_outbox_claim`, `task_outbox_report`): role `nexus_task_core`. The installer grants it to
  no account yet.
- The first migration plan from onboarding is a regular task: each `owner_migration_attempt`
  is one attempt of the task for its thread and provider, `uncertain` becomes `unknown_result`
  and `answered` becomes `done` with the reply's SHA-256 as evidence, once the processor has
  run (see "Running the processor").

## First-plan mirror queue

The triggers on `owner_migration_attempt` belong to the older onboarding writer, so they may
neither refuse that write nor make it wait. Each trigger makes exactly one write: it calls
`task_mirror_enqueue`, which appends one row (thread, provider, `request_id`, attempt status,
SHA-256 of an answer, new attempt or status change) to the append-only queue
`task_mirror_event`. The trigger never reads, locks or changes a task book row.

- The queue has only an auto-increment primary key: no unique key, no foreign key and no
  locking reader, so an append never waits for or conflicts with another row.
- A deadlock (1213, SQLSTATE 40001) and the other conditions that mean the server has rolled
  back the statement or the transaction (1205, 1317, 1927, 1969) are re-raised with `RESIGNAL`
  by a handler for those error numbers, which takes precedence over the `SQLEXCEPTION`
  handler. After a deadlock MariaDB has already rolled back the whole transaction; consuming
  the error would make the onboarding statement look successful while its write is gone. The
  statement therefore fails visibly and the caller can repeat it, exactly as without the
  trigger.
- Any other error of the append is caught and one row is appended to `task_mirror_failure`
  instead (inside its own continue handler); if even that fails, onboarding still proceeds.
  Reconciliation restores the lost event from the attempt itself.
- No `START TRANSACTION`, `COMMIT`, `ROLLBACK` or savepoint on the trigger path.

The existing `task_outbox` is not used for this: it is a wake queue whose rows the dispatcher
updates and locks (`FOR UPDATE SKIP LOCKED`), its key and payload are tied to task events, and
it carries no attempt data. A separate append-only queue keeps the trigger free of any lock the
dispatcher takes.

The processor is `task_plan_reconcile` (role `nexus_task_core`, `CoreTasks.reconcile_plans`;
internally `task_plan_reconcile_run`):

1. `task_mirror_drain_run` reads the queue in id order with consistent (non-locking) reads and
   records every handled event in its own progress table `task_mirror_applied` (`mirrored`,
   `skipped` or `failed`). It never uses `FOR UPDATE` or range locks on the queue.
2. `task_plan_reconcile_attempts` then reads the latest attempt of every (thread, provider)
   from `owner_migration_attempt`, also without locks, and brings the book to it.

Both apply one plan per transaction through `task_plan_apply`, serialised on the single row of
`task_mirror_processor`, which the onboarding writer never touches. A new attempt that is already
in the book, from the queue or from reconciliation, or that a later attempt of the same plan has
superseded, is only advanced and never started twice (`task_plan_attempt_mirrored`). Therefore
the queue and reconciliation can carry the same event in any order and any number of times: one
plan per (thread, provider), in the state of its latest attempt. A failure in the processor is
rolled back and recorded in `task_mirror_failure`; the event is marked `failed`, and the next
reconciliation repairs the plan once the cause is gone. `task_book_import_m3()` runs the same
processor at its end.

## Running the processor

The first plan is in the book only after the processor has run, not at once.

1. **Who runs it today.** Only these places call it:
   - `task_book_import_m3()` at its end (`foundation/task-book.sql`), that is whenever the unit
     `task-book.sql` is applied, on a clean installation or an upgrade;
   - `CoreTasks.reconcile_plans()` (`foundation/task_book.py`), which calls
     `task_plan_reconcile`; nothing in the foundation calls this method automatically;
   - the tests (`tools/test_task_book.py`, and the `fresh` mode of
     `tools/test-manager-bootstrap.sh` after the real onboarding flow).
   No service, timer, console request or `task_dispatcher.py` runs it automatically.
2. **When it does not run.** Onboarding is unaffected: the attempt, its answer and the owner's
   view of onboarding work as before. The queue grows by one row per attempt and status change,
   and the owner's task book view (`owner_console_task_book`) shows no first-plan task, or a
   stale state, until the processor runs. Nothing is lost: the next run (or the next application
   of the unit) mirrors the queue in order and reconciliation brings every plan to its latest
   attempt.
3. **Proposed smallest trigger (not implemented).** Call `CoreTasks(...).reconcile_plans()` in
   the existing cycle of `task_dispatcher.py`, next to `Dispatcher.run_once` and `sweep`, under
   the core identity, with its own connection and transaction. Scope: a few lines in
   `task_dispatcher.py`, plus the decision on the core identity and on running the dispatcher as
   a service (an open point already). Risks: until the dispatcher runs as a service the plan is
   still deferred; a processor error must be logged and must not stop the wake cycle; the cycle
   period bounds the delay. An alternative is a call after the onboarding request has finished,
   outside its transaction, in `foundation/onboarding.py`; it gives the plan at once but touches
   a file that changes often and needs the core role in the console process.

## Schema migration unit

`task-book.sql` is an expand unit of `foundation/schema-migrations.json` (rerunnable, after
`m3-task-recipient-scope.sql`). `nexus_migrate.py apply --clean` applies it on a clean
installation and `nexus_migrate.py apply` on an upgrade, like every other unit; no installer
applies it separately. Its rollback note: earlier applications do not use the task book, so the
additive tables, routines, grants and the first-plan mirror triggers stay.

The unit lists `"allow": ["blocking trigger"]`. The offline check flags every trigger with
`SIGNAL` in its body; this unit has two kinds:

- The `append_only` triggers on `task_event`, `task_delivery`, `task_mirror_failure` and
  `task_mirror_event` refuse updates and deletes of tables that this unit creates (migration
  rule a: no exception needed).
- `task_book_plan_insert` and `task_book_plan_update` are triggers on the existing table
  `owner_migration_attempt`, which the onboarding writer of the previous release keeps writing.
  They are allowed under migration rule c (non-refusing trigger on an existing table), and
  only because of the properties above:
  - What they do: one append to `task_mirror_event`, nothing else.
  - Why they do not refuse the write: the append cannot conflict, and any other error of it is
    caught and recorded; reconciliation restores the event.
  - What they do on 1213: `RESIGNAL`. The server has rolled back the transaction, so the
    onboarding statement must fail visibly instead of looking successful without its write.
  - Why they never wait for task book locks: they touch no task book row, and the processor
    reads the queue only without locks.
  - Proof (`tools/test_task_book.py`, `task-book` mode of `tools/test-manager-bootstrap.sh`):
    "mirror queue: a held task book lock does not delay onboarding ..." (writes under a held
    task row lock with the default `innodb_lock_wait_timeout`, each measured below 2 s), "mirror
    queue: a deadlock (1213) in the queue write fails the onboarding statement visibly ...",
    "mirror queue: another queue write error keeps the onboarding write ...", "mirror queue: a
    failing failure row still keeps the onboarding write ...", "onboarding: a forced mirror
    failure in the processor ..." and "mirror queue: queue and reconciliation in both orders,
    twice, give one plan ...". The `fresh` mode runs the real onboarding flow and then the
    processor.
  - Residual cases, plainly: the first plan is deferred until the processor runs, and nothing
    runs it automatically yet; a lost connection or server stop rolls back the open transaction
    with its queue row, exactly as without the trigger; events that commit out of id order may
    be handled in a later run, while reconciliation enforces the latest attempt in every run;
    the queue and the progress table only grow (pruning is a later decision).

The offline check skips the whole trigger scan for this unit once the exception is listed, so
the reasoning above, not the check, is what keeps these triggers non-refusing. A change of either
trigger or of `task_mirror_enqueue` needs the same review.

## Upgrade

`task-book.sql` only adds tables, procedures and triggers. An installation registered before
`m3-task-recipient-scope.sql` first needs that unit's separately approved fenced transition; the
runner refuses the upgrade until then. On an installation with m3 data it
keeps the m3 tables untouched and imports, once, each shadow task with a message and the
latest first-plan attempt per thread and provider. The m3 shadow procedures keep working.

- A shadow task maps `reported` to `done`, `effect_started` and `uncertain` to
  `unknown_result`, and anything else to `waiting_human`.
- On a message with named recipients the import creates one task per named provider (key
  `import:m3:<id>:<provider_id>`, `recipient_provider_id` set). A thread-only lease never proved
  delivery to such a provider, so `reported` becomes `waiting_human` with the kept
  `evidence_ref`, and the owner decides.
- A plan whose mirror failed, or that has queued events, is not imported; the processor
  mirrors it as a regular task.

## Tests

`tools/test-manager-bootstrap.sh task-book` and `tools/test-manager-bootstrap.sh
task-book-upgrade` run `tools/test_task_book.py` against a private MariaDB built by the
manifest runner: every transition row, a refused transition per state, idempotency,
concurrent claims, leases, evidence and review, rollback, dispatcher backoff, the chat to
`done` flow with rights, named recipients (both forms, owner and core, one and two
recipients, repeats), the first plan through the queue and the processor, a held task book
lock, a forced deadlock, queue and mirror failures with their repair, no duplicates between the
queue and reconciliation, dependency
cycles, the hash chain and the upgrade with an addressed shadow task. The upgrade mode installs
the manifest up to the unit before `m3-task-recipient-scope.sql`, writes historical m3 and
first-plan data (also a lease and report that the recipient contract would refuse today), checks
that the runner refuses the unfenced contract, applies and records the contract as a stand-in for
its fenced transition, and lets the runner apply the task book.
