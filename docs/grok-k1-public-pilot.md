# Grok K1 public pilot assessment

Verified on the pinned Linux Grok Build 1.0.98 application. The pilot uses the exact release
handbook plus task matched by manager_bootstrap.DIGEST, an empty temporary working directory,
a simulated device-account issuer and loopback TLS in an isolated network namespace.

## What the owner would need to approve

A preview for this method must associate the named Grok recipient, account generation, task,
thread, reviewed public text hash and a version of the native envelope. Show the complete
release-owned brief. Explain the two model requests:

1. Grok receives the brief in a request to generate the session title.
2. Grok receives the brief again to answer. Its application supplies the system instruction,
   OS, shell, actual scratch path, date, its rules and a description of its built-in workflows.
   A blank directory does not remove these additional user-role messages.

These requests use the same selected Grok account and may consume its allowance. One task
approval is not evidence that the remote service counts only one request. The bounded trial
tested GROK_MAX_RETRIES=1 and GROK_TURN_TRANSIENT_RETRY=0, retaining the existing
GROK_TITLE_REFRESH=0. One HTTP 503 was followed by an application error after a single main
request and one title request. With the released defaults, the same test instead returned
a successful answer after retrying the main request. This experiment does not establish a
universal retry bound for authentication refresh, all errors or later binary versions.

## Owner contract in the review candidate

The normal owner B1 request uses the target connection UUID, message and main thread.
When the administrator enables the separate Grok pilot, preview can return a Grok task, its current assignment, attempt, lease epoch
and `native_envelope`. The client must display the disclosure before asking for a decision.
Send the exact previously displayed digest, connection and assignment, with `confirm=true`,
`accept_charges=true` (permission to consume plan allowance), and `accepted_envelope` set
to the displayed version. The selected method is exclusively `subscription/grok_device`.

The database permits this export only for the distributed public handbook, on an active
prepared first-team assignment attributed to the same worker, thread and account generation.
The trigger team_pilot_check_dispatch (team-pilot-control.sql) refuses a Grok effect without the native
envelope or without the public handbook digest, and refuses every Claude effect (no reviewed pair transport).
The existing readiness gate still applies. Before invoking Grok, B1 commits the unique
message/connection and assignment identifiers, decision digest and envelope version.
A confirmed native reply stays with that recipient record. A missing reply stays uncertain
and a repeated request does not start another Grok process. A separate export decision
would be necessary to pass an answer to another manager.

Apply the review migration after B1, K1 worker binding, the public pickup unit and
`codex-k1-pilot.sql`. It grants no new worker identity and every pilot defaults off. Reapply the reviewed team-pilot-control.sql unit last.
The local administrator can run CALL team_pilot_set('grok',1) or CALL team_pilot_set('grok',0).
This setting is independent of Codex and Claude. Team targets list a Grok task and assignment
only while the reviewed lease, generation and positive quota measurement remain current.
The owner still sees each stored sent/uncertain receipt after the quota changes, the assignment expires or the administrator disables Grok. Reviewing the original receipt causes no new request.

The device login binds its private account directory to the connection UUID. The dispatch
gate starts the pinned `grok agent --no-leader stdio` in that directory, initializes ACP v1
and reads `_x.ai/billing`. The client fetches its own authenticated credits configuration.
The database records the included usage percentage and the current period's end for the
selected connection. An expired period, missing allowance or prepaid balance alone leaves
the send unavailable. The legacy monthly limit and used cents are supported when the
provider supplies both values and the current billing period. The last-minute check reads
a fresh observation. It never submits a model prompt or changes billing settings.

## Repeat the isolated checks

Use a disposable Ubuntu network/mount namespace, a local trusted Grok binary and the
verified K1 prerequisite checkout. Set `K1_WORKER_SOURCE`, `K1_GROK_BINARY`, and the
MariaDB prefix `B`, then run `bash tools/test-manager-bootstrap.sh grok-k1-pilot`.
Repeat with `TEST_GROK_HTTP_503=1` for the uncertain receipt. Actual login, charges,
production grants and communication between managers are outside these tests.

For the read-only quota scenario, set `K1_GROK_BINARY` and `B` as above and run
`bash tools/test-manager-bootstrap.sh grok-acp-quota`. This uses a fresh database and
two synthetic device identities to check the native request and the dispatch gate.
