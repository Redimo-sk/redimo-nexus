# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Owner notification agenda. Event publication belongs to scoped DB procedures."""
from urllib.parse import parse_qs

PAGE_SIZE = 50
MAX_ID = (1 << 64) - 1


def number(value):
    # Transport big integers as decimal strings, including in browser requests.
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal() or len(value) > 20:
        raise ValueError("Invalid notification number")
    parsed = int(value)
    if not 0 < parsed <= MAX_ID:
        raise ValueError("Invalid notification number")
    return parsed


class Notifications:
    def __init__(self, store, db, onboarding=None):
        self.onboarding = onboarding
        self.store = store
        self.db = db
        if db is not None:
            # The local SQLite preview has one owner and no external publishers.
            with db:
                db.execute("""CREATE TABLE IF NOT EXISTS preview_notification (
                    id INTEGER PRIMARY KEY, read_at TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )""")
                db.execute("INSERT OR IGNORE INTO preview_notification(id) VALUES(1)")

    def reconcile_interrupted(self):
        if self.onboarding is None:
            return
        # The single-owner service publishes the same uncertainty that the
        # first-chat assignment screen reports after a worker or service exit.
        with self.onboarding.lock, self.store.cursor() as cur:
            cur.execute("""SELECT a.request_id,a.run_id,p.provider_key FROM owner_migration_attempt a
                JOIN provider p ON p.id=a.provider_id WHERE a.status='sending'
                AND NOT EXISTS (SELECT 1 FROM owner_migration_attempt b
                   WHERE b.thread_id=a.thread_id AND b.provider_id=a.provider_id AND b.attempt_no>a.attempt_no)
                AND NOT EXISTS (SELECT 1 FROM owner_console_notifications n
                   WHERE n.module_key='nexus-migration' AND n.source_entity_id=p.provider_key
                   AND n.status='active')""")
            for row in cur.fetchall():
                if row["run_id"] != self.onboarding.run_id or self.onboarding.active.get(row["provider_key"]) != row["request_id"]:
                    cur.execute("CALL owner_observe_unfinished_migration(%s,%s)",(row["request_id"],row["run_id"]))

    def snapshot(self, query):
        options = parse_qs(query, strict_parsing=True, keep_blank_values=True, max_num_fields=2)
        summary = options == {'summary':['1']}
        if not summary and (set(options) - {'scope','before'} or any(len(v)!=1 for v in options.values())):
            raise ValueError("Invalid notification filter")
        self.reconcile_interrupted()
        scope = options.get('scope', ['active'])[0]
        if scope not in ('active','resolved'):
            raise ValueError("Invalid notification filter")
        before = number(options['before'][0]) if 'before' in options else None
        release = None
        if self.db is not None:
            key = self.db.execute("SELECT id,read_at,created_at FROM preview_notification WHERE id=1").fetchone()
            rows = [] if scope=='resolved' or before==1 else [
                dict(id='1',revision='1',module='nexus-topology',notificationType='single-node',
                     sourceEntityId='brain',title='Jeden uzol',body='Pri výpadku tohto zariadenia sa práca zastaví.',
                     href='/start',severity='warning',status='active',readAt=key['read_at'],createdAt=key['created_at'])]
            total, unread, severity = 1, int(key['read_at'] is None), 'warning'
        else:
            with self.store.cursor() as cur:
                cur.execute("""SELECT COUNT(*) AS total,COALESCE(SUM(read_at IS NULL),0) AS unread,
                    MAX(CASE severity WHEN 'critical' THEN 3 WHEN 'warning' THEN 2 ELSE 1 END) AS severity
                               FROM owner_console_notifications WHERE status='active'""")
                counts = cur.fetchone()
                total, unread = int(counts['total']), int(counts['unread'])
                severity = {1:'info',2:'warning',3:'critical'}.get(counts['severity'])
                if summary:
                    return dict(totalCount=total,unreadCount=unread,activeSeverity=severity)
                cur.execute("""SELECT check_state AS checkState,verified_at AS verifiedAt,
                    installed_version AS installedVersion,available_version AS availableVersion,
                    update_available AS updateAvailable FROM owner_console_release""")
                release = cur.fetchone()
                if release['verifiedAt']:
                    release['verifiedAt'] = release['verifiedAt'].isoformat()+'Z'
                if release['updateAvailable'] is not None:
                    release['updateAvailable'] = bool(release['updateAvailable'])
                statement = """SELECT id,revision,module_key AS module,notification_type AS notificationType,
                    source_entity_id AS sourceEntityId,title,body,href,severity,status,
                    created_at AS createdAt,read_at AS readAt FROM owner_console_notifications WHERE status=%s"""
                params = [scope]
                if before is not None:
                    statement += " AND id<%s"
                    params.append(before)
                cur.execute(statement+" ORDER BY id DESC LIMIT 51",params)
                rows = list(cur.fetchall())
        if summary:
            return dict(totalCount=total,unreadCount=unread,activeSeverity=severity)
        next_cursor = str(rows[PAGE_SIZE-1]['id']) if len(rows)>PAGE_SIZE else None
        rows = rows[:PAGE_SIZE]
        for row in rows:
            row.update(id=str(row['id']),revision=str(row['revision']),isRead=row['readAt'] is not None,
                       sourceEntityType=row['module'],recipientActorId='foundation-owner',category='system')
            for field in ('readAt','createdAt'):
                value = row[field]
                if value:
                    row[field] = (value.replace(' ','T') if isinstance(value,str) else value.isoformat())+'Z'
        return dict(notifications=rows,totalCount=total,unreadCount=unread,activeSeverity=severity,nextCursor=next_cursor,release=release)

    def mark_read(self, data):
        ident, revision = number(data['id']), number(data['revision'])
        if self.store:
            with self.store.cursor() as cur:
                cur.execute("CALL owner_read_notification(%s,%s)",(ident,revision))
        else:
            if (ident,revision)!=(1,1):
                raise ValueError("Unknown notification")
            with self.db:
                self.db.execute("UPDATE preview_notification SET read_at=COALESCE(read_at,CURRENT_TIMESTAMP) WHERE id=1")
        return {"id":str(ident),"revision":str(revision)}
