#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Codex chatgpt_device: the console takes over the existing selection when the holder's profile is verified.

Synthetic store and selection as in test_grok_ready_holder.py; the launcher's login.sock 'stav' is replaced by
HolderLogin.state (told apart per provider through HolderLogin.provider). No network, no credentials, no native
application (codex_adapter is replaced by AssertionError where the subscription route must not reach it).
- Onboarding.ready('codex','subscription','chatgpt_device'): holder OVERENE for the dispatch session's CID through
  codex_holder_login; otherwise False (no fallback); 5 s cache kept apart from Grok's; never raises.
- Onboarding.roster() / codex_device('status'): a missing or stale session for the selected CID is taken over
  (same CID, confirmed_action, refresh(required=True)), never through a transition with a new CID.
- Grok's takeover and Codex's takeover do not affect each other."""
import contextlib
import io
import sys
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS.parent / "foundation"))
import agent_dispatch  # noqa: E402
import grok_holder_login as console  # noqa: E402
import onboarding  # noqa: E402
from owner_setup import SetupConflict  # noqa: E402

CID = "aaaaaaaa-bbbb-4ccc-8ddd-000000000011"
OTHER = "aaaaaaaa-bbbb-4ccc-8ddd-0000000000ee"
GCID = "aaaaaaaa-bbbb-4ccc-8ddd-000000000022"
DEVICE = ("codex", "subscription", "chatgpt_device")
GROK = ("grok", "subscription", "grok_device")


class Store:
    def __init__(self):
        self.locks = {}

    @contextmanager
    def cursor(self):
        yield object()

    @contextmanager
    def provider_lock(self, name, optional=False):
        lock = self.locks.setdefault(name, threading.Lock())
        if not lock.acquire(blocking=False):
            if optional:
                yield False
                return
            raise SetupConflict("agent_busy")
        try:
            yield True
        finally:
            lock.release()


def card(register=True):
    ob = object.__new__(onboarding.Onboarding)
    ob.store = Store()
    ob.active = {}
    ob.lock = threading.Lock()
    ob.activity_lock = threading.Lock()
    ob.run_id = "fixture"
    ob.dispatch = agent_dispatch.AgentDispatch(ob.store)
    ob.holder_login = console.HolderLogin("/nonexistent/login.sock")
    ob.codex_holder_login = console.HolderLogin("/nonexistent/login.sock", provider="codex")
    ob._holder_cache = {}
    ob._codex_holder_cache = {}
    if register:
        onboarding.Onboarding._live = ob
    return ob


def session(cid=CID, mode="subscription", method="chatgpt_device", confirmed=True):
    s = agent_dispatch.Session(mode, method, cid, True)
    s.confirmed_action = confirmed
    return s


class Base(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.err = self.stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        patch = lambda *a, **k: self.stack.enter_context(mock.patch.object(*a, **k))  # noqa: E731
        self.patch = patch
        onboarding.Onboarding._live = None
        self.stack.callback(setattr, onboarding.Onboarding, "_live", None)
        patch(onboarding, "require_active_owner", lambda cur: None)
        patch(agent_dispatch, "require_active_owner", lambda cur: None)
        patch(onboarding, "application", lambda name, method=None: (name, True, ["subscription", "api"]))
        self.grok_account = mock.Mock(**{"ready.return_value": False})
        patch(onboarding, "SUBSCRIPTION_APPS", {"grok": self.grok_account})
        self.adapter_ready = mock.Mock(return_value=True)
        patch(onboarding.codex_adapter, "ready", self.adapter_ready)
        for name in ("begin", "login_state", "disconnect", "read_subscription_windows"):
            patch(onboarding.codex_adapter, name, side_effect=AssertionError("codex_adapter." + name))
        # login.sock 'stav' per provider: {provider: callable(cid)}
        self.state = {"codex": mock.Mock(return_value=True), "grok": mock.Mock(return_value=False)}
        patch(console.HolderLogin, "state", lambda login, cid: self.state[login.provider](cid))
        self.selected = {"codex": {"access_mode": "subscription", "access_method": "chatgpt_device",
                                   "connection_id": CID}}
        patch(onboarding, "selected_local_connections", lambda cur: {k: dict(v) for k, v in self.selected.items()})
        self.transition = mock.Mock(side_effect=AssertionError("transition with a new CID"))
        patch(agent_dispatch.agent_readiness, "transition", self.transition)
        patch(agent_dispatch.agent_readiness, "change_selection", side_effect=AssertionError("selection change"))
        self.refreshed = []

    def tearDown(self):
        self.stack.close()

    def fake_refresh(self, ob, effect=None, accept=True):
        def refresh(provider, ready, *, required=False):
            s = ob.dispatch.sessions.get(provider)
            self.refreshed.append((provider, required, s.generation if s else None,
                                   s.confirmed_action if s else None, ready(provider, s.mode, s.method) if s else None))
            if effect and (not isinstance(effect, tuple) or effect[0] == provider):
                raise effect[1] if isinstance(effect, tuple) else effect
            if accept and s:
                s.checked = 1.0
        ob.dispatch.refresh = refresh

    def roster(self, ob):
        self.patch(onboarding.agent_readiness, "roster", lambda cur: {"agents": [], "manager_slots": []})
        return ob.roster()


class ReadyTest(Base):
    def test_holder_verified_is_ready(self):
        ob = card()
        ob.dispatch.sessions["codex"] = session()
        self.assertTrue(onboarding.Onboarding.ready(*DEVICE))
        self.assertTrue(ob.ready(*DEVICE))
        self.state["codex"].assert_called_once_with(CID)
        self.state["grok"].assert_not_called()
        self.adapter_ready.assert_not_called()

    def test_not_verified_is_not_ready(self):
        self.state["codex"].return_value = False
        ob = card()
        ob.dispatch.sessions["codex"] = session()
        self.assertFalse(onboarding.Onboarding.ready(*DEVICE))
        self.adapter_ready.assert_not_called()  # no fallback to the console's own Codex login

    def test_unavailable_is_not_ready(self):
        for exc in (console.Unavailable("codex_holder_not_ready"), console.Unavailable("codex_holder_unavailable"),
                    OSError("socket"), ValueError("json")):
            with self.subTest(exc=type(exc).__name__ + str(exc)):
                self.state["codex"].side_effect = exc
                ob = card()
                ob.dispatch.sessions["codex"] = session()
                self.assertFalse(onboarding.Onboarding.ready(*DEVICE))
        self.adapter_ready.assert_not_called()

    def test_without_session_not_ready(self):
        ob = card()
        self.assertFalse(onboarding.Onboarding.ready(*DEVICE))
        ob.dispatch.sessions["codex"] = session(mode="api", method="openai_api")
        self.assertFalse(onboarding.Onboarding.ready(*DEVICE))
        self.state["codex"].assert_not_called()

    def test_without_instance_not_ready(self):
        self.assertIsNone(onboarding.Onboarding._live)
        self.assertFalse(onboarding.Onboarding.ready(*DEVICE))
        self.state["codex"].assert_not_called()
        self.adapter_ready.assert_not_called()

    def test_without_codex_holder_login_not_ready(self):
        ob = card()
        del ob.codex_holder_login  # an instance built without the Codex holder (as test_grok_ready_holder's)
        ob.dispatch.sessions["codex"] = session()
        self.assertFalse(onboarding.Onboarding.ready(*DEVICE))
        self.state["codex"].assert_not_called()

    def test_cache_five_seconds_per_provider(self):
        ob = card()
        ob.dispatch.sessions["codex"] = session()
        clock = [100.0]
        self.patch(onboarding.time, "monotonic", lambda: clock[0])
        self.assertTrue(ob.ready(*DEVICE))
        self.state["codex"].return_value = False
        clock[0] = 104.9
        self.assertTrue(ob.ready(*DEVICE))
        self.assertEqual(self.state["codex"].call_count, 1)
        clock[0] = 105.0
        self.assertFalse(ob.ready(*DEVICE))
        self.assertEqual(self.state["codex"].call_count, 2)
        self.assertEqual(ob._codex_holder_cache, {CID: (105.0, False)})
        self.assertEqual(ob._holder_cache, {})  # Grok's cache untouched
        # another CID is never served from this cache
        ob.dispatch.sessions["codex"] = session(OTHER)
        self.state["codex"].return_value = True
        self.assertTrue(ob.ready(*DEVICE))
        self.state["codex"].assert_called_with(OTHER)
        # the same CID in Grok's cache does not answer for Codex, and the reverse
        ob._holder_cache = {OTHER: (clock[0], False)}
        ob._codex_holder_cache = {}
        self.assertTrue(ob.holder_verified(OTHER, "codex"))
        self.assertFalse(ob.holder_verified(OTHER))
        self.assertEqual(self.state["grok"].call_count, 0)

    def test_codex_api_unchanged(self):
        card().dispatch.sessions["codex"] = session()
        self.assertTrue(onboarding.Onboarding.ready("codex", "api", "openai_api"))
        self.adapter_ready.assert_called_once_with("api")
        self.adapter_ready.return_value = False
        self.assertFalse(onboarding.Onboarding.ready("codex", "api", None))
        # the console's own subscription route (no method) stays False without asking anything
        self.assertFalse(onboarding.Onboarding.ready("codex", "subscription", None))
        self.assertEqual(self.adapter_ready.call_count, 2)
        self.state["codex"].assert_not_called()


class RosterTest(Base):
    def test_takeover_when_verified(self):
        ob = card()
        self.fake_refresh(ob)
        self.roster(ob)
        s = ob.dispatch.sessions["codex"]
        self.assertEqual((s.mode, s.method, s.generation, s.bound, s.confirmed_action),
                         ("subscription", "chatgpt_device", CID, True, True))
        self.assertEqual(self.refreshed[0], ("codex", True, CID, True, True))
        self.transition.assert_not_called()
        self.assertEqual(self.selected["codex"]["connection_id"], CID)
        self.roster(ob)
        self.assertIs(ob.dispatch.sessions["codex"], s)
        self.assertEqual([r for r in self.refreshed if r[1]], [self.refreshed[0]])

    def test_stale_session_is_replaced(self):
        for stale in (session(confirmed=False), session(OTHER)):
            with self.subTest(stale=stale):
                ob = card()
                self.fake_refresh(ob)
                ob.dispatch.sessions["codex"] = stale
                self.roster(ob)
                s = ob.dispatch.sessions["codex"]
                self.assertIsNot(s, stale)
                self.assertEqual((s.generation, s.confirmed_action), (CID, True))

    def test_not_verified_nothing(self):
        self.state["codex"].return_value = False
        ob = card()
        self.fake_refresh(ob)
        self.roster(ob)
        self.assertEqual(ob.dispatch.sessions, {})
        self.assertEqual(self.refreshed, [])

    def test_unavailable_nothing(self):
        for code in ("codex_holder_not_ready", "codex_holder_unavailable"):
            with self.subTest(code=code):
                self.state["codex"].side_effect = console.Unavailable(code)
                ob = card()
                self.fake_refresh(ob)
                self.roster(ob)
                self.assertEqual(ob.dispatch.sessions, {})
                self.assertEqual(self.err.getvalue(), "")

    def test_other_method_or_no_selection_nothing(self):
        for row in ({"access_mode": "api", "access_method": "openai_api", "connection_id": CID}, None):
            with self.subTest(row=row):
                self.selected = {"codex": row} if row else {}
                ob = card()
                self.fake_refresh(ob)
                self.roster(ob)
                self.assertEqual(ob.dispatch.sessions, {})
                self.state["codex"].assert_not_called()

    def test_existing_correct_session_nothing(self):
        ob = card()
        self.fake_refresh(ob)
        existing = session()
        ob.dispatch.sessions["codex"] = existing
        self.roster(ob)
        self.assertIs(ob.dispatch.sessions["codex"], existing)
        self.assertEqual([r[:2] for r in self.refreshed], [("codex", False)])  # only the ordinary 15 s refresh

    def test_refresh_error_drops_session_and_roster_continues(self):
        for exc, code in ((SetupConflict("agent_connection_changed"), "agent_connection_changed"),
                          (RuntimeError("secret detail https://x"), "neznamy_kod"), (OSError(1213, "msg"), "1213"),
                          (AssertionError("codex_adapter.read_subscription_windows"), "neznamy_kod"),
                          (RuntimeError("codex_readiness_identity_unverified"), "codex_readiness_identity_unverified"),
                          (KeyError("0123456789abcdef" * 4), "neznamy_kod")):
            with self.subTest(exc=type(exc).__name__):
                self.err.seek(0)
                self.err.truncate()
                ob = card()
                self.fake_refresh(ob, effect=exc)
                result = self.roster(ob)
                self.assertEqual(result, {"agents": []})
                self.assertEqual(ob.dispatch.sessions, {})
                self.assertEqual(self.err.getvalue().strip(), f"codex_adopt: {type(exc).__name__} {code}")
                self.assertNotIn(CID, self.err.getvalue())

    def test_refresh_not_accepting_drops_session(self):
        ob = card()
        self.fake_refresh(ob, accept=False)
        self.roster(ob)
        self.assertEqual(ob.dispatch.sessions, {})

    def test_active_or_lock_busy_nothing(self):
        ob = card()
        self.fake_refresh(ob)
        ob.active["codex"] = object()
        self.roster(ob)
        self.assertEqual(ob.dispatch.sessions, {})
        ob = card()
        self.fake_refresh(ob)
        with ob.store.provider_lock("codex"):
            self.roster(ob)
        self.assertEqual(ob.dispatch.sessions, {})
        ob = card()
        self.fake_refresh(ob)
        with ob.lock:
            self.roster(ob)
        self.assertEqual(ob.dispatch.sessions, {})
        self.state["codex"].assert_not_called()

    def test_real_refresh_does_not_transition(self):
        """With the real AgentDispatch.refresh and the real provider_observations.collect: a bound session skips
        ensure_bound (no transition); the console profile has no windows, so they stay unknown."""
        self.patch(onboarding.codex_adapter, "read_subscription_windows", return_value=None)
        ob = card()
        calls = []
        self.patch(agent_dispatch.agent_readiness, "manager_gate",
                   lambda cur, *a, **k: {"connection_id": CID, "seat_id": 7})
        self.patch(agent_dispatch.agent_readiness, "report_local",
                   lambda cur, *a, **k: calls.append(("report", a, k["authenticated"], k["windows"])))
        self.patch(agent_dispatch.manager_bootstrap, "bind_authenticated", lambda cur, *a: calls.append(("bind", a)))

        class Cur:
            def execute(self, *a):
                pass

            def fetchone(self):
                return {"id": 1}

        @contextmanager
        def cursor():
            yield Cur()
        ob.store.cursor = cursor
        self.roster(ob)
        self.transition.assert_not_called()
        self.assertEqual([c[0] for c in calls], ["report", "bind"])
        self.assertEqual(calls[0][1][:4], DEVICE + (CID,))
        self.assertTrue(calls[0][2])
        self.assertEqual(calls[0][3], [])
        self.assertEqual(calls[1][1], DEVICE + (CID,))
        self.assertGreater(ob.dispatch.sessions["codex"].checked, 0)

    def test_collect_errors_stay_unknown_windows(self):
        """provider_observations.collect catches what codex_adapter.read_subscription_windows raises on the
        console profile (OSError incl. PermissionError/TimeoutError, EOFError, ValueError incl. JSON and
        UnicodeDecodeError, RuntimeError incl. RecursionError, SubprocessError): unknown windows, no exception."""
        import subprocess
        import provider_observations
        for exc in (PermissionError(13, "x"), FileNotFoundError(2, "x"), TimeoutError(), EOFError(),
                    ValueError("frame"), UnicodeDecodeError("utf-8", b"\xff", 0, 1, "x"), RuntimeError("perm"),
                    RecursionError(), subprocess.TimeoutExpired("codex", 5), None):
            with self.subTest(exc=type(exc).__name__):
                self.patch(onboarding.codex_adapter, "read_subscription_windows",
                           side_effect=exc) if exc is not None else \
                    self.patch(onboarding.codex_adapter, "read_subscription_windows", return_value=None)
                out = provider_observations.collect("codex", "subscription", seat_id=7, connection_generation=CID)
                self.assertEqual((out["status"], out["windows"], out["observed_at"]), ("unavailable", [], None))

    def test_public_roster_not_unbound_after_takeover(self):
        ob = card()
        self.fake_refresh(ob)
        raw = {"manager_slots": [{"agent": "c", "identity_bound": True, "provider": "codex"}],
               "agents": [{"agent": "c", "name": "Codex", "provider": "codex", "local_manager": True,
                           "connection_id": CID, "reasons": [], "dispatchable": True, "windows": [],
                           "last_ack_at": None, "last_reply_at": None, "measured_at": None}]}
        self.patch(onboarding.agent_readiness, "roster", lambda cur: raw)
        before = agent_dispatch.public_roster(raw, set(), {})["agents"][0]["state"]
        after = ob.roster()["agents"][0]["state"]
        self.assertEqual((before, after), ("unbound", "ready"))


class CardStatusTest(Base):
    def status(self, verified):
        return lambda login, owner, cid, gen, *, observed: {"ready": verified, "login_state": "ready" if verified else "idle",
                                               "holder_verified": verified}

    def test_status_verified_takes_over(self):
        ob = card()
        self.fake_refresh(ob)
        self.patch(console.HolderLogin, "status", self.status(True))
        out = ob.codex_device("status", "owner-a")
        self.assertEqual((out["provider"], out["connection_id"], out["holder_verified"]), ("codex", CID, True))
        s = ob.dispatch.sessions["codex"]
        self.assertEqual((s.generation, s.confirmed_action, s.method), (CID, True, "chatgpt_device"))
        self.assertEqual(self.refreshed, [("codex", True, CID, True, True)])
        self.state["codex"].assert_not_called()  # the card's own OVERENE is reused for ready()
        self.transition.assert_not_called()

    def test_status_through_invoke_takes_over(self):
        ob = card()
        self.fake_refresh(ob)
        self.patch(console.HolderLogin, "status", self.status(True))
        slot = {"provider_key": "codex", "app_installed": True, "modes": ["subscription"],
                "access": {"methods": [{"id": "chatgpt_device", "nexus_mode": "subscription", "app_installed": True,
                                        "flow": "device"}]}}
        self.patch(onboarding, "catalogue", lambda cur, name=None: [slot])
        out = ob.invoke(dict(action="status", provider="codex", mode="subscription", access_method="chatgpt_device"),
                        owner_session="owner-a")
        self.assertEqual((out["connection_id"], out["holder_verified"]), (CID, True))
        self.assertEqual(ob.dispatch.sessions["codex"].generation, CID)

    def test_status_not_verified_or_busy_nothing(self):
        ob = card()
        self.fake_refresh(ob)
        self.patch(console.HolderLogin, "status", self.status(False))
        ob.codex_device("status", "owner-a")
        self.assertEqual(ob.dispatch.sessions, {})
        self.patch(console.HolderLogin, "status", self.status(True))
        with ob.lock:
            out = ob.codex_device("status", "owner-a")
        self.assertTrue(out["holder_verified"])
        self.assertEqual(ob.dispatch.sessions, {})
        ob.active["codex"] = object()
        ob.codex_device("status", "owner-a")
        self.assertEqual(ob.dispatch.sessions, {})

    def test_status_launcher_not_ready_is_idle_nothing(self):
        ob = card()
        self.fake_refresh(ob)

        def not_ready(login, owner, cid, gen, *, observed):
            raise console.Unavailable("codex_holder_not_ready")
        self.patch(console.HolderLogin, "status", not_ready)
        out = ob.codex_device("status", "owner-a")
        self.assertEqual((out["login_state"], out["holder_verified"]), ("idle", False))
        self.assertEqual(ob.dispatch.sessions, {})

    def test_status_refresh_error_keeps_answer(self):
        ob = card()
        self.fake_refresh(ob, effect=RuntimeError("detail https://x"))
        self.patch(console.HolderLogin, "status", self.status(True))
        out = ob.codex_device("status", "owner-a")
        self.assertTrue(out["ready"])
        self.assertEqual(ob.dispatch.sessions, {})
        self.assertEqual(self.err.getvalue().strip(), "codex_adopt: RuntimeError neznamy_kod")

    def test_login_does_not_take_over(self):
        ob = card()
        self.fake_refresh(ob)
        self.patch(console.HolderLogin, "begin", self.status(True))
        ob.codex_device("login", "owner-a")
        self.assertEqual(ob.dispatch.sessions, {})


class IsolationTest(Base):
    def setUp(self):
        super().setUp()
        self.selected["grok"] = {"access_mode": "subscription", "access_method": "grok_device",
                                 "connection_id": GCID}

    def test_only_codex_verified(self):
        ob = card()
        self.fake_refresh(ob)
        self.roster(ob)
        self.assertEqual(set(ob.dispatch.sessions), {"codex"})
        self.state["grok"].assert_called_once_with(GCID)
        self.state["codex"].assert_called_once_with(CID)
        self.assertEqual(set(ob._holder_cache), {GCID})
        self.assertEqual(set(ob._codex_holder_cache), {CID})

    def test_only_grok_verified(self):
        self.state["grok"].return_value = True
        self.state["codex"].return_value = False
        ob = card()
        self.fake_refresh(ob)
        self.roster(ob)
        self.assertEqual(set(ob.dispatch.sessions), {"grok"})
        self.assertEqual(ob.dispatch.sessions["grok"].generation, GCID)
        self.assertFalse(onboarding.Onboarding.ready(*DEVICE))
        self.assertTrue(onboarding.Onboarding.ready(*GROK))

    def test_both_and_errors_kept_apart(self):
        self.state["grok"].return_value = True
        ob = card()
        self.fake_refresh(ob, effect=("codex", RuntimeError("detail https://x")))
        self.roster(ob)
        self.assertEqual(set(ob.dispatch.sessions), {"grok"})
        self.assertEqual(self.err.getvalue().strip(), "codex_adopt: RuntimeError neznamy_kod")
        ob = card()
        self.fake_refresh(ob, effect=("grok", RuntimeError("detail https://x")))
        self.err.seek(0)
        self.err.truncate()
        self.roster(ob)
        self.assertEqual(set(ob.dispatch.sessions), {"codex"})
        self.assertEqual(self.err.getvalue().strip(), "grok_adopt: RuntimeError neznamy_kod")
        ob = card()
        self.fake_refresh(ob)
        self.roster(ob)
        self.assertEqual({p: s.generation for p, s in ob.dispatch.sessions.items()}, {"grok": GCID, "codex": CID})

    def test_codex_card_status_leaves_grok(self):
        self.state["grok"].return_value = True
        ob = card()
        self.fake_refresh(ob)
        grok = agent_dispatch.Session("subscription", "grok_device", GCID, True)
        grok.confirmed_action = True
        ob.dispatch.sessions["grok"] = grok
        self.patch(console.HolderLogin, "status",
                   lambda login, owner, cid, gen, *, observed: {"ready": True, "login_state": "ready", "holder_verified": True})
        ob.codex_device("status", "owner-a")
        self.assertIs(ob.dispatch.sessions["grok"], grok)
        self.assertEqual(ob.dispatch.sessions["codex"].generation, CID)
        self.assertEqual(ob._holder_cache, {})  # Codex's card OVERENE never lands in Grok's cache
        self.assertEqual(set(ob._codex_holder_cache), {CID})
        self.state["grok"].assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
