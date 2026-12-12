#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Grok grok_device: the console takes over the existing selection when the holder's profile is verified.

Synthetic store and selection as in test_grok_selection_only.py; the launcher's login.sock 'stav' is replaced
by HolderLogin.state. No network, no credentials, no native application.
- Onboarding.ready('grok','subscription','grok_device'): holder OVERENE for the dispatch session's CID, or the
  console's own grok_account (fallback); 5 s cache; never raises.
- Onboarding.roster() / holder_device('status'): a missing or stale session for the selected CID is taken
  over (same CID, confirmed_action, refresh(required=True)), never through a transition with a new CID."""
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

CID = "aaaaaaaa-bbbb-4ccc-8ddd-000000000001"
OTHER = "aaaaaaaa-bbbb-4ccc-8ddd-0000000000ff"
DEVICE = ("grok", "subscription", "grok_device")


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
    ob._holder_cache = {}
    if register:
        onboarding.Onboarding._live = ob
    return ob


def session(cid=CID, mode="subscription", method="grok_device", confirmed=True):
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
        patch(onboarding, "application", lambda name, method=None: ("Grok", True, ["subscription", "api"]))
        self.account = mock.Mock(**{"ready.return_value": False})
        patch(onboarding, "SUBSCRIPTION_APPS", {"grok": self.account, "qwen": mock.Mock(**{"ready.return_value": True})})
        self.api = mock.Mock(**{"ready.return_value": True})
        patch(onboarding, "API_APPS", {"grok": self.api})
        self.state = mock.Mock(return_value=True)
        patch(console.HolderLogin, "state", lambda login, cid: self.state(cid))
        self.selected = {"grok": {"access_mode": "subscription", "access_method": "grok_device", "connection_id": CID}}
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
            if effect:
                raise effect
            if accept and s:
                s.checked = 1.0
        ob.dispatch.refresh = refresh

    def roster(self, ob):
        self.patch(onboarding.agent_readiness, "roster", lambda cur: {"agents": [], "manager_slots": []})
        return ob.roster()


class ReadyTest(Base):
    def test_holder_verified_is_ready(self):
        ob = card()
        ob.dispatch.sessions["grok"] = session()
        self.assertTrue(onboarding.Onboarding.ready(*DEVICE))
        self.assertTrue(ob.ready(*DEVICE))
        self.state.assert_called_once_with(CID)
        self.account.ready.assert_not_called()

    def test_not_verified_and_no_account_is_not_ready(self):
        self.state.return_value = False
        ob = card()
        ob.dispatch.sessions["grok"] = session()
        self.assertFalse(onboarding.Onboarding.ready(*DEVICE))
        self.account.ready.assert_called_once_with()

    def test_not_verified_with_account_falls_back(self):
        self.state.return_value = False
        self.account.ready.return_value = True
        ob = card()
        ob.dispatch.sessions["grok"] = session()
        self.assertTrue(onboarding.Onboarding.ready(*DEVICE))

    def test_unavailable_falls_back(self):
        for exc in (console.Unavailable("grok_holder_unavailable"), OSError("socket"), ValueError("json")):
            with self.subTest(exc=type(exc).__name__):
                self.state.side_effect = exc
                ob = card()
                ob.dispatch.sessions["grok"] = session()
                self.account.ready.return_value = False
                self.assertFalse(onboarding.Onboarding.ready(*DEVICE))
                self.account.ready.return_value = True
                self.assertTrue(onboarding.Onboarding.ready(*DEVICE))

    def test_without_session_only_fallback(self):
        ob = card()
        self.assertFalse(onboarding.Onboarding.ready(*DEVICE))
        ob.dispatch.sessions["grok"] = session(mode="api", method="xai_api")
        self.assertFalse(onboarding.Onboarding.ready(*DEVICE))
        self.state.assert_not_called()
        self.account.ready.return_value = True
        self.assertTrue(onboarding.Onboarding.ready(*DEVICE))

    def test_without_instance_only_fallback(self):
        self.assertIsNone(onboarding.Onboarding._live)
        self.assertFalse(onboarding.Onboarding.ready(*DEVICE))
        self.account.ready.return_value = True
        self.assertTrue(onboarding.Onboarding.ready(*DEVICE))
        self.state.assert_not_called()

    def test_cache_five_seconds(self):
        ob = card()
        ob.dispatch.sessions["grok"] = session()
        clock = [100.0]
        self.patch(onboarding.time, "monotonic", lambda: clock[0])
        self.assertTrue(ob.ready(*DEVICE))
        self.state.return_value = False
        clock[0] = 104.9
        self.assertTrue(ob.ready(*DEVICE))
        self.assertEqual(self.state.call_count, 1)
        clock[0] = 105.0
        self.assertFalse(ob.ready(*DEVICE))
        self.assertEqual(self.state.call_count, 2)
        # another CID is never served from this cache
        ob.dispatch.sessions["grok"] = session(OTHER)
        self.state.return_value = True
        self.assertTrue(ob.ready(*DEVICE))
        self.state.assert_called_with(OTHER)

    def test_other_routes_unchanged(self):
        card().dispatch.sessions["grok"] = session()
        self.assertTrue(onboarding.Onboarding.ready("grok", "api", "xai_api"))
        self.api.ready.assert_called_once_with()
        self.assertFalse(onboarding.Onboarding.ready("grok", "subscription", None))  # account (False)
        self.assertTrue(onboarding.Onboarding.ready("qwen", "subscription", "qwen_account"))
        self.state.assert_not_called()


class RosterTest(Base):
    def test_takeover_when_verified(self):
        ob = card()
        self.fake_refresh(ob)
        self.roster(ob)
        s = ob.dispatch.sessions["grok"]
        self.assertEqual((s.mode, s.method, s.generation, s.bound, s.confirmed_action),
                         ("subscription", "grok_device", CID, True, True))
        self.assertEqual(self.refreshed[0], ("grok", True, CID, True, True))
        self.transition.assert_not_called()
        self.assertEqual(self.selected["grok"]["connection_id"], CID)
        # the next roster finds the session and does not take over again
        self.roster(ob)
        self.assertIs(ob.dispatch.sessions["grok"], s)
        self.assertEqual([r for r in self.refreshed if r[1]], [self.refreshed[0]])

    def test_stale_session_is_replaced(self):
        for stale in (session(confirmed=False), session(OTHER)):
            with self.subTest(stale=stale):
                ob = card()
                self.fake_refresh(ob)
                ob.dispatch.sessions["grok"] = stale
                self.roster(ob)
                s = ob.dispatch.sessions["grok"]
                self.assertIsNot(s, stale)
                self.assertEqual((s.generation, s.confirmed_action), (CID, True))

    def test_not_verified_nothing(self):
        self.state.return_value = False
        ob = card()
        self.fake_refresh(ob)
        self.roster(ob)
        self.assertEqual(ob.dispatch.sessions, {})
        self.assertEqual(self.refreshed, [])

    def test_unavailable_nothing(self):
        self.state.side_effect = console.Unavailable("grok_holder_unavailable")
        ob = card()
        self.fake_refresh(ob)
        self.roster(ob)
        self.assertEqual(ob.dispatch.sessions, {})

    def test_other_method_or_no_selection_nothing(self):
        for row in ({"access_mode": "api", "access_method": "xai_api", "connection_id": CID}, None):
            with self.subTest(row=row):
                self.selected = {"grok": row} if row else {}
                ob = card()
                self.fake_refresh(ob)
                self.roster(ob)
                self.assertEqual(ob.dispatch.sessions, {})
                self.state.assert_not_called()

    def test_existing_correct_session_nothing(self):
        ob = card()
        self.fake_refresh(ob)
        existing = session()
        ob.dispatch.sessions["grok"] = existing
        self.roster(ob)
        self.assertIs(ob.dispatch.sessions["grok"], existing)
        self.assertEqual([r[:2] for r in self.refreshed], [("grok", False)])  # only the ordinary 15 s refresh

    def test_refresh_error_drops_session_and_roster_continues(self):
        hex_token = "0123456789abcdef" * 4  # shaped like a code ([a-z0-9_]{1,64}), but not a listed one
        for exc, code in ((SetupConflict("agent_connection_changed"), "agent_connection_changed"),
                          (RuntimeError("secret detail https://x"), "neznamy_kod"), (OSError(1213, "msg"), "1213"),
                          (KeyError(hex_token), "neznamy_kod"), (ValueError("sk_live_abc123"), "neznamy_kod"),
                          (RuntimeError(), "neznamy_kod"), (RuntimeError(True), "neznamy_kod"),
                          (RuntimeError(10 ** 12), "neznamy_kod")):
            with self.subTest(exc=type(exc).__name__):
                self.err.seek(0)
                self.err.truncate()
                ob = card()
                self.fake_refresh(ob, effect=exc)
                result = self.roster(ob)
                self.assertEqual(result, {"agents": []})
                self.assertEqual(ob.dispatch.sessions, {})
                self.assertEqual(self.err.getvalue().strip(), f"grok_adopt: {type(exc).__name__} {code}")
                self.assertNotIn(CID, self.err.getvalue())
                self.assertNotIn(hex_token, self.err.getvalue())

    def test_refresh_not_accepting_drops_session(self):
        ob = card()
        self.fake_refresh(ob, accept=False)
        self.roster(ob)
        self.assertEqual(ob.dispatch.sessions, {})

    def test_active_or_lock_busy_nothing(self):
        ob = card()
        self.fake_refresh(ob)
        ob.active["grok"] = object()
        self.roster(ob)
        self.assertEqual(ob.dispatch.sessions, {})
        ob = card()
        self.fake_refresh(ob)
        with ob.store.provider_lock("grok"):
            self.roster(ob)
        self.assertEqual(ob.dispatch.sessions, {})
        ob = card()
        self.fake_refresh(ob)
        with ob.lock:
            self.roster(ob)
        self.assertEqual(ob.dispatch.sessions, {})
        self.state.assert_not_called()

    def test_real_refresh_does_not_transition(self):
        """With the real AgentDispatch.refresh: bound session skips ensure_bound (no transition at all)."""
        ob = card()
        calls = []
        self.patch(agent_dispatch.agent_readiness, "manager_gate",
                   lambda cur, *a, **k: {"connection_id": CID, "seat_id": 7})
        self.patch(agent_dispatch, "collect", lambda *a, **k: {"binding": {"seat_id": 7, "connection_generation": CID,
                   "provider_key": "grok", "mode": "subscription"}, "status": "unavailable", "windows": []})
        self.patch(agent_dispatch.agent_readiness, "report_local",
                   lambda cur, *a, **k: calls.append(("report", a, k["authenticated"])))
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
        self.assertEqual(calls[1][1], DEVICE + (CID,))
        self.assertGreater(ob.dispatch.sessions["grok"].checked, 0)

    def test_public_roster_not_unbound_after_takeover(self):
        ob = card()
        self.fake_refresh(ob)
        raw = {"manager_slots": [{"agent": "g", "identity_bound": True, "provider": "grok"}],
               "agents": [{"agent": "g", "name": "Grok", "provider": "grok", "local_manager": True,
                           "connection_id": CID, "reasons": [], "dispatchable": True, "windows": [],
                           "last_ack_at": None, "last_reply_at": None, "measured_at": None}]}
        self.patch(onboarding.agent_readiness, "roster", lambda cur: raw)
        before = agent_dispatch.public_roster(raw, set(), {})["agents"][0]["state"]
        after = ob.roster()["agents"][0]["state"]
        self.assertEqual((before, after), ("unbound", "ready"))

    def test_public_roster_names_the_exact_connection(self):
        # Buzz K3: connection_id is the readiness row's own value, unchanged; an unbound manager slot has none.
        raw = {"manager_slots": [{"agent": "g", "identity_bound": True, "provider": "grok"},
                                 {"agent": None, "identity_bound": False, "provider": "codex"}],
               "agents": [{"agent": "g", "name": "Grok", "provider": "grok", "local_manager": False,
                           "connection_id": CID, "reasons": [], "dispatchable": True, "windows": [],
                           "last_ack_at": None, "last_reply_at": None, "measured_at": None},
                          {"agent": "w", "name": "Worker", "provider": "grok", "local_manager": False,
                           "connection_id": None, "reasons": ["identity_unverified"], "dispatchable": False,
                           "windows": [], "last_ack_at": None, "last_reply_at": None, "measured_at": None}]}
        agents = agent_dispatch.public_roster(raw, set(), {})["agents"]
        self.assertEqual([(a["id"], a["connection_id"]) for a in agents],
                         [("g", CID), ("w", None), ("manager-slot:codex", None)])


class CardStatusTest(Base):
    def test_status_verified_takes_over(self):
        ob = card()
        self.fake_refresh(ob)
        self.patch(console.HolderLogin, "status",
                   lambda login, owner, cid, gen: {"ready": True, "login_state": "ready", "holder_verified": True})
        out = ob.holder_device("status", {}, "owner-a")
        self.assertEqual(out["connection_id"], CID)
        s = ob.dispatch.sessions["grok"]
        self.assertEqual((s.generation, s.confirmed_action), (CID, True))
        self.assertEqual(self.refreshed, [("grok", True, CID, True, True)])
        self.state.assert_not_called()  # the card's own OVERENE is reused for ready()
        self.transition.assert_not_called()

    def test_status_not_verified_or_busy_nothing(self):
        ob = card()
        self.fake_refresh(ob)
        self.patch(console.HolderLogin, "status",
                   lambda login, owner, cid, gen: {"ready": False, "login_state": "idle", "holder_verified": False})
        ob.holder_device("status", {}, "owner-a")
        self.assertEqual(ob.dispatch.sessions, {})
        self.patch(console.HolderLogin, "status",
                   lambda login, owner, cid, gen: {"ready": True, "login_state": "ready", "holder_verified": True})
        with ob.lock:
            out = ob.holder_device("status", {}, "owner-a")
        self.assertTrue(out["holder_verified"])
        self.assertEqual(ob.dispatch.sessions, {})

    def test_status_refresh_error_keeps_answer(self):
        ob = card()
        self.fake_refresh(ob, effect=RuntimeError("x"))
        self.patch(console.HolderLogin, "status",
                   lambda login, owner, cid, gen: {"ready": True, "login_state": "ready", "holder_verified": True})
        out = ob.holder_device("status", {}, "owner-a")
        self.assertTrue(out["ready"])
        self.assertEqual(ob.dispatch.sessions, {})


class OtherProvidersTest(Base):
    def test_other_sessions_refresh_as_before(self):
        ob = card()
        self.selected = {}
        self.fake_refresh(ob)
        ob.dispatch.sessions["codex"] = session(mode="subscription", method="chatgpt_device")
        ob.dispatch.sessions["codex"].generation = OTHER
        self.roster(ob)
        self.assertEqual([r[:3] for r in self.refreshed], [("codex", False, OTHER)])
        self.state.assert_not_called()

    def test_grok_api_selection_untouched(self):
        self.selected = {"grok": {"access_mode": "api", "access_method": "xai_api", "connection_id": CID}}
        ob = card()
        self.fake_refresh(ob)
        api = session(mode="api", method="xai_api")
        ob.dispatch.sessions["grok"] = api
        self.roster(ob)
        self.assertIs(ob.dispatch.sessions["grok"], api)
        self.assertEqual([r[:3] for r in self.refreshed], [("grok", False, CID)])
        self.state.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
