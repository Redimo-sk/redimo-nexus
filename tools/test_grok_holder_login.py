#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Grok card login into the holder's persistent profile (R6a.2). Synthetic CLI only; no network or account.

The console (grok_holder_login, onboarding.holder_device) talks to a real launcher login socket whose helper
and CLI run as real processes under the test's uid (fixture in test_nexus_bridge_launcher_login).
"""
import contextlib
import io
import logging
import os
import signal
import sys
import threading
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(TOOLS.parent / "foundation"))
from test_nexus_bridge_launcher_login import CID, MARKER, URL, Fixture, gone, wait_for  # noqa: E402
import grok_device_challenge as gdc  # noqa: E402
import grok_holder_login as console  # noqa: E402
import nexus_bridge_launcher as L  # noqa: E402
import onboarding  # noqa: E402
from owner_setup import SetupConflict  # noqa: E402


class ChallengeTest(unittest.TestCase):
    def test_only_the_exact_device_link_passes(self):
        good = b"Open " + URL.encode() + b"\n"
        self.assertEqual(gdc.challenge(good), {"url": URL, "code": MARKER})
        for bad in (b"https://accounts.x.ai.evil/oauth2/device?user_code=ABCD-1234",
                    b"https://evil.test/oauth2/device?user_code=ABCD-1234",
                    b"https://accounts.x.ai/oauth2/device?user_code=ABCD-1234#x",
                    b"https://accounts.x.ai/oauth2/device?user_code=ABCD-1234&next=x",
                    b"https://accounts.x.ai/oauth2/device?user_code=abcd-1234",
                    b"https://accounts.x.ai/oauth2/device?user_code=ABCD1234",
                    b"https://accounts.x.ai/oauth2/device?user_code=ABCD-1234&user_code=WXYZ-9876",
                    b"https://accounts.x.ai/oauth2/other?user_code=ABCD-1234",
                    b"http://accounts.x.ai/oauth2/device?user_code=ABCD-1234"):
            with self.subTest(bad=bad):
                self.assertIsNone(gdc.challenge(bad))

    def test_split_blocks(self):
        raw = b"\x1b[1mOpen " + URL.encode() + b"\x1b[0m\n"
        for cut in range(1, len(raw)):
            buf = bytearray()
            found = None
            for block in (raw[:cut], raw[cut:]):
                buf.extend(block)
                found = gdc.challenge(bytes(buf)) or found
            self.assertEqual(found, {"url": URL, "code": MARKER}, cut)

    def test_state_mapping(self):
        ok = b"Default model: grok-build\nAvailable models:\n grok-build\n"
        self.assertEqual(gdc.verdict(0, ok), (True, "ok"))
        self.assertEqual(gdc.verdict(0, b"You are not authenticated.\n" + ok), (False, "odhlaseny"))
        self.assertEqual(gdc.verdict(1, ok), (False, "rc_nenulove"))
        self.assertEqual(gdc.verdict(0, b"Available models:\nDefault model: x\n"), (False, "neznamy_vystup"))
        self.assertEqual(gdc.verdict(None, None), (False, "cli_nespustena"))

    def test_provider_validity_wins_when_shorter(self):
        self.assertEqual(gdc.provider_seconds(b"The code expires in 5 minutes"), 300)
        self.assertEqual(gdc.provider_seconds(b"expires in 3600 seconds"), 600)
        self.assertEqual(gdc.provider_seconds(b"nothing"), 600)


class Cursor:
    def __init__(self, statements):
        self.statements = statements

    def execute(self, sql, args=None):
        self.statements.append(sql)

    def fetchall(self):
        return []

    def fetchone(self):
        return None


class Store:
    def __init__(self):
        self.statements = []

    @contextmanager
    def cursor(self):
        yield Cursor(self.statements)


def card(fx, generation=CID):
    """An Onboarding with only what the Grok device path uses; transition must never be reached."""
    ob = object.__new__(onboarding.Onboarding)
    ob.store = Store()
    ob.active = {}
    ob.holder_login = console.HolderLogin(str(fx.sock))
    session = SimpleNamespace(mode="subscription", method="grok_device", generation=generation)
    ob.dispatch = SimpleNamespace(sessions={"grok": session} if generation else {},
                                  transition=mock.Mock(side_effect=AssertionError("transition")),
                                  begin_action=mock.Mock(side_effect=AssertionError("begin_action")))
    return ob


SELECTED = {"grok": {"access_mode": "subscription", "access_method": "grok_device", "connection_id": CID}}


class CardTest(unittest.TestCase):
    def setUp(self):
        self.fx = Fixture()
        self.out, self.err = io.StringIO(), io.StringIO()
        self.logs = io.StringIO()
        self.handler = logging.StreamHandler(self.logs)
        logging.getLogger().addHandler(self.handler)
        logging.getLogger().setLevel(logging.DEBUG)
        self.stack = contextlib.ExitStack()
        self.stack.enter_context(contextlib.redirect_stdout(self.out))
        self.stack.enter_context(contextlib.redirect_stderr(self.err))
        self.stack.enter_context(mock.patch.object(onboarding, "require_active_owner", lambda cur: None))
        self.stack.enter_context(mock.patch.object(onboarding, "selected_local_connections",
                                                   lambda cur: SELECTED))
        self.stack.enter_context(mock.patch.object(onboarding.agent_readiness, "transition",
                                                   side_effect=AssertionError("readiness transition")))

    def tearDown(self):
        self.stack.close()
        logging.getLogger().removeHandler(self.handler)
        self.fx.close()

    def no_leak(self, ob=None):
        everything = self.out.getvalue() + self.err.getvalue() + self.logs.getvalue()
        self.assertNotIn(MARKER, everything)
        self.assertNotIn("oauth2/device", everything)
        self.assertNotIn(MARKER.encode(), self.fx.journal())
        if ob is not None:
            self.assertEqual(ob.store.statements, [])  # no DB write, no audit row

    def test_signed_in_is_verified_and_ready(self):
        ob = card(self.fx)
        first = ob.holder_device("login", {}, "owner-a")
        self.assertEqual((first["url"], first["code"], first["login_state"]), (URL, MARKER, "pending"))
        self.assertEqual(first["connection_id"], CID)
        self.assertTrue(wait_for(lambda: ob.holder_login.attempt is None))
        state = ob.holder_device("status", {}, "owner-a")
        self.assertEqual((state["ready"], state["login_state"], state["holder_verified"]), (True, "ready", True))
        self.assertTrue(self.fx.auth().is_file())
        self.assertTrue(str(self.fx.auth()).endswith("providers/grok/1/subscription/.grok/auth.json"))
        self.no_leak(ob)

    def test_signed_out_is_not_verified(self):
        self.fx.scenario(url=URL, approve=0.3, write_auth=False)  # CLI exits 0, profile stays signed out
        ob = card(self.fx)
        ob.holder_device("login", {}, "owner-a")
        self.assertTrue(wait_for(lambda: ob.holder_login.attempt is None))
        self.assertEqual(ob.holder_login.last.result, {"stav": "NEOVERENE", "dovod": "odhlaseny"})
        time.sleep(L.STATE_CACHE_SECONDS)
        state = ob.holder_device("status", {}, "owner-a")
        self.assertEqual((state["ready"], state["login_state"]), (False, "idle"))
        self.no_leak(ob)

    def test_timeout_expires_and_ends_the_helper_and_cli(self):
        self.fx.scenario(url=URL, expires=2)
        ob = card(self.fx)
        self.assertEqual(ob.holder_device("login", {}, "owner-a")["expires_in"] <= 2, True)
        pid = self.fx.cli_pids()[0]
        self.assertTrue(gone(pid, 10))
        self.assertTrue(wait_for(lambda: ob.holder_login.attempt is None, 10))
        self.assertTrue(wait_for(lambda: all(h.poll() is not None for h in self.fx.helpers), 10))
        state = ob.holder_device("status", {}, "owner-a")
        self.assertEqual((state["ready"], state["login_state"]), (False, "expired"))
        with self.fx.application().locked_profile(blocking=False):
            pass  # the profile lock is free again
        self.no_leak(ob)

    def hold_profile(self, seconds):
        """Hold the holder's profile lock in this process, as a bot's or the manager's turn or the B1 measurement does."""
        held, release = threading.Event(), threading.Event()

        def hold():
            with self.fx.application().locked_profile():
                held.set()
                release.wait(seconds)
        thread = threading.Thread(target=hold)
        thread.start()
        self.assertTrue(held.wait(5))
        self.addCleanup(lambda: (release.set(), thread.join(10)))
        return release

    def test_busy_profile_released_within_the_wait_continues_the_sign_in(self):
        # R6b A: the state check waits its 5 s, the sign-in then waits for the lock and continues once it is free.
        self.hold_profile(8)
        ob = card(self.fx)
        started = time.monotonic()
        first = ob.holder_device("login", {}, "owner-a")
        self.assertGreaterEqual(time.monotonic() - started, 7.5)
        self.assertEqual((first["url"], first["code"], first["login_state"]), (URL, MARKER, "pending"))
        self.assertTrue(wait_for(lambda: ob.holder_login.attempt is None))
        state = ob.holder_device("status", {}, "owner-a")
        self.assertEqual((state["ready"], state["login_state"]), (True, "ready"))
        self.no_leak(ob)

    def test_profile_busy_longer_than_the_wait_is_its_own_code(self):
        # R6b B: still busy after the wait: grok_profile_busy (409 and the catalogue sentence), no CLI was started.
        release = self.hold_profile(60)
        ob = card(self.fx)
        started = time.monotonic()
        with self.assertRaises(console.Unavailable) as caught:
            ob.holder_device("login", {}, "owner-a")
        waited = time.monotonic() - started
        release.set()
        self.assertEqual(str(caught.exception), "grok_profile_busy")
        self.assertTrue(30 <= waited < L.HolderLogin.CHALLENGE_SECONDS + 10, waited)
        self.assertEqual(self.fx.cli_pids(), [])
        self.assertIn("grok_profile_busy", onboarding.LOG_CODES)
        # the log carries the listed code, never neznamy_kod (Rozhranie 2)
        logged = io.StringIO()
        with contextlib.redirect_stderr(logged):
            onboarding._log_code("grok_holder", caught.exception)
        self.assertEqual(logged.getvalue(), "grok_holder: Unavailable grok_profile_busy\n")
        self.assertNotIn(onboarding.UNKNOWN_LOG_CODE, logged.getvalue())
        self.no_leak(ob)

    def test_bad_links_never_pass(self):
        ob = card(self.fx)
        for url in ("https://evil.test/oauth2/device?user_code=" + MARKER,
                    URL + "#frag", URL + "&next=x", "https://accounts.x.ai/oauth2/device?user_code=MRKR7Q2Z"):
            with self.subTest(url=url):
                self.fx.scenario(url=url)
                before = len(self.fx.cli_pids())
                with self.assertRaises(console.Unavailable):
                    ob.holder_device("login", {}, "owner-a")
                self.assertIsNone(ob.holder_login.attempt)
                self.assertTrue(gone(self.fx.cli_pids()[before], 25))
        self.no_leak(ob)

    def test_profile_survives_a_console_and_launcher_restart(self):
        ob = card(self.fx)
        ob.holder_device("login", {}, "owner-a")
        self.assertTrue(wait_for(lambda: ob.holder_login.attempt is None))
        # New launcher handler (no cache) and new console objects: only the profile remembers.
        self.fx.handler.states.clear()
        restarted = card(self.fx, generation=None)
        state = restarted.holder_device("status", {}, "owner-b")
        self.assertEqual((state["ready"], state["holder_verified"]), (True, True))
        self.no_leak(restarted)

    def test_verified_profile_starts_no_second_login(self):
        ob = card(self.fx)
        ob.holder_device("login", {}, "owner-a")
        self.assertTrue(wait_for(lambda: ob.holder_login.attempt is None))
        logins = self.fx.lines("calls").count("login")
        again = ob.holder_device("login", {}, "owner-a")
        self.assertEqual((again["ready"], again["holder_verified"]), (True, True))
        self.assertNotIn("url", again)
        self.assertEqual(self.fx.lines("calls").count("login"), logins)

    def test_cid_and_generation_stay_the_same(self):
        ob = card(self.fx)
        before = (dict(SELECTED["grok"]), ob.dispatch.sessions["grok"].generation, dict(ob.dispatch.sessions))
        ob.holder_device("login", {}, "owner-a")
        self.assertTrue(wait_for(lambda: ob.holder_login.attempt is None))
        ob.holder_device("status", {}, "owner-a")
        after = (dict(SELECTED["grok"]), ob.dispatch.sessions["grok"].generation, dict(ob.dispatch.sessions))
        self.assertEqual(before, after)
        ob.dispatch.transition.assert_not_called()
        ob.dispatch.begin_action.assert_not_called()
        self.assertEqual(ob.store.statements, [])

    def test_missing_binding_creates_nothing(self):
        ob = card(self.fx)
        with mock.patch.object(onboarding, "selected_local_connections", lambda cur: {}):
            with self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
                ob.holder_device("login", {}, "owner-a")
        with self.assertRaisesRegex(SetupConflict, "agent_connection_changed"):
            ob.holder_device("login", {"connection_id": "aaaaaaaa-bbbb-4ccc-8ddd-000000000099"}, "owner-a")
        self.assertEqual(self.fx.helpers, [])
        ob.dispatch.transition.assert_not_called()

    def test_one_attempt_same_session_continues_other_session_conflicts(self):
        self.fx.scenario(url=URL)
        ob = card(self.fx)
        first = ob.holder_device("login", {}, "owner-a")
        again = ob.holder_device("login", {}, "owner-a")
        self.assertEqual((again["url"], again["code"]), (first["url"], first["code"]))
        self.assertEqual(self.fx.lines("calls").count("login"), 1)
        with self.assertRaisesRegex(SetupConflict, "grok_login_pending"):
            ob.holder_device("login", {}, "owner-b")
        self.assertEqual(ob.holder_device("status", {}, "owner-b")["login_state"], "pending")
        self.assertNotIn("url", ob.holder_device("status", {}, "owner-b"))
        ob.holder_login.cancel()
        self.no_leak(ob)


class ConsoleSourceTest(unittest.TestCase):
    """nexus.py writes no access log (no path, query or body) and /provider answers no-store; the card hides
    the login button for a verified holder profile."""

    def test_access_log_and_no_store(self):
        source = (TOOLS.parent / "foundation" / "nexus.py").read_text(encoding="utf-8")
        self.assertIn("def log_message(self,*args):\n            pass", source)
        self.assertIn('def respond(self,status,body,mime="application/json",download_name=None,cache="no-store"', source)
        self.assertIn("onboarding.invoke(payload, owner_session=owner_session)", source)
        self.assertIn('return self.respond(502,b\'{"error":"provider_unavailable"}\')', source)

    def test_busy_profile_is_a_conflict_with_a_catalogue_sentence(self):
        # R6b B: only grok_profile_busy becomes 409; the sentence is a key in every console dictionary.
        import json
        foundation = TOOLS.parent / "foundation"
        source = (foundation / "nexus.py").read_text(encoding="utf-8")
        self.assertIn("if isinstance(problem, RuntimeError) and str(problem) == 'grok_profile_busy':\n"
                      "                            return self.respond(409,b'{\"error\":\"grok_profile_busy\"}')", source)
        sentence = "Grok práve pracuje alebo meria limit. Skús sa prihlásiť o minútu."
        self.assertIn("if(code==='grok_profile_busy') throw Error('" + sentence + "');",
                      (foundation / "onboarding.js").read_text(encoding="utf-8"))
        languages = json.loads((foundation / "console-locales.json").read_text(encoding="utf-8"))
        for lang in languages:
            if lang != "sk":
                text = json.loads((foundation / ("console-%s.json" % lang)).read_text(encoding="utf-8")).get(sentence)
                self.assertTrue(isinstance(text, str) and text.strip() and text != sentence, lang)

    def test_card_hides_login_when_verified(self):
        source = (TOOLS.parent / "foundation" / "onboarding.js").read_text(encoding="utf-8")
        self.assertIn("} else if (device && state!=='pending' && !session.holder_verified) {", source)


class CliEndTest(unittest.TestCase):
    """The CLI (own session in _execute) ends on every way an attempt ends; a late result is never kept."""

    def setUp(self):
        self.fx = Fixture()
        self.fx.scenario(url=URL)
        self.redirect = contextlib.redirect_stdout(io.StringIO())
        self.redirect.__enter__()
        self.login = console.HolderLogin(str(self.fx.sock))

    def tearDown(self):
        self.redirect.__exit__(None, None, None)
        self.fx.close()

    def started(self):
        self.login.begin("owner-a", CID, CID)
        return self.fx.cli_pids()[-1]

    def released(self):
        with self.fx.application().locked_profile(blocking=False):
            return True

    def test_console_disconnect(self):
        pid = self.started()
        self.login.cancel()
        self.assertTrue(gone(pid))
        self.assertTrue(wait_for(self.released))

    def test_generation_change(self):
        pid = self.started()
        self.login.status("owner-a", CID, "new-generation")
        self.assertTrue(gone(pid))
        self.assertTrue(wait_for(self.released))

    def test_expiry(self):
        self.fx.scenario(url=URL, expires=1)
        pid = self.started()
        self.assertTrue(gone(pid, 10))
        self.assertTrue(wait_for(self.released))

    def test_helper_crash(self):
        pid = self.started()
        helper = self.fx.helpers[-1]
        os.kill(helper.pid, signal.SIGKILL)
        self.assertTrue(gone(pid))
        self.assertTrue(wait_for(self.released))

    def test_late_result_after_cancel_is_rejected(self):
        self.fx.scenario(url=URL, approve=1.0)
        self.started()
        attempt = self.login.attempt
        self.login.cancel()
        time.sleep(2)
        self.assertIsNone(self.login.attempt)
        self.assertIsNone(self.login.last)
        self.assertIsNone(self.login.verified)
        self.assertIsNone(attempt.result)
        self.assertFalse(self.fx.auth().exists())  # the CLI ended before it could write


if __name__ == "__main__":
    unittest.main(verbosity=2)
