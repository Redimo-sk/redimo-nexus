# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Owner-initiated first assignment. Only this public brief can leave the console."""
import manager_bootstrap
from owner_setup import SetupConflict
import uuid
import threading

import claude_native
import codex_adapter
import kimi_native
import meta_api_native
import provider_prepare
from l0_catalog import API_APPS, METHOD_APPS, SUBSCRIPTION_APPS, application, catalogue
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

    def start_topics(self):
        with self.store.cursor() as cur:
            require_active_owner(cur)
            cur.execute("SELECT topic_key,topic_revision,kind,title,guidance FROM owner_console_start_topics "
                        "ORDER BY sort_order,topic_key")
            return {"topics": list(cur.fetchall())}

    def status(self):
        with self.activity_lock, self.store.cursor() as cur:
            require_active_owner(cur)
            public = manager_bootstrap.read(cur)
            query = """SELECT a.request_id, p.provider_key AS provider, a.attempt_no,
                a.handbook_revision, h.guide, h.migration_task, h.brief_sha256, a.access_mode AS mode, a.access_method, a.runtime_app, a.status, a.run_id, a.reply, a.submitted_at, a.answered_at
                FROM owner_migration_attempt a JOIN provider p ON p.id=a.provider_id
                LEFT JOIN owner_public_handbook h ON h.revision=a.handbook_revision
                JOIN owner_console_threads t ON t.id=a.thread_id AND t.thread_key='first'
                ORDER BY a.submitted_at,a.request_id"""
            # Old deployments can show their original history during an additive upgrade.
            for field in range(4):
                try:
                    cur.execute(query)
                    break
                except self.store.driver.OperationalError as err:
                    missing = next((name for name in ('runtime_app', 'answered_at', 'access_method')
                                    if "a."+name in str(err.args[1]) and "a."+name in query), None)
                    if err.args[0] != 1054 or not missing or field == 3:
                        raise
                    query = query.replace("a."+missing, "NULL AS "+missing)

            attempts = list(cur.fetchall())
            for row in attempts:
                revision=row.pop("handbook_revision")
                guide,task,saved_hash=(row.pop(k) for k in ("guide","migration_task","brief_sha256"))
                original=BRIEF if revision is None else guide+"\n\n"+task
                if revision is not None and manager_bootstrap.digest(original)!=saved_hash:
                    raise SetupConflict("public_handbook_unverified")
                row["brief"]=original
                row['mode'] = row['mode'] or self.default_mode(row['provider'])
                row['status'] = self.effective_attempt_status(row)
                del row['run_id']
                row['submitted_at'] = row['submitted_at'].isoformat(sep=' ')
                row['answered_at'] = row['answered_at'].isoformat(sep=' ') if row['answered_at'] else None
        return {'brief':public['brief'],'brief_digest':public['digest'],'guide':public['guide'],'guide_revision':public['revision'],'attempts':attempts}

    @staticmethod
    def default_mode(name):
        return 'subscription' if name == 'codex' else 'api'

    @staticmethod
    def ready(name, mode, method=None):
        _, installed, modes = application(name, method)
        if not installed or mode not in modes:
            return False
        if name == 'kimi':
            return kimi_native.ready(method)
        if name == 'codex':
            return codex_adapter.ready(mode)
        if mode == 'subscription' and name in SUBSCRIPTION_APPS:
            return SUBSCRIPTION_APPS[name].ready()
        if name in ('claude','meta'):
            return (claude_native if name == 'claude' else meta_api_native).ready()
        return name in API_APPS and API_APPS[name].ready()

    def invoke(self, data):
        name = data['provider']
        with self.store.cursor() as cur:
            require_active_owner(cur)
            slot = next((row for row in catalogue(cur, name) if row["provider_key"] == name), None)
        if slot is None:
            raise ValueError("unsupported_provider")
        # Older clients omit mode and retain their original billing route.
        mode = data.get('mode', self.default_mode(name))
        action = data['action']
        if action == 'access' and set(data) == {'action', 'provider'}:
            return slot
        if action == 'prepare':
            if set(data) - {'action', 'provider', 'install_consent', 'access_method'} or data.get('install_consent') is not True:
                raise ValueError('installation_requires_consent')
            if 'access_method' in data:
                entry = next((m for m in slot['access']['methods'] if m['id'] == data['access_method']), None)
                if entry is None:
                    raise ValueError('select_access_method')
                if entry.get('prepare_allowed') is False:
                    raise ValueError('unsupported_method_preparation')
                if not entry['app_installed']:
                    detail = METHOD_APPS.get(entry['id'])
                    entry['prepare_state'] = provider_prepare.request_install(detail[2] if detail else name)
            elif not application(name)[1]:
                slot['prepare_state'] = provider_prepare.request_install(name)
            return slot
        if not slot["app_installed"] or not slot["modes"]:
            if action == 'status':
                return {'provider': name, 'mode': mode, 'ready': False, 'login_state': 'unavailable'}
            raise ValueError('official_application_unavailable')
        offered = [entry for entry in slot['access']['methods'] if entry['nexus_mode'] == mode]
        if mode not in slot['modes'] or not offered:
            raise ValueError('unsupported_mode')
        method = data.get('access_method')
        if method is None and len(offered) == 1:
            method = offered[0]['id']
        selected = next((entry for entry in offered if entry['id'] == method), None)
        if selected is None:
            raise ValueError('select_access_method')
        if not selected.get('app_installed', slot['app_installed']):
            if action == 'status':
                return {'provider': name, 'mode': mode, 'ready': False, 'login_state': 'unavailable'}
            raise ValueError('official_application_unavailable')
        if action == 'assign' and set(data)-{'action','request_id','provider','mode','access_method','send_brief','retry_of','brief_digest'}:
            raise ValueError('only_fixed_migration_brief_supported')
        if action == 'status':
            if name == 'kimi':
                return {'provider': name, 'mode': mode, **kimi_native.status(method)}
            if name == 'codex' and mode == 'subscription':
                lifecycle = codex_adapter.login_state()
                return {'provider': name, 'mode': mode, 'ready': lifecycle == 'ready', 'login_state': lifecycle}
            if mode == 'subscription' and name in SUBSCRIPTION_APPS:
                return {'provider': name, 'mode': mode, **SUBSCRIPTION_APPS[name].status()}
            return {'ready': self.ready(name, mode, method), 'provider': name, 'mode': mode}
        with self.lock:
            if action == 'assign' and data.get('send_brief') is True:
                with self.activity_lock:
                    return self.assign(name, mode, method, data)
            if name in self.active:
                raise ValueError('busy')
            if action == 'disconnect':
                if name == 'kimi':
                    kimi_native.disconnect(method)
                elif name == 'codex':
                    codex_adapter.disconnect(mode)
                elif mode == 'subscription' and name in SUBSCRIPTION_APPS:
                    SUBSCRIPTION_APPS[name].disconnect()
                elif name in ('claude','meta'):
                    (claude_native if name == 'claude' else meta_api_native).disconnect()
                elif name in API_APPS:
                    API_APPS[name].disconnect()
            elif action == 'login' and name == 'kimi' and method == 'kimi_device':
                return kimi_native.begin()
            elif action == 'login' and name == 'codex' and mode == 'subscription':
                return codex_adapter.begin()
            elif action == 'login' and mode == 'subscription' and name in SUBSCRIPTION_APPS:
                return SUBSCRIPTION_APPS[name].begin()
            elif action == 'connect' and selected['flow'] == 'api_key' and data.get('api_consent') is True:
                if name == 'kimi':
                    kimi_native.connect(data['credential'], data['model'], method)
                elif name == 'codex':
                    codex_adapter.connect_api(data['credential'], data['model'], api_consent=True)
                elif name in ('claude','meta'):
                    app = claude_native if name == 'claude' else meta_api_native
                    app.finish(data['credential'], data['model'], api_consent=True)
                elif name in API_APPS:
                    API_APPS[name].connect(data['credential'], data['model'])
                else:
                    raise ValueError('official_application_unavailable')
            else:
                raise ValueError()
        return {'ready': self.ready(name, mode, method), 'provider': name, 'mode': mode}

    def assign(self, name, mode, method, data):
        rid = str(uuid.UUID(data['request_id']))
        with self.store.cursor() as cur:
            cur.execute("SELECT id FROM owner_console_threads WHERE thread_key='first' FOR UPDATE")
            thread = cur.fetchone()['id']
            cur.execute("""SELECT p.provider_key,a.access_mode,a.access_method FROM owner_migration_attempt a JOIN provider p ON p.id=a.provider_id
                           WHERE a.thread_id=%s AND a.request_id=%s""",(thread,rid))
            saved = cur.fetchone()
            if saved:
                if (saved['provider_key']!=name or (saved['access_mode'] or self.default_mode(name))!=mode
                        or (saved['access_method'] is not None and saved['access_method']!=method)):
                    raise ValueError('request_mode_conflict')
                return {'request_id':rid}
            public=manager_bootstrap.read(cur)
            if data.get("brief_digest")!=public["digest"]:
                raise SetupConflict("brief_preview_changed")
            if name in self.active:
                raise ValueError('busy')
            cur.execute("SELECT id FROM provider WHERE provider_key=%s",(name,))
            provider = cur.fetchone()['id']
            cur.execute("""SELECT request_id,run_id,status,attempt_no,access_mode,access_method FROM owner_migration_attempt
                           WHERE thread_id=%s AND provider_id=%s ORDER BY attempt_no DESC LIMIT 1""",
                        (thread,provider))
            last = cur.fetchone()
            if last:
                uncertain = last['status']=='uncertain' or (last['status']=='sending' and
                    (last['run_id']!=self.run_id or name not in self.active))
                if (not uncertain or data.get('retry_of') != last['request_id']
                        or (last['access_mode'] or self.default_mode(name))!=mode
                        or (last['access_method'] is not None and last['access_method']!=method)):
                    raise ValueError()
            if not self.ready(name, mode, method):
                raise ValueError()
            cur.execute("CALL owner_require_migration()")
            cur.execute("""INSERT INTO owner_migration_attempt
                (request_id,thread_id,provider_id,attempt_no,run_id,status,access_mode,runtime_app,access_method,handbook_revision)
                VALUES (%s,%s,%s,%s,%s,'sending',%s,%s,%s,%s)""",
                (rid,thread,provider,last['attempt_no']+1 if last else 1,self.run_id,mode,application(name,method)[0],method,public['revision']))
        self.active[name] = rid
        threading.Thread(target=self.deliver,args=(name,mode,method,rid,public['brief']),daemon=True).start()
        return {'request_id':rid}

    def deliver(self, name, mode, method, rid, approved_brief):
        status, reply = 'uncertain', None
        try:
            with self.store.cursor() as cur:
                require_active_owner(cur)
                slot = next((row for row in catalogue(cur, name) if row["provider_key"] == name), None)
            if (slot is None or mode not in slot["modes"] or not any(
                    entry['id']==method and entry['nexus_mode']==mode and entry.get('app_installed', slot['app_installed'])
                    for entry in slot['access']['methods'])):
                raise RuntimeError('official_application_unavailable')
            if name == 'kimi':
                answer = kimi_native.plan(approved_brief, method)
            elif name == 'codex':
                answer = codex_adapter.plan(approved_brief, mode)
            elif mode == 'subscription' and name in SUBSCRIPTION_APPS:
                answer = SUBSCRIPTION_APPS[name].plan(approved_brief)
            elif name in ('claude','meta') and mode == 'api':
                answer = (claude_native if name == 'claude' else meta_api_native).plan(approved_brief)
            elif name in API_APPS and mode == 'api':
                answer = API_APPS[name].plan(approved_brief)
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
