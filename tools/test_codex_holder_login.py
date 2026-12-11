#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""R6a-CX: Codex sign-in of the holder's persistent profile through the bridge helper and login socket checks.

The device output follows the official client 0.173.0 checked without an account (link line, code prompt with
"expires in 15 minutes", code alone on the next line). A synthetic CLI stands in for the pinned client."""
from dataclasses import replace
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import codex_device_challenge as cdc  # noqa: E402
import grok_profile_login as helper  # noqa: E402
import provider_bridge_catalog as catalog  # noqa: E402

CID = "aaaaaaaa-bbbb-4ccc-8ddd-0000000000cc"
CODE = "Q7RK-5TZ2M"
DEVICE = ("\x1b[1mWelcome to Codex\x1b[0m [v0.173.0]\nOpenAI's command-line coding agent\n\n"
          "Follow these steps to sign in with ChatGPT using device code authorization:\n\n"
          "1. Open this link in your browser and sign in to your account\n"
          "   \x1b[94mhttps://auth.openai.com/codex/device\x1b[0m\n\n"
          "2. Enter this one-time code \x1b[90m(expires in 15 minutes)\x1b[0m\n"
          "   \x1b[94m" + CODE + "\x1b[0m\n\n"
          "Continue only if you started this login in Codex. If a website or another person gave you this code, cancel.\n")

FAKE = r'''#!/usr/bin/env python3
import os, sys, time
home = os.environ["CODEX_HOME"]; mode = open(os.environ["HOME"] + "/../../../../../fake-mode").read().strip()
args = sys.argv[1:]
if args[-2:] == ["login", "status"]:
    if os.path.exists(home + "/auth.json"):
        print("Logged in using ChatGPT"); sys.exit(0)
    sys.stderr.write("Not logged in\n"); sys.exit(1)
if args[-2:] == ["app-server", "--stdio"]:
    import json
    open(os.environ["HOME"] + "/../../../../../calls", "a").write("app-server\n")
    for line in sys.stdin:
        req = json.loads(line)
        if "id" not in req:
            continue
        if req["method"] == "initialize":
            result = {"userAgent": "fake"}
        elif mode == "slow":
            time.sleep(60); result = {}
        else:
            result = {"rateLimitsByLimitId": {"codex": {"limitId": "codex", "planType": "plus",
                      "primary": {"usedPercent": 17, "windowDurationMins": 300, "resetsAt": 1999999999},
                      "secondary": {"usedPercent": 4, "windowDurationMins": 10080, "resetsAt": 2000000999}},
                      "other": {"limitId": "other", "primary": {"usedPercent": 99}}},
                      "account": {"email": "ucet@example.invalid"}}
        sys.stdout.write(json.dumps({"id": req["id"], "result": result}) + "\n"); sys.stdout.flush()
    sys.exit(0)
if args[-2:] == ["login", "--device-auth"]:
    sys.stdout.write(open(os.environ["HOME"] + "/../../../../../fake-device").read()); sys.stdout.flush()
    if mode == "approve":
        time.sleep(0.3); open(home + "/auth.json", "w").write("{}"); sys.exit(0)
    time.sleep(30); sys.exit(1)
sys.exit(2)
'''


class Checks(unittest.TestCase):
    def test_challenge_of_the_official_output(self):
        raw = DEVICE.encode()
        self.assertEqual(cdc.challenge(raw), {"url": cdc.VERIFY_URL, "code": CODE})
        self.assertEqual(cdc.provider_seconds(raw), 900)
        cut = raw[:raw.index(CODE.encode())]
        self.assertIsNone(cdc.challenge(cut))  # code not yet printed

    def test_foreign_or_doubled_links_and_bad_codes_never_pass(self):
        for bad in (DEVICE.replace("https://auth.openai.com/codex/device", "https://evil.test/codex/device"),
                    DEVICE.replace("codex/device\x1b", "codex/device?user_code=X\x1b"),
                    DEVICE + "https://auth.openai.com/codex/device\n",
                    DEVICE.replace(CODE, "Q7RK 5TZ2M"), DEVICE.replace(CODE, "Q7RK_5TZ2M"),
                    DEVICE.replace(CODE, "ABC"), DEVICE.replace(CODE, "A" * 25)):
            with self.subTest(bad=bad[-140:]):
                self.assertIsNone(cdc.challenge(bad.encode()))

    def test_launcher_shape(self):
        good = {"url": cdc.VERIFY_URL, "code": CODE, "seconds": 900}
        self.assertTrue(cdc.valid(good))
        for bad in (dict(good, seconds=901), dict(good, seconds=0), dict(good, seconds="900"),
                    dict(good, url=cdc.VERIFY_URL + "?x=1"), dict(good, code="bad code"), dict(good, extra=1),
                    {"url": "https://accounts.x.ai/oauth2/device?user_code=MRKR-7Q2Z", "code": "MRKR-7Q2Z",
                     "seconds": 600}):
            with self.subTest(bad=bad):
                self.assertFalse(cdc.valid(bad))

    def test_verdict_only_a_chatgpt_sign_in(self):
        self.assertEqual(cdc.verdict(0, b"Logged in using ChatGPT\n"), (True, "ok"))
        self.assertEqual(cdc.verdict(1, b"Not logged in\n"), (False, "odhlaseny"))
        self.assertEqual(cdc.verdict(0, b"Logged in using an API key - sk-...\n"), (False, "api_kluc"))
        self.assertEqual(cdc.verdict(0, b"something else\n"), (False, "neznamy_vystup"))
        self.assertEqual(cdc.verdict(2, b"Logged in using ChatGPT\n"), (False, "rc_nenulove"))
        self.assertEqual(cdc.verdict(None, None), (False, "cli_nespustena"))


class Helper(unittest.TestCase):
    """grok_profile_login.serve with "provider": "codex" against the synthetic client in a private owner state."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        os.chmod(root, 0o700)
        self.state = root / "state"
        self.state.mkdir(mode=0o700)
        fake = root / "codex"
        fake.write_text(FAKE)
        fake.chmod(0o700)
        # HOME is <state>/providers/codex/1/subscription: the synthetic client finds its two control files five up.
        (root / "fake-device").write_text(DEVICE)
        self.mode = root / "fake-mode"
        self.mode.write_text("approve")
        patch = mock.patch.dict(catalog.PROVIDERS, codex=replace(catalog.PROVIDERS["codex"], binary=fake, available=None))
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.tmp.cleanup)

    def run_helper(self, op):
        setup = dict(op=op, connection=CID, account=1, owner_state=str(self.state), provider="codex")
        sink = io.BytesIO()
        helper.serve(io.BytesIO((json.dumps(setup) + "\n").encode()), sink)
        return [json.loads(line) for line in sink.getvalue().splitlines()]

    def test_state_signed_out_then_login_and_verified(self):
        self.assertEqual(self.run_helper("stav"), [{"stav": "NEOVERENE", "dovod": "odhlaseny"}])
        events = self.run_helper("login")
        self.assertEqual(events, [{"url": cdc.VERIFY_URL, "code": CODE, "seconds": 900},
                                  {"stav": "OVERENE", "dovod": "ok"}])
        self.assertTrue(cdc.valid(events[0]))
        self.assertTrue((self.state / "providers/codex/1/subscription/.codex/auth.json").exists())
        self.assertEqual(self.run_helper("stav"), [{"stav": "OVERENE", "dovod": "ok"}])

    def test_quota_reads_only_the_codex_windows_and_keeps_the_login(self):
        self.run_helper("login")
        auth = self.state / "providers/codex/1/subscription/.codex/auth.json"
        before = auth.stat()
        events = self.run_helper("kvota")
        self.assertEqual(len(events), 1)
        reply = events[0]
        self.assertEqual(set(reply), {"windows", "observed_at"})
        self.assertEqual(reply["windows"], [
            {"window_key": "primary", "used_percent": 17, "window_minutes": 300, "resets_at": 1999999999},
            {"window_key": "secondary", "used_percent": 4, "window_minutes": 10080, "resets_at": 2000000999}])
        self.assertNotIn("plus", json.dumps(reply))
        self.assertNotIn("ucet@", json.dumps(reply))
        after = auth.stat()
        self.assertEqual((after.st_ino, after.st_size, after.st_mtime_ns),
                         (before.st_ino, before.st_size, before.st_mtime_ns))
        from nexus_bridge_launcher import HolderLogin
        self.assertEqual(HolderLogin.quota_reply(reply, "codex"), reply)

    def test_quota_waits_for_the_holder_turn_and_then_fails_closed(self):
        self.run_helper("login")
        import provider_application
        app = helper.application(dict(op="kvota", connection=CID, account=1, owner_state=str(self.state),
                                      provider="codex"))
        with mock.patch.object(helper, "BUSY_RETRY_SECONDS", 0.5), app.locked_profile():
            with self.assertRaises(helper.Stop) as stop:
                self.run_helper("kvota")
        self.assertEqual(str(stop.exception), "profil_obsadeny")
        calls = Path(self.tmp.name) / "calls"
        self.assertFalse(calls.exists() and "app-server" in calls.read_text())

    def test_quota_launcher_shape_refuses_anything_else(self):
        from nexus_bridge_launcher import HolderLogin, LoginRefused
        good = {"window_key": "primary", "used_percent": 1, "window_minutes": None, "resets_at": None}
        for bad in ({"windows": [good], "observed_at": 5, "plan": "plus"},
                    {"windows": [dict(good, email="x")], "observed_at": 5},
                    {"windows": [good, good], "observed_at": 5},
                    {"windows": [dict(good, used_percent=101)], "observed_at": 5},
                    {"windows": [good], "observed_at": "5"},
                    {"window": None, "observed_at_ms": 5, "end_ms": None}):
            with self.subTest(bad=bad), self.assertRaises(LoginRefused):
                HolderLogin.quota_reply(bad, "codex")
        self.assertEqual(HolderLogin.quota_reply({"windows": [], "observed_at": 5}, "codex"),
                         {"windows": [], "observed_at": 5})

    def test_foreign_link_sends_nothing(self):
        (Path(self.tmp.name) / "fake-device").write_text(DEVICE.replace("auth.openai.com", "evil.test"))
        self.mode.write_text("wait")
        with mock.patch.object(cdc, "CHALLENGE_SECONDS", 2):
            with self.assertRaises(helper.Stop) as stop:
                self.run_helper("login")
        self.assertIn(str(stop.exception), ("challenge_timeout", "challenge_neplatny"))

    def test_grok_setup_without_provider_is_unchanged(self):
        grok = mock.patch.dict(catalog.PROVIDERS, grok=replace(catalog.PROVIDERS["grok"], available=None))
        grok.start()
        self.addCleanup(grok.stop)
        self.assertEqual(helper.application(dict(op="stav", connection=CID, account=1,
                                                 owner_state=str(self.state))).provider.key, "grok")
        for bad in (dict(provider="claude"), dict(provider="codex", extra=1)):
            with self.subTest(bad=bad), self.assertRaises(helper.Stop):
                helper.application(dict(op="stav", connection=CID, account=1, owner_state=str(self.state), **bad))


if __name__ == "__main__":
    unittest.main(verbosity=2)
