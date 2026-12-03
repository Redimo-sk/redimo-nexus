# L0+ manager voting and owner decisions

*Slovensky: [sk/l0-rozhodovanie.md](sk/l0-rozhodovanie.md)*

The foundation runs one to three L0+ managers. Larger changes are decided by their votes or by
the owner of the installation. The rules live in the database (`foundation/l0-decisions.sql`).
Definer procedures are the only writers. Neither the console nor a manager can write the tables
directly. `foundation/l0_decisions.py` is a thin client.

## Who decides

| Kind (`kind`) | Situation | Decided by |
|---|---|---|
| `routine` | routine proposal | at least 2 approvals on the same version and no rejection: 2 of 3, both of 2; with 1 manager the owner |
| `serious` | serious proposal or a change to the ecosystem | every configured manager on the identical version; with 1 manager the owner |
| `outage_fix` | serious fix during a proven outage of one node | 2 of 2 remaining managers (of 3) on the identical version with active outage evidence; otherwise the owner |
| `data_loss_restore` | restore that loses confirmed data | only the owner; manager votes are advisory |
| `owner_personal` | the owner's personal acts (sign-in, payment, consent) | only the owner; no voting at all |

The owner also decides on disagreement (any `reject` vote), when everyone voted without enough
approvals, and when the deadline passes with a missing vote.

**Production changes.** A proposal flagged `production` also needs an approval from a model
family other than the author's, or an owner decision. This rule is evaluated separately from the
vote count. The author may vote, but the author's vote never satisfies it. An unknown family
(`other`) never counts as different.

**Versions.** Every change of content creates a new immutable version with its own
fingerprint. Only votes on the current version with its exact fingerprint count. A new version
voids all earlier votes. Owner decisions and executions are bound to the exact fingerprint. Only
the approved version can be executed.

## Identities and rights

- The manager register is not duplicated. The roster is the owner's latest committed choice
  (`owner_setup_members`), linked to agents through `owner_manager_identity`. The model family
  comes from `agent.model_family`. When that is `other`, it comes from `l0_provider_family`
  (first-party providers only).
- A manager acts only as its own local SQL login. An administrator binds the login to the
  manager agent in `l0_decision_voter` and grants the role `nexus_l0_manager`. The installer
  binds nobody. No procedure takes a voter or owner identity as a parameter.
- The role `nexus_l0_manager` has `EXECUTE` on the manager procedures and `SELECT` on the view
  `l0_manager_proposals`. It has no table grant.
- The owner console role `nexus_owner_console` gets `EXECUTE` on `owner_l0_decide` and
  `l0_refresh`, and `SELECT` on `owner_console_l0_decisions`. A login bound as a manager cannot
  decide as the owner.

## Records

| Table | Content |
|---|---|
| `l0_proposal` | idempotency key, kind, production flag, summary without personal data, author (login, agent, provider, family), deadline, state, `row_version` |
| `l0_proposal_version` | version number, canonical content, SHA-256 `fingerprint`; immutable |
| `l0_proposal_elector` | managers registered when the proposal was created |
| `l0_vote` | proposal, version, exact fingerprint, voter and family, `approve`/`reject`/`abstain`, reason, time; unique per (proposal, version, manager); immutable |
| `l0_outage_evidence` | node, affected manager (optional), time, `evidence_sha256`, source, recorded by, active |
| `l0_owner_decision` | proposal, version, fingerprint, `approve`/`reject`, reason, owner, time |
| `l0_execution` | final approved version and fingerprint, executor, start, end, outcome, `evidence_ref`; one per proposal, idempotent by request key |
| `l0_verification` | verifier (a login other than the executor), evidence, `ok`/`failed` |
| `l0_decision_event` | SHA-256 chained event for every change of a proposal (same pattern as `m3_task_event`) |

States: `open`, `approved`, `rejected`, `escalated` (waiting for the owner), `owner_decided`,
`executing`, `executed`, `verified`, `failed`, `cancelled`.

## Canonical content

```
{"body":{...},"kind":"routine","production":false,"summary":"..."}
```

This is the `JSON_NORMALIZE` form: sorted keys, no whitespace, UTF-8 characters unescaped. Only
the escapes `\"`, `\\`, `\n` and `\t` are allowed. Values are strings, booleans, `null`, lists
and objects. Numbers are not allowed, because MariaDB rewrites them. The fingerprint is
`SHA2(content,256)`, and `l0_decisions.fingerprint()` computes the same value. The database
refuses non-canonical text with `invalid_content`.

## Example

```python
import l0_decisions as l0
row = l0.propose(cur, "req-2026-12-03-backup", "routine", False,
                 "Change the backup window", {"plan": "Move the window to 02:00"}, 86400)
l0.vote(cur, row["proposal_id"], row["version_no"], row["fingerprint"], "approve", "Checked the plan")
l0.status(cur, row["proposal_id"])          # state, tally, current fingerprint
# owner console
l0.owner_pending(cur)                        # also served read-only at GET /l0-decisions
l0.owner_decide(cur, pid, version, fingerprint, "approve", "Accepted")
# after approval
l0.execute_begin(cur, pid, version, fingerprint, "run-2026-12-03-01")
l0.execute_finish(cur, pid, "run-2026-12-03-01", "succeeded", "evidence:run-01")
l0.verify(other_cur, pid, "ok", evidence_sha256)
```

Error codes are returned as `DecisionError.code`. Examples: `fingerprint_mismatch`,
`stale_version`, `vote_conflict`, `not_a_manager`, `owner_only`, `deadline_passed`,
`voting_closed`, `not_approved`, `version_not_approved`, `verifier_must_differ`,
`owner_decision_not_required`.

`l0_refresh()` escalates every open proposal whose deadline has passed. A vote after the deadline
escalates the proposal and fails with `deadline_passed`.

## Schema migration unit

`l0-decisions.sql` is an `expand` unit of `foundation/schema-migrations.json`, marked `rerunnable`
and applied by `foundation/nexus_migrate.py` after the earlier units. It carries
`"allow": ["blocking trigger"]` because its refusing triggers only protect the immutability of the
new tables this unit creates; no existing table is changed.

## Test

```
docker run --rm --privileged -v "$PWD":/src:ro -w /src nexus-zaklad-test:noble \
  bash -c 'B=/usr bash tools/test-manager-bootstrap.sh l0-decisions'
```
