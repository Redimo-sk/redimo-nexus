#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Console side of the Codex quota read through the bridge launcher (op 'kvota' on login.sock).

Confirmed shape (Rozhranie 2, 21:07Z): request {"op":"kvota","connection":"<CID>"}\\n, one answer, then close.
Success {"windows":[{window_key, used_percent, window_minutes, resets_at}, ...], "observed_at": <int s>};
error {"error": "<code>"}. HolderLogin(path, provider='codex').quota returns (windows, observed_at) only for exactly
the allowed keys and types, otherwise None; it never raises and logs nothing. holder_quota('codex', cid) uses the
same class; provider_observations.collect('codex') asks it only when the console's own account reports nothing.
A fake launcher on a temporary Unix socket answers one line and closes. No network, no credentials.
Run: cd tools && python3 -B test_codex_holder_quota.py"""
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
NOW = 1_765_380_000
W5 = {"window_key": "primary", "used_percent": 12, "window_minutes": 300, "resets_at": 1_765_390_000}
WW = {"window_key": "secondary", "used_percent": 40.5, "window_minutes": 10080, "resets_at": None}
WN = {"window_key": "primary", "used_percent": 0, "window_minutes": None, "resets_at": None}
GROK_WINDOW = {"kind": "credits", "used_pct": 12.5, "resets_at": 1_767_225_600, "source": "device_app"}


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


def line(reply):
    return (json.dumps(reply) + "\n").encode() if isinstance(reply, dict) else reply


class QuotaTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sock = Path(self.tmp.name) / "login.sock"
        self.fake = None

    def tearDown(self):
        if self.fake:
            self.fake.close()
        self.tmp.cleanup()

    def reset(self):
        if self.fake:
            self.fake.close()
            os.unlink(self.sock)
            self.fake = None

    def answer(self, reply):
        self.fake = FakeLauncher(self.sock, line(reply))
        with self.assertNoLogs(level=logging.DEBUG):
            return console.HolderLogin(str(self.sock), provider="codex").quota(CID)

    def none_for_each(self, replies):
        for reply in replies:
            with self.subTest(reply=reply if isinstance(reply, dict) else reply[:20]):
                self.assertIsNone(self.answer(reply))
                self.reset()

    def test_valid(self):
        self.assertEqual(self.answer({"windows": [W5, WW], "observed_at": NOW}), ([W5, WW], NOW))

    def test_valid_null_fields(self):
        self.assertEqual(self.answer({"windows": [WN], "observed_at": NOW}), ([WN], NOW))

    def test_empty_windows(self):
        self.assertEqual(self.answer({"windows": [], "observed_at": NOW}), ([], NOW))

    def test_keys_match_codex_adapter(self):
        """The element keys are those codex_adapter.read_subscription_windows() builds."""
        src = (Path(console.__file__).parent / "codex_adapter.py").read_text()
        start = src.index("def read_subscription_windows")
        body = src[start:src.index("\ndef ", start + 1)]
        for key in console.CODEX_WINDOW_KEYS:
            self.assertIn('"%s":' % key, body)
        self.assertEqual(console.CODEX_WINDOW_KEYS, {"window_key", "used_percent", "window_minutes", "resets_at"})

    def test_request_shape(self):
        self.answer({"windows": [W5], "observed_at": NOW})
        self.assertEqual(len(self.fake.requests), 1)
        req = self.fake.requests[0]
        self.assertTrue(req.endswith(b"\n") and req.count(b"\n") == 1, req)
        self.assertEqual(json.loads(req), {"op": "kvota", "connection": CID})

    def test_extra_or_missing_key_answer(self):
        self.none_for_each(({"windows": [W5], "observed_at": NOW, "x": 1},
                            {"windows": [W5]},
                            {"observed_at": NOW},
                            {"windows": [W5], "observed_at": NOW, "error": "zlyhanie"},
                            {"window": GROK_WINDOW, "observed_at_ms": NOW * 1000, "end_ms": None},
                            {}))

    def test_extra_or_missing_key_element(self):
        self.none_for_each(({"windows": [dict(W5, extra=1)], "observed_at": NOW},
                            {"windows": [{k: v for k, v in W5.items() if k != "resets_at"}], "observed_at": NOW},
                            {"windows": [{k: v for k, v in W5.items() if k != "window_key"}], "observed_at": NOW},
                            {"windows": [W5, dict(WW, used_pct=1)], "observed_at": NOW}))

    def test_bad_types(self):
        self.none_for_each((
            {"windows": [dict(W5, used_percent=True)], "observed_at": NOW},     # bool as percent
            {"windows": [dict(W5, used_percent=False)], "observed_at": NOW},
            {"windows": [dict(W5, used_percent=101)], "observed_at": NOW},      # out of range
            {"windows": [dict(W5, used_percent=-1)], "observed_at": NOW},
            {"windows": [dict(W5, used_percent=100.5)], "observed_at": NOW},
            {"windows": [dict(W5, used_percent="12")], "observed_at": NOW},     # string
            {"windows": [dict(W5, used_percent=None)], "observed_at": NOW},
            {"windows": [dict(W5, window_minutes="300")], "observed_at": NOW},  # string instead of int
            {"windows": [dict(W5, window_minutes=300.0)], "observed_at": NOW},
            {"windows": [dict(W5, window_minutes=True)], "observed_at": NOW},
            {"windows": [dict(W5, resets_at="1765390000")], "observed_at": NOW},
            {"windows": [dict(W5, resets_at=1.5)], "observed_at": NOW},
            {"windows": [dict(W5, resets_at=False)], "observed_at": NOW},
            {"windows": [dict(W5, window_key=1)], "observed_at": NOW},
            {"windows": [dict(W5, window_key=None)], "observed_at": NOW},
            {"windows": ["primary"], "observed_at": NOW},
            {"windows": [None], "observed_at": NOW},
            {"windows": {"primary": W5}, "observed_at": NOW},
            {"windows": None, "observed_at": NOW},
            {"windows": [W5], "observed_at": str(NOW)},
            {"windows": [W5], "observed_at": float(NOW)},
            {"windows": [W5], "observed_at": True},
            {"windows": [W5], "observed_at": 0},
            {"windows": [W5], "observed_at": -5},
            {"windows": [W5], "observed_at": None}))

    def test_percent_bounds_and_float(self):
        for used in (0, 100, 0.0, 100.0, 55.5):
            with self.subTest(used=used):
                item = dict(W5, used_percent=used)
                self.assertEqual(self.answer({"windows": [item], "observed_at": NOW}), ([item], NOW))
                self.reset()

    def test_error(self):
        self.none_for_each([{"error": code} for code in
                            ("nepripravene", "neplatne_spojenie", "prebieha", "vyprsalo", "zlyhanie")])

    def test_garbage_and_eof(self):
        self.none_for_each((b"not json\n", b"[1,2]\n", b"null\n", b"", b"x" * 2000))

    def test_timeout(self):
        with mock.patch.object(console, "QUOTA_SECONDS", 0.3):
            started = time.monotonic()
            self.assertIsNone(self.answer(None))
            self.assertLess(time.monotonic() - started, 5)

    def test_default_timeout(self):
        seen = []

        def ask(path, op, cid, seconds):
            seen.append((path, op, cid, seconds))
            raise OSError("no launcher")
        with mock.patch.object(console, "_ask", ask):
            self.assertIsNone(console.HolderLogin(str(self.sock), provider="codex").quota(CID))
        self.assertEqual(seen, [(str(self.sock), "kvota", CID, 70)])

    def test_missing_socket(self):
        with self.assertNoLogs(level=logging.DEBUG):
            self.assertIsNone(console.HolderLogin(str(self.sock), provider="codex").quota(CID))

    def test_holder_quota_codex(self):
        self.fake = FakeLauncher(self.sock, line({"windows": [W5], "observed_at": NOW}))
        with mock.patch.object(console, "CODEX_LOGIN_SOCKET", str(self.sock)), self.assertNoLogs(level=logging.DEBUG):
            self.assertEqual(console.holder_quota("codex", CID), ([W5], NOW))
            self.assertIsNone(console.holder_quota("meta", CID))
        self.assertEqual([json.loads(r) for r in self.fake.requests], [{"op": "kvota", "connection": CID}])

    def test_holder_quota_codex_uses_codex_class(self):
        made = []
        real = console.HolderLogin

        def spy(*args, **kw):
            made.append((args, kw))
            return real(*args, **kw)
        with mock.patch.object(console, "CODEX_LOGIN_SOCKET", str(self.sock)), \
                mock.patch.object(console, "HolderLogin", spy):
            console.holder_quota("codex", CID)
        self.assertEqual(made, [((str(self.sock),), {"provider": "codex"})])
        self.assertEqual(console.CODEX_LOGIN_SOCKET, console.LOGIN_SOCKET)
        # the Codex card's instance (onboarding) uses the same default login socket
        self.assertEqual(console.HolderLogin(provider="codex").path, console.CODEX_LOGIN_SOCKET)

    def test_holder_quota_codex_missing_socket(self):
        with mock.patch.object(console, "CODEX_LOGIN_SOCKET", str(self.sock)):
            self.assertIsNone(console.holder_quota("codex", CID))

    def test_holder_quota_never_raises(self):
        with mock.patch.object(console.HolderLogin, "quota", side_effect=RuntimeError("boom")):
            self.assertIsNone(console.holder_quota("codex", CID))
        with mock.patch.object(console, "_codex_quota", side_effect=RuntimeError("boom")), \
                mock.patch.object(console, "_ask", return_value=(mock.Mock(), {"windows": [], "observed_at": NOW})):
            self.assertIsNone(console.holder_quota("codex", CID))


class GrokUnchangedTest(unittest.TestCase):
    """The Grok shape is still the only one accepted for provider 'grok'; the Codex shape is not."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sock = Path(self.tmp.name) / "login.sock"
        self.fake = None

    def tearDown(self):
        if self.fake:
            self.fake.close()
        self.tmp.cleanup()

    def test_grok_shapes(self):
        grok = {"window": GROK_WINDOW, "observed_at_ms": NOW * 1000, "end_ms": None}
        for reply, expected in ((grok, (GROK_WINDOW, NOW * 1000, None)),
                                ({"windows": [W5], "observed_at": NOW}, None)):
            with self.subTest(reply=reply):
                self.fake = FakeLauncher(self.sock, line(reply))
                with mock.patch.object(console, "LOGIN_SOCKET", str(self.sock)):
                    self.assertEqual(console.holder_quota("grok", CID), expected)
                    self.assertEqual(console.HolderLogin(str(self.sock)).quota(CID), expected)
                self.fake.close()
                os.unlink(self.sock)
                self.fake = None

    def test_codex_shape_rejects_grok_answer(self):
        self.fake = FakeLauncher(self.sock, line({"window": GROK_WINDOW, "observed_at_ms": NOW * 1000,
                                                  "end_ms": None}))
        self.assertIsNone(console.HolderLogin(str(self.sock), provider="codex").quota(CID))


class ObservationTest(unittest.TestCase):
    """Bound observations must come from the selected holder bridge."""

    def collect(self, account, bridge, *, binding=True):
        import provider_observations as po
        hq = mock.Mock(return_value=bridge) if not isinstance(bridge, BaseException) else mock.Mock(side_effect=bridge)
        with mock.patch.object(po.codex_adapter, "read_subscription_windows", return_value=account) as shared, \
                mock.patch.object(po.grok_holder_login, "holder_quota", hq):
            selected = {"seat_id": 7, "connection_generation": CID} if binding else {}
            got = po.collect("codex", "subscription", **selected)
        if binding:
            shared.assert_not_called()
        else:
            shared.assert_called_once_with()
        return got, hq

    def test_unbound_diagnostic_uses_console_account(self):
        got, hq = self.collect([W5], AssertionError("asked the bridge"), binding=False)
        hq.assert_not_called()
        self.assertEqual((got["status"], got["windows"]), ("observed", [W5]))
        self.assertLessEqual(abs(got["observed_at"] - time.time()), 2)

    def test_bound_observation_uses_only_selected_holder(self):
        for account in (None, [], [dict(W5, used_percent=99)]):
            with self.subTest(account=account):
                got, hq = self.collect(account, ([W5, WW], NOW))
                hq.assert_called_once_with("codex", CID)
                self.assertEqual((got["status"], got["observed_at"], got["windows"], got["source"]),
                                 ("observed", NOW, [W5, WW], "codex_rate_limits"))
                self.assertNotIn("observed_at_ms", got)

    def test_bridge_empty_windows_unavailable(self):
        got, hq = self.collect(None, ([], NOW))
        hq.assert_called_once_with("codex", CID)
        self.assertEqual((got["status"], got["observed_at"], got["windows"]), ("unavailable", None, []))

    def test_bridge_none_unavailable(self):
        got, _ = self.collect([W5], None)
        self.assertEqual((got["status"], got["observed_at"], got["windows"]), ("unavailable", None, []))

    def test_real_holder_quota_missing_socket(self):
        import provider_observations as po
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(po.codex_adapter, "read_subscription_windows", return_value=None), \
                mock.patch.object(console, "CODEX_LOGIN_SOCKET", str(Path(tmp) / "none.sock")):
            got = po.collect("codex", "subscription", seat_id=7, connection_generation=CID)
        self.assertEqual((got["status"], got["windows"]), ("unavailable", []))

    def test_api_mode_not_asked(self):
        import provider_observations as po
        with mock.patch.object(po.grok_holder_login, "holder_quota", side_effect=AssertionError("asked")):
            got = po.collect("codex", "api", seat_id=7, connection_generation=CID)
        self.assertEqual(got["status"], "unsupported")

    def test_dispatch_accepts_bridge_windows(self):
        """agent_dispatch.convert_windows maps the bridge's windows like the console account's (int percent)."""
        import agent_dispatch
        got = agent_dispatch.convert_windows([W5, dict(WW, used_percent=40)])
        self.assertEqual(sorted((w["kind"], w["used_pct"]) for w in got), [("five_hour", 12), ("weekly", 40)])


if __name__ == "__main__":
    unittest.main(verbosity=2)
