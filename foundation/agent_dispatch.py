# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Provenance and last-minute admission for the owner's selected native app."""
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import risk_consent
import time
import threading
import logging
from uuid import UUID, uuid4

import qwen_native
import agent_readiness
import manager_bootstrap
from maria_owner import require_active_owner
from owner_setup import SetupConflict
from provider_observations import collect
from l0_catalog import unavailable_manager_api, selected_local_connections

DURATIONS = {300: "five_hour", 1440: "daily", 10080: "weekly"}
# Each listed native connect/finish requires a model reply to the authorized test prompt.
# A login, API model list or an unknown future billing route gives no inference evidence.
PROBED_API_METHODS = {
    "meta":"meta_api", "kimi":"moonshot_api",
    "deepseek":"deepseek_headless_api", "mistral":"mistral_agents_api", "groq":"groq_mcp_api",
    "cerebras":"cerebras_sdk_api", "qwen":"qwen_cloud_intl_standard", "grok":"xai_api"
}


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def convert_windows(windows):
    mapped = {}
    for item in windows:
        kind = DURATIONS.get(item.get("window_minutes"))
        used = item.get("used_percent")
        if not kind or type(used) is not int or not 0 <= used <= 100:
            continue
        if kind in mapped:
            # Distinct native windows with the same length cannot safely be combined.
            mapped[kind] = {"kind":kind,"error":"ambiguous_duration","source":"device_app"}
            continue
        reset = item.get("resets_at")
        mapped[kind] = {"kind":kind, "used_pct":used, "source":"device_app",
                        "resets_at":datetime.fromtimestamp(reset,timezone.utc).replace(tzinfo=None) if reset else None}
    return list(mapped.values())


@dataclass
class Session:
    mode: str
    method: str
    generation: str
    bound: bool
    confirmed_action: bool = False
    last_reply: datetime = None
    checked: float = 0
    previously_authenticated: bool = False


class ClusterDispatchUnavailable(SetupConflict):
    """This database topology cannot authorize this external operation."""


def first_plan_cluster(cur, provider, mode, method):
    """Return the certified cluster identity, or None for a verified standalone DB."""
    cur.execute("SHOW GLOBAL VARIABLES WHERE Variable_name IN ('wsrep_provider','wsrep_on','wsrep_cluster_address')")
    values = {row["Variable_name"].lower(): str(row["Value"]).strip().lower() for row in cur.fetchall()}
    if (values.get("wsrep_provider") in ("none", "") and values.get("wsrep_on") in ("off", "0")
            and values.get("wsrep_cluster_address") == ""):
        return None
    if ((provider, mode, method) != ("mistral", "api", "mistral_agents_api")
            or values.get("wsrep_on") != "on" or not values.get("wsrep_provider")
            or not values.get("wsrep_cluster_address", "").startswith("gcomm://")):
        raise ClusterDispatchUnavailable("cluster_dispatch_unavailable")
    cur.execute("""SELECT @@SESSION.wsrep_on AS replicated, @@GLOBAL.wsrep_desync AS desynced,
                   @@GLOBAL.innodb_flush_log_at_trx_commit AS durable,
                   @@GLOBAL.wsrep_provider_options REGEXP
                      '(^|;)[[:space:]]*pc[.]ignore_quorum[[:space:]]*=[[:space:]]*false[[:space:]]*(;|$)' AS quorum,
                   @@GLOBAL.wsrep_provider_options REGEXP
                      '(^|;)[[:space:]]*pc[.]ignore_sb[[:space:]]*=[[:space:]]*false[[:space:]]*(;|$)' AS split_guard""")
    if cur.fetchone() != {"replicated": 1, "desynced": 0, "durable": 1, "quorum": 1, "split_guard": 1}:
        raise ClusterDispatchUnavailable("cluster_dispatch_unavailable")
    cur.execute("""SHOW GLOBAL STATUS WHERE Variable_name IN ('wsrep_cluster_status','wsrep_connected',
                'wsrep_ready','wsrep_provider_name','wsrep_local_state_comment','wsrep_cluster_size','wsrep_cluster_state_uuid','wsrep_incoming_addresses')""")
    observed = {row["Variable_name"].lower(): row["Value"] for row in cur.fetchall()}
    # garbd has a vote and contributes to cluster_size, but advertises no SQL endpoint.
    members = [part.strip().lower() for part in str(observed.get("wsrep_incoming_addresses") or "").split(",")]
    if len(members) != 3 or len(set(members)) != 3:
        raise ClusterDispatchUnavailable("cluster_dispatch_unavailable")
    for member in members:
        host, _, port = member.rpartition(":")
        if (not host or host == "auto" or not port.isascii() or not port.isdecimal()
                or len(port) > 5 or not 1 <= int(port) <= 65535):
            raise ClusterDispatchUnavailable("cluster_dispatch_unavailable")
    if (observed.get("wsrep_provider_name") != "Galera" or observed.get("wsrep_cluster_status") != "Primary" or observed.get("wsrep_connected") != "ON"
            or observed.get("wsrep_ready") != "ON" or observed.get("wsrep_local_state_comment") != "Synced"
            or observed.get("wsrep_cluster_size") != "3"):
        raise ClusterDispatchUnavailable("cluster_dispatch_unavailable")
    try:
        identity = UUID(observed["wsrep_cluster_state_uuid"])
        if identity.int:
            cur.execute('SET SESSION wsrep_sync_wait=1')
            return str(identity)
    except (ValueError, KeyError, TypeError):
        pass
    raise ClusterDispatchUnavailable("cluster_dispatch_unavailable")


# Legacy callers without an expected selection: the transition replaces whatever is selected.
ANY = object()


class AgentDispatch:
    def __init__(self,store):
        self.store = store
        self.sessions = {}
        # Trusted in-process owner readers only. No configuration from a browser or model.
        self.owner_card_sources = {}
        self.owner_meta_link = None
        self.owner_subscription_groups = None

    def restart(self):
        # A previous process may have left fresh-looking reports and a durable
        # selection after losing its in-memory native credential binding.
        with self.store.cursor() as cur:
            require_active_owner(cur)
            registered = selected_local_connections(cur)
        # Invalidate Codex before a legacy provider can interrupt startup with a handled conflict.
        for provider in sorted(registered, key=lambda key: key != "codex"):
            row = registered[provider]
            try:
                self.revoke_local(provider, row["access_mode"], row["access_method"], row["connection_id"], on_restart=True)
            except Exception as exc:
                if (provider,row["access_mode"],row["access_method"]) == ("codex","subscription","chatgpt_device"):
                    raise RuntimeError("codex_readiness_invalidation_unavailable") from exc
                raise

    def revoke_local(self, provider, mode, method, generation, *, on_restart=False, lock_held=False):
        # The same per-provider lock covers all application login and rotation paths.
        with (nullcontext() if lock_held else self.store.provider_lock(provider)):
            with self.store.cursor() as cur:
                require_active_owner(cur)
                current = selected_local_connections(cur).get(provider)
                if (current is None or current["connection_id"] != generation or
                        (current["access_mode"], current["access_method"]) != (mode, method)):
                    return False
                if (provider, mode, method) == ("codex", "subscription", "chatgpt_device"):
                    cur.execute("CALL owner_codex_readiness(%s,%s)", ("suspend" if on_restart else "revoke", generation))
                    result = cur.fetchone()
                    if not result or result["changed"] != 1:
                        if not on_restart:
                            return False
                        # 2001060: the selection was reported by another DB account (reporter <> USER(): another
                        # service account, a manual CALL), so owner_codex_readiness may not suspend it. A restart
                        # must still not keep it: drop it like any other provider's, so the console starts and the
                        # card asks for a new login under this console's account. Nothing else is touched.
                        agent_readiness.transition(cur, provider, mode, method, None)
                elif on_restart and (provider, mode, method) == ("claude", "subscription", "claude_manager_terminal"):
                    try:
                        # The CLI belongs to the Ubuntu user. Revoke its work lease and require a fresh account check.
                        cur.execute("CALL owner_terminal_suspend(%s)", (generation,))
                        cur.fetchone()
                    except Exception as exc:
                        if not exc.args or exc.args[0] not in (1305, 1370):
                            raise
                        # Installations without terminal recovery must require a new personal login.
                        agent_readiness.transition(cur, provider, mode, method, None)
                elif on_restart and (provider, mode, method) == ("grok", "subscription", "grok_device"):
                    # R6a.1: the manager bridge answers from the holder's persistent profile and checks its
                    # sign-in before every message. While it serves exactly this connection, a console restart
                    # only suspends it; otherwise (or on an older schema) the selection goes as before.
                    try:
                        cur.execute("CALL owner_grok_bridge_readiness(%s)", (generation,))
                        result = cur.fetchone()
                    except Exception as exc:
                        if not exc.args or exc.args[0] not in (1305, 1370):
                            raise
                        result = None
                    if not result or result["changed"] != 1:
                        agent_readiness.transition(cur, provider, mode, method, None)
                else:
                    agent_readiness.transition(cur, provider, mode, method, None)
            session = self.sessions.get(provider)
            if session and session.generation == generation:
                self.sessions.pop(provider, None)
            return True

    def transition(self,provider,mode,method,expected=ANY):
        # Called before any credential can be presented, removed or replaced.
        # R6a.3: with `expected` (a CID, or None for nothing selected) the selection changes only while it is
        # still that one; otherwise SetupConflict and nothing changes, not even the in-memory session.
        cid = str(uuid4())
        with self.store.cursor() as cur:
            require_active_owner(cur)
            bound = self._change(cur,provider,mode,method,expected,cid)
        self.sessions.pop(provider,None)
        session = Session(mode,method,cid,bound)
        self.sessions[provider] = session
        return session

    @staticmethod
    def _change(cur,provider,mode,method,expected,cid):
        if expected is ANY:
            return agent_readiness.transition(cur,provider,mode,method,cid)
        bound = agent_readiness.change_selection(cur,provider,mode,method,expected,cid)
        if bound is None:
            raise SetupConflict("agent_connection_changed")
        return bound

    def confirmed_connection(self,provider,mode,method):
        session = self.sessions.get(provider)
        return bool(session and session.confirmed_action and (session.mode,session.method)==(mode,method))

    def begin_action(self,provider,mode,method,action,expected=ANY):
        if action in ("login","connect","disconnect"):
            if action == "disconnect":
                with self.store.cursor() as cur:
                    require_active_owner(cur)
                    self._change(cur,provider,mode,method,expected,None)
                self.sessions.pop(provider,None)
                return None
            return self.transition(provider,mode,method,expected)
        return None

    @staticmethod
    def confirm(provider,session,action):
        if session is None or action == "disconnect":
            return
        session.confirmed_action = True
        api_probe = session.mode == "api" and PROBED_API_METHODS.get(provider) == session.method
        qwen_probe = provider == "qwen" and qwen_native.cloud_mode(session.method) == session.mode
        if action == "connect" and session.bound and (api_probe or qwen_probe):
            session.last_reply = utcnow()

    def ensure_bound(self,provider,session):
        if not session.bound:
            # The owner may have connected a provider inside a still-incomplete slot.
            # transition cannot create any seat; only an explicit manager choice does.
            with self.store.cursor() as cur:
                require_active_owner(cur)
                session.bound = agent_readiness.transition(cur,provider,session.mode,session.method,session.generation)

    def refresh(self,provider,ready,*,required=False):
        session = self.sessions.get(provider)
        if not session or not session.confirmed_action:
            return
        if not required and time.monotonic()-session.checked < 15:
            return
        self.ensure_bound(provider,session)
        if not session.bound:
            return
        with self.store.cursor() as cur:
            require_active_owner(cur)
            cur.execute("SELECT id FROM owner_console_threads WHERE thread_key='first'")
            row = agent_readiness.manager_gate(cur,cur.fetchone()["id"],provider,session.mode,session.method,session.generation)
        if not row or row.get("connection_id") != session.generation:
            return
        authenticated = ready(provider,session.mode,session.method)
        observed = utcnow()
        windows = []
        if (session.mode == "subscription" and authenticated
                and (provider in ("codex","meta") or (provider,session.method)==("grok","grok_device"))):
            observation = collect(provider,session.mode,seat_id=row["seat_id"],connection_generation=session.generation)
            expected = {"seat_id":row["seat_id"],"connection_generation":session.generation,"provider_key":provider,"mode":session.mode}
            if observation["binding"] != expected:
                raise SetupConflict("agent_connection_changed")
            # Codex timestamps the actual synchronous read in whole seconds; keep
            # the higher-resolution local sampling time only for a matching read.
            stamp=observation.get("observed_at")
            sampled=observed.replace(tzinfo=timezone.utc).timestamp()
            if provider == "meta" and observation["status"] == "observed":
                observed = utcnow()
                native_ms = observation.get("observed_at_ms")
                if type(native_ms) is int and sampled - 120 < native_ms / 1000 <= time.time():
                    native_at = datetime.fromtimestamp(native_ms / 1000,timezone.utc).replace(tzinfo=None)
                    for item in observation["windows"]:
                        used = item["used_percent"]
                        # Muse can exceed 100%. The database represents this as
                        # proven exhaustion with an unspecified numeric percentage.
                        windows.append(dict(kind=DURATIONS[item["window_minutes"]], native_at=native_at,
                            used_pct=used if used <= 100 else None, source="device_app",
                            resets_at=datetime.fromtimestamp(item["resets_at"],timezone.utc).replace(tzinfo=None)))
            elif provider == "grok":
                observed = utcnow()
                ms = observation.get("observed_at_ms")
                if type(ms) is int and sampled - .001 <= ms / 1000 <= time.time():
                    observed = datetime.fromtimestamp(ms // 1000, timezone.utc).replace(
                        microsecond=(ms % 1000) * 1000, tzinfo=None)
                    if observation["status"] == "observed" and type(stamp) is int and ms // 1000 == stamp:
                        for item in observation["windows"]:
                            reset = datetime.fromtimestamp(item["resets_at"], timezone.utc).replace(tzinfo=None)
                            end_ms = observation.get("grok_reset_ms")
                            if type(end_ms) is int and end_ms // 1000 == item["resets_at"]:
                                reset = reset.replace(microsecond=(end_ms % 1000) * 1000)
                            windows.append(dict(item, resets_at=reset))
            elif observation["status"]=="observed" and type(stamp) is int and sampled-1 <= stamp <= time.time()+1:
                windows = convert_windows(observation["windows"])
            # Missing/failed windows remain unknown. The native session alone proves no quota.
        with self.store.cursor() as cur:
            require_active_owner(cur)
            agent_readiness.report_local(cur,provider,session.mode,session.method,session.generation,observed,
                authenticated=authenticated,availability="ready" if authenticated else "offline",
                evidence="official_api" if session.mode=="api" else "official_app",
                windows=windows,last_reply_at=session.last_reply)
            if authenticated:
                manager_bootstrap.bind_authenticated(cur,provider,session.mode,session.method,session.generation)
        session.previously_authenticated |= authenticated
        session.checked = time.monotonic()

    def maintain(self,onboarding):
        """Recheck a previously authenticated peer's SAME local CLI. Never run a model turn."""
        # Snapshot under the normal owner-action lock, but do not block access to the
        # UI during the native check. The per-provider DB lease serializes it with
        # login, disconnect, assignments and another service running maintenance.
        if not onboarding.lock.acquire(blocking=False):
            return
        try:
            sessions={p:s for p,s in self.sessions.items() if s.bound and s.previously_authenticated
                      and s.confirmed_action and p not in onboarding.active}
        finally:
            onboarding.lock.release()
        if len(sessions)<2:
            return
        with self.store.cursor() as cur:
            require_active_owner(cur)
            # GET_LOCK here is host-local. Only operate in an explicitly standalone DB.
            if first_plan_cluster(cur,"","",None) is not None:
                return
            cur.execute("SELECT id FROM owner_console_threads WHERE thread_key='first'")
            thread=cur.fetchone()["id"]
            roster=agent_readiness.roster(cur,thread)
        # A recent CLI login/limit read is not proof of agent activity.
        healthy=[r for r in roster["agents"] if r["local_manager"] and r["dispatchable"] and r["quota"]=="positive" and r["worker_recent"]
                 and sessions.get(r["provider"]) and sessions[r["provider"]].generation==r["connection_id"]]
        for target in sorted(roster["agents"],key=lambda r:sessions[r["provider"]].checked if r["provider"] in sessions else 0):
            provider=target["provider"]
            session=sessions.get(provider)
            if (not session or not target["local_manager"] or target["connection_id"]!=session.generation
                    or target["availability"]=="busy" or not {"stale","offline"} & set(target["reasons"])
                    or time.monotonic()-session.checked<30):
                continue
            peer=next((r for r in healthy if r["provider"]!=provider),None)
            if not peer:
                continue
            with self.store.provider_lock(provider,optional=True) as acquired:
                if not acquired or self.sessions.get(provider) is not session or provider in onboarding.active:
                    continue
                with self.store.cursor() as cur:
                    require_active_owner(cur)
                    _,digest=risk_consent.terms(Path(__file__).with_name("START.md"))
                    cur.execute("SELECT seq FROM risk_console_latest WHERE accepted=1 AND digest=%s",(digest,))
                    if cur.fetchone() is None:
                        return
                    witness=agent_readiness.manager_gate(cur,thread,peer["provider"],peer["access_mode"],
                                                        peer["access_method"],peer["connection_id"])
                if not witness or not witness["worker_recent"] or not witness["dispatchable"] or witness["quota"]!="positive":
                    continue
                self.refresh(provider,onboarding.ready,required=True)
                return  # At most one bounded native observation per tick.

    def require(self,thread_id,provider,mode,method,ready,expected=None,*,own_request_id=None):
        if unavailable_manager_api(provider, mode, method):
            raise SetupConflict("unsupported_mode")
        session = self.sessions.get(provider)
        if not session or not session.confirmed_action or (session.mode,session.method)!=(mode,method):
            raise SetupConflict("agent_readiness_required")
        if expected is not None and expected!=session.generation:
            raise SetupConflict("agent_connection_changed")
        if not ready(provider,mode,method):
            raise SetupConflict("agent_readiness_required")
        self.refresh(provider,ready,required=True)
        with self.store.cursor() as cur:
            require_active_owner(cur)
            first_plan_cluster(cur,provider,mode,method)
            row=agent_readiness.manager_gate(cur,thread_id,provider,mode,method,session.generation,own_request_id=own_request_id,ready_only=True)
        if not row or row["connection_id"]!=session.generation or not row["dispatchable"]:
            raise SetupConflict("agent_readiness_required")
        return session.generation


@contextmanager
def maintenance(onboarding,interval=30):
    """The owner service starts and stops its local observer with its HTTP listeners."""
    if onboarding is None:
        yield
        return
    stop=threading.Event()
    def observe():
        while not stop.wait(interval):
            try:
                onboarding.dispatch.maintain(onboarding)
            except Exception:
                # The next tick rereads permissions, bindings, quota and DB topology.
                # Never include native output, credentials or application exception details.
                logging.getLogger(__name__).debug("Manager observation deferred")
    worker=threading.Thread(target=observe,name="nexus-manager-observer",daemon=True)
    worker.start()
    try:
        yield
    finally:
        stop.set()
        worker.join()


def public_roster(raw,busy,sessions):
    managers={s["agent"] for s in raw["manager_slots"] if s["identity_bound"]}
    agents=[]
    for row in raw["agents"]:
        reasons=set(row["reasons"])
        local=sessions.get(row["provider"]) if row.get("local_manager") else None
        if row.get("local_manager") and (row["agent"] not in managers or not local or
                not local.confirmed_action or local.generation!=row["connection_id"]):
            state="unbound"
            reasons.add("identity_unverified")
        elif row["provider"] in busy and row["agent"] in managers: state="busy"
        elif "identity_unverified" in reasons or "connection_changed" in reasons: state="unbound"
        elif "offline" in reasons: state="offline"
        elif "busy" in reasons: state="busy"
        elif "stale" in reasons or "quota_stale" in reasons: state="stale"
        elif "quota_exhausted" in reasons: state="quota_exhausted"
        else: state="ready" if row["dispatchable"] else "unknown"
        limits=[]
        for w in row["windows"]:
            limits.append(dict(window=w["kind"],used_percent=float(Decimal(w["used_pct"])) if w["used_pct"] is not None else None,
                    remaining=w["remaining"],reset_at=w["resets_at"],source=w["source"],observed_at=w["measured_at"],
                    freshness={"positive":"fresh","exhausted":"fresh","not_applicable":"fresh","stale":"stale"}.get(w["state"],"unknown")))
        agents.append(dict(id=row["agent"],name=row["name"],provider=row["provider"],device=row.get("device"),
                    role="L0+" if row["agent"] in managers else None,eligible=state=="ready" and row["dispatchable"],
                    last_agent_ack_at=row["last_ack_at"],last_agent_reply_at=row["last_reply_at"],
                    state=state,reason=("identity_unverified" if state=="unbound" else row["reasons"][0] if row["reasons"] else None),observed_at=row["measured_at"],limits=limits))
    for slot in raw["manager_slots"]:
        if not slot["identity_bound"]:
            agents.append(dict(id="manager-slot:"+slot["provider"],name=slot["provider"],provider=slot["provider"],
                    role="L0+",device=None,eligible=False,state="unbound",reason="identity_unverified",observed_at=None,limits=[]))
    return {"agents":agents}
