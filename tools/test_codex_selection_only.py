#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""R6a.3c: the Codex card (chatgpt_device) creates a missing selection without any login.

Synthetic store: FakeDb emulates readiness_selection_change (check and write under one lock, the role of
owner_setup_lock) and owner_codex_readiness (removes only readiness_selected with exactly that CID).
Both procedures run against MariaDB in test_readiness_selection_change.py (--codex part included).
No network, no CLI, no terminal: codex_adapter, subprocess and the enrollment route fail the test if touched.
R6a-CX: with a selection, login and status go to the holder login socket; here no launcher listens on it
(status: idle, login: provider unavailable). The launcher path itself is in test_codex_holder_login.py."""
import contextlib
import io
import subprocess
import sys
import threading
import time
import unittest
import uuid
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(TOOLS.parent / "foundation"))
import agent_dispatch  # noqa: E402
import codex_enrollment  # noqa: E402
import grok_holder_login  # noqa: E402
import onboarding  # noqa: E402
from owner_setup import SetupConflict  # noqa: E402

CID = "aaaaaaaa-bbbb-4ccc-8ddd-000000000001"
OTHER = "aaaaaaaa-bbbb-4ccc-8ddd-0000000000ff"
DEVICE = {"access_mode": "subscription", "access_method": "chatgpt_device"}
SLOT = {"provider_key": "codex", "app_installed": True, "modes": ["subscription", "api"],
        "access": {"methods": [{"id": "chatgpt_device", "nexus_mode": "subscription", "flow": "device", "app_installed": True},
                               {"id": "fixture_api", "nexus_mode": "api", "flow": "api_key", "app_installed": True}]}}
CODEX = {"provider": "codex", "mode": "subscription", "access_method": "chatgpt_device"}
PROFILE = {"provider": "codex", "mode": "subscription", "ready": False, "native_status": "unverified",
           "login_state": "personal_profile_required", "profile_endpoint": "/codex-profile"}
IDLE = {"provider": "codex", "mode": "subscription", "ready": False, "login_state": "idle", "holder_verified": False}
OWNER = "owner-a"
NO_LAUNCHER = "/nonexistent/redimo-nexus-test/login.sock"


class FakeDb:
    """The Codex selection; change() is readiness_selection_change, revoke() is owner_codex_readiness('revoke')."""

    def __init__(self, selected=None, bound=True):
        self.selected = dict(selected) if selected else None
        self.bound = bound
        self.setup_lock = threading.Lock()
        self.changes = []
        self.revokes = []
        self.events = []
        self.binds = []
        self.bind_answer = "bound"  # a result string, or an exception to raise

    def bind(self, cur, cid, provider="grok"):
        """owner_codex_bridge_bind: answers only for the still selected chatgpt_device CID."""
        if provider != "codex":
            raise AssertionError("bridge bind for " + provider)
        self.events.append(("bind", cur))
        self.binds.append(cid)
        if isinstance(self.bind_answer, Exception):
            raise self.bind_answer
        if not self.selected or self.selected != dict(DEVICE, connection_id=cid):
            return "conflict"
        return self.bind_answer

    def rows(self, cur):
        return {"codex": dict(self.selected)} if self.selected else {}

    def change(self, cur, provider, mode, method, expected, cid):
        self.events.append(("change", cur))
        with self.setup_lock:
            current = self.selected["connection_id"] if self.selected else None
            if current != expected:
                return None
            time.sleep(0.05)  # widen any race window
            self.changes.append((provider, mode, method, expected, cid))
            if not self.bound and cid is not None:
                return False
            self.selected = None if cid is None else {"access_mode": mode, "access_method": method, "connection_id": cid}
            return cid is not None

    def revoke(self, op, cid):
        with self.setup_lock:
            self.revokes.append((op, cid))
            if not self.selected or self.selected != dict(DEVICE, connection_id=cid):
                return {"changed": 0}
            if op == "revoke":
                self.selected = None
            return {"changed": 1}


class Cursor:
    def __init__(self, db):
        self.db, self.result = db, None

    def execute(self, query, args=()):
        if query != "CALL owner_codex_readiness(%s,%s)":
            raise AssertionError("unexpected SQL: " + query)
        self.result = self.db.revoke(*args)

    def fetchone(self):
        return self.result


class MySQLError(Exception):
    pass


class Store:
    driver = type("Driver", (), {"MySQLError": MySQLError})
    events = None  # a list to record cursor opening and closing

    def __init__(self, db):
        self.db = db
        self.locks = {}

    @contextmanager
    def cursor(self):
        cur = Cursor(self.db)
        if self.events is not None:
            self.events.append(("open", cur))
        try:
            yield cur
        finally:
            if self.events is not None:
                self.events.append(("close", cur))

    @contextmanager
    def provider_lock(self, name, optional=False):
        lock = self.locks.setdefault(name, threading.Lock())
        if not lock.acquire(blocking=False):
            raise SetupConflict("agent_busy")
        try:
            yield True
        finally:
            lock.release()


class Forbidden:
    """Any use of the native Codex adapter fails the test."""

    def __getattr__(self, name):
        raise AssertionError("codex_adapter." + name)


def card(db):
    ob = object.__new__(onboarding.Onboarding)
    ob.store = Store(db)
    ob.active = {}
    ob.lock = threading.Lock()
    ob.activity_lock = threading.Lock()
    ob.run_id = "fixture"
    ob.dispatch = agent_dispatch.AgentDispatch(ob.store)
    ob.codex_holder_login = grok_holder_login.HolderLogin(NO_LAUNCHER, provider="codex")
    return ob


class Base(unittest.TestCase):
    selected = None

    def setUp(self):
        self.db = FakeDb(self.selected)
        self.stack = contextlib.ExitStack()
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        patch = lambda *a, **k: self.stack.enter_context(mock.patch.object(*a, **k))  # noqa: E731
        patch(onboarding, "require_active_owner", lambda cur: None)
        patch(agent_dispatch, "require_active_owner", lambda cur: None)
        patch(onboarding, "selected_local_connections", self.db.rows)
        patch(agent_dispatch, "selected_local_connections", self.db.rows)
        patch(onboarding, "catalogue", lambda cur, name: [SLOT])
        patch(onboarding, "application", lambda name, method=None: ("Codex", True, ["subscription", "api"]))
        patch(agent_dispatch.agent_readiness, "change_selection", self.db.change)
        patch(agent_dispatch.agent_readiness, "transition", side_effect=AssertionError("unconditional transition"))
        patch(onboarding.agent_readiness, "bridge_bind", self.db.bind)
        patch(onboarding, "codex_adapter", Forbidden())
        patch(onboarding, "SUBSCRIPTION_APPS", {})
        patch(onboarding, "API_APPS", {})
        for name in ("Popen", "run", "call", "check_call", "check_output"):
            patch(subprocess, name, side_effect=AssertionError("process " + name))
        patch(codex_enrollment, "route", side_effect=AssertionError("/codex-profile enrollment"))

    def tearDown(self):
        self.stack.close()

    def snapshot(self, ob):
        return (dict(self.db.selected) if self.db.selected else None, dict(ob.dispatch.sessions))


class NoSelectionTest(Base):
    def test_login_creates_exactly_one_selection_without_any_login(self):
        ob = card(self.db)
        result = ob.invoke(dict(CODEX, action="login"))
        self.assertEqual(len(self.db.changes), 1)
        cid = self.db.selected["connection_id"]
        self.assertEqual(str(uuid.UUID(cid)), cid)
        self.assertEqual(self.db.changes, [("codex", "subscription", "chatgpt_device", None, cid)])
        self.assertEqual(result, dict(PROFILE, connection_id=cid))
        self.assertEqual(ob.dispatch.sessions["codex"].generation, cid)
        self.assertFalse(ob.dispatch.sessions["codex"].confirmed_action)  # nothing signed in
        self.assertEqual(self.db.revokes, [])

    def test_second_login_makes_no_further_cid(self):
        ob = card(self.db)
        first = ob.invoke(dict(CODEX, action="login"), owner_session=OWNER)
        before = self.snapshot(ob)
        # R6a-CX: with the selection the second login goes to the launcher (none here); no CID either way.
        with self.assertRaises(grok_holder_login.Unavailable):
            ob.invoke(dict(CODEX, action="login", connection_id=first["connection_id"]), owner_session=OWNER)
        self.assertEqual(self.snapshot(ob), before)
        self.assertEqual(len(self.db.changes), 1)

    def test_two_concurrent_logins_make_one_selection(self):
        ob = card(self.db)
        results, errors = [], []

        def click():
            try:
                results.append(ob.invoke(dict(CODEX, action="login"), owner_session=OWNER))
            except (SetupConflict, grok_holder_login.Unavailable) as exc:
                errors.append(exc)
        threads = [threading.Thread(target=click) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(self.db.changes), 1)
        cid = self.db.selected["connection_id"]
        self.assertEqual({r["connection_id"] for r in results}, {cid})
        self.assertEqual(len(results) + len(errors), 2)

    def test_two_concurrent_cards_make_one_selection(self):
        # Two console processes: separate in-memory locks; only the expected-CID change decides.
        first, second = card(self.db), card(self.db)
        outcomes = []

        def click(ob):
            try:
                outcomes.append(ob.codex_select())
            except SetupConflict as exc:
                outcomes.append(exc)
        with mock.patch.object(onboarding.Onboarding, "selection", lambda self, name: None):
            threads = [threading.Thread(target=click, args=(ob,)) for ob in (first, second)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(len(self.db.changes), 1)
        self.assertEqual(sorted(type(o).__name__ for o in outcomes), ["SetupConflict", "str"])
        self.assertIn(self.db.selected["connection_id"], outcomes)

    def test_status_writes_nothing_and_answers_as_before(self):
        ob = card(self.db)
        self.assertEqual(ob.invoke(dict(CODEX, action="status")), PROFILE)
        self.assertEqual(self.db.changes, [])
        self.assertIsNone(self.db.selected)
        self.assertEqual(ob.dispatch.sessions, {})

    def test_status_after_login_names_the_selection(self):
        ob = card(self.db)
        cid = ob.invoke(dict(CODEX, action="login"))["connection_id"]
        # R6a-CX: the holder profile state through the launcher; a launcher not ready is idle, not an error.
        self.assertEqual(ob.invoke(dict(CODEX, action="status"), owner_session=OWNER), dict(IDLE, connection_id=cid))
        self.assertEqual(len(self.db.changes), 1)

    def test_plain_disconnect_writes_nothing(self):
        ob = card(self.db)
        with self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
            ob.invoke(dict(CODEX, action="disconnect"))
        self.assertEqual((self.db.changes, self.db.revokes, ob.dispatch.sessions), ([], [], {}))

    def test_without_personal_slot_nothing_is_offered(self):
        self.db.bound = False
        ob = card(self.db)
        with self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
            ob.invoke(dict(CODEX, action="login"))
        self.assertIsNone(self.db.selected)
        self.assertEqual(ob.dispatch.sessions, {})

    def test_selection_made_elsewhere_in_the_meantime_conflicts(self):
        ob = card(self.db)
        moved = dict(DEVICE, connection_id=OTHER)
        with mock.patch.object(onboarding.Onboarding, "selection", lambda self, name: None):
            self.db.selected = moved  # selected by another console after this one read "nothing"
            with self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
                ob.invoke(dict(CODEX, action="login"))
        self.assertEqual(self.db.selected, moved)
        self.assertEqual((self.db.changes, ob.dispatch.sessions), ([], {}))


class ExistingSelectionTest(Base):
    selected = dict(DEVICE, connection_id=CID)

    def test_existing_selection_stays_the_same(self):
        ob = card(self.db)
        ob.dispatch.sessions["codex"] = agent_dispatch.Session("subscription", "chatgpt_device", CID, True)
        before = self.snapshot(ob)
        self.assertEqual(ob.invoke(dict(CODEX, action="status"), owner_session=OWNER), dict(IDLE, connection_id=CID))
        with self.assertRaises(grok_holder_login.Unavailable):  # R6a-CX: holder login, no launcher here
            ob.invoke(dict(CODEX, action="login", connection_id=CID), owner_session=OWNER)
        self.assertEqual(self.snapshot(ob), before)
        self.assertIs(ob.dispatch.sessions["codex"], before[1]["codex"])
        self.assertEqual((self.db.changes, self.db.revokes), ([], []))

    def test_disconnect_of_a_foreign_cid_changes_nothing(self):
        ob = card(self.db)
        before = self.snapshot(ob)
        with self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
            ob.invoke(dict(CODEX, action="disconnect", connection_id=OTHER))
        self.assertEqual(self.snapshot(ob), before)
        self.assertEqual((self.db.changes, self.db.revokes), ([], []))

    def test_selection_moved_before_the_procedure_changes_nothing(self):
        # The Python pre-check passes; the procedure re-checks the CID under owner_setup_lock and refuses.
        ob = card(self.db)
        moved = dict(DEVICE, connection_id=OTHER)
        reads = iter([{"codex": dict(DEVICE, connection_id=CID)}])
        with mock.patch.object(agent_dispatch, "selected_local_connections", lambda cur: next(reads)):
            self.db.selected = moved
            with self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
                ob.invoke(dict(CODEX, action="disconnect", connection_id=CID))
        self.assertEqual(self.db.selected, moved)
        self.assertEqual(self.db.revokes, [("revoke", CID)])
        self.assertEqual(self.db.changes, [])

    def test_disconnect_of_the_own_cid_removes_it(self):
        ob = card(self.db)
        ob.dispatch.sessions["codex"] = agent_dispatch.Session("subscription", "chatgpt_device", CID, True)
        result = ob.invoke(dict(CODEX, action="disconnect", connection_id=CID))
        self.assertEqual(result, {"provider": "codex", "ready": False, "removed": True})
        self.assertIsNone(self.db.selected)
        self.assertEqual(self.db.revokes, [("revoke", CID)])
        self.assertEqual((self.db.changes, ob.dispatch.sessions), ([], {}))

    def order(self, ob):
        """R7 F2 for Codex: records the revoke and the attempt's end in order."""
        calls = []
        real = ob.dispatch.revoke_local
        ob.codex_holder_login.cancel = mock.Mock(side_effect=lambda cid=None: calls.append(("cancel", cid)))

        def revoke(*args, **kw):
            calls.append(("revoke", args[3]))
            return real(*args, **kw)
        return calls, mock.patch.object(ob.dispatch, "revoke_local", revoke)

    def test_disconnect_ends_the_attempt_only_after_the_revoke(self):
        for data in (dict(CODEX, action="disconnect", connection_id=CID), dict(CODEX, action="disconnect")):
            with self.subTest(addressed="connection_id" in data):
                self.db.selected = dict(DEVICE, connection_id=CID)
                self.db.revokes.clear()
                ob = card(self.db)
                calls, patched = self.order(ob)
                with patched:
                    if "connection_id" in data:
                        ob.invoke(data, owner_session=OWNER)
                        self.assertEqual(calls, [("revoke", CID), ("cancel", CID)])
                    else:
                        with self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
                            ob.invoke(data, owner_session=OWNER)
                        self.assertEqual(calls, [])
                        self.assertEqual(self.db.selected["connection_id"], CID)

    def test_failed_or_refused_revoke_keeps_the_attempt(self):
        ob = card(self.db)
        calls, patched = self.order(ob)
        moved = dict(DEVICE, connection_id=OTHER)
        reads = iter([{"codex": dict(DEVICE, connection_id=CID)}])
        with patched, mock.patch.object(agent_dispatch, "selected_local_connections", lambda cur: next(reads)):
            self.db.selected = moved
            with self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
                ob.invoke(dict(CODEX, action="disconnect", connection_id=CID))
        self.assertEqual(calls, [("revoke", CID)])
        ob = card(self.db)
        ob.codex_holder_login.cancel = mock.Mock()
        with mock.patch.object(ob.dispatch, "revoke_local", side_effect=RuntimeError("codex_readiness_identity_unverified")):
            with self.assertRaises(RuntimeError):
                ob.invoke(dict(CODEX, action="disconnect", connection_id=OTHER))
        ob.codex_holder_login.cancel.assert_not_called()

    def test_successful_revoke_ends_only_the_attempt_of_that_cid(self):
        """With the real HolderLogin: an attempt for another CID stays, the attempt of the revoked CID ends."""
        for attempt_cid, ends in ((OTHER, False), (CID, True)):
            with self.subTest(attempt=attempt_cid):
                self.db.selected = dict(DEVICE, connection_id=CID)
                self.db.revokes.clear()
                ob = card(self.db)
                closed = []
                attempt = mock.Mock(cid=attempt_cid, result=None)
                attempt.close = lambda: closed.append(attempt_cid)
                ob.codex_holder_login.attempt = attempt
                result = ob.invoke(dict(CODEX, action="disconnect", connection_id=CID), owner_session=OWNER)
                self.assertTrue(result["removed"])
                self.assertEqual(self.db.revokes, [("revoke", CID)])
                self.assertEqual(closed, [attempt_cid] if ends else [])
                if ends:
                    self.assertIsNone(ob.codex_holder_login.attempt)
                else:
                    self.assertIs(ob.codex_holder_login.attempt, attempt)


class OtherCodexMethodTest(Base):
    selected = {"access_mode": "api", "access_method": "fixture_api", "connection_id": CID}

    def test_login_with_another_method_selected_conflicts(self):
        ob = card(self.db)
        before = self.snapshot(ob)
        with self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
            ob.invoke(dict(CODEX, action="login"), owner_session=OWNER)
        self.assertEqual(self.snapshot(ob), before)
        self.assertEqual((self.db.changes, self.db.revokes), ([], []))

    def test_status_with_another_method_names_no_connection(self):
        ob = card(self.db)
        self.assertEqual(ob.invoke(dict(CODEX, action="status")), PROFILE)
        self.assertEqual(self.db.changes, [])

    def test_disconnect_of_its_cid_through_the_device_route_changes_nothing(self):
        ob = card(self.db)
        before = self.snapshot(ob)
        with self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
            ob.invoke(dict(CODEX, action="disconnect", connection_id=CID))
        self.assertEqual(self.snapshot(ob), before)
        self.assertEqual((self.db.changes, self.db.revokes), ([], []))


if __name__ == "__main__":
    unittest.main(verbosity=2)
