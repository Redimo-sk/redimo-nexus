#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""R6a.3: the Grok card creates a missing selection without any login; selection changes carry the expected CID.

Synthetic store: FakeDb emulates readiness_selection_change (check and write under one lock, the role of
owner_setup_lock). The procedure itself runs against MariaDB in test_readiness_selection_change.py.
The launcher with a real helper and synthetic CLI comes from test_nexus_bridge_launcher_login (no network)."""
import contextlib
import io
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
from test_nexus_bridge_launcher_login import CID, URL, MARKER, Fixture, wait_for  # noqa: E402
import agent_dispatch  # noqa: E402
import grok_holder_login as console  # noqa: E402
import onboarding  # noqa: E402
from owner_setup import SetupConflict  # noqa: E402

DEVICE = {"access_mode": "subscription", "access_method": "grok_device"}
OTHER = "aaaaaaaa-bbbb-4ccc-8ddd-0000000000ff"
SLOT = {"provider_key": "grok", "app_installed": True, "modes": ["subscription", "api"],
        "access": {"methods": [{"id": "grok_device", "nexus_mode": "subscription", "flow": "device", "app_installed": True},
                               {"id": "fixture_api", "nexus_mode": "api", "flow": "api_key", "app_installed": True}]}}
GROK = {"provider": "grok", "mode": "subscription", "access_method": "grok_device"}


class FakeDb:
    """One provider's durable selection; change() is readiness_selection_change."""

    def __init__(self, selected=None, bound=True):
        self.selected = dict(selected) if selected else None
        self.bound = bound
        self.setup_lock = threading.Lock()
        self.changes = []
        self.events = []
        self.binds = []
        self.bind_answer = "bound"  # a result string, or an exception to raise

    def bind(self, cur, cid):
        """owner_grok_bridge_bind: answers only for the still selected grok_device CID."""
        self.events.append(("bind", cur))
        self.binds.append(cid)
        if isinstance(self.bind_answer, Exception):
            raise self.bind_answer
        if not self.selected or self.selected["connection_id"] != cid:
            return "conflict"
        return self.bind_answer

    def rows(self, cur):
        return {"grok": dict(self.selected)} if self.selected else {}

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


class MySQLError(Exception):
    pass


class Store:
    driver = type("Driver", (), {"MySQLError": MySQLError})
    events = None  # a list to record cursor opening and closing

    def __init__(self):
        self.locks = {}

    @contextmanager
    def cursor(self):
        cur = object()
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


def card(db, socket_path="/nonexistent/login.sock"):
    ob = object.__new__(onboarding.Onboarding)
    ob.store = Store()
    ob.active = {}
    ob.lock = threading.Lock()
    ob.activity_lock = threading.Lock()
    ob.run_id = "fixture"
    ob.dispatch = agent_dispatch.AgentDispatch(ob.store)
    ob.holder_login = console.HolderLogin(socket_path)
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
        patch(onboarding, "catalogue", lambda cur, name: [SLOT])
        patch(onboarding, "application", lambda name, method=None: ("Grok", True, ["subscription", "api"]))
        patch(agent_dispatch.agent_readiness, "change_selection", self.db.change)
        patch(agent_dispatch.agent_readiness, "transition", side_effect=AssertionError("unconditional transition"))
        patch(onboarding.agent_readiness, "bridge_bind", self.db.bind)
        self.native = mock.Mock(**{"begin.side_effect": AssertionError("console login"),
                                   "status.side_effect": AssertionError("console status"),
                                   "disconnect.side_effect": AssertionError("console disconnect")})
        patch(onboarding, "SUBSCRIPTION_APPS", {"grok": self.native})
        self.api = mock.Mock()
        patch(onboarding, "API_APPS", {"grok": self.api})

    def tearDown(self):
        self.stack.close()

    def snapshot(self, ob):
        return (dict(self.db.selected) if self.db.selected else None, dict(ob.dispatch.sessions))


class NoSelectionTest(Base):
    def test_login_creates_exactly_one_selection_without_any_login(self):
        ob = card(self.db)
        with mock.patch.object(console, "_ask", side_effect=AssertionError("launcher")):
            result = ob.invoke(dict(GROK, action="login"), owner_session="owner-a")
        self.assertEqual(len(self.db.changes), 1)
        cid = self.db.selected["connection_id"]
        self.assertEqual(str(uuid.UUID(cid)), cid)
        self.assertEqual(self.db.changes, [("grok", "subscription", "grok_device", None, cid)])
        self.assertEqual(result, {"provider": "grok", "mode": "subscription", "ready": False, "login_state": "idle",
                                  "holder_verified": False, "connection_id": cid})
        self.assertEqual(ob.dispatch.sessions["grok"].generation, cid)
        self.assertFalse(ob.dispatch.sessions["grok"].confirmed_action)  # nothing signed in
        self.assertIsNone(ob.holder_login.attempt)

    def test_two_concurrent_logins_make_one_selection(self):
        ob = card(self.db)
        results, errors = [], []

        def click():
            try:
                results.append(ob.invoke(dict(GROK, action="login"), owner_session="owner-a"))
            except Exception as exc:  # the second click must stop before the launcher
                errors.append(exc)
        with mock.patch.object(console, "_ask", side_effect=AssertionError("unexpected launcher")) as launch:
            threads = [threading.Thread(target=click) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(len(self.db.changes), 1)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["connection_id"], self.db.selected["connection_id"])
        self.assertEqual([type(e) for e in errors], [SetupConflict])
        self.assertEqual(str(errors[0]), "agent_connection_changed")
        launch.assert_not_called()

    def test_two_concurrent_cards_make_one_selection(self):
        # Two console processes: separate in-memory locks; only the expected-CID change decides.
        first, second = card(self.db), card(self.db)
        outcomes = []

        def click(ob):
            try:
                outcomes.append(ob.holder_select({}))
            except SetupConflict as exc:
                outcomes.append(exc)
        with mock.patch.object(onboarding.Onboarding, "selection", lambda self, name: None):
            threads = [threading.Thread(target=click, args=(ob,)) for ob in (first, second)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(len(self.db.changes), 1)
        self.assertEqual(sorted(type(o).__name__ for o in outcomes), ["SetupConflict", "dict"])

    def test_status_is_harmless_and_writes_nothing(self):
        ob = card(self.db)
        with mock.patch.object(console, "_ask", side_effect=AssertionError("launcher")):
            state = ob.invoke(dict(GROK, action="status"), owner_session="owner-a")
        self.assertEqual(state, {"provider": "grok", "mode": "subscription", "ready": False, "login_state": "idle",
                                 "holder_verified": False})
        self.assertEqual(self.db.changes, [])
        self.assertEqual(ob.dispatch.sessions, {})

    def test_addressed_status_or_login_without_selection_conflicts(self):
        ob = card(self.db)
        for action in ("status", "login"):
            with self.subTest(action=action), self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
                ob.invoke(dict(GROK, action=action, connection_id=OTHER), owner_session="owner-a")
        self.assertEqual(self.db.changes, [])

    def test_without_personal_slot_nothing_is_offered(self):
        self.db.bound = False
        ob = card(self.db)
        with self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
            ob.invoke(dict(GROK, action="login"), owner_session="owner-a")
        self.assertIsNone(self.db.selected)
        self.assertEqual(ob.dispatch.sessions, {})


class SecondLoginTest(Base):
    def test_second_login_without_launcher_is_not_ready_and_makes_no_cid(self):
        ob = card(self.db)
        first = ob.invoke(dict(GROK, action="login"), owner_session="owner-a")
        before = self.snapshot(ob)
        with self.assertRaises(console.Unavailable):
            ob.invoke(dict(GROK, action="login", connection_id=first["connection_id"]), owner_session="owner-a")
        self.assertEqual(self.snapshot(ob), before)
        self.assertEqual(len(self.db.changes), 1)
        self.assertEqual(self.db.selected["connection_id"], first["connection_id"])

    def test_second_login_with_launcher_gives_the_challenge_for_the_same_cid(self):
        fx = Fixture()
        self.addCleanup(fx.close)
        fx.scenario(url=URL)
        ob = card(self.db, str(fx.sock))
        with mock.patch.object(agent_dispatch, "uuid4", lambda: uuid.UUID(CID)):
            first = ob.invoke(dict(GROK, action="login"), owner_session="owner-a")
        self.assertEqual(first["connection_id"], CID)
        self.assertEqual(fx.lines("calls").count("login"), 0)
        before = self.snapshot(ob)
        second = ob.invoke(dict(GROK, action="login", connection_id=first["connection_id"]), owner_session="owner-a")
        self.assertEqual((second["login_state"], second["url"], second["code"], second["connection_id"]),
                         ("pending", URL, MARKER, CID))
        self.assertEqual(self.snapshot(ob), before)
        self.assertEqual(len(self.db.changes), 1)
        ob.holder_login.cancel()


class ExistingSelectionTest(Base):
    selected = dict(DEVICE, connection_id=CID)

    def test_existing_selection_stays_byte_for_byte(self):
        ob = card(self.db)
        ob.dispatch.sessions["grok"] = agent_dispatch.Session("subscription", "grok_device", "generation-1", True)
        before = self.snapshot(ob)
        for action in ("status", "login"):
            with self.subTest(action=action), self.assertRaises(console.Unavailable):
                ob.invoke(dict(GROK, action=action, connection_id=CID), owner_session="owner-a")  # no launcher here
        self.assertEqual(self.snapshot(ob), before)
        self.assertEqual(ob.dispatch.sessions["grok"].generation, "generation-1")
        self.assertEqual(self.db.changes, [])


class OtherGrokMethodTest(Base):
    selected = {"access_mode": "api", "access_method": "fixture_api", "connection_id": CID}

    def test_other_method_conflicts_and_nothing_changes(self):
        ob = card(self.db)
        before = self.snapshot(ob)
        for action in ("status", "login", "disconnect"):
            with self.subTest(action=action), self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
                ob.invoke(dict(GROK, action=action), owner_session="owner-a")
        self.assertEqual(self.snapshot(ob), before)
        self.assertEqual(self.db.changes, [])


class PendingReloadTest(Base):
    """DOPLNOK 2A: status during pending returns the code only to the owner session that started it."""
    selected = dict(DEVICE, connection_id=CID)

    def test_reload_in_the_same_session_shows_the_same_code(self):
        fx = Fixture()
        self.addCleanup(fx.close)
        fx.scenario(url=URL)
        ob = card(self.db, str(fx.sock))
        first = ob.invoke(dict(GROK, action="login", connection_id=CID), owner_session="owner-a")
        again = ob.invoke(dict(GROK, action="status"), owner_session="owner-a")
        self.assertEqual((again["login_state"], again["url"], again["code"]), ("pending", first["url"], first["code"]))
        self.assertLessEqual(again["expires_in"], first["expires_in"])
        other = ob.invoke(dict(GROK, action="status"), owner_session="owner-b")
        self.assertEqual(other["login_state"], "pending")
        self.assertFalse({"url", "code", "expires_in"} & set(other))
        self.assertEqual(fx.lines("calls").count("login"), 1)
        ob.holder_login.cancel()


class GrokDisconnectTest(Base):
    """DOPLNOK 2B: "Odpojiť účet" for grok_device ends the attempt and uses the expected-CID change."""
    selected = dict(DEVICE, connection_id=CID)

    def test_own_selection_is_removed_after_the_attempt_ends(self):
        ob = card(self.db)
        ob.holder_login.cancel = mock.Mock(wraps=ob.holder_login.cancel)
        result = ob.invoke(dict(GROK, action="disconnect", connection_id=CID), owner_session="owner-a")
        self.assertEqual(result, {"ready": False, "provider": "grok", "mode": "subscription"})
        ob.holder_login.cancel.assert_called_once_with(CID)
        self.assertIsNone(self.db.selected)
        self.assertEqual(self.db.changes, [("grok", "subscription", "grok_device", CID, None)])
        self.native.disconnect.assert_not_called()

    def test_attempt_ends_only_after_the_change_succeeded(self):
        """R7 F2: the selection change runs first; when it fails, the running attempt stays."""
        ob = card(self.db)
        order = []
        ob.holder_login.cancel = mock.Mock(side_effect=lambda cid=None: order.append(("cancel", cid)))
        real = ob.dispatch.begin_action

        def failing(*args, **kw):
            order.append(("change", kw.get("expected")))
            raise SetupConflict("agent_connection_changed")
        with mock.patch.object(ob.dispatch, "begin_action", failing):
            with self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
                ob.invoke(dict(GROK, action="disconnect", connection_id=CID), owner_session="owner-a")
        self.assertEqual(order, [("change", CID)])
        ob.holder_login.cancel.assert_not_called()
        order.clear()
        with mock.patch.object(ob.dispatch, "begin_action",
                               lambda *a, **kw: order.append(("change", kw.get("expected"))) or real(*a, **kw)):
            ob.invoke(dict(GROK, action="disconnect", connection_id=CID), owner_session="owner-a")
        self.assertEqual(order, [("change", CID), ("cancel", CID)])

    def test_cancel_with_a_cid_ends_only_that_attempt(self):
        login = console.HolderLogin("/nonexistent")
        closed = []
        attempt = mock.Mock(cid=OTHER)
        attempt.close = lambda: closed.append(OTHER)
        login.attempt = attempt
        login.cancel(CID)
        self.assertIs(login.attempt, attempt)
        self.assertEqual(closed, [])
        login.cancel(OTHER)
        self.assertIsNone(login.attempt)
        self.assertEqual(closed, [OTHER])
        login.attempt = attempt
        login.cancel()
        self.assertIsNone(login.attempt)

    def test_foreign_selection_is_untouched(self):
        ob = card(self.db)
        ob.holder_login.cancel = mock.Mock()
        before = self.snapshot(ob)
        with self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
            ob.invoke(dict(GROK, action="disconnect", connection_id=OTHER), owner_session="owner-a")
        self.assertEqual(self.snapshot(ob), before)
        self.assertEqual(self.db.changes, [])
        ob.holder_login.cancel.assert_not_called()

    def test_selection_moved_between_read_and_change_is_untouched(self):
        ob = card(self.db)
        moved = dict(DEVICE, connection_id=OTHER)
        reads = iter([dict(DEVICE, connection_id=CID)])
        with mock.patch.object(onboarding.Onboarding, "selection", lambda self, name: next(reads)):
            self.db.selected = moved  # changed elsewhere after the card read it
            with self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
                ob.invoke(dict(GROK, action="disconnect", connection_id=CID), owner_session="owner-a")
        self.assertEqual(self.db.selected, moved)
        self.assertEqual(self.db.changes, [])


class ExpectedTransitionTest(Base):
    """DOPLNOK 1: the ordinary card (an API key method here) selects and disconnects with the expected CID."""
    selected = dict(DEVICE, connection_id=CID)
    API = {"provider": "grok", "mode": "api", "access_method": "fixture_api"}

    def connect(self, ob):
        return ob.invoke(dict(self.API, action="connect", api_consent=True, credential="fixture", model="m"))

    def test_matching_original_cid_changes(self):
        ob = card(self.db)
        with mock.patch.object(ob, "ready", lambda *a: False):
            self.connect(ob)
        self.assertEqual(self.db.changes[0][3], CID)
        self.assertEqual(self.db.selected["access_method"], "fixture_api")
        self.api.connect.assert_called_once()

    def test_mismatching_original_cid_conflicts_and_changes_nothing(self):
        ob = card(self.db)
        before = self.snapshot(ob)
        with mock.patch.object(onboarding.Onboarding, "selection", lambda self, name: dict(DEVICE, connection_id=OTHER)):
            with self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
                self.connect(ob)
        self.assertEqual(self.snapshot(ob), before)
        self.assertEqual(self.db.changes, [])
        self.api.connect.assert_not_called()

    def test_concurrent_changes_one_passes_one_conflicts(self):
        dispatches = [agent_dispatch.AgentDispatch(Store()) for _ in range(2)]
        outcomes = []

        def change(dispatch):
            try:
                outcomes.append(dispatch.transition("grok", "api", "fixture_api", CID).generation)
            except SetupConflict as exc:
                outcomes.append(exc)
        threads = [threading.Thread(target=change, args=(d,)) for d in dispatches]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(self.db.changes), 1)
        self.assertEqual(sorted(type(o).__name__ for o in outcomes), ["SetupConflict", "str"])
        self.assertIn(self.db.selected["connection_id"], outcomes)

    def test_disconnect_of_a_foreign_cid_changes_nothing(self):
        ob = card(self.db)
        before = self.snapshot(ob)
        with self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
            ob.invoke(dict(self.API, action="disconnect", connection_id=OTHER))
        self.assertEqual(self.snapshot(ob), before)
        self.assertEqual(self.db.changes, [])
        self.api.disconnect.assert_not_called()
        with self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
            ob.dispatch.begin_action("grok", "api", "fixture_api", "disconnect", OTHER)
        self.assertEqual(self.snapshot(ob), before)

    def test_disconnect_of_the_own_cid_removes_it(self):
        ob = card(self.db)
        with mock.patch.object(ob, "ready", lambda *a: False):
            ob.invoke(dict(self.API, action="disconnect", connection_id=CID))
        self.assertIsNone(self.db.selected)
        self.assertEqual(self.db.changes, [("grok", "api", "fixture_api", CID, None)])


class BridgeBindTest(Base):
    """R2-P132: every grok_device login binds the selected CID to the bridge holder (owner_grok_bridge_bind)."""

    def login(self, ob, **extra):
        return ob.invoke(dict(GROK, action="login", **extra), owner_session="owner-a")

    def no_launcher(self):
        return mock.patch.object(console, "_ask", side_effect=AssertionError("launcher"))

    def test_bind_after_the_selection_is_created(self):
        ob = card(self.db)
        with self.no_launcher():
            result = self.login(ob)
        cid = self.db.selected["connection_id"]
        self.assertEqual(self.db.binds, [cid])
        self.assertEqual(result, dict(onboarding.HOLDER_NOT_READY, connection_id=cid))

    def test_order_selection_committed_then_bind_in_its_own_cursor(self):
        ob = card(self.db)
        ob.store.events = self.db.events
        held = []
        real = self.db.bind

        def bind(cur, cid):
            held.append((ob.lock.locked(), ob.store.locks["grok"].locked()))
            return real(cur, cid)
        with self.no_launcher(), mock.patch.object(onboarding.agent_readiness, "bridge_bind", bind):
            self.login(ob)
        kinds = [kind for kind, _ in self.db.events]
        change_cur = next(cur for kind, cur in self.db.events if kind == "change")
        bind_cur = next(cur for kind, cur in self.db.events if kind == "bind")
        self.assertIsNot(change_cur, bind_cur)
        self.assertLess(self.db.events.index(("close", change_cur)), self.db.events.index(("open", bind_cur)))
        self.assertLess(kinds.index("change"), kinds.index("bind"))
        self.assertEqual(held, [(True, True)])

    def test_conflict_is_409_and_no_launcher(self):
        self.db.bind_answer = "conflict"
        ob = card(self.db)
        with self.no_launcher(), self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
            self.login(ob)
        self.assertEqual(len(self.db.binds), 1)

    def test_older_schema_without_the_procedure_behaves_as_before(self):
        self.db.bind_answer = MySQLError(1305, "PROCEDURE nexus.owner_grok_bridge_bind does not exist")
        ob = card(self.db)
        with self.no_launcher():
            result = self.login(ob)
        cid = self.db.selected["connection_id"]
        self.assertEqual(result, dict(onboarding.HOLDER_NOT_READY, connection_id=cid))
        with self.assertRaises(console.Unavailable):  # R6a.2 with an unreachable launcher, as today
            self.login(ob, connection_id=cid)
        self.assertEqual(self.db.binds, [cid, cid])
        self.assertEqual(len(self.db.changes), 1)

    def test_other_database_error_is_502(self):
        for err in (MySQLError(1644, "login_bound_to_another_agent"), MySQLError(2013, "lost")):
            with self.subTest(err=err.args[0]):
                self.db.selected, self.db.binds, self.db.changes = None, [], []
                self.db.bind_answer = err
                ob = card(self.db)
                with self.no_launcher(), self.assertRaises(console.Unavailable):
                    self.login(ob)
                self.assertEqual(len(self.db.binds), 1)


class BridgeBindExistingTest(Base):
    selected = dict(DEVICE, connection_id=CID)

    def login(self, ob, **extra):
        extra.setdefault("connection_id", CID)
        return ob.invoke(dict(GROK, action="login", **extra), owner_session="owner-a")

    def test_bind_before_the_login_of_an_existing_selection(self):
        fx = Fixture()
        self.addCleanup(fx.close)
        fx.scenario(url=URL)
        ob = card(self.db, str(fx.sock))
        asked = []
        real = self.db.bind

        def bind(cur, cid):
            asked.append(("bind", fx.lines("calls").count("login")))
            return real(cur, cid)
        with mock.patch.object(onboarding.agent_readiness, "bridge_bind", bind):
            result = self.login(ob, connection_id=CID)
        self.assertEqual(asked, [("bind", 0)])
        self.assertEqual(self.db.binds, [CID])
        self.assertEqual((result["login_state"], result["connection_id"]), ("pending", CID))
        self.assertEqual(fx.lines("calls").count("login"), 1)
        self.assertEqual(self.db.changes, [])
        ob.holder_login.cancel()

    def test_existing_bridge_skips_the_bind_and_logs_the_code(self):
        # R6a-CX poistka: Grok already has a bridge thread (VM 119: pinned in its project thread).
        ob = card(self.db)
        ob.store.grok_bridge_threads = lambda cur: {3}
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(console.Unavailable):  # login as before
            self.login(ob)
        self.assertEqual(self.db.binds, [])
        self.assertIn("holder_select: grok_bind_skipped bridge_present", err.getvalue())
        self.assertEqual(self.db.changes, [])

    def test_empty_bridge_still_binds(self):
        ob = card(self.db)
        ob.store.grok_bridge_threads = lambda cur: set()
        with self.assertRaises(console.Unavailable):
            self.login(ob)
        self.assertEqual(self.db.binds, [CID])

    def test_failed_check_binds_nothing_and_the_next_sign_in_binds(self):
        # R7 N2 (R6c): fail-closed; a transient read error never loses the binding for good.
        ob = card(self.db)
        ob.store.grok_bridge_threads = mock.Mock(side_effect=MySQLError(2013, "lost"))
        err = io.StringIO()
        with contextlib.redirect_stderr(err), \
                mock.patch.object(console, "_ask", side_effect=AssertionError("launcher")), \
                self.assertRaisesRegex(console.Unavailable, "grok_holder_unavailable"):
            self.login(ob)
        self.assertEqual(self.db.binds, [])
        self.assertIn("holder_select: grok_bind_skipped bridge_unknown", err.getvalue())
        self.assertEqual(self.db.changes, [])
        ob.store.grok_bridge_threads = lambda cur: set()  # the database answers again
        with self.assertRaises(console.Unavailable):  # bound, then R6a.2 without a launcher
            self.login(ob)
        self.assertEqual(self.db.binds, [CID])

    def test_repeated_bind_on_every_login(self):
        ob = card(self.db)
        before = self.snapshot(ob)
        for _ in range(3):
            with self.assertRaises(console.Unavailable):  # bound, then R6a.2 without a launcher
                self.login(ob)
        self.assertEqual(self.db.binds, [CID] * 3)
        self.assertEqual(self.snapshot(ob), before)
        self.assertEqual(self.db.changes, [])

    def test_conflict_is_409_and_no_launcher(self):
        self.db.bind_answer = "conflict"
        ob = card(self.db)
        with mock.patch.object(console, "_ask", side_effect=AssertionError("launcher")), \
                self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
            self.login(ob)
        self.assertEqual(self.db.binds, [CID])
        self.assertIsNone(ob.holder_login.attempt)

    def test_holder_or_thread_missing_is_idle_with_the_cid_and_no_launcher(self):
        for answer in ("holder_missing", "thread_missing"):
            with self.subTest(answer=answer):
                self.db.bind_answer, self.db.binds = answer, []
                ob = card(self.db)
                with mock.patch.object(console, "_ask", side_effect=AssertionError("launcher")):
                    result = self.login(ob)
                self.assertEqual(result, {"provider": "grok", "mode": "subscription", "ready": False,
                                          "login_state": "idle", "holder_verified": False, "connection_id": CID})
                self.assertEqual(self.db.binds, [CID])
                self.assertIsNone(ob.holder_login.attempt)
                self.assertEqual(self.db.changes, [])

    def test_other_database_error_is_502_and_no_launcher(self):
        self.db.bind_answer = MySQLError(1213, "deadlock")
        ob = card(self.db)
        with mock.patch.object(console, "_ask", side_effect=AssertionError("launcher")), \
                self.assertRaisesRegex(console.Unavailable, "grok_holder_unavailable"):
            self.login(ob)

    def test_addressed_foreign_cid_conflicts_without_bind(self):
        ob = card(self.db)
        with self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
            self.login(ob, connection_id=OTHER)
        self.assertEqual(self.db.binds, [])

    def test_disconnect_and_status_do_not_bind(self):
        ob = card(self.db)
        ob.holder_login.cancel = mock.Mock()
        with self.assertRaises(console.Unavailable):
            ob.invoke(dict(GROK, action="status"), owner_session="owner-a")
        ob.invoke(dict(GROK, action="disconnect", connection_id=CID), owner_session="owner-a")
        self.assertIsNone(self.db.selected)
        self.assertEqual(self.db.binds, [])


class CardSourceTest(unittest.TestCase):
    def test_card_uses_existing_texts_and_no_disconnect_while_grok_pending(self):
        source = (TOOLS.parent / "foundation" / "onboarding.js").read_text(encoding="utf-8")
        self.assertIn("(device && state==='pending' && !challenge && method.id!=='grok_device')", source)
        self.assertIn("if (!auth.url || !auth.code) { await refresh(auth); return; }", source)
        self.assertIn("challenge=challengeBlock(session);", source)
        self.assertIn("idle:'Poskytovateľ čaká na pripojenie.',", source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
