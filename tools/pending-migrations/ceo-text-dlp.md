# Scoped CEO-text pickup (candidate, unnumbered)

This optional unit has no configured issuer, policy or worker grant on installation. It takes effect only on the Claude subscription terminal path in the first owner conversation. One to three people may be addressed in the source message. All records and transfer rights belonging to this feature apply to the single assigned Claude connection and its confirmed project. Existing public-handbook pickup remains separate.

An installation administrator verifies the trusted local classifier, its private policy and the SHA-256 of that exact policy outside Nexus. Provision a dedicated local Unix-socket login, its existing project/connection reporter scope and a bounded ceo_text_authority with a new UUID, the exact policy revision and SHA-256. Grant this login only EXECUTE on dlp_assess_ceo_text for this feature. No key, rule list, private file, classifier, owner credential or connection to a remote classifier is bundled. The worker receives only EXECUTE on agent_pickup_ceo_text; neither worker nor console receives write access to the authority table. Provision through the installation's normal authorization process. A worker or the owner's login cannot issue an assessment.

Use parameterized local socket calls; never put the note, output or identity secrets in a command line or trace. An enforcing classifier supplies the named routine arguments in the order declared in ceo-text-dlp.sql, including the assignment attempt, scope epoch, source SHA-256, output SHA-256 and exact UTF-8 output. Ground both digests in the exact bytes, without normalization. Records can be evaluated only for a currently attached, unambiguous Claude account on the confirmed project. Only ceo_own plus owner_manager_chat plus allow produces an offer. All other classifications with a valid scope and timestamp record a withheld assessment and clear previous approval. A digest mismatch on output also withholds it. A maximum five-minute measurement age at issuance and fifteen-minute maximum lifetime limit each evaluation. An authorized publisher can withdraw an outstanding offer with a newer withholding assessment. Administrators can permanently revoke the authority by setting revoked_at. Replacing the authority requires a fresh UUID, fresh evaluation and new personal approval. Keep the private classifier configuration out of the public distribution.

The owner sees the exact safe output, project, policy revision, intended recipient, task, message and connection through preview_ceo_pickup. Only an explicit approve_ceo_pickup on the exact approval digest and current consent authorizes one local MCP pickup_ceo(task_id). A collected receipt contains metadata; no worker can reopen the payload. This operation does not send an API request, prove a model answer or authorize another recipient. Legacy approvals and public-brief pickups give no right to this operation.

Run the isolated regression on Ubuntu with a disposable MariaDB prefix from the repository root:

```sh
NEXUS_QA_CEO_DLP=focused unshare -m -n -- python3 -B tools/test_manager_public_pickup.py "$DB_PREFIX" claude "$PWD/foundation/nexus_mcp.py"
```

The fixture uses synthetic socket identities, the normal owner HTTP route, and a real local MCP stdio worker. The classifier and its production policy must be validated independently.


The local MCP result includes an ephemeral receipt. Its digest is recorded with the
assignment, approval, Unix actor and lease in the same transaction as collection.
Until the receiving process returns it with ack_ceo (or reply_ceo), owner status is
ceo_issued. Confirmation proves possession by the authorized MCP client. An
identical reply is idempotent and conflicts are refused. Only the original
owner-visible message exposes the reply, including after revocation. No account is
granted EXECUTE on agent_reply_ceo by installation. Enrollment can grant it to
the separately approved worker alongside agent_pickup_ceo_text. This optional
project-scoped contract does not authorize ordinary projectless chat exports.
