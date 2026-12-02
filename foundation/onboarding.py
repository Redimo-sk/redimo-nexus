# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Owner-initiated first assignment. Only this public brief can leave the console."""
import uuid
import threading

import claude_native
import codex_adapter
from l0_catalog import application, catalogue
from maria_owner import require_active_owner

MIGRATION_SCOPE = "plán migrácie existujúceho ekosystému do Redimo Nexus"
BRIEF = (f"Priprav {MIGRATION_SCOPE}. "
         "V slovenčine navrhni poradie agend, inventarizáciu cez prístup iba na čítanie, "
         "skúšobný import, kontrolu počtov, väzieb a duplicít, overenie obnovy "
         "a podmienky schválenia živých zápisov vlastníkom pre každú agendu. "
         "Na konci uveď prvú otázku pre vlastníka. Máš iba toto zadanie, bez údajov zdroja.")


class Onboarding:
    task_title = f"Pripraviť {MIGRATION_SCOPE}."

    def __init__(self, store):
        self.store = store
        self.run_id = str(uuid.uuid4())
        self.active = {}
        self.lock = threading.Lock()
        self.activity_lock = threading.Lock()

    def effective_attempt_status(self, row):
        # Caller holds the lock shared with worker registration/removal.
        if row['status']=='sending' and (row['run_id']!=self.run_id or self.active.get(row['provider'])!=row['request_id']):
            return 'uncertain'
        return row['status']

    def status(self):
        with self.activity_lock, self.store.cursor() as cur:
            query = """SELECT a.request_id, p.provider_key AS provider, a.attempt_no,
                a.access_mode AS mode, a.runtime_app, a.status, a.run_id, a.reply, a.submitted_at, a.answered_at
                FROM owner_migration_attempt a JOIN provider p ON p.id=a.provider_id
                JOIN owner_console_threads t ON t.id=a.thread_id AND t.thread_key='first'
                ORDER BY a.submitted_at,a.request_id"""
            # Old deployments can show their original history during an additive upgrade.
            for field in range(3):
                try:
                    cur.execute(query)
                    break
                except self.store.driver.OperationalError as err:
                    missing = next((name for name in ('runtime_app', 'answered_at')
                                    if "a."+name in str(err.args[1]) and "a."+name in query), None)
                    if err.args[0] != 1054 or not missing or field == 2:
                        raise
                    query = query.replace("a."+missing, "NULL AS "+missing)

            attempts = list(cur.fetchall())
            for row in attempts:
                row['mode'] = row['mode'] or self.default_mode(row['provider'])
                row['status'] = self.effective_attempt_status(row)
                del row['run_id']
                row['submitted_at'] = row['submitted_at'].isoformat(sep=' ')
                row['answered_at'] = row['answered_at'].isoformat(sep=' ') if row['answered_at'] else None
        return {'brief': BRIEF, 'attempts': attempts}

    @staticmethod
    def default_mode(name):
        return 'subscription' if name == 'codex' else 'api'

    @staticmethod
    def ready(name, mode):
        _, installed, modes = application(name)
        if not installed or mode not in modes:
            return False
        if name == 'codex':
            return codex_adapter.ready(mode)
        return name == 'claude' and claude_native.ready()

    def invoke(self, data):
        name = data['provider']
        with self.store.cursor() as cur:
            require_active_owner(cur)
            slot = next((row for row in catalogue(cur) if row["provider_key"] == name), None)
        if slot is None:
            raise ValueError("unsupported_provider")
        # Older clients omit mode and retain their original billing route.
        mode = data.get('mode', self.default_mode(name))
        action = data['action']
        if not slot["app_installed"] or not slot["modes"]:
            if action == 'status':
                return {'provider': name, 'mode': mode, 'ready': False, 'login_state': 'unavailable'}
            raise ValueError('official_application_unavailable')
        if mode not in slot["modes"]:
            raise ValueError('unsupported_mode')
        if action == 'assign' and set(data)-{'action','request_id','provider','mode','send_brief','retry_of'}:
            raise ValueError('only_fixed_migration_brief_supported')
        if action == 'status':
            if name == 'codex' and mode == 'subscription':
                lifecycle = codex_adapter.login_state()
                return {'provider': name, 'mode': mode, 'ready': lifecycle == 'ready', 'login_state': lifecycle}
            return {'ready': self.ready(name, mode), 'provider': name, 'mode': mode}
        with self.lock:
            if action == 'assign' and data.get('send_brief') is True:
                with self.activity_lock:
                    return self.assign(name, mode, data)
            if name in self.active:
                raise ValueError('busy')
            if action == 'disconnect':
                if name == 'codex':
                    codex_adapter.disconnect(mode)
                elif name == 'claude':
                    claude_native.disconnect()
            elif action == 'login' and name == 'codex' and mode == 'subscription':
                return codex_adapter.begin()
            elif action == 'connect' and mode == 'api' and data.get('api_consent') is True:
                if name == 'codex':
                    codex_adapter.connect_api(data['credential'], data['model'], api_consent=True)
                elif name == 'claude':
                    claude_native.finish(data['credential'], data['model'])
                else:
                    raise ValueError('official_application_unavailable')
            else:
                raise ValueError()
        return {'ready': self.ready(name, mode), 'provider': name, 'mode': mode}

    def assign(self, name, mode, data):
        rid = str(uuid.UUID(data['request_id']))
        with self.store.cursor() as cur:
            cur.execute("SELECT id FROM owner_console_threads WHERE thread_key='first' FOR UPDATE")
            thread = cur.fetchone()['id']
            cur.execute("""SELECT p.provider_key,a.access_mode FROM owner_migration_attempt a JOIN provider p ON p.id=a.provider_id
                           WHERE a.thread_id=%s AND a.request_id=%s""",(thread,rid))
            saved = cur.fetchone()
            if saved:
                if saved['provider_key']!=name or (saved['access_mode'] or self.default_mode(name))!=mode:
                    raise ValueError('request_mode_conflict')
                return {'request_id':rid}
            if name in self.active:
                raise ValueError('busy')
            cur.execute("SELECT id FROM provider WHERE provider_key=%s",(name,))
            provider = cur.fetchone()['id']
            cur.execute("""SELECT request_id,run_id,status,attempt_no,access_mode FROM owner_migration_attempt
                           WHERE thread_id=%s AND provider_id=%s ORDER BY attempt_no DESC LIMIT 1""",
                        (thread,provider))
            last = cur.fetchone()
            if last:
                uncertain = last['status']=='uncertain' or (last['status']=='sending' and
                    (last['run_id']!=self.run_id or name not in self.active))
                if not uncertain or data.get('retry_of') != last['request_id']:
                    raise ValueError()
            if not self.ready(name, mode):
                raise ValueError()
            cur.execute("CALL owner_require_migration()")
            cur.execute("""INSERT INTO owner_migration_attempt
                (request_id,thread_id,provider_id,attempt_no,run_id,status,access_mode,runtime_app)
                VALUES (%s,%s,%s,%s,%s,'sending',%s,%s)""",
                (rid,thread,provider,last['attempt_no']+1 if last else 1,self.run_id,mode,application(name)[0]))
        self.active[name] = rid
        threading.Thread(target=self.deliver,args=(name,mode,rid),daemon=True).start()
        return {'request_id':rid}

    def deliver(self, name, mode, rid):
        status, reply = 'uncertain', None
        try:
            with self.store.cursor() as cur:
                require_active_owner(cur)
                slot = next((row for row in catalogue(cur) if row["provider_key"] == name), None)
            if slot is None or mode not in slot["modes"]:
                raise RuntimeError('official_application_unavailable')
            if name == 'codex':
                answer = codex_adapter.plan(BRIEF, mode)
            elif name == 'claude' and mode == 'api':
                answer = claude_native.plan(BRIEF)
            else:
                raise RuntimeError('official_application_unavailable')
            if isinstance(answer,str) and 0 < len(answer.strip()) <= 12000:
                status, reply = 'answered', answer.strip()
        except Exception:
            pass  # Keep application errors, account details and credentials out of the DB/log.
        try:
            with self.store.cursor() as cur:
                cur.execute("""UPDATE owner_migration_attempt SET status=%s,reply=%s
                               WHERE request_id=%s AND run_id=%s AND status='sending'""",
                            (status,reply,rid,self.run_id))
        except Exception:
            pass  # The durable sending record becomes uncertain after the worker leaves.
        finally:
            with self.lock, self.activity_lock:
                self.active.pop(name, None)
