#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""2001247 R7: the public limits overview never carries the registration e-mail of kvota_detail.

grok_limits.studio_services(include_registration=False) does not put the e-mail into the public projection
(test_grok_kvota_detail.py). This test checks the second line in owner_overview._provider_limits: a Grok card that
still holds an e-mail ('@' anywhere, or context.registration_account) is dropped from the public snapshot, while the
same card without it passes. Mutant: owner_overview without the '@' check lets the leaked card through (must fail).
No network, credentials, database or application. Run: cd tools && python3 -B test_grok_detail_public_guard.py"""
from datetime import datetime, timedelta
import importlib
import json
from pathlib import Path
import sys
import types
import unittest
from unittest import mock

FOUNDATION = Path(__file__).resolve().parent.parent / "foundation"
sys.path.insert(0, str(FOUNDATION))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import grok_holder_login as console  # noqa: E402
import grok_limits  # noqa: E402
import test_grok_kvota_detail as k  # noqa: E402

EMAIL = k.DETAIL["registration"]["email"]
SCOPE = {("grok", k.CID): {"provider_key": "grok", "connection_id": k.CID, "seat_id": 41, "generation": 41,
                           "access_mode": "subscription", "access_method": "grok_device", "identity_ok": True}}


def card(include_registration):
    """The card _v2 builds for the bound detail of kvota_detail (as ProjectionTest.card of test_grok_kvota_detail)."""
    stamp = datetime(2026, 12, 12, 18, 0, 0, 123000)
    row = dict(measured_at=stamp, now_utc=stamp + timedelta(seconds=5), bound_at=stamp - timedelta(hours=1),
               fresh_seconds=60, identity_ok=1, authenticated=1, evidence="official_app",
               instance_uuid="5f0c3a52-8d3e-4c55-9e0b-0a1b2c3d4e5f")
    console._plan_sample = (k.CID, grok_limits._milliseconds(stamp), console.checked_detail(k.DETAIL), dict(k.BINDING))
    service = dict(provider_id="grok", connection_id=k.CID, connection_label="Grok", service_id="build",
                   service_label="Grok Build", access_mode="subscription", connection_state="connected",
                   windows=[dict(window_id="service", label="Kvóta služby", status="unknown", reason="not_reported")])
    with mock.patch("grok_account.cached_limit_details", return_value=None):
        return grok_limits._v2(service, row, False, include_registration, k.Cursor(dict(k.SNAP)))


def public(overview, grok_cards):
    with mock.patch.object(overview, "require_active_owner", return_value="owner-thread"), \
            mock.patch.object(overview, "_scope", return_value=SCOPE), \
            mock.patch.object(overview, "_claude_services", return_value=[]), \
            mock.patch.object(overview, "_qwen_services", return_value=[]), \
            mock.patch.object(overview, "_meta_services", return_value=[]), \
            mock.patch.object(overview.grok_limits, "studio_services", return_value=grok_cards):
        return overview._provider_limits(object(), "owner-thread", SCOPE, 1, None)


class PublicGuard(unittest.TestCase):
    overview = None

    @classmethod
    def setUpClass(cls):
        if cls.overview is None:
            cls.overview = importlib.import_module("owner_overview")

    def setUp(self):
        self.clean = card(False)
        self.assertNotIn("@", json.dumps(self.clean))
        self.assertIn("plan", self.clean.get("context", {}), "fixture: the bound detail is shown")
        from provider_limits_schema import valid_service
        self.assertTrue(valid_service(dict(self.clean, generation=41)), "fixture: a valid public card")

    def test_clean_public_card_passes(self):
        services = public(self.overview, [self.clean])["services"]
        self.assertEqual([s["connection_id"] for s in services], [k.CID])

    def test_private_card_never_reaches_the_public_snapshot(self):
        private = card(True)
        self.assertEqual(private["context"]["registration_account"]["label"], EMAIL)
        snapshot = public(self.overview, [private])
        self.assertEqual(snapshot["services"], [])
        self.assertNotIn(EMAIL, json.dumps(snapshot))

    def test_leaked_email_anywhere_drops_the_card(self):
        leaked = []
        context = json.loads(json.dumps(self.clean["context"]))
        context["plan"]["name"] = EMAIL
        leaked.append(dict(self.clean, context=context))
        leaked.append(dict(self.clean, connection_label=EMAIL))
        for service in leaked:
            with self.subTest(service=service.get("connection_label")):
                snapshot = public(self.overview, [service])
                self.assertEqual(snapshot["services"], [])
                self.assertNotIn("@", json.dumps(snapshot))


def mutant():
    """owner_overview without the '@' check: the leaked card must make the suite fail."""
    source = (FOUNDATION / "owner_overview.py").read_text(encoding="utf-8")
    changed = source.replace(' or "@" in json.dumps(service):', ":")
    if changed == source:
        raise SystemExit("mutant: no change")
    module = types.ModuleType("owner_overview_mutant")
    module.__file__ = str(FOUNDATION / "owner_overview.py")
    exec(compile(changed, module.__file__, "exec"), module.__dict__)

    class Mutant(PublicGuard):
        overview = module
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(Mutant))
    result = unittest.TextTestRunner(stream=open("/dev/null", "w")).run(suite)
    return not result.wasSuccessful()


if __name__ == "__main__":
    result = unittest.main(exit=False).result
    caught = mutant()
    print("mutant owner_overview bez kontroly @: " + ("caught" if caught else "MISSED"))
    sys.exit(0 if result.wasSuccessful() and caught else 1)
