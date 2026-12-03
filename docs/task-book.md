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
| `task_mirror_failure` | append-only record of a first-plan mirror that failed: time, thread, provider, `request_id`, attempt status, error code |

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
  and `answered` becomes `done` with the reply's SHA-256 as evidence.

## First-plan mirror failures

The triggers on `owner_migration_attempt` belong to the older onboarding writer, so the
mirror must never fail that write. They call `task_plan_mirror_guarded`, which sets a savepoint,
runs the mirror and, on any error, undoes the mirror's own changes to the savepoint and
appends one row to `task_mirror_failure`. The trigger path contains no `START TRANSACTION`,
`COMMIT` or `ROLLBACK`; MariaDB permits savepoints in triggers.

`task_plan_reconcile` (role `nexus_task_core`, `CoreTasks.reconcile_plans`) repairs missing and
lagging mirrors from the latest attempt per thread and provider, one transaction per plan, and
returns how many it repaired. `task_book_import_m3()` runs the same repair at its end. A plan
that still fails is recorded again and the others proceed.

## Upgrade

`task-book.sql` only adds tables, procedures and triggers. On an installation with m3 data it
keeps the m3 tables untouched and imports, once, each shadow task with a message and the
latest first-plan attempt per thread and provider. The m3 shadow procedures keep working.

- A shadow task maps `reported` to `done`, `effect_started` and `uncertain` to
  `unknown_result`, and anything else to `waiting_human`.
- On a message with named recipients the import creates one task per named provider (key
  `import:m3:<id>:<provider_id>`, `recipient_provider_id` set). A thread-only lease never proved
  delivery to such a provider, so `reported` becomes `waiting_human` with the kept
  `evidence_ref`, and the owner decides.
- A plan whose live mirror failed is not imported; the repair above recreates it as a regular
  task.

## Tests

`tools/test-manager-bootstrap.sh task-book` and `tools/test-manager-bootstrap.sh
task-book-upgrade` run `tools/test_task_book.py` against a private MariaDB built from the
installer's SQL order: every transition row, a refused transition per state, idempotency,
concurrent claims, leases, evidence and review, rollback, dispatcher backoff, the chat to
`done` flow with rights, named recipients (both forms, owner and core, one and two
recipients, repeats), the first plan and a forced mirror failure with its repair, dependency
cycles, the hash chain and the upgrade with an addressed shadow task.
