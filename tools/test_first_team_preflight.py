# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""The first migration never delegates a multi-member roster to an individual account."""
import json
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"foundation"))
from onboarding import Onboarding
from owner_setup import SetupConflict


class TeamPreflight(unittest.TestCase):
    def setUp(self):
        self.service = Onboarding(Mock())
        self.providers = ["codex", "claude", "grok"]
        self.cursor = Mock()
        self.config = {"managers_target":3,"manager_providers":json.dumps(self.providers),"draft_target":None}
        self.cursor.fetchone.return_value = self.config
        for provider in self.providers:
            self.service.dispatch.sessions[provider] = SimpleNamespace(
                bound=True,confirmed_action=True,mode="subscription",method="fixture",generation=provider+"-current")
        self.rows = {p:dict(connection_id=p+"-current",dispatchable=True,reasons=[],availability="ready",
                            authenticated=True,measured_at="fixture",quota="positive") for p in self.providers}
        gate = patch("agent_readiness.manager_gate",side_effect=lambda cur,thread,provider,*rest:self.rows[provider])
        self.addCleanup(gate.stop)
        gate.start()

    def test_all_ready_does_not_authorize_individual_provider(self):
        result = self.service.first_assignment(self.cursor,1)
        self.assertEqual(result["state"], "coordination_unavailable")
        self.assertEqual(result["missing"], [])
        self.assertFalse(result["coordinated"])
        with self.assertRaisesRegex(SetupConflict, "first_assignment_coordination_unavailable"):
            self.service.require_individual(self.cursor,1,"codex")

    def test_changed_generation_and_unknown_observation(self):
        self.rows["codex"]["connection_id"] = "previous"
        self.rows["claude"].update(dispatchable=False,reasons=["not_measured"],measured_at=None,authenticated=False)
        self.rows["grok"].update(dispatchable=False,reasons=["offline"],authenticated=False,availability="offline")
        result = self.service.first_assignment(self.cursor,1)
        self.assertEqual([m["state"] for m in result["members"]], ["unbound","unknown","disconnected"])
        self.assertEqual(result["missing"], self.providers)
        with self.assertRaisesRegex(SetupConflict, "first_assignment_managers_unavailable"):
            self.service.require_individual(self.cursor,1,"codex")

    def test_unfinished_owner_choice_does_not_default_to_single(self):
        self.config.update(managers_target=1,manager_providers=None)
        with self.assertRaisesRegex(SetupConflict, "first_assignment_roster_incomplete"):
            self.service.require_individual(self.cursor,1,"codex")
        self.config.update(manager_providers='["codex"]',draft_target=2)
        with self.assertRaisesRegex(SetupConflict, "first_assignment_roster_incomplete"):
            self.service.require_individual(self.cursor,1,"codex")


if __name__=="__main__":
    unittest.main()
