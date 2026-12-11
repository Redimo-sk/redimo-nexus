#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""R7 N1 (R6c): two sign-ins of one holder at once; the older one that ends while the newer one runs records nothing.

The helper is replaced by a scripted stand-in: each attempt first returns its device challenge and then waits for
the test to release its verdict, so the order of the two endings is exact."""
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import codex_device_challenge as cdc  # noqa: E402
import nexus_bridge_launcher as nbl  # noqa: E402

CID = "aaaaaaaa-bbbb-4ccc-8ddd-0000000000cc"
NAME = "nexus-codex-1"
CHALLENGE = {"url": cdc.VERIFY_URL, "code": "Q7RK-5TZ2M", "seconds": 900}


class Attempt:
    def __init__(self, verdict):
        self.verdict, self.release, self.waiting, self.calls = verdict, threading.Event(), threading.Event(), 0


class TwoSignIns(unittest.TestCase):
    def setUp(self):
        cfg = SimpleNamespace(provider="grok", grok={NAME: {"connection": CID, "provider": "codex"}}, holders={})
        self.login = nbl.HolderLogin(cfg, {NAME: threading.Event()}, 0)
        self.queue = []
        patches = [mock.patch.object(nbl.HolderLogin, "start", lambda _s, _n, _op, _c: self.queue.pop(0)),
                   mock.patch.object(nbl, "stop", lambda child: None),
                   mock.patch.object(nbl, "helper_line", self.line),
                   mock.patch.object(nbl, "log", lambda *a, **k: None)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    @staticmethod
    def line(child, seconds, conn=None):
        child.calls += 1
        if child.calls == 1:
            return dict(CHALLENGE)
        child.waiting.set()
        assert child.release.wait(10), "verdict never released"
        return dict(child.verdict)

    def run_login(self, attempt, out):
        self.queue.append(attempt)
        out.append(self.login.login(NAME, CID, mock.MagicMock()))

    def begin(self, attempt):
        out = []
        thread = threading.Thread(target=self.run_login, args=(attempt, out))
        thread.start()
        self.addCleanup(thread.join, 10)  # cleanups run last-in first-out: release, join, then the patches end
        self.addCleanup(attempt.release.set)
        self.assertTrue(attempt.waiting.wait(10))
        return thread, out

    def test_older_success_during_newer_attempt_records_nothing(self):
        old, new = Attempt({"stav": "OVERENE", "dovod": "ok"}), Attempt({"stav": "NEOVERENE", "dovod": "odhlaseny"})
        t_old, out_old = self.begin(old)
        t_new, out_new = self.begin(new)
        old.release.set()
        t_old.join(10)
        self.assertEqual(out_old, [{"stav": "OVERENE", "dovod": "ok"}])  # the older caller still gets its verdict
        self.assertNotIn((NAME, CID), self.login.states)  # but the card never shows ready during the newer attempt
        self.assertNotIn((NAME, CID), self.login.verified)
        self.assertFalse(self.login.wake[NAME].is_set())
        new.release.set()
        t_new.join(10)
        self.assertEqual(out_new, [{"stav": "NEOVERENE", "dovod": "odhlaseny"}])
        self.assertEqual(self.login.states[(NAME, CID)][1], {"stav": "NEOVERENE", "dovod": "odhlaseny"})
        self.assertNotIn((NAME, CID), self.login.verified)

    def test_newer_success_is_recorded_after_an_older_failure(self):
        old, new = Attempt({"stav": "NEOVERENE", "dovod": "vyprsalo"}), Attempt({"stav": "OVERENE", "dovod": "ok"})
        t_old, _ = self.begin(old)
        t_new, _ = self.begin(new)
        new.release.set()
        t_new.join(10)
        old.release.set()
        t_old.join(10)
        self.assertEqual(self.login.states[(NAME, CID)][1], {"stav": "OVERENE", "dovod": "ok"})
        self.assertIn((NAME, CID), self.login.verified)
        self.assertTrue(self.login.wake[NAME].is_set())

    def test_single_sign_in_is_recorded_even_after_state_checks_meanwhile(self):
        only = Attempt({"stav": "OVERENE", "dovod": "ok"})
        thread, _ = self.begin(only)
        with self.login.lock:
            self.login.generation[NAME] += 3  # state checks during the sign-in do not make it older
        only.release.set()
        thread.join(10)
        self.assertEqual(self.login.states[(NAME, CID)][1], {"stav": "OVERENE", "dovod": "ok"})
        self.assertIn((NAME, CID), self.login.verified)


if __name__ == "__main__":
    unittest.main()
