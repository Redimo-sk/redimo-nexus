# K3 team metadata classification delta

This unnumbered expansion follows the 51-unit registry at 96e5f388 and the project-confirmation table in the accepted 0052 SQL (31f329fda3152846c53c115dca5d80554b7388fc8f9e1c6c1b94c6695abddab4). It inserts catalogue metadata for 15 base tables. Table defaults and 29 explicit column classifications cover exactly the 79 column names reviewed. No application rows, provider permissions, disclosures, retention jobs or export policies are changed.

The generator uses the table/default and first-match column rules of tools/gen_data_class.py at 8e86ea8, SHA-256 5ad7a8cffd678a26d9e95d2b6d85839164839b15c648ea1c8e3d8267ee42cf6c. Its only database input is the table and column catalogue. The old 0039 SQL and release manifest retain their original bytes.

| Tables | Default | Retention profile |
| --- | --- | --- |
| manager_pair_effect, manager_pair_scope, manager_pair_target | T2 project activity and routing | while_active |
| manager_pair_review, manager_public_pickup | T3 personal review and receipt | audit_chain |
| mcp_launch_lease, mcp_terminal_suspension, task_agent_presence | T3 personal session and presence | short_lived |
| mcp_terminal_account, mcp_terminal_confirmed_project | T3 confirmed personal identity and project | while_active |
| manager_pickup_reader | T3 per-task personal collection record, with T4 lease handle | audit_chain |
| manager_pickup_reply | T3 worker-supplied free text, recording time and task linkage | while_active |
| owner_thread_primary_change | T3 owner selection of a recipient and account generation, including removal | audit_chain |
| owner_message_primary_receipt | T2 links a message to the thread and the specific recipient-selection revision | while_active |
| team_pilot_setting | T1 operational flags | installation |

Exceptions supplement the original name rules. Replies and reviewed export text stay T3 even for a public pilot because their columns can carry free text. Source/export/approval digests can correlate the exact content and decision. They, enrolled connection identifiers, seat/agent identifiers within personal records and database login names are T3. The five T4 columns are the account-verification pin digest, the native lease and replacement handles, the lease recording who collected the task, and the corresponding presence session handle. Treat these as credential-sensitive even though direct use also requires independent Unix identity and scope checks. No value is extracted or copied by the classifier. T4 classification grants no permission to export a verifier, to store a new secret or to bypass vault requirements.

Retention profiles use the existing K3 names. A recipient-selection receipt contains message ID, thread ID and revision only. The selected provider and generation are in the separate owner decision. The collection record contains a task ID and lease handle; neither its existence nor a recipient-selection receipt proves a worker reply. The actual reply is free text and can contain personal data even when the prompt is public. Their enforcement, including expiry of a grant and preservation of one-time effects and uncertainty evidence before cleanup, remains under the installation's retention policy. Expiration of a lease or review does not itself authorize deletion of history.

The release owner substitutes the assigned four-digit ID for the literal `@UNIT_ID@` in the SQL template and registers the resulting bytes. The unresolved template refuses execution. Existing matching rows are idempotent. Conflicting rows cause the transaction to abort without overwriting an older or stricter classification.

Reproduce with `tools/test-manager-bootstrap.sh v3-registry-class-delta` in the isolated Ubuntu 24.04 MariaDB fixture. Set `V3_RUNNER` to the Stavba runner, `CLASS_GENERATOR` to its pinned generator, `TEAM_TERMINAL_SQL` to the verified 0052 SQL, `CLAUDE_REPLY_SQL` to the integrated claude-public-reply.sql from 3905199 with the byte-exact public-brief checks, `THREAD_PRIMARY_SQL` to thread-primary.sql from d1e7f82a, and `B` to the fixture MariaDB prefix. The test ID 9999 exists only in this disposable database. With 51 registered units the test verifies the original 62 missing columns. With 0052 already registered the test starts at 66. Both verify the 66 after 0052, the 79 after the two companion modules, the regenerated template, full coverage, unchanged earlier catalogue rows, idempotency, refusal to overwrite a stricter row and rejection of an unresolved template.

The earlier standalone 0052 evidence remains reproducible at 8d464bfd21e0e01b27a94c4b6e38748d80a580d0: 66 missing columns to `classes OK`, using the prior template SHA-256 01f1a8b6432fec8ac27cb2fb8d161000fcb012a8271d156c3d288ab2e2d11590.

The reviewed template has SHA-256 014dbbbd5f672376896f92220c2ba2496139daa05c619e2f02fb0a0af273bd67. Substituting 0055 produces the registered SHA-256 d1b4dbeed1c8db3f3d585638bbcba1a2c4d9b81455179304d5b8d90bfead7116. Cleanup runs before creating the session-local table and on a SQL exception, including retries on the same connection.

R7C P2 records a storage exception for 0048, subject to the architect's acceptance. The mode key uses the utf8mb4 ENUM with exactly the labels codex, claude and grok. This is a fixed control vocabulary; no arbitrary provider text or account identity is stored in this column. The registry fixture checks its actual type, labels and character set.
