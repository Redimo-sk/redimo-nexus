# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Owner-initiated first assignment. Only this public brief can leave the console."""
import uuid
import threading

import api_adapter
import claude_adapter
import codex_adapter
from l0_catalog import catalogue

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
                a.access_mode AS mode, a.status, a.run_id, a.reply, a.submitted_at, a.answered_at
                FROM owner_migration_attempt a JOIN provider p ON p.id=a.provider_id
                JOIN owner_console_threads t ON t.id=a.thread_id AND t.thread_key='first'
                ORDER BY a.submitted_at,a.request_id"""
            try:
                cur.execute(query)
            except self.store.driver.OperationalError as err:
                if err.args[0] != 1054 or 'a.answered_at' not in err.args[1]:
                    raise
                # Preserve the earlier console projection during an additive rollout.
                cur.execute(query.replace('a.answered_at','NULL AS answered_at'))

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
        if name == 'codex':
            return codex_adapter.ready() if mode == 'subscription' else api_adapter.ready('openai')
        if name == 'claude':
            return claude_adapter.ready()
        return api_adapter.ready(name)

    def invoke(self, data):
        name = data['provider']
        with self.store.cursor() as cur:
            slot = next((row for row in catalogue(cur) if row["provider_key"] == name), None)
        if slot is None:
            raise ValueError("unsupported_provider")
        # Older clients omit mode and retain their original billing route.
        mode = data.get('mode', self.default_mode(name))
        if mode not in ('api', 'subscription') or (mode == 'subscription' and (name != 'codex' or not slot['subscription_mode'])):
            raise ValueError('unsupported_mode')
        action = data['action']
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
                if name == 'codex' and mode == 'subscription':
                    codex_adapter.disconnect()
                elif name == 'claude':
                    claude_adapter.disconnect()
                else:
                    api_adapter.disconnect('openai' if name == 'codex' else name)
            elif action == 'login' and name == 'codex' and mode == 'subscription':
                return codex_adapter.begin()
            elif action == 'connect' and mode == 'api' and data.get('api_consent') is True:
                if name == 'claude':
                    claude_adapter.finish(data['credential'], data['model'])
                else:
                    api_name = 'openai' if name == 'codex' else name
                    api_adapter.connect(api_name, data['credential'], data['model'], data.get('workspace',''))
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
                (request_id,thread_id,provider_id,attempt_no,run_id,status,access_mode)
                VALUES (%s,%s,%s,%s,%s,'sending',%s)""",
                (rid,thread,provider,last['attempt_no']+1 if last else 1,self.run_id,mode))
        self.active[name] = rid
        threading.Thread(target=self.deliver,args=(name,mode,rid),daemon=True).start()
        return {'request_id':rid}

    def deliver(self, name, mode, rid):
        status, reply = 'uncertain', None
        try:
            if name == 'codex' and mode == 'subscription':
                answer = codex_adapter.plan(BRIEF)
            elif name == 'claude':
                answer = claude_adapter.plan(BRIEF)
            else:
                answer = api_adapter.plan('openai' if name == 'codex' else name, BRIEF)
            if isinstance(answer,str) and 0 < len(answer.strip()) <= 12000:
                status, reply = 'answered', answer.strip()
        except Exception:
            pass  # Keep SDK errors, account details and credentials out of the DB/log.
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
