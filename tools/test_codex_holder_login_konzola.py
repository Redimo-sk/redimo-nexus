#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""R6a-CX: the Codex card (chatgpt_device) signs the holder's persistent profile in through login.sock.

Codex is not in nexus_bridge_launcher.py yet, so the launcher here is a fake: a Unix socket server in this test
that speaks exactly the login.sock protocol (one {op, connection} line; 'stav' -> {stav, dovod};
'login' -> {url, code, seconds}, then {stav, dovod} on the same connection; EOF from the console cancels).
No network, no CLI, no account, no secret. The card runs through Onboarding.invoke with the synthetic store of
test_codex_selection_only (codex_adapter, subprocess and /codex-profile enrollment fail the test if touched).
"""
import contextlib
import io
import json
import logging
import select
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path

import sys
TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(TOOLS.parent / "foundation"))
import test_codex_selection_only as base  # noqa: E402
import codex_adapter  # noqa: E402
import grok_holder_login as console  # noqa: E402
import onboarding  # noqa: E402
from owner_setup import SetupConflict  # noqa: E402

CID, OTHER, CODEX, DEVICE = base.CID, base.OTHER, base.CODEX, base.DEVICE
URL = "https://auth.openai.com/codex/device"
MARKER = "CDX7-Q2ZM"


def wait_for(check, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.02)
    return bool(check())


class FakeLauncher:
    """login.sock for one configured connection (CID), Codex challenge; records requests and cancellations."""

    def __init__(self):
        self.dir = tempfile.TemporaryDirectory()
        self.sock = str(Path(self.dir.name) / "login.sock")
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(self.sock)
        self.server.listen(8)
        self.lock = threading.Lock()
        self.verified = False
        self.requests, self.cancelled, self.sent_results = [], 0, []
        self.scenario()
        self.closing = False
        threading.Thread(target=self.serve, daemon=True).start()

    def scenario(self, event=None, approve=0.2, verdict=("OVERENE", "ok"), not_ready=False):
        self.event = event if event is not None else {"url": URL, "code": MARKER, "seconds": 600}
        self.approve, self.verdict, self.not_ready = approve, verdict, not_ready

    def serve(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self.handle, args=(conn,), daemon=True).start()

    def handle(self, conn):
        with conn:
            data = b""
            while b"\n" not in data:
                piece = conn.recv(512)
                if not piece:
                    return
                data += piece
            request = json.loads(data.split(b"\n", 1)[0])
            with self.lock:
                self.requests.append(request)
            if set(request) != {"op", "connection"} or request["op"] not in ("login", "stav"):
                return self.send(conn, {"error": "denied"})
            if self.not_ready or request["connection"] != CID:
                return self.send(conn, {"error": "nepripravene"})
            if request["op"] == "stav":
                return self.send(conn, {"stav": "OVERENE" if self.verified else "NEOVERENE",
                                        "dovod": "ok" if self.verified else "odhlaseny"})
            self.send(conn, self.event)
            if set(self.event) != {"url", "code", "seconds"}:
                return
            # The helper waits for the provider; an EOF from the console ends it before any result.
            ready, _, _ = select.select([conn], [], [], self.approve if self.approve is not None else 30)
            if ready and not conn.recv(64):
                with self.lock:
                    self.cancelled += 1
                return
            if self.approve is None:
                return
            stav, dovod = self.verdict
            if self.send(conn, {"stav": stav, "dovod": dovod}):
                with self.lock:
                    self.sent_results.append(stav)
                    if stav == "OVERENE":
                        self.verified = True

    @staticmethod
    def send(conn, event):
        try:
            conn.sendall((json.dumps(event) + "\n").encode("ascii"))
            return True
        except OSError:
            return False

    def logins(self):
        with self.lock:
            return sum(1 for r in self.requests if r.get("op") == "login")

    def close(self):
        self.server.close()
        self.dir.cleanup()


class ChallengeTest(unittest.TestCase):
    def test_constants_in_one_place(self):
        self.assertEqual(console.CODEX_VERIFY_URL, codex_adapter.VERIFY_URL)
        self.assertEqual(console.CODEX_VERIFY_URL, URL)
        self.assertEqual(console.CODEX_CODE_PATTERN, r"[A-Za-z0-9-]{4,24}")
        self.assertEqual(console.CODEX_MAX_SECONDS, 900)

    def test_only_the_exact_codex_challenge_passes(self):
        good = {"url": URL, "code": MARKER, "seconds": 900}
        self.assertEqual(console.codex_challenge(good), {"url": URL, "code": MARKER})
        self.assertEqual(console.codex_challenge(dict(good, seconds=1, code="abcd")), {"url": URL, "code": "abcd"})
        for bad in (dict(good, url="https://auth.openai.com.evil/codex/device"),
                    dict(good, url="https://evil.test/codex/device"),
                    dict(good, url=URL + "?user_code=" + MARKER),
                    dict(good, url=URL + "#x"),
                    dict(good, url=URL + "/"),
                    dict(good, url="http://auth.openai.com/codex/device"),
                    dict(good, code="ABC"), dict(good, code="A" * 25), dict(good, code="ABCD 1234"),
                    dict(good, code="ABCD_1234"), dict(good, code="ABCD-1234\n"), dict(good, code=1234),
                    dict(good, seconds=0), dict(good, seconds=901), dict(good, seconds="600"),
                    dict(good, seconds=True), dict(good, seconds=60.0),
                    dict(good, extra=1), {"url": URL, "code": MARKER}, {"error": "x"}):
            with self.subTest(bad=bad):
                self.assertIsNone(console.codex_challenge(bad))

    def test_grok_instance_keeps_the_grok_check(self):
        self.assertIs(console.HolderLogin("/x").check, console.grok_challenge)
        self.assertIs(console.HolderLogin("/x", provider="codex").check, console.codex_challenge)
        self.assertIsNone(console.grok_challenge({"url": URL, "code": MARKER, "seconds": 60}))
        # the Grok check is not widened to 900 s
        grok = "https://accounts.x.ai/oauth2/device?user_code=ABCD-1234"
        self.assertIsNone(console.grok_challenge({"url": grok, "code": "ABCD-1234", "seconds": 601}))
        self.assertEqual(console.grok_challenge({"url": grok, "code": "ABCD-1234", "seconds": 600}),
                         {"url": grok, "code": "ABCD-1234"})


class CardBase(base.Base):
    selected = dict(DEVICE, connection_id=CID)

    def setUp(self):
        super().setUp()
        self.fx = FakeLauncher()
        self.err, self.logs = io.StringIO(), io.StringIO()
        self.handler = logging.StreamHandler(self.logs)
        logging.getLogger().addHandler(self.handler)
        logging.getLogger().setLevel(logging.DEBUG)
        self.stack.enter_context(contextlib.redirect_stderr(self.err))
        self.out = io.StringIO()
        self.stack.enter_context(contextlib.redirect_stdout(self.out))
        self.ob = base.card(self.db)
        self.ob.codex_holder_login = console.HolderLogin(self.fx.sock, provider="codex")
        self.login = self.ob.codex_holder_login

    def tearDown(self):
        self.login.cancel()
        super().tearDown()
        logging.getLogger().removeHandler(self.handler)
        self.fx.close()

    def call(self, action, owner="owner-a", **extra):
        if action == "login" and self.selected:
            extra.setdefault("connection_id", self.selected["connection_id"])
        return self.ob.invoke(dict(CODEX, action=action, **extra), owner_session=owner)

    def no_leak(self):
        everything = self.out.getvalue() + self.err.getvalue() + self.logs.getvalue()
        self.assertNotIn(MARKER, everything)
        self.assertNotIn("codex/device", everything)


class CardTest(CardBase):
    def test_signed_in_is_verified_and_ready(self):
        first = self.call("login")
        self.assertEqual(first, {"provider": "codex", "mode": "subscription", "ready": False, "login_state": "pending",
                                 "holder_verified": False, "url": URL, "code": MARKER,
                                 "expires_in": first["expires_in"], "connection_id": CID})
        self.assertTrue(590 <= first["expires_in"] <= 600)
        self.assertNotIn("profile_endpoint", first)
        self.assertNotIn("personal_profile_required", json.dumps(first))
        self.assertTrue(wait_for(lambda: self.login.attempt is None))
        self.assertEqual(self.login.last.result, {"stav": "OVERENE", "dovod": "ok"})
        self.assertEqual(self.login.verified[:2], (CID, CID))
        state = self.call("status")
        self.assertEqual(state, {"provider": "codex", "mode": "subscription", "ready": True, "login_state": "ready",
                                 "holder_verified": True, "connection_id": CID})
        again = self.call("login")  # a verified profile starts no second login
        self.assertEqual((again["ready"], again["holder_verified"]), (True, True))
        self.assertNotIn("url", again)
        self.assertEqual(self.fx.logins(), 1)
        self.assertEqual((self.db.changes, self.db.revokes), ([], []))  # no new CID, no selection change
        self.assertEqual(self.db.selected, dict(DEVICE, connection_id=CID))
        self.no_leak()

    def test_not_verified(self):
        self.fx.scenario(verdict=("NEOVERENE", "odhlaseny"))
        self.call("login")
        self.assertTrue(wait_for(lambda: self.login.attempt is None))
        self.assertEqual(self.login.last.result, {"stav": "NEOVERENE", "dovod": "odhlaseny"})
        self.assertIsNone(self.login.verified)
        state = self.call("status")
        self.assertEqual((state["ready"], state["login_state"], state["holder_verified"]), (False, "idle", False))
        self.no_leak()

    def test_expiry(self):
        self.fx.scenario(event={"url": URL, "code": MARKER, "seconds": 1}, approve=None)
        self.login.result_grace = 1
        self.assertLessEqual(self.call("login")["expires_in"], 1)
        time.sleep(1.1)
        state = self.call("status")
        self.assertEqual((state["ready"], state["login_state"]), (False, "expired"))
        self.assertNotIn("code", state)
        self.assertIsNone(self.login.attempt)
        self.assertEqual(self.login.last.result, {"stav": "NEOVERENE", "dovod": "vyprsalo"})
        self.assertTrue(wait_for(lambda: self.fx.cancelled == 1, 5))  # the connection ends after the window
        self.no_leak()

    def test_bad_challenges_never_pass(self):
        good = {"url": URL, "code": MARKER, "seconds": 600}
        for event in (dict(good, url="https://evil.test/codex/device"), dict(good, url=URL + "?next=x"),
                      dict(good, url=URL + "#frag"), dict(good, code="AB"), dict(good, code="ABCD/1234"),
                      dict(good, seconds=0), dict(good, seconds=901), {"error": "challenge_neplatny"}):
            with self.subTest(event=event):
                self.fx.scenario(event=event)
                with self.assertRaises(console.Unavailable) as caught:
                    self.call("login")
                self.assertEqual(str(caught.exception), "codex_device_login_failed")
                self.assertIsNone(self.login.attempt)
        self.no_leak()

    def test_reload_same_session_gets_the_code_other_session_only_pending(self):
        self.fx.scenario(approve=None)
        first = self.call("login")
        again = self.call("status")
        self.assertEqual((again["login_state"], again["url"], again["code"]), ("pending", URL, MARKER))
        self.assertEqual(self.call("login")["code"], first["code"])
        other = self.call("status", owner="owner-b")
        self.assertEqual(other, {"provider": "codex", "mode": "subscription", "ready": False,
                                 "login_state": "pending", "holder_verified": False, "connection_id": CID})
        self.assertEqual(self.fx.logins(), 1)
        self.no_leak()

    def test_other_session_login_conflicts(self):
        self.fx.scenario(approve=None)
        self.call("login")
        with self.assertRaisesRegex(SetupConflict, "grok_login_pending"):
            self.call("login", owner="owner-b")
        self.assertIsNotNone(self.login.attempt)
        self.assertEqual(self.fx.logins(), 1)

    def test_generation_change_ends_the_attempt(self):
        self.fx.scenario(approve=None)
        self.call("login")
        self.ob.dispatch.sessions["codex"] = base.agent_dispatch.Session("subscription", "chatgpt_device",
                                                                         "new-generation", True)
        state = self.call("status")
        self.assertEqual(state["login_state"], "idle")
        self.assertNotIn("code", state)
        self.assertIsNone(self.login.attempt)
        self.assertTrue(wait_for(lambda: self.fx.cancelled == 1))

    def test_disconnect_cancels_the_attempt(self):
        for extra in ({}, {"connection_id": CID}):
            with self.subTest(extra=extra):
                self.db.selected = dict(DEVICE, connection_id=CID)
                cancelled = self.fx.cancelled
                self.fx.scenario(approve=None)
                self.call("login")
                if not extra:
                    attempt = self.login.attempt
                    with self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
                        self.call("disconnect")
                    self.assertIs(self.login.attempt, attempt)
                    self.assertEqual(self.fx.cancelled, cancelled)
                self.call("disconnect", connection_id=CID)
                self.assertIsNone(self.login.attempt)
                self.assertTrue(wait_for(lambda: self.fx.cancelled == cancelled + 1))
        # Only the two addressed actions may revoke the selected connection.
        self.assertEqual(self.db.revokes, [("revoke", CID), ("revoke", CID)])

    def test_disconnect_of_a_foreign_cid_keeps_the_attempt(self):
        self.fx.scenario(approve=None)
        self.call("login")
        with self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
            self.call("disconnect", connection_id=OTHER)
        self.assertIsNotNone(self.login.attempt)
        self.assertEqual(self.db.selected, dict(DEVICE, connection_id=CID))

    def test_late_result_after_cancel_is_not_recorded(self):
        self.fx.scenario(approve=0.5)
        self.call("login")
        attempt = self.login.attempt
        self.call("disconnect", connection_id=CID)
        time.sleep(1.0)
        self.assertIsNone(self.login.attempt)
        self.assertIsNone(self.login.last)
        self.assertIsNone(self.login.verified)
        self.assertIsNone(attempt.result)
        self.assertEqual(self.fx.sent_results, [])
        self.assertFalse(self.fx.verified)

    def test_launcher_not_ready(self):
        self.fx.scenario(not_ready=True)
        self.assertEqual(self.call("status"), {"provider": "codex", "mode": "subscription", "ready": False,
                                               "login_state": "idle", "holder_verified": False,
                                               "connection_id": CID})
        with self.assertRaises(console.Unavailable):
            self.call("login")
        self.fx.close()  # no launcher on the socket at all: still idle
        self.assertEqual(self.call("status")["login_state"], "idle")

    def test_another_codex_method_conflicts(self):
        self.db.selected = {"access_mode": "api", "access_method": "fixture_api", "connection_id": CID}
        with self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
            self.call("login")
        self.assertEqual(self.fx.requests, [])

    def test_no_owner_session_conflicts(self):
        with self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
            self.ob.invoke(dict(CODEX, action="login", connection_id=CID))
        self.assertEqual(self.fx.requests, [])


class NoSelectionTest(CardBase):
    selected = None

    def test_login_without_selection_only_selects(self):
        result = self.call("login")
        cid = self.db.selected["connection_id"]
        self.assertEqual(result, dict(base.PROFILE, connection_id=cid))
        self.assertEqual(len(self.db.changes), 1)
        self.assertEqual(self.fx.requests, [])  # the launcher is not asked
        self.assertIsNone(self.login.attempt)

    def test_status_without_selection_answers_as_before(self):
        self.assertEqual(self.call("status"), base.PROFILE)
        self.assertEqual(self.fx.requests, [])


class ProtocolTest(CardBase):
    def test_requests_are_exactly_op_and_connection(self):
        self.call("status")
        self.call("login")
        self.assertTrue(wait_for(lambda: self.login.attempt is None))
        self.assertEqual(self.fx.requests, [{"op": "stav", "connection": CID}, {"op": "stav", "connection": CID},
                                            {"op": "login", "connection": CID}])


class BridgeBindNewSelectionTest(CardBase):
    """R2-P132: a login that creates the Codex selection binds the new CID (owner_codex_bridge_bind)."""
    selected = None

    def test_bind_after_the_selection_is_created(self):
        result = self.call("login")
        cid = self.db.selected["connection_id"]
        self.assertEqual(self.db.binds, [cid])
        self.assertEqual(result, dict(base.PROFILE, connection_id=cid))
        self.assertEqual(self.fx.requests, [])

    def test_order_selection_committed_then_bind_in_its_own_cursor(self):
        self.ob.store.events = self.db.events
        held = []
        real = self.db.bind

        def bind(cur, cid, provider="grok"):
            held.append((provider, self.ob.lock.locked(), self.ob.store.locks["codex"].locked()))
            return real(cur, cid, provider)
        with base.mock.patch.object(onboarding.agent_readiness, "bridge_bind", bind):
            self.call("login")
        kinds = [kind for kind, _ in self.db.events]
        change_cur = next(cur for kind, cur in self.db.events if kind == "change")
        bind_cur = next(cur for kind, cur in self.db.events if kind == "bind")
        self.assertIsNot(change_cur, bind_cur)
        self.assertLess(self.db.events.index(("close", change_cur)), self.db.events.index(("open", bind_cur)))
        self.assertLess(kinds.index("change"), kinds.index("bind"))
        self.assertEqual(held, [("codex", True, True)])

    def test_holder_or_thread_missing_answers_as_before(self):
        for answer in ("holder_missing", "thread_missing"):
            with self.subTest(answer=answer):
                self.db.selected, self.db.binds, self.db.changes = None, [], []
                self.db.bind_answer = answer
                result = self.call("login")
                cid = self.db.selected["connection_id"]
                self.assertEqual(result, dict(base.PROFILE, connection_id=cid))
                self.assertEqual(self.db.binds, [cid])
        self.assertEqual(self.fx.requests, [])

    def test_conflict_is_409(self):
        self.db.bind_answer = "conflict"
        with self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
            self.call("login")
        self.assertEqual(len(self.db.binds), 1)
        self.assertEqual(self.fx.requests, [])

    def test_older_schema_without_the_procedure_behaves_as_before(self):
        self.db.bind_answer = base.MySQLError(1305, "PROCEDURE nexus.owner_codex_bridge_bind does not exist")
        result = self.call("login")
        cid = self.db.selected["connection_id"]
        self.assertEqual(result, dict(base.PROFILE, connection_id=cid))
        self.assertEqual(self.db.binds, [cid])
        self.assertEqual(len(self.db.changes), 1)

    def test_other_database_error_is_502(self):
        for err in (base.MySQLError(1644, "login_bound_to_another_agent"), base.MySQLError(2013, "lost")):
            with self.subTest(err=err.args[0]):
                self.db.selected, self.db.binds, self.db.changes = None, [], []
                self.db.bind_answer = err
                with self.assertRaisesRegex(console.Unavailable, "^codex_holder_unavailable$"):
                    self.call("login")
                self.assertEqual(len(self.db.binds), 1)
        self.assertEqual(self.fx.requests, [])


class BridgeBindExistingTest(CardBase):
    """R2-P132: with an existing chatgpt_device selection every login binds it before the launcher is asked."""

    def test_bind_before_the_login_of_an_existing_selection(self):
        asked = []
        real = self.db.bind

        def bind(cur, cid, provider="grok"):
            asked.append((provider, self.ob.lock.locked(), self.ob.store.locks["codex"].locked(), self.fx.logins()))
            return real(cur, cid, provider)
        with base.mock.patch.object(onboarding.agent_readiness, "bridge_bind", bind):
            result = self.call("login")
        self.assertEqual(asked, [("codex", True, True, 0)])
        self.assertEqual(self.db.binds, [CID])
        self.assertEqual((result["login_state"], result["connection_id"]), ("pending", CID))
        self.assertEqual(self.fx.logins(), 1)
        self.assertEqual(self.db.changes, [])
        self.assertFalse(self.ob.lock.locked())

    def test_repeated_bind_on_every_login(self):
        self.fx.scenario(not_ready=True)
        for _ in range(3):
            with self.assertRaises(console.Unavailable):  # bound, then the launcher is not ready, as today
                self.call("login")
        self.assertEqual(self.db.binds, [CID] * 3)
        self.assertEqual((self.db.changes, self.db.revokes), ([], []))
        self.assertEqual(len(self.fx.requests), 3)  # each login still went to the launcher after its bind

    def test_conflict_is_409_and_no_launcher(self):
        self.db.bind_answer = "conflict"
        with self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
            self.call("login")
        self.assertEqual(self.db.binds, [CID])
        self.assertEqual(self.fx.requests, [])
        self.assertIsNone(self.login.attempt)

    def test_holder_or_thread_missing_is_idle_with_the_cid_and_no_launcher(self):
        for answer in ("holder_missing", "thread_missing"):
            with self.subTest(answer=answer):
                self.db.bind_answer, self.db.binds = answer, []
                result = self.call("login")
                self.assertEqual(result, dict(base.IDLE, connection_id=CID))
                self.assertEqual(self.db.binds, [CID])
                self.assertIsNone(self.login.attempt)
        self.assertEqual(self.fx.requests, [])
        self.assertEqual(self.db.changes, [])

    def test_older_schema_without_the_procedure_logs_in_as_before(self):
        self.db.bind_answer = base.MySQLError(1305, "PROCEDURE nexus.owner_codex_bridge_bind does not exist")
        result = self.call("login")
        self.assertEqual((result["login_state"], result["code"], result["connection_id"]), ("pending", MARKER, CID))
        self.assertEqual(self.db.binds, [CID])
        self.assertEqual(self.fx.logins(), 1)

    def test_console_without_the_routine_grant_logs_in_as_before(self):
        # MariaDB answers the console role 1370 for a routine its schema does not have yet.
        self.db.bind_answer = base.MySQLError(
            1370, "execute command denied to user 'nexus'@'localhost' for routine 'nexus.owner_codex_bridge_bind'")
        result = self.call("login")
        self.assertEqual((result["login_state"], result["connection_id"]), ("pending", CID))
        self.assertEqual(self.db.binds, [CID])
        for other in ("'nexus.owner_grok_bridge_bind'", "'nexus.owner_codex_readiness'"):
            with self.subTest(other=other):
                self.db.bind_answer = base.MySQLError(1370, "execute command denied for routine " + other)
                with self.assertRaisesRegex(console.Unavailable, "^codex_holder_unavailable$"):
                    self.call("login")

    def test_other_database_error_is_502_and_no_launcher(self):
        self.db.bind_answer = base.MySQLError(1213, "deadlock")
        with self.assertRaisesRegex(console.Unavailable, "^codex_holder_unavailable$"):
            self.call("login")
        self.assertEqual(self.fx.requests, [])

    def test_another_codex_method_conflicts_without_bind(self):
        self.db.selected = {"access_mode": "api", "access_method": "fixture_api", "connection_id": CID}
        with self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
            self.call("login")
        self.assertEqual(self.db.binds, [])

    def test_disconnect_and_status_do_not_bind(self):
        self.call("status")
        self.call("disconnect", connection_id=CID)
        self.db.selected = dict(DEVICE, connection_id=CID)
        with self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
            self.call("disconnect")
        self.assertEqual(self.db.selected["connection_id"], CID)
        self.call("disconnect", connection_id=CID)
        self.assertIsNone(self.db.selected)
        self.assertEqual(self.db.binds, [])


class GrokSourceUnchangedTest(unittest.TestCase):
    def test_one_instance_per_provider(self):
        source = (TOOLS.parent / "foundation" / "onboarding.py").read_text(encoding="utf-8")
        self.assertIn("self.holder_login = grok_holder_login.HolderLogin()\n", source)
        self.assertIn("self.codex_holder_login = grok_holder_login.HolderLogin(provider='codex')\n", source)

    def test_card_offers_no_disconnect_while_codex_waits(self):
        source = (TOOLS.parent / "foundation" / "onboarding.js").read_text(encoding="utf-8")
        self.assertIn("(method.id!=='chatgpt_device' && (device && state==='pending' && !challenge && method.id!=='grok_device'))", source)
        self.assertIn("} else if (device && state!=='pending' && !session.holder_verified) {", source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
