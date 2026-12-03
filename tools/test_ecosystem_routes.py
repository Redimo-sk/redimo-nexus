# SPDX-License-Identifier: AGPL-3.0-only
"""Scope and generation regression; external provider clients are never loaded."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'foundation'))
import agent_readiness as readiness


class Routing(unittest.TestCase):
    def test_selects_first_eligible_authorized_identity(self):
        def state(_cur,thread,agent,gen,**kwargs):
            self.assertEqual((thread,kwargs),(7,{'own_request_id':None}))
            return dict(agent=agent,provider='codex',access_mode='api',access_method='method',
                        connection_id=gen,dispatchable=(agent=='healthy'))
        route=lambda key:(key,'codex','api','method','generation')
        with patch.object(readiness,'gate',side_effect=state) as gate:
            candidates=[route('busy'),route('healthy'),route('other')]
            self.assertEqual(readiness.select_ecosystem_route(None,7,candidates)['agent'],'healthy')
            self.assertEqual(gate.call_count,2)
            self.assertIsNone(readiness.select_ecosystem_route(None,7,[]))
            self.assertIsNone(readiness.select_ecosystem_route(None,7,[('healthy','other','api','method','generation')]))

if __name__=='__main__':
    unittest.main()
