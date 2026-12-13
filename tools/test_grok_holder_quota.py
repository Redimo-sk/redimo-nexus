#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Console side of the Grok quota read through the bridge launcher (op 'kvota' on login.sock).

A fake launcher on a temporary Unix socket answers one line and closes. HolderLogin.quota returns
(window, observed_at_ms, end_ms) only for exactly the allowed keys and types, otherwise None; it never raises
and logs nothing. holder_quota answers only for Grok. No network, no credentials, no native application.
Run: cd tools && python3 -B test_grok_holder_quota.py"""
import json
import logging
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "foundation"))
import grok_holder_login as console  # noqa: E402

CID = "0b3c1f7e-5d6a-4c2b-9e8f-1a2b3c4d5e6f"
NOW_MS = 1_765_380_000_123
GEN = "11111111-2222-4333-8444-555555555555"
WINDOW = {"kind": "credits", "used_pct": 12.5, "resets_at": 1_767_225_600, "source": "device_app"}


class FakeLauncher:
    """Accepts connections, records the request line, answers with `reply` (bytes) or stays silent."""

    def __init__(self, path, reply):
        self.path, self.reply, self.requests = str(path), reply, []
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(self.path)
        self.srv.listen(4)
        self.release = threading.Event()
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            with conn:
                data = b""
                while b"\n" not in data:
                    piece = conn.recv(1024)
                    if not piece:
                        break
                    data += piece
                self.requests.append(data)
                if self.reply is None:
                    self.release.wait(10)  # silent: the console must time out
                else:
                    conn.sendall(self.reply)

    def close(self):
        self.release.set()
        self.srv.close()


class QuotaTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sock = Path(self.tmp.name) / "login.sock"
        self.fake = None

    def tearDown(self):
        if self.fake:
            self.fake.close()
        self.tmp.cleanup()

    def answer(self, reply):
        if isinstance(reply, dict):
            reply = (json.dumps(reply) + "\n").encode()
        self.fake = FakeLauncher(self.sock, reply)
        with self.assertNoLogs(level=logging.DEBUG):
            return console.HolderLogin(str(self.sock)).quota(CID)

    def test_valid(self):
        got = self.answer({"window": WINDOW, "observed_at_ms": NOW_MS, "end_ms": 1_767_225_600_456})
        self.assertEqual(got, (WINDOW, NOW_MS, 1_767_225_600_456))

    def test_window_null(self):
        got = self.answer({"window": None, "observed_at_ms": NOW_MS, "end_ms": 1_767_225_600_456})
        self.assertEqual(got, (None, NOW_MS, 1_767_225_600_456))

    def test_end_null(self):
        self.assertEqual(self.answer({"window": WINDOW, "observed_at_ms": NOW_MS, "end_ms": None}),
                         (WINDOW, NOW_MS, None))

    def test_request_shape(self):
        self.answer({"window": WINDOW, "observed_at_ms": NOW_MS, "end_ms": None})
        self.assertEqual(len(self.fake.requests), 1)
        line = self.fake.requests[0]
        self.assertTrue(line.endswith(b"\n") and line.count(b"\n") == 1, line)
        self.assertEqual(json.loads(line), {"op": "kvota", "connection": CID})

    def test_extra_key(self):
        self.assertIsNone(self.answer({"window": WINDOW, "observed_at_ms": NOW_MS, "end_ms": None, "x": 1}))

    def test_missing_key(self):
        self.assertIsNone(self.answer({"window": WINDOW, "observed_at_ms": NOW_MS}))

    def test_bad_types(self):
        for bad in ({"window": [WINDOW], "observed_at_ms": NOW_MS, "end_ms": None},
                    {"window": "x", "observed_at_ms": NOW_MS, "end_ms": None},
                    {"window": WINDOW, "observed_at_ms": str(NOW_MS), "end_ms": None},
                    {"window": WINDOW, "observed_at_ms": float(NOW_MS), "end_ms": None},
                    {"window": WINDOW, "observed_at_ms": True, "end_ms": None},
                    {"window": WINDOW, "observed_at_ms": 0, "end_ms": None},
                    {"window": WINDOW, "observed_at_ms": -5, "end_ms": None},
                    {"window": WINDOW, "observed_at_ms": NOW_MS, "end_ms": "1"},
                    {"window": WINDOW, "observed_at_ms": NOW_MS, "end_ms": 1.5},
                    {"window": WINDOW, "observed_at_ms": NOW_MS, "end_ms": False}):
            with self.subTest(bad=bad):
                self.assertIsNone(self.answer(bad))
                self.fake.close()
                os.unlink(self.sock)
                self.fake = None

    def test_error(self):
        self.assertIsNone(self.answer({"error": "zlyhanie"}))

    def test_garbage_and_eof(self):
        for reply in (b"not json\n", b"[1,2]\n", b"", b"x" * 2000):
            with self.subTest(reply=reply[:20]):
                self.assertIsNone(self.answer(reply))
                self.fake.close()
                os.unlink(self.sock)
                self.fake = None

    def test_timeout(self):
        with mock.patch.object(console, "QUOTA_SECONDS", 0.3):
            started = time.monotonic()
            self.assertIsNone(self.answer(None))
            self.assertLess(time.monotonic() - started, 5)

    def test_default_timeout(self):
        seen = []

        def ask(path, op, cid, seconds):
            seen.append((op, cid, seconds))
            raise OSError("no launcher")
        with mock.patch.object(console, "_ask", ask):
            self.assertIsNone(console.HolderLogin(str(self.sock)).quota(CID))
        self.assertEqual(seen, [("kvota", CID, 70)])

    def test_missing_socket(self):
        with self.assertNoLogs(level=logging.DEBUG):
            self.assertIsNone(console.HolderLogin(str(self.sock)).quota(CID))

    def test_holder_quota_other_provider(self):
        binding = {"connection": CID, "generation": 1, "owner": 1, "project": 1, "thread": 1, "agent": 1,
                   "mode": "subscription", "holder": "a1" * 32}  # 2001247: op kvota_detail
        self.fake = FakeLauncher(self.sock, (json.dumps({"window": WINDOW, "observed_at_ms": NOW_MS,
                                                         "end_ms": None, "binding": binding,
                                                         "profile_generation": 0}) + "\n").encode())
        with mock.patch.object(console, "LOGIN_SOCKET", str(self.sock)):
            self.assertIsNone(console.holder_quota("codex", CID))
            self.assertIsNone(console.holder_quota("meta", CID))
            self.assertEqual(self.fake.requests, [])
            self.assertEqual(console.holder_quota("grok", CID), (WINDOW, NOW_MS, None))
        self.assertEqual([json.loads(r) for r in self.fake.requests], [{"op": "kvota_detail", "connection": CID}])

    def test_old_launcher_falls_back_to_quota_without_plan(self):
        old = {"window": WINDOW, "observed_at_ms": NOW_MS, "end_ms": None}
        conn = mock.Mock()
        with mock.patch.object(console, "_ask", side_effect=[(conn, {"error": "denied"}), (conn, {"error": "denied"}),
                                                             (conn, old)]) as ask:
            self.assertEqual(console.holder_quota("grok", CID), (WINDOW, NOW_MS, None))
        self.assertEqual([call.args[1] for call in ask.call_args_list], ["kvota_detail", "kvota_plan", "kvota"])
        self.assertIsNone(console.holder_plan(CID, NOW_MS))


    def test_holder_quota_default_path_missing(self):
        with mock.patch.object(console, "LOGIN_SOCKET", str(self.sock)):
            self.assertIsNone(console.holder_quota("grok", CID))

    def test_holder_quota_never_raises(self):
        with mock.patch.object(console.HolderLogin, "quota", side_effect=RuntimeError("boom")):
            self.assertIsNone(console.holder_quota("grok", CID))


class ObservationTest(unittest.TestCase):
    """provider_observations.collect('grok'): without a console account the launcher's sample is used."""

    def test_collect_uses_holder_quota(self):
        import provider_observations as po
        gen = "11111111-2222-4333-8444-555555555555"
        with mock.patch.object(po.grok_account, "read_subscription_sample", return_value=None), \
                mock.patch.object(po.grok_holder_login, "holder_quota",
                                  return_value=(WINDOW, NOW_MS, 1_767_225_600_456)) as hq:
            got = po.collect("grok", "subscription", seat_id=7, connection_generation=gen)
        hq.assert_called_once_with("grok", gen)
        self.assertEqual((got["status"], got["observed_at"], got["observed_at_ms"], got["grok_reset_ms"],
                          got["windows"]), ("observed", NOW_MS // 1000, NOW_MS, 1_767_225_600_456, [WINDOW]))

    def test_collect_account_first(self):
        import provider_observations as po
        with mock.patch.object(po.grok_account, "read_subscription_sample",
                               return_value=(WINDOW, NOW_MS, None)), \
                mock.patch.object(po.grok_holder_login, "holder_quota", side_effect=AssertionError("asked")):
            got = po.collect("grok", "subscription", seat_id=7, connection_generation=GEN)
        self.assertEqual(got["status"], "observed")

    def test_collect_none(self):
        import provider_observations as po
        with mock.patch.object(po.grok_account, "read_subscription_sample", return_value=None), \
                mock.patch.object(po.grok_holder_login, "holder_quota", return_value=None):
            got = po.collect("grok", "subscription", seat_id=7, connection_generation=GEN)
        self.assertEqual((got["status"], got["observed_at"], got["windows"]), ("unavailable", None, []))


if __name__ == "__main__":
    unittest.main(verbosity=2)
