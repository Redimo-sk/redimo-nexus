#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""2001247 console side of op 'kvota_detail' (socket v1 of the Grok bridge launcher).

A fake launcher on a temporary Unix socket answers one line per connection. The console accepts the bound detail
only for exactly this connection in subscription mode, filters it again, keeps the window when only the detail is
unknown, falls back only on {"error": "denied"} and shows the detail only after the owner's own snapshot confirms
the binding. The registration e-mail reaches only the private projection. No network, credentials or application.
Run: cd tools && python3 -B test_grok_kvota_detail.py"""
from datetime import datetime, timedelta
import json
import logging
from pathlib import Path
import socket
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "foundation"))
import grok_holder_login as console  # noqa: E402
import grok_limits  # noqa: E402

CID = "0b3c1f7e-5d6a-4c2b-9e8f-1a2b3c4d5e6f"
OTHER = "9d8c7b6a-5d6a-4c2b-9e8f-1a2b3c4d5e6f"
NOW_MS = 1_765_380_000_123
END_MS = NOW_MS + 10 * 86_400_000
WINDOW = {"kind": "credits", "used_pct": 12.5, "resets_at": 1_767_225_600, "source": "device_app"}
HOLDER = "a1" * 32  # R7 kolo 2, nález 2: the opaque holder reference of the launcher
BINDING = {"connection": CID, "generation": 41, "owner": 3, "project": 9, "thread": 17, "agent": 5,
           "mode": "subscription", "holder": HOLDER}
DETAIL = {"plan": "SuperGrok", "start_ms": NOW_MS - 86_400_000, "end_ms": END_MS, "cycle": "monthly",
          "prepaidBalance": 250, "onDemandCap": 0, "onDemandUsed": 0, "monthlyLimit": 3000, "used": 120,
          "unified": True, "on_demand_enabled": False,
          "registration": {"subject": "user-1234", "email": "owner@example.test"}}
ERRORS = ("neplatne_spojenie", "nepripravene", "prebieha", "vyprsalo", "zlyhanie")


def reply(**changes):
    base = {"window": WINDOW, "observed_at_ms": NOW_MS, "end_ms": END_MS, "binding": dict(BINDING),
            "profile_generation": 0, "detail": json.loads(json.dumps(DETAIL))}
    for key, value in changes.items():
        if value is KeyError:
            base.pop(key)
        else:
            base[key] = value
    return base


class FakeLauncher:
    """Answers each request line from `answers` (op -> bytes or dict); records the requests."""

    def __init__(self, path, answers):
        self.path, self.answers, self.requests = str(path), answers, []
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(self.path)
        self.srv.listen(4)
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
                req = json.loads(data.split(b"\n", 1)[0])
                self.requests.append(req)
                answer = self.answers.get(req["op"], {"error": "denied"})
                if isinstance(answer, dict):
                    answer = (json.dumps(answer) + "\n").encode()
                conn.sendall(answer)

    def close(self):
        self.srv.close()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sock = Path(self.tmp.name) / "login.sock"
        self.fake = None
        console._plan_sample = None

    def tearDown(self):
        if self.fake:
            self.fake.close()
        self.tmp.cleanup()
        console._plan_sample = None

    def read(self, answers):
        self.fake = FakeLauncher(self.sock, answers)
        with mock.patch.object(console, "LOGIN_SOCKET", str(self.sock)), self.assertNoLogs(level=logging.DEBUG):
            return console.holder_quota("grok", CID)

    def ops(self):
        return [r["op"] for r in self.fake.requests]


class SocketTest(Base):
    def test_ok_keeps_window_and_bound_detail(self):
        self.assertEqual(self.read({"kvota_detail": reply()}), (WINDOW, NOW_MS, END_MS))
        self.assertEqual(self.fake.requests, [{"op": "kvota_detail", "connection": CID}])
        seen = []
        got = console.holder_detail(CID, NOW_MS, lambda b: seen.append(b) or True)
        self.assertEqual(seen, [BINDING])
        expected = dict(DETAIL, registration=("user-1234", "owner@example.test"))
        self.assertEqual(got, expected)
        self.assertIsNone(console.holder_detail(CID, NOW_MS, lambda b: False))
        self.assertIsNone(console.holder_detail(CID, NOW_MS + 1, lambda b: True), "another observation")
        self.assertIsNone(console.holder_detail(OTHER, NOW_MS, lambda b: True), "another connection")
        self.assertIsNone(console.holder_plan(CID, NOW_MS), "a bound plan never bypasses the binding check")

    def test_check_raising_is_refusal(self):
        self.read({"kvota_detail": reply()})
        self.assertIsNone(console.holder_detail(CID, NOW_MS, mock.Mock(side_effect=RuntimeError("db"))))
        self.assertIsNone(console.holder_detail(CID, NOW_MS, lambda b: 1), "only True confirms")

    def test_every_error_ends_without_fallback(self):
        for code in ERRORS:
            with self.subTest(code=code):
                self.tearDown()
                self.setUp()
                self.assertIsNone(self.read({"kvota_detail": {"error": code},
                                             "kvota_plan": {"window": WINDOW, "observed_at_ms": NOW_MS,
                                                            "end_ms": None},
                                             "kvota": {"window": WINDOW, "observed_at_ms": NOW_MS,
                                                       "end_ms": None}}))
                self.assertEqual(self.ops(), ["kvota_detail"])
                self.assertIsNone(console._plan_sample)

    def test_denied_falls_back_to_plan_then_quota(self):
        old = {"window": WINDOW, "observed_at_ms": NOW_MS, "end_ms": None}
        self.assertEqual(self.read({"kvota_plan": dict(old, plan="Super"), "kvota": old}), (WINDOW, NOW_MS, None))
        self.assertEqual(self.ops(), ["kvota_detail", "kvota_plan"])
        self.assertEqual(console.holder_detail(CID, NOW_MS, lambda b: False), {"plan": "Super"},
                         "a legacy plan carries no binding and no other detail")
        self.assertEqual(console.holder_plan(CID, NOW_MS), "Super")
        self.tearDown()
        self.setUp()
        self.assertEqual(self.read({"kvota": old}), (WINDOW, NOW_MS, None))
        self.assertEqual(self.ops(), ["kvota_detail", "kvota_plan", "kvota"])
        self.assertIsNone(console._plan_sample)

    def test_foreign_or_malformed_binding_drops_everything(self):
        bad = [dict(BINDING, connection=OTHER), dict(BINDING, mode="api"), dict(BINDING, generation=0),
               dict(BINDING, owner=True), dict(BINDING, thread="17"), dict(BINDING, agent=2**64),
               {k: v for k, v in BINDING.items() if k != "project"}, dict(BINDING, seat=1), None, [],
               {k: v for k, v in BINDING.items() if k != "holder"}, dict(BINDING, holder="A1" * 32),
               dict(BINDING, holder="a1" * 31), dict(BINDING, holder=1)]
        for binding in bad:
            with self.subTest(binding=binding):
                self.tearDown()
                self.setUp()
                self.assertIsNone(self.read({"kvota_detail": reply(binding=binding)}))
                self.assertEqual(self.ops(), ["kvota_detail"])
                self.assertIsNone(console._plan_sample)

    def test_malformed_reply_drops_everything(self):
        for changes in ({"binding": KeyError}, {"profile_generation": KeyError}, {"profile_generation": -1},
                        {"profile_generation": True}, {"observed_at_ms": 0}, {"window": []}, {"end_ms": "x"},
                        {"extra": 1}):
            with self.subTest(changes=changes):
                self.tearDown()
                self.setUp()
                self.assertIsNone(self.read({"kvota_detail": reply(**changes)}))

    def test_unknown_detail_key_drops_only_the_detail(self):
        for detail in (dict(DETAIL, account_id="x"), dict(DETAIL, plan="Gold"), dict(DETAIL, used=-1),
                       dict(DETAIL, cycle=["weekly"]), dict(DETAIL, unified=1),
                       dict(DETAIL, registration={"subject": "user-1234", "email": "a@b@c"}),
                       dict(DETAIL, registration={"subject": "user-1234", "email": "a@b.test", "x": 1}), []):
            with self.subTest(detail=detail):
                self.tearDown()
                self.setUp()
                self.assertEqual(self.read({"kvota_detail": reply(detail=detail)}), (WINDOW, NOW_MS, END_MS))
                self.assertIsNone(console._plan_sample)
                self.assertIsNone(console.holder_detail(CID, NOW_MS, lambda b: True))

    def test_reply_size(self):
        long_window = dict(WINDOW, source="d" * 2500)  # over the old 1024-byte line, within 4096
        self.assertEqual(self.read({"kvota_detail": reply(window=long_window)}), (long_window, NOW_MS, END_MS))
        self.tearDown()
        self.setUp()
        self.assertIsNone(self.read({"kvota_detail": reply(window=dict(WINDOW, source="d" * 4100))}))
        self.assertEqual(self.ops(), ["kvota_detail"])

    def test_codex_unchanged(self):
        self.assertIsNone(console.HolderLogin(str(self.sock), provider="codex").quota_detail(CID))


class Cursor:
    def __init__(self, snapshot):
        self.snapshot, self.calls = snapshot, []

    def execute(self, sql, params):
        self.calls.append((sql, params))

    def fetchone(self):
        return self.snapshot


SNAP = {"generations": 1, "generation": 41, "owners": 1, "owner": 3, "canonical": 1, "agents": 1, "agent": 5,
        "live": 1}


class SnapshotTest(unittest.TestCase):
    def test_match(self):
        cur = Cursor(dict(SNAP))
        self.assertTrue(grok_limits._binding_current(cur, CID)(dict(BINDING)))
        # R7 kolo 1, nález 1: the live binding is read for exactly the launcher's binding.
        self.assertEqual(cur.calls[0][1], {"cid": CID, "generation": 41, "owner": 3, "project": 9, "thread": 17,
                                           "agent": 5, "holder": HOLDER})
        self.assertIn("holder_ref", cur.calls[0][0])
        self.assertIn("owner_grok_live_binding", cur.calls[0][0])

    def test_every_difference_refuses(self):
        for key, value in (("generations", 2), ("generation", 40), ("owners", 0), ("owner", 4),
                           ("canonical", 0), ("agents", 2), ("agent", 6), ("live", 0), ("live", 2)):
            with self.subTest(key=key):
                self.assertFalse(grok_limits._binding_current(Cursor(dict(SNAP, **{key: value})), CID)(dict(BINDING)))
        self.assertFalse(grok_limits._binding_current(Cursor(None), CID)(dict(BINDING)))
        self.assertFalse(grok_limits._binding_current(None, CID)(dict(BINDING)), "no cursor, no detail")
        self.assertFalse(grok_limits._binding_current(Cursor(dict(SNAP)), OTHER)(dict(BINDING)))
        self.assertFalse(grok_limits._binding_current(Cursor(dict(SNAP)), CID)(dict(BINDING, mode="api")))
        for key in ("generation", "owner", "project", "thread", "agent", "holder"):
            with self.subTest(missing=key):
                cur = Cursor(dict(SNAP))
                self.assertFalse(grok_limits._binding_current(cur, CID)(dict(BINDING, **{key: None})))
                self.assertEqual(cur.calls, [], "a malformed binding is refused before any statement")


class FinalConfirmationTest(Base):
    """R7 kolo 1, nález 1: owner_limit_cards confirms a private registration again in its last snapshot."""

    def test_registration_current(self):
        stamp = datetime(2026, 12, 12, 18, 0, 0, 123000)
        ms = grok_limits._milliseconds(stamp)
        at = grok_limits._utc(stamp)
        console._plan_sample = (CID, ms, console.checked_detail(DETAIL), dict(BINDING))
        self.assertTrue(grok_limits.registration_current(Cursor(dict(SNAP)), CID, at))
        self.assertFalse(grok_limits.registration_current(Cursor(dict(SNAP, live=0)), CID, at),
                         "the agent's scope ended after the read: no label")
        self.assertFalse(grok_limits.registration_current(Cursor(dict(SNAP)), OTHER, at))
        self.assertFalse(grok_limits.registration_current(Cursor(dict(SNAP)), CID, grok_limits._utc(stamp + timedelta(milliseconds=1))))
        self.assertFalse(grok_limits.registration_current(Cursor(dict(SNAP)), CID, "not a time"))
        console._plan_sample = (CID, ms, {"plan": "SuperGrok"}, None)
        self.assertFalse(grok_limits.registration_current(Cursor(dict(SNAP)), CID, at), "a legacy read has no binding")

    def test_label_must_be_the_sample_email(self):
        """R7 kolo 2, nález 1: the kept label is the email of exactly the confirmed sample."""
        stamp = datetime(2026, 12, 12, 18, 0, 0, 123000)
        at, ms = grok_limits._utc(stamp), grok_limits._milliseconds(stamp)
        console._plan_sample = (CID, ms, console.checked_detail(DETAIL), dict(BINDING))
        self.assertTrue(grok_limits.registration_current(Cursor(dict(SNAP)), CID, at, "owner@example.test"))
        self.assertFalse(grok_limits.registration_current(Cursor(dict(SNAP)), CID, at, "other@example.test"))

    def test_login_during_the_final_statement_drops_the_label(self):
        """R7 kolo 2, nález 1: a login that begins while the final snapshot runs (the statement still says live=1)."""
        stamp = datetime(2026, 12, 12, 18, 0, 0, 123000)
        at, ms = grok_limits._utc(stamp), grok_limits._milliseconds(stamp)
        console._plan_sample = (CID, ms, console.checked_detail(DETAIL), dict(BINDING))

        class LoginDuring(Cursor):
            def execute(self, sql, params=None):
                super().execute(sql, params)
                console._forget_detail(CID)
        self.assertFalse(grok_limits.registration_current(LoginDuring(dict(SNAP)), CID, at, "owner@example.test"))
        self.assertIsNone(console._plan_sample)


class NewLoginTest(Base):
    """R7 kolo 1, nález 5: a new login for the same connection ends the stored detail."""

    def test_begin_forgets_the_detail(self):
        self.read({"kvota_detail": reply()})
        self.assertIsNotNone(console.holder_detail(CID, NOW_MS, lambda b: True))
        login = console.HolderLogin(str(self.sock))
        with self.assertRaises(console.Unavailable):  # the fake launcher refuses 'stav'; the detail is gone anyway
            login.begin("owner-a", CID, 41)
        self.assertIsNone(console.holder_detail(CID, NOW_MS, lambda b: True))
        self.assertIsNone(console.holder_binding(CID, NOW_MS))

    def test_other_connection_keeps_its_detail(self):
        self.read({"kvota_detail": reply()})
        console._forget_detail(OTHER)
        self.assertIsNotNone(console.holder_detail(CID, NOW_MS, lambda b: True))

    def test_read_overlapping_a_login_is_not_stored(self):
        self.fake = FakeLauncher(self.sock, {"kvota_detail": reply()})
        real = console.HolderLogin.quota_detail
        def during_login(holder, cid):
            got = real(holder, cid)
            console._forget_detail(cid)  # a login started while the launcher answered
            return got
        with mock.patch.object(console, "LOGIN_SOCKET", str(self.sock)), \
                mock.patch.object(console.HolderLogin, "quota_detail", during_login):
            self.assertEqual(console.holder_quota("grok", CID), (WINDOW, NOW_MS, END_MS), "the window stays")
        self.assertIsNone(console._plan_sample)
        self.assertIsNone(console.holder_detail(CID, NOW_MS, lambda b: True))


class ProjectionTest(Base):
    """_v2 shows the bound detail only after the owner's snapshot; the e-mail only in the private projection."""

    def card(self, snapshot, include_registration):
        stamp = datetime(2026, 12, 12, 18, 0, 0, 123000)
        row = dict(measured_at=stamp, now_utc=stamp + timedelta(seconds=5), bound_at=stamp - timedelta(hours=1),
                   fresh_seconds=60, identity_ok=1, authenticated=1, evidence="official_app",
                   instance_uuid="5f0c3a52-8d3e-4c55-9e0b-0a1b2c3d4e5f")
        ms = grok_limits._milliseconds(stamp)
        console._plan_sample = (CID, ms, console.checked_detail(DETAIL), dict(BINDING))
        service = dict(provider_id="grok", connection_id=CID, connection_label=CID, service_id="build",
                       service_label="Grok Build", access_mode="subscription",
                       windows=[dict(window_id="service", label="Kvóta služby", status="unknown", reason="x")])
        with mock.patch("grok_account.cached_limit_details", return_value=None):
            return grok_limits._v2(service, row, False, include_registration, Cursor(snapshot))

    def test_public_projection_has_no_email(self):
        out = self.card(dict(SNAP), False)
        self.assertEqual(out["context"]["plan"], {"name": "SuperGrok"})
        self.assertNotIn("@", json.dumps(out))
        self.assertNotIn("registration_account", out["context"])

    def test_private_projection_has_registration(self):
        out = self.card(dict(SNAP), True)
        self.assertEqual(out["context"]["registration_account"]["label"], "owner@example.test")

    def test_mismatch_shows_no_detail(self):
        out = self.card(dict(SNAP, generation=40), True)
        self.assertNotIn("context", out)
        self.assertNotIn("@", json.dumps(out))


if __name__ == "__main__":
    unittest.main()
