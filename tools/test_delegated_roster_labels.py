# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Exercise the owner and delegated roster serializers with synthetic DB rows."""
from datetime import datetime
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
from agent_readiness import roster, roster_l0


class RosterCursor:
    def __init__(self, name, device, member=True):
        self.member = member
        self.row = dict(agent_key="fixture-agent", provider_key="codex", seat_key="fixture-seat",
                        device=device, display_name=name, now_utc=datetime(2026, 1, 1),
                        fresh_seconds=120, required_windows="", busy_count=0, identity_ok=True,
                        authenticated=False, availability="offline", local_manager=False, bound=True,
                        quota_policy=None, seat_id=1, connection_id="fixture-generation",
                        access_mode="subscription", access_method="chatgpt_device", evidence=None,
                        measured_at=None, last_reply_at=None, last_ack_at=None)

    def execute(self, query, params):
        if "FROM l0_readiness_threads " in query:
            self.rows = [{"thread_id": 1}] if self.member else []
        elif "FROM owner_readiness_scope " in query or "FROM l0_readiness_agents " in query:
            self.rows = [self.row]
        elif any(view in query for view in ("owner_readiness_managers", "owner_readiness_windows",
                                             "l0_readiness_windows")):
            self.rows = []
        else:
            raise AssertionError(query)

    def fetchone(self):
        return next(iter(self.rows), None)

    def fetchall(self):
        return self.rows


class LabelPrivacy(unittest.TestCase):
    def test_owner_and_delegated_labels(self):
        for name, device in [
                ("Agent <member+tag@example.invalid>", "Workstation of Ă­va@prĂ­klad.test"),
                ('"a b"@example.invalid', "user@localhost"),
                ("Fixture agent", "Fixture workstation"), ("Fixture agent", None)]:
            with self.subTest(name=name, device=device):
                cur = RosterCursor(name, device)
                owner = roster(cur, 1)["agents"][0]
                self.assertEqual((owner["name"], owner["device"]), (name, device))
                delegated = roster_l0(cur, 1)["agents"][0]
                self.assertEqual(delegated["agent"], "fixture-agent")
                self.assertEqual(delegated["name"], "codex" if "@" in name else name)
                self.assertEqual(delegated["device"], None if device and "@" in device else device)
                self.assertNotIn("@", json.dumps(delegated))
                self.assertNotIn("connection_id", delegated)
        self.assertIsNone(roster_l0(RosterCursor("a@b", None, member=False), 1))


if __name__ == "__main__":
    unittest.main()
