# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Read local operations and document-index evidence under the paired owner role."""
from maria_owner import require_active_owner


def snapshot(store):
    with store.cursor() as cur:
        require_active_owner(cur)
        cur.execute("""SELECT severity, COUNT(*) AS n FROM owner_console_notifications
                       WHERE status='active' GROUP BY severity""")
        notices = {'info': 0, 'warning': 0, 'critical': 0}
        notices.update((row['severity'], row['n']) for row in cur.fetchall())
        cur.execute("SELECT check_state, checked_at, verified_at, update_available FROM owner_console_release")
        release = cur.fetchone()
        if release:
            for field in ('checked_at', 'verified_at'):
                value = release[field]
                release[field] = value.isoformat()+'Z' if value else None
        # The owner view restricts project membership, file types and input size.
        # Aggregate only redacted states: names, file contents and hashes stay in DB.
        cur.execute("""SELECT CASE
                         WHEN approved_sha IS NULL THEN IF(cleanup_pending,'revoked_cleanup_pending','unapproved')
                         WHEN BINARY current_sha <> BINARY approved_sha THEN 'changed'
                         WHEN BINARY indexed_sha = BINARY approved_sha THEN 'indexed'
                         ELSE 'approved' END AS state, COUNT(*) AS n
                       FROM owner_vector_documents GROUP BY state""")
        documents = {row['state']: row['n'] for row in cur.fetchall()}
        cur.execute("SELECT UTC_TIMESTAMP() AS measured")
        measured = cur.fetchone()['measured'].isoformat()+'Z'
    return {'measured': measured, 'notifications': notices, 'release': release, 'documents': documents}
