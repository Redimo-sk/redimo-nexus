# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""The API worker rule and a positive quota are independent. No DB or provider calls."""
from datetime import datetime, timedelta
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import agent_readiness as readiness


class ApiRule(unittest.TestCase):
    def setUp(self):
        now = datetime(2026, 12, 12, 12)
        self.cid = "12345678-0000-4000-8000-012345678901"
        self.row = dict(agent_key="sample", display_name="Sample", provider_key="grok", seat_id=1,
                        seat_key="seat", local_manager=0, device=None, connection_id=self.cid, identity_ok=1,
                        access_mode="api", access_method="xai_vault_api", api_allowed=0, busy_count=0,
                        bound_at=now-timedelta(seconds=60), measured_at=now, received_at=now, now_utc=now,
                        fresh_seconds=120, authenticated=1, availability="ready", evidence="official_api",
                        quota_policy="numeric", required_windows="credits", last_ack_at=None, last_reply_at=None)
        self.windows = [dict(window_kind="credits", remaining_amount=8, used_pct=None, resets_at=None,
                             source="provider_portal", bound_evidence=1, error_code=None,
                             window_absent=0, measured_at=now)]

    def check_route(self, expected, quota):
        row = self.row
        route = (row["agent_key"], row["provider_key"], row["access_mode"], row["access_method"], self.cid)
        cur = Mock()
        cur.fetchone.return_value = row
        cur.fetchall.return_value = self.windows
        direct = readiness._decision(row, self.windows, self.cid)
        gated = readiness.route_gate(cur, 7, *route)
        self.assertEqual(gated, direct)
        self.assertEqual(gated["quota"], quota)
        self.assertIs(gated["dispatchable"], expected)
        self.assertEqual(readiness.select_ecosystem_route(cur, 7, [route]), gated if expected else None)
        return gated

    def test_numeric_credit_requires_explicit_api_rule(self):
        for local in (0, 1):
            for flag in (1, 0, None, "0", 2):
                with self.subTest(local=local, api_allowed=flag):
                    self.row.update(local_manager=local, api_allowed=flag)
                    result = self.check_route(flag == 1, "positive")
                    self.assertEqual(result["reasons"], [] if flag == 1 else ["api_not_allowed"])

    def test_unpublished_requires_current_rule_and_evidence(self):
        self.row.update(quota_policy="official_api_unpublished", required_windows="",
                        last_reply_at=self.row["measured_at"])
        self.check_route(False, "positive")  # An optional numeric window must not override the rule.
        self.windows = []
        self.check_route(False, "unknown")
        self.row["api_allowed"] = 1
        self.check_route(True, "unpublished_verified")
        self.row["last_reply_at"] = None
        self.check_route(False, "unknown")

    def test_subscription_and_exhaustion_are_unchanged(self):
        self.windows[0]["remaining_amount"] = 0
        self.row["api_allowed"] = 1
        self.check_route(False, "exhausted")
        self.windows[0]["remaining_amount"] = 8
        self.row.update(access_mode="subscription", access_method="grok_device", evidence="official_app",
                        api_allowed=0)
        self.check_route(True, "positive")


if __name__ == "__main__":
    unittest.main()
