# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Owner-initiated first assignment. Only this public brief can leave the console."""
from pathlib import Path
import manager_bootstrap
import risk_consent
from owner_setup import SetupConflict
import json
import re
import uuid
import sys
import threading
import time

from l0_catalog import VAULT_API_METHODS, retired_api, vault_api_choice
import codex_adapter
import kimi_native
import meta_sessions
import provider_prepare
from l0_catalog import API_APPS, METHOD_APPS, SUBSCRIPTION_APPS, application, catalogue
from maria_owner import require_active_owner
import qwen_native
import agent_dispatch
import agent_readiness
import grok_holder_login
from l0_catalog import selected_local_connections

MIGRATION_SCOPE = "plán migrácie existujúceho ekosystému do Redimo Nexus"
BRIEF = (f"Priprav {MIGRATION_SCOPE}. "
         "V slovenčine navrhni poradie agend, inventarizáciu cez prístup iba na čítanie, "
         "skúšobný import, kontrolu počtov, väzieb a duplicít, overenie obnovy "
         "a podmienky schválenia živých zápisov vlastníkom pre každú agendu. "
         "Na konci uveď prvú otázku pre vlastníka. Máš iba toto zadanie, bez údajov zdroja.")


# R6a.3: the Grok card state without a usable holder login yet (card text 'idle').
HOLDER_NOT_READY = {'provider': 'grok', 'mode': 'subscription', 'ready': False, 'login_state': 'idle',
                    'holder_verified': False}
GROK_DEVICE = ('grok', 'subscription', 'grok_device')
# R6a-CX: the device routes served by the holder's persistent profile behind the bridge launcher (login.sock),
# with the console's HolderLogin and the 5 s cache of each provider (kept apart per provider).
HOLDER_ROUTES = {'grok': ('subscription', 'grok_device'), 'codex': ('subscription', 'chatgpt_device')}
# 2000367 (Codex QA 12. 12.): the first individual plan has no route bound to the selected holder for these
# selections. codex_adapter.plan() would run in the shared console profile (/run/redimo-nexus/codex), not in
# the profile of the selected CID. Until the bound route (R6g) exists, such a plan is refused as not sent:
# before an attempt is recorded, before the one-attempt permit (plan_claimed) is spent, never through plan().
FIRST_PLAN_UNROUTED = frozenset({('codex', 'subscription', 'chatgpt_device')})
HOLDER_LOGINS = {'grok': 'holder_login', 'codex': 'codex_holder_login'}
HOLDER_CACHES = {'grok': '_holder_cache', 'codex': '_codex_holder_cache'}
# The launcher caches the profile state for 5 s too; ready() runs on every roster/refresh/dispatch check.
HOLDER_CACHE_SECONDS = 5
# R7 F1: the takeover logs only these fixed codes (raised by refresh, readiness and the holder's launcher) or a
# database/OS error number. Any other first argument (a message, a token, a key) is replaced, never matched by shape.
LOG_CODES = frozenset({
    'agent_connection_changed', 'agent_readiness_required', 'agent_busy', 'ai_messages_disabled',
    'unsupported_mode', 'cluster_dispatch_unavailable',
    'grok_holder_unavailable', 'grok_holder_not_ready', 'grok_device_login_failed',
    'codex_holder_unavailable', 'codex_holder_not_ready', 'codex_device_login_failed',
    'codex_readiness_invalidation_unavailable', 'codex_readiness_identity_unverified',
})
UNKNOWN_LOG_CODE = 'neznamy_kod'


def _log_code(where, exc):
    """stderr gets the exception type and a fixed code only; never a message, CID or native output."""
    code = exc.args[0] if exc.args else None
    if not ((type(code) is int and 0 <= code <= 99999) or (type(code) is str and code in LOG_CODES)):
        code = UNKNOWN_LOG_CODE
    print(f'{where}: {type(exc).__name__} {code}', file=sys.stderr, flush=True)


class Onboarding:
    task_title = f"Pripraviť {MIGRATION_SCOPE}."
    # The console's live instance; ready() is a staticmethod and also called through the class.
    _live = None

    def __init__(self, store):
        self.store = store
        self.run_id = str(uuid.uuid4())
        self.active = {}
        self.assignment_reviews = {}  # One bounded, short-lived review per provider.
        self.lock = threading.Lock()
        self.activity_lock = threading.Lock()
        self.dispatch = agent_dispatch.AgentDispatch(store)
        self.holder_login = grok_holder_login.HolderLogin()
        # R6a-CX: the Codex card signs the holder's persistent profile in through the same login socket.
        self.codex_holder_login = grok_holder_login.HolderLogin(provider='codex')
        self._holder_cache = {}  # Grok: cid -> (monotonic, verified)
        self._codex_holder_cache = {}  # Codex: the same, kept apart
        Onboarding._live = self

    # Presence of a pending migration alone never enables a team pilot.
    public_team_brief_only = True

    def _pilot_enabled(self, mode):
        from owner_setup import SetupSchemaUnavailable
        with self.store.cursor() as cur:
            require_active_owner(cur)
            cur.execute("""SELECT 1 AS present FROM information_schema.TABLES
                           WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='owner_team_pilot_settings'""")
            if not cur.fetchone():
                return False
            cur.execute("SELECT enabled,schema_ready FROM owner_team_pilot_settings WHERE mode=%s", (mode,))
            record=cur.fetchone()
            if record is None and mode == "grok":
                return False  # Earlier control unit has no Grok setting.
            if record is None or (record["enabled"] and not record["schema_ready"]):
                raise SetupSchemaUnavailable()
            return bool(record["enabled"])

    @property
    def pair_export_enabled(self):
        return self._pilot_enabled("codex")

    @property
    def ordinary_codex_pair_enabled(self):
        # A pilot approval alone does not authorize ordinary reviewed text.
        with self.store.cursor() as cur:
            require_active_owner(cur)
            cur.execute("""SELECT 1 FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE()
                           AND TABLE_NAME='reviewed_codex_pair_setting'""")
            if not cur.fetchone():
                return False
            cur.execute("SELECT enabled FROM reviewed_codex_pair_setting WHERE singleton=1")
            row = cur.fetchone()
            return bool(row and row["enabled"])

    @property
    def public_pickup_enabled(self):
        return self._pilot_enabled("claude")

    @property
    def grok_pilot_enabled(self):
        return self._pilot_enabled("grok")

    def roster(self):
        # Keep other observations responsive while a provider is processing a request.
        with self.store.cursor() as cur:
            require_active_owner(cur)
        if self.lock.acquire(blocking=False):
            try:
                self._adopt_grok()
                self._adopt_codex()
                for provider in list(self.dispatch.sessions):
                    if provider not in self.active:
                        with self.store.provider_lock(provider,optional=True) as acquired:
                            if acquired:
                                self.dispatch.refresh(provider,self.ready)
            finally:
                self.lock.release()
        with self.store.cursor() as cur:
            require_active_owner(cur)
            raw = agent_readiness.roster(cur)
        return agent_dispatch.public_roster(raw,set(self.active),self.dispatch.sessions)

    def terminal_address(self, cur, thread):
        return self.store.terminal_address(cur,thread)

    def first_assignment(self, cur, thread):
        cur.execute("SELECT * FROM owner_console_setup")
        config = cur.fetchone() or {}
        providers = json.loads(config.get("manager_providers") or "[]")
        members = []
        for provider in providers:
            if provider == "claude":
                generation, reason = self.terminal_address(cur,thread)
                # An attached personal terminal can receive a local draft. Model capacity is independent.
                members.append({"provider":provider,"state":"unknown" if generation else "unbound",
                                "eligible":False,"addressable":bool(generation),"address_reason":reason})
                continue
            session = self.dispatch.sessions.get(provider)
            state = "unbound"
            addressable = False
            if session and session.bound and session.confirmed_action:
                row = agent_readiness.manager_gate(cur, thread, provider, session.mode,
                                                  session.method, session.generation)
                if row and row["connection_id"] == session.generation:
                    reasons = set(row["reasons"])
                    # A local receipt costs no tokens. Preserve all dispatch/quota checks
                    # for the later, personally approved provider operation.
                    addressable = bool(row.get("authenticated") and row["availability"] in ("ready","busy")
                                       and not (reasons & {"identity_unverified","connection_changed","stale","not_measured"}))
                    if row["dispatchable"]:
                        state = "ready"
                    elif "stale" in reasons or "quota_stale" in reasons:
                        state = "stale"
                    elif not row["authenticated"] and row["measured_at"] and row["availability"] == "offline":
                        state = "disconnected"
                    elif row["availability"] == "busy":
                        state = "busy"
                    elif row["quota"] == "exhausted":
                        state = "quota_exhausted"
                    else:
                        state = "unknown"
            members.append({"provider":provider, "state":state, "eligible":state=="ready","addressable":addressable})
        missing = [m["provider"] for m in members if not m["eligible"]]
        if not config.get("managers_target"):
            state = "setup_required"
        elif config.get("draft_target") or len(members) != config["managers_target"]:
            state = "roster_incomplete"
        elif len(members) == 1:
            state = "individual"
        else:
            state = "waiting_for_managers" if missing else "coordination_unavailable"
        return {"members":members, "missing":missing, "state":state, "coordinated":False,
                "can_prepare_local":False,"prepared_local":None,"roster_revision":config.get("roster_revision")}

    def prepare_first_team(self, data):
        if not isinstance(data, dict) or set(data)-{"address_selected"} != {"request_id","expected_roster_revision","brief_digest"} or ("address_selected" in data and data["address_selected"] is not True):
            raise ValueError("invalid_first_team_request")
        rid = str(uuid.UUID(data["request_id"])) if isinstance(data["request_id"],str) else None
        revision, digest = data["expected_roster_revision"], data["brief_digest"]
        if (rid is None or rid != data["request_id"] or type(revision) is not int or not 1<=revision<2**63
                or not isinstance(digest,str) or not re.fullmatch(r"[a-f0-9]{64}",digest)):
            raise ValueError("invalid_first_team_request")
        with self.lock, self.store.cursor() as cur:
            require_active_owner(cur)
            if digest != manager_bootstrap.read(cur)["digest"]:
                raise SetupConflict("brief_preview_changed")
            generations = None
            if data.get("address_selected"):
                cur.execute("SELECT id FROM owner_console_threads WHERE thread_key='first'")
                thread_id = cur.fetchone()["id"]
                flight = self.first_assignment(cur, thread_id)
                generations = {}
                if flight["roster_revision"] == revision:
                    for member in flight["members"]:
                        provider = member["provider"]
                        if provider == "claude":
                            generation, _ = self.terminal_address(cur,thread_id)
                            if generation:
                                generations[provider] = generation
                            continue
                        session = self.dispatch.sessions.get(provider)
                        if member["addressable"] and session and self.ready(provider,session.mode,session.method):
                            generations[provider] = session.generation
            _, plan = self.local_team_plan(cur, rid, revision, digest, generations)
            if plan is None:
                raise SetupConflict("first_team_prepare_unavailable")
            return plan

    def local_team_plan(self, cur, rid, revision, digest, generations=None):
        try:
            if generations is None:
                cur.execute("CALL owner_prepare_first_team(%s,%s,%s)", (rid,revision,digest))
            else:
                cur.execute("CALL owner_prepare_addressed_team(%s,%s,%s,%s)", (rid,revision,digest,json.dumps(generations)))
            capable = bool(cur.fetchone()["can_prepare_local"])
            cur.nextset()
            rows = list(cur.fetchall())
            while cur.nextset():
                pass
        except self.store.driver.MySQLError as err:
            if err.args[0] in (1305,1370,1142) and any(proc in str(err.args[1]) for proc in ("owner_prepare_first_team","owner_prepare_addressed_team")):
                if rid is None:
                    return False, None
                raise SetupConflict("first_team_prepare_unavailable") from None
            if err.args[0] == 1644:
                raise SetupConflict(str(err.args[1])) from None
            raise
        if not rows:
            return capable, None
        result = next(row for row in rows if row["kind"]=="result")
        return capable, {"state":"prepared_local","coordinated":False,"request_id":rid,"roster_revision":revision,
                "addressed_message_id":result.get("addressed_message_id"),
                "goal_task_id":result["goal_task_id"],"goal_state":result["goal_state"],
                "ordered_steps":[row for row in rows if row["kind"]=="step"],
                "result_task_id":result["task_id"],"result_state":result["task_state"],
                "result_depends_on":result["depends_on_task_id"]}

    def require_individual(self, cur, thread, provider):
        # The database setup lock acquired by this procedure serializes the decision
        # with roster edits. It is released before any potentially external observation.
        cur.execute("CALL owner_require_migration()")
        preflight = self.first_assignment(cur, thread)
        state = preflight["state"]
        if state != "individual":
            if state == "waiting_for_managers":
                raise SetupConflict("first_assignment_managers_unavailable")
            if state == "coordination_unavailable":
                raise SetupConflict("first_assignment_coordination_unavailable")
            raise SetupConflict("first_assignment_roster_incomplete")
        if preflight["members"][0]["provider"] != provider:
            raise SetupConflict("provider_not_selected")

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
            cur.execute("SELECT id FROM owner_console_threads WHERE thread_key='first'")
            thread = cur.fetchone()["id"]
            try:
                preflight = self.first_assignment(cur, thread)
                if preflight["roster_revision"]:
                    preflight["can_prepare_local"],preflight["prepared_local"] = self.local_team_plan(
                        cur,None,preflight["roster_revision"],public["digest"])
                    cur.execute("""SELECT 1 AS available FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA=DATABASE()
                                AND ROUTINE_NAME='owner_prepare_addressed_team' AND ROUTINE_TYPE='PROCEDURE'""")
                    prepared = preflight["prepared_local"]
                    untouched = not prepared or all(step["task_state"] in ("new","ready") for step in prepared["ordered_steps"])
                    preflight["can_address_local"] = (bool(cur.fetchone()) and preflight["can_prepare_local"]
                                                       and untouched and all(m["addressable"] for m in preflight["members"]))
            except self.store.driver.MySQLError as err:
                # A partially upgraded installation can still display its original attempts.
                if err.args[0] not in (1054, 1146):
                    raise
                preflight = {"state":"roster_incomplete","members":[],"missing":[],"coordinated":False,"roster_revision":None,"can_prepare_local":False,"prepared_local":None}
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
            ledger = {}
            if attempts:
                try:
                    cur.execute("""SELECT l.plan_request_id,l.task_id FROM owner_console_task_ledger l
                        JOIN owner_console_threads t ON t.id=l.thread_id AND t.thread_key='first'
                        WHERE l.plan_request_id IS NOT NULL""")
                    ledger = {entry['plan_request_id']: entry['task_id'] for entry in cur.fetchall()}
                except self.store.driver.MySQLError as err:
                    if err.args[0] != 1146 or 'owner_console_task_ledger' not in err.args[1]:
                        raise
            for row in attempts:
                if row['request_id'] in ledger:
                    row['task_id'] = ledger[row['request_id']]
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
        return {'brief':public['brief'],'brief_digest':public['digest'],'guide':public['guide'],'guide_revision':public['revision'],'attempts':attempts,'first_assignment':preflight}

    @staticmethod
    def default_mode(name):
        return 'subscription' if name == 'codex' else 'api'

    @staticmethod
    def ready(name, mode, method=None):
        if (name, mode, method) == GROK_DEVICE:
            # The holder's persistent profile behind the bridge launcher, for the CID the console's dispatch
            # session holds. No DB read here: callers may be inside an open transaction.
            live = Onboarding._live
            if live is not None and live._holder_ready():
                return True
            # Fallback (installations without the bridge): the console's own Grok account below.
        if (name, mode) == ('codex', 'subscription') and method == HOLDER_ROUTES['codex'][1]:
            # R6a-CX: the same for Codex chatgpt_device. There is no fallback: the console's own Codex
            # subscription login is never ready (below), so without a verified holder profile it stays False.
            live = Onboarding._live
            return live is not None and live._holder_ready('codex')
        _, installed, modes = application(name, method)
        if not installed or mode not in modes:
            return False
        if name == 'qwen':
            if method is None:
                method = 'qwen_account' if mode == 'subscription' else qwen_native.DEFAULT_METHOD
            if method != 'qwen_account':
                return mode == qwen_native.cloud_mode(method) and qwen_native.ready(method)
            return mode == 'subscription' and SUBSCRIPTION_APPS[name].ready()
        if name == 'kimi':
            return kimi_native.ready(method)
        if name == 'codex':
            return mode != "subscription" and codex_adapter.ready(mode)
        if name == 'meta':
            route = (mode, method or ('meta_device' if mode == 'subscription' else 'meta_api'))
            handle = meta_sessions.sessions.wizard(route)
            return bool(handle and handle.ready())
        if mode == 'subscription' and name in SUBSCRIPTION_APPS:
            return SUBSCRIPTION_APPS[name].ready()
        return name in API_APPS and API_APPS[name].ready()

    def holder_verified(self, cid, provider='grok'):
        """OVERENE of the holder's profile for this CID through the launcher's login.sock 'stav', cached 5 s
        per provider (grok: holder_login, codex: codex_holder_login). Any failure is False; nothing is raised."""
        if not cid or provider not in HOLDER_ROUTES:
            return False
        name = HOLDER_CACHES[provider]
        cache = getattr(self, name, None)
        if cache is None:
            cache = {}
            setattr(self, name, cache)
        now = time.monotonic()
        hit = cache.get(cid)
        if hit is not None and now - hit[0] < HOLDER_CACHE_SECONDS:
            return hit[1]
        holder = getattr(self, HOLDER_LOGINS[provider], None)
        if holder is None:
            return False  # no holder login for this provider in this instance: nothing asked, nothing cached
        try:
            verified = holder.state(cid) is True
        except (grok_holder_login.Unavailable, OSError, ValueError):
            verified = False
        cache.clear()  # only the current CID matters
        cache[cid] = (now, verified)
        return verified

    def _holder_ready(self, provider='grok'):
        session = self.dispatch.sessions.get(provider)
        if session is None or (session.mode, session.method) != HOLDER_ROUTES[provider]:
            return False
        return self.holder_verified(session.generation, provider)

    def _adopt_grok(self, verified_cid=None):
        """Take over an existing Grok device selection whose holder profile is verified (OVERENE)."""
        self._adopt('grok', verified_cid)

    def _adopt_codex(self, verified_cid=None):
        """R6a-CX: the same for an existing Codex chatgpt_device selection."""
        self._adopt('codex', verified_cid)

    def _adopt(self, provider, verified_cid=None):
        """Take over an existing device selection of the provider whose holder profile is verified (OVERENE).

        The caller holds self.lock. Same CID, no transition, no new CID, the selection does not change:
        readiness_personal_transition refuses an existing CID (new_personal_connection_required), so the
        session is created bound after a read-only check that the selection is exactly this CID, and refresh()
        then checks the manager gate, reports readiness and binds the manager thread. Never raises."""
        if provider in self.active:
            return
        route = HOLDER_ROUTES[provider]
        session = None
        try:
            with self.store.provider_lock(provider, optional=True) as acquired:
                if not acquired or provider in self.active:
                    return
                row = self.selection(provider)
                if not row or (row['access_mode'], row['access_method']) != route:
                    return
                cid = str(uuid.UUID(row['connection_id']))
                # An addressed status read must never trigger adoption of a replacement.
                if verified_cid is not None and cid != verified_cid:
                    return
                current = self.dispatch.sessions.get(provider)
                if current is not None and current.confirmed_action and current.generation == cid:
                    return
                if verified_cid == cid:
                    # The card's status has just read OVERENE for this CID; refresh's ready() reuses it.
                    setattr(self, HOLDER_CACHES[provider], {cid: (time.monotonic(), True)})
                elif not self.holder_verified(cid, provider):
                    return
                session = agent_dispatch.Session(route[0], route[1], cid, True)
                session.confirmed_action = True
                self.dispatch.sessions[provider] = session
                self.dispatch.refresh(provider, self.ready, required=True)
                if not session.checked:
                    # refresh did not accept it (no manager gate for this CID): nothing taken over.
                    self._drop_adopted(session, provider)
        except Exception as exc:
            if session is not None:
                self._drop_adopted(session, provider)
            _log_code(provider + '_adopt', exc)

    def _adopt_grok_from_card(self, cid):
        """Best effort beside the card's status answer: without blocking, never raising into it."""
        self._adopt_from_card('grok', cid)

    def _adopt_from_card(self, provider, cid):
        """Best effort beside the card's status answer: without blocking, never raising into it."""
        try:
            if not self.lock.acquire(blocking=False):
                return
        except Exception as exc:
            _log_code(provider + '_adopt', exc)
            return
        try:
            self._adopt(provider, verified_cid=cid)
        finally:
            self.lock.release()

    def _drop_adopted(self, session, provider='grok'):
        if self.dispatch.sessions.get(provider) is session:
            self.dispatch.sessions.pop(provider, None)

    def selection(self, name):
        with self.store.cursor() as cur:
            require_active_owner(cur)
            return selected_local_connections(cur).get(name)

    @staticmethod
    def addressed(data):
        """The connection a request names, canonical, or None."""
        cid = data.get('connection_id')
        if cid is None:
            return None
        if not isinstance(cid, str):
            raise ValueError('invalid_connection_id')
        return str(uuid.UUID(cid))

    def holder_binding(self, data, *, optional=False):
        """R6a.2: the selected Grok device connection the bridge launcher is configured with.
        Read only; no transition, no new CID, the selection and generation stay as they are.
        optional (R6a.3): no Grok selection at all and none addressed gives None instead of a conflict."""
        row = self.selection('grok')
        if row is None and optional and data.get('connection_id') is None:
            return None
        if not row or (row['access_mode'], row['access_method']) != ('subscription', 'grok_device'):
            raise SetupConflict('agent_connection_changed')
        cid = str(uuid.UUID(row['connection_id']))
        current = self.dispatch.sessions.get('grok')
        generation = current.generation if current and (current.mode, current.method) == ('subscription', 'grok_device') else cid
        expected = data.get('connection_id')
        if expected is not None and expected != cid:
            raise SetupConflict('agent_connection_changed')
        return cid, generation

    @staticmethod
    def _begin_checked(holder, owner, cid, generation, observed, read_binding):
        # Never nest the DB and login locks. Even the same owner, CID and
        # generation can have a newer attempt by the time the read completes.
        creator = object()
        try:
            state = holder.begin(owner, cid, generation, observed=observed, creator=creator)
            if read_binding() != (cid, generation):
                raise SetupConflict('agent_connection_changed')
            return state
        except Exception:
            holder.retire(owner, cid, generation, creator=creator)
            raise

    def holder_device(self, action, data, owner_session):
        """Grok device login and state of the holder's persistent profile through the bridge launcher."""
        if not isinstance(owner_session, str) or not owner_session:
            raise SetupConflict('agent_connection_changed')
        observed = self.holder_login.pending_id()
        binding = self.holder_binding(data, optional=action == 'status')
        if binding is None:
            # R6a.3: nothing selected yet; a harmless "not ready" that writes and creates nothing.
            return dict(HOLDER_NOT_READY)
        cid, generation = binding
        if action == 'status':
            state = self.holder_login.status(owner_session, cid, generation, observed=observed)
            if state.get('holder_verified') is True:
                if self.holder_binding(data, optional=True) != (cid, generation):
                    raise SetupConflict('agent_connection_changed')
                # The card shows "Relácia je pripravená." – the console takes the selection over the same way.
                self._adopt_grok_from_card(cid)
            if self.holder_binding(data, optional=True) != (cid, generation):
                raise SetupConflict('agent_connection_changed')
        else:
            state = self._begin_checked(self.holder_login, owner_session, cid, generation, observed,
                                        lambda: self.holder_binding(data))
        return {'provider': 'grok', 'mode': 'subscription', **state, 'connection_id': cid}

    def holder_select(self, data):
        """R6a.3: without any Grok selection the card creates and selects the device connection the way it did
        before R6a.2 (begin_action, one transition, one new CID), but signs nothing in: no account flow, no
        launcher, no CLI, no temporary profile. The expected-CID change makes a selection made elsewhere in
        the meantime a conflict. None when a selection exists: the R6a.2 login then applies unchanged.
        R2-P132: on every login with an existing or a just created grok_device selection the selected CID is
        bound to the bridge holder (owner_grok_bridge_bind) in its own cursor after the selection's commit,
        still under both locks. Without a holder or thread the card stays 'not ready' and no launcher is asked."""
        with self.lock, self.store.provider_lock('grok'):
            row = self.selection('grok')
            if row is not None:
                if (row['access_mode'], row['access_method']) != ('subscription', 'grok_device'):
                    return None  # holder_binding answers the conflict as before
                cid = str(uuid.UUID(row['connection_id']))
                if data.get('connection_id') != cid:
                    # Explicit null is a first choice, never permission to start another tab's login.
                    raise SetupConflict('agent_connection_changed')
                if self.grok_bridged():
                    # R6a-CX poistka (architekt 11. 12.): Grok already answers over the bridge in a thread (a pinned
                    # installation such as VM 119 in its project thread). Binding again would add the system thread,
                    # where nobody listens. The selection's bridge stays as it is; the login continues as before.
                    print('holder_select: grok_bind_skipped bridge_present', file=sys.stderr, flush=True)
                    return None
                if self.bridge_bind(cid) in (None, 'bound'):
                    return None
                return dict(HOLDER_NOT_READY, connection_id=cid)
            if data.get('connection_id') is not None:
                raise SetupConflict('agent_connection_changed')
            session = self.dispatch.begin_action('grok', 'subscription', 'grok_device', 'login', expected=None)
            if not session.bound:
                # No personal Grok slot: nothing was stored, so no CID is offered to the card.
                self.dispatch.sessions.pop('grok', None)
                raise SetupConflict('agent_connection_changed')
            self.bridge_bind(session.generation)
            return dict(HOLDER_NOT_READY, connection_id=session.generation)

    def grok_bridged(self):
        """True when the selected Grok connection already has a bridge thread (grok_bridge_ready). A bridge row exists
        only for the selected connection, so a new CID starts empty. Without the method (an older store): False, so
        the card binds exactly as before (R2-P132). R7 N2 (R6c): a failed read is the unavailable holder (502), so a
        transient error never adds a second binding; nothing is stored, the next sign-in asks again."""
        threads = getattr(self.store, 'grok_bridge_threads', None)
        if threads is None:
            return False
        try:
            with self.store.cursor() as cur:
                return bool(threads(cur))
        except Exception:
            print('holder_select: grok_bind_skipped bridge_unknown', file=sys.stderr, flush=True)
            raise grok_holder_login.Unavailable('grok_holder_unavailable') from None

    def bridge_bind(self, cid, provider='grok'):
        """R2-P132: owner_<provider>_bridge_bind (grok, codex) for the selected CID in a separate statement and
        cursor. Returns 'bound', 'holder_missing' or 'thread_missing', or None on an older schema without the
        procedure (1305). 'conflict' is 409; any other database error is the unavailable holder (502,
        '<provider>_holder_unavailable' as in the holder login)."""
        from maria_owner import DatabaseUnavailable
        unavailable = provider + '_holder_unavailable'
        try:
            with self.store.cursor() as cur:
                try:
                    # Grok keeps its R2-P132 call unchanged; Codex names the provider.
                    result = (agent_readiness.bridge_bind(cur, cid) if provider == 'grok'
                              else agent_readiness.bridge_bind(cur, cid, provider))
                except self.store.driver.MySQLError as err:
                    if err.args and err.args[0] == 1305:
                        return None
                    # Codex: the console role has no EXECUTE on a routine its schema does not have yet, and
                    # MariaDB checks that grant first (1370 naming exactly this routine): an older schema too.
                    if (provider != 'grok' and len(err.args) > 1 and err.args[0] == 1370
                            and "'nexus." + agent_readiness.BRIDGE_BIND[provider] + "'" in str(err.args[1])):
                        return None
                    raise grok_holder_login.Unavailable(unavailable) from None
        except DatabaseUnavailable:
            raise grok_holder_login.Unavailable(unavailable) from None
        if result == 'conflict':
            raise SetupConflict('agent_connection_changed')
        if result not in ('bound', 'holder_missing', 'thread_missing'):
            raise grok_holder_login.Unavailable(unavailable)
        return result

    def codex_select(self, *, require_empty=False):
        """R6a.3c: the Codex card creates a missing chatgpt_device selection the way holder_select does for Grok,
        and signs nothing in: no codex_adapter, no terminal, no /codex-profile enrollment. An existing
        chatgpt_device selection stays as it is; another Codex method is a conflict. Returns the selected CID.
        R2-P132: a just created selection is bound to the bridge holder (owner_codex_bridge_bind) in its own
        cursor after the selection's commit, still under both locks; only 'conflict' changes the answer (409)."""
        with self.lock, self.store.provider_lock('codex'):
            row = self.selection('codex')
            if row is not None:
                if require_empty or (row['access_mode'], row['access_method']) != ('subscription', 'chatgpt_device'):
                    raise SetupConflict('agent_connection_changed')
                return str(uuid.UUID(row['connection_id']))
            session = self.dispatch.begin_action('codex', 'subscription', 'chatgpt_device', 'login', expected=None)
            if not session.bound:
                # No personal Codex slot: nothing was stored, so no CID is offered to the card.
                self.dispatch.sessions.pop('codex', None)
                raise SetupConflict('agent_connection_changed')
            self.bridge_bind(session.generation, 'codex')
            return session.generation

    def codex_bind(self, expected):
        """R2-P132: before the holder login of an existing chatgpt_device selection, bind its CID to the bridge
        holder (owner_codex_bridge_bind) under self.lock and the Codex provider lock (both non-reentrant, taken
        once here; codex_select is not called on this path). None: log in as before ('bound', or an older
        schema without the procedure). A changed selection is rejected before binding.
        Otherwise the card stays 'not ready' with the CID and no launcher is asked; 'conflict' is 409."""
        with self.lock, self.store.provider_lock('codex'):
            row = self.selection('codex')
            if not row or (row['access_mode'], row['access_method']) != ('subscription', 'chatgpt_device'):
                raise SetupConflict('agent_connection_changed')
            cid = str(uuid.UUID(row['connection_id']))
            if cid != expected:
                raise SetupConflict('agent_connection_changed')
            if self.bridge_bind(cid, 'codex') in (None, 'bound'):
                return None
            return {'provider': 'codex', 'mode': 'subscription', 'ready': False, 'login_state': 'idle',
                    'holder_verified': False, 'connection_id': cid}

    def codex_binding(self):
        """R6a-CX: the selected Codex chatgpt_device connection and its generation, read only (no transition)."""
        row = self.selection('codex')
        if not row or (row['access_mode'], row['access_method']) != ('subscription', 'chatgpt_device'):
            raise SetupConflict('agent_connection_changed')
        cid = str(uuid.UUID(row['connection_id']))
        current = self.dispatch.sessions.get('codex')
        generation = (current.generation if current and (current.mode, current.method) == ('subscription', 'chatgpt_device')
                      else cid)
        return cid, generation

    def codex_device(self, action, owner_session, *, expected=None):
        """R6a-CX: Codex login and state of the holder's persistent profile through the bridge launcher, the way
        holder_device does it for Grok. A launcher not ready for Codex is 'idle' in status, not an error."""
        if not isinstance(owner_session, str) or not owner_session:
            raise SetupConflict('agent_connection_changed')
        observed = self.codex_holder_login.pending_id()
        cid, generation = self.codex_binding()
        if expected is not None and cid != expected:
            raise SetupConflict('agent_connection_changed')
        if action == 'status':
            try:
                state = self.codex_holder_login.status(owner_session, cid, generation, observed=observed)
            except grok_holder_login.Unavailable as problem:
                if not str(problem).endswith('_not_ready'):
                    raise
                state = {'ready': False, 'login_state': 'idle', 'holder_verified': False}
            if state.get('holder_verified') is True:
                if self.codex_binding() != (cid, generation):
                    raise SetupConflict('agent_connection_changed')
                # R6a-CX: the card has just read OVERENE for the selected CID: take the selection over.
                self._adopt_from_card('codex', cid)
            if self.codex_binding() != (cid, generation):
                raise SetupConflict('agent_connection_changed')
        else:
            state = self._begin_checked(self.codex_holder_login, owner_session, cid, generation, observed,
                                        self.codex_binding)
        return {'provider': 'codex', 'mode': 'subscription', **state, 'connection_id': cid}

    def holder_disconnect(self, data):
        """R6a.3: "Odpojiť účet" for the Grok device connection. The selection goes through the expected-CID
        change; another selection stays untouched (conflict). R7 F2: only after that change succeeded does a
        running login attempt end, and only the one for the disconnected CID.
        The holder's persistent profile is never touched from the console."""
        expected = self.addressed(data)
        if not expected or data.get('connection_id') != expected:
            raise SetupConflict('agent_connection_changed')
        with self.lock, self.store.provider_lock('grok'):
            row = self.selection('grok')
            if row is None:
                raise SetupConflict('agent_connection_changed')
            current = str(uuid.UUID(row['connection_id']))
            if ((row['access_mode'], row['access_method']) != ('subscription', 'grok_device')
                    or expected != current):
                raise SetupConflict('agent_connection_changed')
            self.dispatch.begin_action('grok', 'subscription', 'grok_device', 'disconnect', expected=current)
            self.holder_login.cancel(current)
        return {'ready': False, 'provider': 'grok', 'mode': 'subscription'}

    def invoke(self, data, owner_session=None):
        name = data['provider']
        with self.store.cursor() as cur:
            require_active_owner(cur)
            slot = next((row for row in catalogue(cur, name) if row["provider_key"] == name), None)
        if slot is None:
            raise ValueError("unsupported_provider")
        # Older clients omit mode and retain their original billing route.
        mode = data.get('mode', self.default_mode(name))
        action = data['action']
        method_requested = data.get('access_method')
        if method_requested in VAULT_API_METHODS.values():
            if (vault_api_choice(name, method_requested) and mode == 'api' and action == 'status' and
                    set(data) == {'action', 'provider', 'mode', 'access_method'}):
                return {'provider': name, 'mode': mode, 'ready': False, 'login_state': 'unavailable',
                        'reason': 'vault_worker_unavailable'}
            raise ValueError('unsupported_mode')
        if retired_api(name, data.get('mode'), data.get('access_method')) or (
                name == 'claude' and action in ('connect', 'login') and 'mode' not in data):
            if action == 'status':
                return {'provider': name, 'mode': mode, 'ready': False, 'login_state': 'unavailable'}
            if action == 'disconnect' and set(data) == {'action','provider','mode','access_method','connection_id'}:
                if not isinstance(data['connection_id'], str):
                    raise ValueError('invalid_connection_id')
                generation = str(uuid.UUID(data['connection_id']))
                removed = self.dispatch.revoke_local(name, mode, data['access_method'], generation)
                return {'provider': name, 'ready': False, 'removed': removed}
            raise ValueError('unsupported_mode')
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
        if name == 'meta' and 'connection_id' in data:
            # An addressed UI request can inspect or remove only its own current wizard selection.
            current = self.dispatch.sessions.get(name)
            if (action not in ('status', 'disconnect') or current is None
                    or current.generation != data['connection_id']
                    or (current.mode, current.method) != (mode, method_requested)):
                raise SetupConflict('agent_connection_changed')
        if action == 'assign' and set(data)-{'action','request_id','provider','mode','access_method','send_brief','retry_of','brief_digest','review_id','approve_new_assignment'}:
            raise ValueError('only_fixed_migration_brief_supported')
        if action == "assign" and data.get("send_brief") is True:
            # Even a client aimed at a missing application gets the roster decision.
            rid = str(uuid.UUID(data["request_id"]))
            with self.store.cursor() as cur:
                cur.execute("SELECT id FROM owner_console_threads WHERE thread_key='first' LOCK IN SHARE MODE")
                thread = cur.fetchone()["id"]
                if self.saved_assignment(cur, thread, rid, name, mode, data.get("access_method")):
                    return {"request_id":rid}
                cur.execute("SELECT managers_target,draft_target FROM owner_console_setup")
                settings = cur.fetchone()
                if settings and (settings["draft_target"] or (settings["managers_target"] or 0) > 1):
                    self.require_individual(cur, thread, name)
        if not slot["app_installed"] or not slot["modes"]:
            if action == 'status':
                return {'provider': name, 'mode': mode, 'ready': False, 'login_state': 'unavailable'}
            raise ValueError('official_application_unavailable')
        offered = [entry for entry in slot['access']['methods'] if entry['nexus_mode'] == mode]
        if mode not in slot['modes'] or not offered:
            raise ValueError('unsupported_mode')
        method = data.get('access_method')
        if method is None and name == 'qwen':
            method = 'qwen_account' if mode == 'subscription' else qwen_native.DEFAULT_METHOD
        if method is None and len(offered) == 1:
            method = offered[0]['id']
        selected = next((entry for entry in offered if entry['id'] == method), None)
        if selected is None:
            raise ValueError('select_access_method')
        if not selected.get('app_installed', slot['app_installed']):
            if action == 'status':
                return {'provider': name, 'mode': mode, 'ready': False, 'login_state': 'unavailable'}
            raise ValueError('official_application_unavailable')
        if (name, mode, method) == ('codex', 'subscription', 'chatgpt_device'):
            # No Unix owner or personal generation is bound to this legacy endpoint.
            # Only an explicitly addressed withdrawal of a *readiness* connection is meaningful here.
            if action == 'disconnect' and not set(data)-{'action','provider','mode','access_method','connection_id'}:
                cid = data.get('connection_id')
                if not cid:
                    raise SetupConflict('agent_connection_changed')
                if not isinstance(cid, str) or str(uuid.UUID(cid)) != cid:
                    raise ValueError('invalid_connection_id')
                if not self.dispatch.revoke_local(name, mode, method, cid):
                    raise SetupConflict('agent_connection_changed')
                # Only a successful targeted revoke may cancel the in-progress login.
                self.codex_holder_login.cancel(cid)
                return {'provider': name, 'ready': False, 'removed': True}
            fields = {'action','provider','mode','access_method'}
            if action == 'login':
                fields.add('connection_id')
            if action in ('status', 'login') and not set(data)-fields:
                state = {'provider': name, 'mode': mode, 'ready': False, 'native_status': 'unverified',
                         'login_state': 'personal_profile_required', 'profile_endpoint': '/codex-profile'}
                row = self.selection('codex')
                if action == 'login':
                    current = str(uuid.UUID(row['connection_id'])) if row else None
                    if data.get('connection_id') != current:
                        raise SetupConflict('agent_connection_changed')
                    if row is None:
                        return dict(state, connection_id=self.codex_select(require_empty=True))
                    # R6a-CX: with a selection, the holder login through the launcher (another method: 409).
                    # R2-P132: the selected CID is bound to the bridge holder first; without one, no launcher.
                    return self.codex_bind(current) or self.codex_device('login', owner_session, expected=current)
                if action == 'status' and row and (row['access_mode'], row['access_method']) == ('subscription', 'chatgpt_device'):
                    return self.codex_device('status', owner_session)
                return state
            if action != 'assign':
                raise ValueError('personal_profile_required')
        if action == 'status':
            if name == 'kimi':
                return {'provider': name, 'mode': mode, **kimi_native.status(method)}
            if name == 'meta' and 'connection_id' in data:
                handle = meta_sessions.sessions.get(data['connection_id'], (mode, method))
                result = handle.status() if (mode, method) == meta_sessions.DEVICE else {'ready': handle.ready()}
                return {'provider': name, 'mode': mode, **result}
            if name == 'meta' and (mode, method) == meta_sessions.DEVICE:
                handle = meta_sessions.sessions.wizard((mode, method))
                return {'provider': name, 'mode': mode, **(handle.status() if handle else {'ready': False, 'login_state': 'idle'})}
            if mode == 'subscription' and selected['flow'] != 'api_key' and name in SUBSCRIPTION_APPS:
                if (name,method) == ('grok','grok_device'):
                    # R6a.2: only the holder's persistent profile; no temporary console login.
                    return self.holder_device('status', data, owner_session)
                return {'provider': name, 'mode': mode, **SUBSCRIPTION_APPS[name].status()}
            return {'ready': self.ready(name, mode, method), 'provider': name, 'mode': mode}
        if action in ('login', 'disconnect') and (name,mode,method) == ('grok','subscription','grok_device'):
            if name in self.active:
                raise ValueError('busy')
            if action == 'disconnect':
                return self.holder_disconnect(data)
            if not isinstance(owner_session, str) or not owner_session:
                raise SetupConflict('agent_connection_changed')
            return self.holder_select(data) or self.holder_device('login', data, owner_session)
        with self.lock, self.store.provider_lock(name):
            if action == 'assign' and data.get('send_brief') is True:
                with self.activity_lock:
                    return self.assign(name, mode, method, data)
            if name in self.active:
                raise ValueError('busy')
            allowed = selected['flow']!='vault_worker_api' and (
                action=='disconnect' or (action=='login' and selected['flow']!='api_key') or (
                action=='connect' and selected['flow']=='api_key' and data.get('api_consent') is True))
            if not allowed:
                raise ValueError('unsupported_connection_action')
            device_login = (name,mode,method) == ('grok','subscription','grok_device')
            current = self.dispatch.sessions.get(name) if name == 'grok' else None
            if name == 'grok' and current and (current.mode,current.method) != (mode,method):
                raise ValueError('agent_connection_changed')
            if device_login:
                expected = data.get('connection_id')
                if expected is not None and (not current or current.generation != expected):
                    raise ValueError('agent_connection_changed')
                if action == 'login' and current:
                    state = SUBSCRIPTION_APPS[name].status()
                    if state['ready'] or state['login_state'] == 'pending':
                        if not state['ready']:
                            state.update(SUBSCRIPTION_APPS[name].begin(current.generation))
                        return dict(state, connection_id=current.generation)
                if action == 'disconnect' and not current:
                    return {'ready': False, 'provider': name, 'mode': mode}
            previous = self.dispatch.sessions.get(name) if name == 'meta' else None
            if previous is not None and action in ('connect','login','disconnect'):
                if ((previous.mode, previous.method) != (mode,method) or action != 'disconnect'
                        or data.get('connection_id', previous.generation) != previous.generation):
                    raise SetupConflict('agent_connection_changed')
            if name == 'meta' and action == 'disconnect':
                if previous is None:
                    raise SetupConflict('agent_connection_changed')
                removed = self.dispatch.revoke_local(name, mode, method, previous.generation, lock_held=True)
                # A stale process can clear only its own native handle, never a newer durable selection.
                if self.dispatch.sessions.get(name) is previous:
                    self.dispatch.sessions.pop(name)
                meta_sessions.sessions.remove(previous.generation, (mode, method))
                if previous.bound and not removed:
                    raise SetupConflict('agent_connection_changed')
                return {'ready': False, 'provider': name, 'mode': mode}
            # R6a.3: the selection changes only from the one read here (the addressed one for a disconnect);
            # check and write run in one transaction under owner_setup_lock, a change elsewhere is a conflict.
            row = self.selection(name) if action in ('login','connect','disconnect') else None
            expected = str(uuid.UUID(row['connection_id'])) if row else None
            if action == 'disconnect' and self.addressed(data) not in (None, expected):
                raise SetupConflict('agent_connection_changed')
            session=self.dispatch.begin_action(name,mode,method,action,expected)
            if action == 'disconnect':
                if name == 'kimi':
                    kimi_native.disconnect(method)
                elif name == 'qwen' and method in qwen_native.CLOUD_ENDPOINTS:
                    qwen_native.disconnect()
                elif name == 'codex':
                    codex_adapter.disconnect(mode)
                elif mode == 'subscription' and name in SUBSCRIPTION_APPS:
                    SUBSCRIPTION_APPS[name].disconnect()
                elif name in API_APPS:
                    API_APPS[name].disconnect()
            elif action == 'login' and name == 'kimi' and method == 'kimi_device':
                result = kimi_native.begin()
            elif action == 'login' and (name,mode,method) == ('grok','subscription','grok_device'):
                result = dict(SUBSCRIPTION_APPS[name].begin(session.generation), connection_id=session.generation)
            elif name == 'meta' and action == 'login' and (mode,method) == meta_sessions.DEVICE:
                result = dict(meta_sessions.sessions.select_wizard(session.generation, (mode,method)).begin(), connection_id=session.generation)
            elif action == 'login' and mode == 'subscription' and name in SUBSCRIPTION_APPS:
                result = SUBSCRIPTION_APPS[name].begin()
            elif action == 'connect' and selected['flow'] == 'api_key' and data.get('api_consent') is True:
                if name == 'kimi':
                    kimi_native.connect(data['credential'], data['model'], method)
                elif name == 'qwen' and method in qwen_native.CLOUD_ENDPOINTS:
                    qwen_native.connect(data['credential'], data['model'], method)
                elif name == 'meta':
                    meta_sessions.sessions.select_wizard(session.generation, (mode,method)).finish(
                        data['credential'], data['model'], api_consent=True)
                elif name in API_APPS:
                    API_APPS[name].connect(data['credential'], data['model'])
                else:
                    raise ValueError('official_application_unavailable')
            else:
                raise ValueError()
            self.dispatch.confirm(name,session,action)
            if action == 'login':
                return result
        return {'ready': self.ready(name, mode, method), 'provider': name, 'mode': mode}

    def saved_assignment(self, cur, thread, rid, provider, mode, method):
        cur.execute("""SELECT p.provider_key,a.access_mode,a.access_method FROM owner_migration_attempt a
                       JOIN provider p ON p.id=a.provider_id WHERE a.thread_id=%s AND a.request_id=%s""",
                    (thread,rid))
        saved = cur.fetchone()
        if saved and (saved['provider_key'] != provider or (saved['access_mode'] or self.default_mode(provider)) != mode
                      or (method is not None and saved['access_method'] is not None and saved['access_method'] != method)):
            raise ValueError('request_mode_conflict')
        return bool(saved)

    def assign(self, name, mode, method, data):
        rid = str(uuid.UUID(data['request_id']))
        with self.store.cursor() as cur:
            cur.execute("SELECT id FROM owner_console_threads WHERE thread_key='first' LOCK IN SHARE MODE")
            thread = cur.fetchone()['id']
            if self.saved_assignment(cur, thread, rid, name, mode, method):
                return {"request_id":rid}
            if (name, mode, method) in FIRST_PLAN_UNROUTED:
                # Nothing is recorded or spent; the console shows the reviewed "plan not sent" sentence (Konzola 12. 12.).
                raise SetupConflict('first_plan_route_unavailable')
            cluster = agent_dispatch.first_plan_cluster(cur,name,mode,method)
            public=manager_bootstrap.read(cur)
            if data.get("brief_digest")!=public["digest"]:
                raise SetupConflict("brief_preview_changed")
            if name in self.active:
                raise ValueError('busy')
            cur.execute("SELECT id FROM provider WHERE provider_key=%s",(name,))
            provider = cur.fetchone()['id']
            cur.execute("""SELECT request_id,run_id,status,attempt_no,access_mode,access_method,connection_id,plan_cluster_uuid FROM owner_migration_attempt
                           WHERE thread_id=%s AND provider_id=%s ORDER BY attempt_no DESC LIMIT 1""",
                        (thread,provider))
            last = cur.fetchone()
            if last:
                if cluster or last['plan_cluster_uuid']:
                    raise SetupConflict('cluster_dispatch_unavailable')
                uncertain = last['status'] in ('uncertain','not_sent') or (last['status']=='sending' and
                    (last['run_id']!=self.run_id or name not in self.active))
                if not uncertain or data.get('retry_of') != last['request_id']:
                    raise ValueError('review_previous_attempt')
            self.require_individual(cur, thread, name)
        # No SQL row lock is held during the native evidence read. The caller
        # still has the cross-process provider lock; recheck setup before recording.
        cid=self.dispatch.require(thread,name,mode,method,self.ready)
        supersedes=None
        if last and (last['connection_id']!=cid or (last['access_mode'] or self.default_mode(name))!=mode or
                     (last['access_method'] is not None and last['access_method']!=method)):
            context=(rid,last['request_id'],cid,mode,method,public['digest'])
            review=self.assignment_reviews.get(name)
            if not review or review[0]!=context or review[1]<=time.monotonic():
                review=(context,time.monotonic()+300,str(uuid.uuid4()))
                self.assignment_reviews[name]=review
            if data.get('approve_new_assignment') is not True or data.get('review_id')!=review[2]:
                conflict=SetupConflict('agent_connection_changed')
                conflict.review_id=review[2]
                raise conflict
            supersedes=last['request_id']
        elif 'review_id' in data or 'approve_new_assignment' in data:
            raise SetupConflict('assignment_review_changed')
        with self.store.cursor() as cur:
            require_active_owner(cur)
            self.require_individual(cur, thread, name)
            if manager_bootstrap.read(cur)['digest'] != public['digest']:
                raise SetupConflict('brief_preview_changed')
            if agent_dispatch.first_plan_cluster(cur,name,mode,method) != cluster:
                raise SetupConflict('cluster_dispatch_unavailable')
            cur.execute("""INSERT INTO owner_migration_attempt
                (request_id,thread_id,provider_id,attempt_no,run_id,status,access_mode,runtime_app,access_method,handbook_revision,connection_id,reviewed_previous_request_id,plan_cluster_uuid)
                VALUES (%s,%s,%s,%s,%s,'sending',%s,%s,%s,%s,%s,%s,%s)""",
                (rid,thread,provider,last['attempt_no']+1 if last else 1,self.run_id,mode,application(name,method)[0],method,public['revision'],cid,supersedes,cluster))
        self.assignment_reviews.pop(name,None)
        self.active[name] = rid
        threading.Thread(target=self.deliver,args=(name,mode,method,rid,public['brief'],thread,cid),daemon=True).start()
        return {'request_id':rid}

    def deliver(self, name, mode, method, rid, approved_brief, thread_id, connection_id):
        status, reply = 'not_sent', None
        may_finalize, holds_claim = True, False
        try:
            if (name, mode, method) in FIRST_PLAN_UNROUTED:
                # An attempt recorded before this guard (another process, an older release): it ends as not sent,
                # before the cluster permit and before any provider call.
                raise RuntimeError('official_application_unavailable')
            with self.store.cursor() as cur:
                require_active_owner(cur)
                cluster = agent_dispatch.first_plan_cluster(cur,name,mode,method)
                if cluster:
                    may_finalize = False
                slot = next((row for row in catalogue(cur, name) if row["provider_key"] == name), None)
            if (slot is None or mode not in slot["modes"] or not any(
                    entry['id']==method and entry['nexus_mode']==mode and entry.get('app_installed', slot['app_installed'])
                    for entry in slot['access']['methods'])):
                raise RuntimeError('official_application_unavailable')
            with self.store.provider_lock(name):
                if not manager_bootstrap.is_public_brief(approved_brief):
                    raise SetupConflict('public_handbook_unverified')
                _,digest=risk_consent.terms(Path(__file__).with_name('START.md'))
                with self.store.cursor() as cur:
                    require_active_owner(cur)
                    self.require_individual(cur, thread_id, name)
                    cur.execute("""SELECT a.request_id,a.plan_cluster_uuid FROM owner_migration_attempt a JOIN provider p ON p.id=a.provider_id
                                   WHERE a.request_id=%s AND a.thread_id=%s AND a.run_id=%s AND a.status='sending'
                                   AND a.connection_id=%s AND p.provider_key=%s AND a.access_mode=%s
                                   AND a.access_method=%s AND a.handbook_revision=%s""",
                                (rid,thread_id,self.run_id,connection_id,name,mode,method,manager_bootstrap.REVISION))
                    attempt = cur.fetchone()
                    if not attempt:
                        raise SetupConflict('agent_connection_changed')
                    if attempt['plan_cluster_uuid'] != cluster:
                        raise agent_dispatch.ClusterDispatchUnavailable('cluster_dispatch_unavailable')
                    cur.execute("SELECT seq FROM risk_console_latest WHERE accepted=1 AND digest=%s",(digest,))
                    if not cur.fetchone():
                        raise SetupConflict('owner_consent_required')
                self.dispatch.require(thread_id,name,mode,method,self.ready,connection_id,own_request_id=rid)
                if cluster:
                    # Only a successfully committed, permanent CAS grants permission.
                    # Neither a lost COMMIT response nor a crash transfers that permission.
                    with self.store.cursor() as cur:
                        self.require_individual(cur, thread_id, name)
                        if agent_dispatch.first_plan_cluster(cur,name,mode,method) != cluster:
                            raise agent_dispatch.ClusterDispatchUnavailable('cluster_dispatch_unavailable')
                        cur.execute("""UPDATE owner_migration_attempt SET plan_claimed=TRUE
                            WHERE request_id=%s AND attempt_no=1 AND run_id=%s AND connection_id=%s
                            AND plan_cluster_uuid=%s AND status='sending' AND plan_claimed=FALSE""",
                            (rid,self.run_id,connection_id,cluster))
                        if cur.rowcount != 1:
                            raise SetupConflict('cluster_plan_already_claimed')
                    may_finalize, holds_claim = True, True
                    with self.store.cursor() as cur:
                        if agent_dispatch.first_plan_cluster(cur,name,mode,method) != cluster:
                            raise agent_dispatch.ClusterDispatchUnavailable('cluster_dispatch_unavailable')
                        # A paused worker must observe a committed revocation on another
                        # member before using its permit. The consumed permit stays spent.
                        require_active_owner(cur)
                        self.require_individual(cur, thread_id, name)
                        cur.execute("SELECT seq FROM risk_console_latest WHERE accepted=1 AND digest=%s",(digest,))
                        if not cur.fetchone():
                            raise SetupConflict('owner_consent_required')
                        row=agent_readiness.manager_gate(cur,thread_id,name,mode,method,connection_id,
                                                        own_request_id=rid)
                        if not row or not row["dispatchable"]:
                            raise SetupConflict('agent_readiness_required')
                else:
                    # Re-read the selected roster after any potentially slow native observation.
                    with self.store.cursor() as cur:
                        require_active_owner(cur)
                        self.require_individual(cur, thread_id, name)
                # From here a failed provider call may have reached its destination.
                status = 'uncertain'
                if name == 'kimi':
                    answer = kimi_native.plan(approved_brief, method)
                elif name == 'qwen' and method in qwen_native.CLOUD_ENDPOINTS:
                    answer = qwen_native.plan(approved_brief, method)
                elif name == 'codex':
                    answer = codex_adapter.plan(approved_brief, mode)
                elif name == 'meta':
                    answer = meta_sessions.sessions.get(connection_id, (mode,method)).plan(approved_brief)
                elif mode == 'subscription' and name in SUBSCRIPTION_APPS:
                    answer = SUBSCRIPTION_APPS[name].plan(approved_brief)
                elif name in API_APPS and mode == 'api':
                    answer = API_APPS[name].plan(approved_brief)
                else:
                    status = 'not_sent'
                    raise RuntimeError('official_application_unavailable')
                if isinstance(answer,str) and 0 < len(answer.strip()) <= 12000:
                    status, reply = 'answered', answer.strip()
                    self.dispatch.sessions[name].last_reply = agent_dispatch.utcnow()
        except agent_dispatch.ClusterDispatchUnavailable:
            # A durable sending marker can predate the change of topology. Preserve uncertainty.
            status = 'uncertain'
        except Exception:
            pass  # Keep application errors, account details and credentials out of the DB/log.
        try:
            if not may_finalize:
                return
            with self.store.cursor() as cur:
                cur.execute("""UPDATE owner_migration_attempt SET status=%s,reply=%s
                               WHERE request_id=%s AND run_id=%s AND connection_id=%s AND status='sending'
                               AND (plan_claimed=FALSE OR %s)""",
                            (status,reply,rid,self.run_id,connection_id,holds_claim))
        except Exception:
            pass  # The durable sending record becomes uncertain after the worker leaves.
        finally:
            with self.lock, self.activity_lock:
                if self.active.get(name)==rid:
                    self.active.pop(name)
