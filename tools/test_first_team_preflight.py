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
        # Claude takes part only through its personal manager terminal (units 0050-0052). The store resolves
        # that scope per thread (owner_first_terminal_scope); here a terminal is attached for the thread.
        self.service.store.terminal_address = Mock(return_value=("claude-terminal-current", None))

    def test_all_ready_does_not_authorize_individual_provider(self):
        result = self.service.first_assignment(self.cursor,1)
        self.service.store.terminal_address.assert_called_with(self.cursor,1)
        # An attached terminal makes Claude addressable for a local draft, never eligible for a dispatch.
        self.assertEqual([(m["provider"],m["state"],m["eligible"],m["addressable"]) for m in result["members"]],
                         [("codex","ready",True,True),("claude","unknown",False,True),("grok","ready",True,True)])
        self.assertEqual(result["missing"], ["claude"])
        self.assertEqual(result["state"], "waiting_for_managers")
        self.assertFalse(result["coordinated"])
        with self.assertRaisesRegex(SetupConflict, "first_assignment_managers_unavailable"):
            self.service.require_individual(self.cursor,1,"codex")
        # Without Claude every member is ready, and the team still does not authorize one of them.
        self.config.update(managers_target=2,manager_providers=json.dumps(["codex","grok"]))
        result = self.service.first_assignment(self.cursor,1)
        self.assertEqual(result["state"], "coordination_unavailable")
        self.assertEqual(result["missing"], [])
        self.assertFalse(result["coordinated"])
        with self.assertRaisesRegex(SetupConflict, "first_assignment_coordination_unavailable"):
            self.service.require_individual(self.cursor,1,"codex")

    def test_changed_generation_and_unknown_observation(self):
        self.rows["codex"]["connection_id"] = "previous"
        self.rows["grok"].update(dispatchable=False,reasons=["offline"],authenticated=False,availability="offline")
        self.service.store.terminal_address.return_value = (None, "terminal_project_session_required")
        result = self.service.first_assignment(self.cursor,1)
        self.assertEqual([m["state"] for m in result["members"]], ["unbound","unbound","disconnected"])
        self.assertEqual([m["addressable"] for m in result["members"]], [False,False,False])
        self.assertEqual(result["members"][1]["address_reason"], "terminal_project_session_required")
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
