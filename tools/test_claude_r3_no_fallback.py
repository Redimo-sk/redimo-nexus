# SPDX-License-Identifier: AGPL-3.0-only
"""No subprocess or network. Prove an unavailable Claude seat never selects another transport."""
from pathlib import Path
import contextlib, os, sys, types, unittest
from unittest.mock import patch
if os.name=='nt':
    for k in ('grp','pwd','fcntl'):sys.modules.setdefault(k,types.ModuleType(k))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'foundation'))
import claude_connection as seats, bridge_provider_start as child, nexus_bridge_launcher as launch
from types import SimpleNamespace
class Pinning(unittest.TestCase):
    def test_selected_or_enrolled_subscription_never_spawns(self):
        uid=1107
        with contextlib.ExitStack() as st:
            st.enter_context(patch.object(os,'getuid',create=True,return_value=uid));st.enter_context(patch.object(os,'geteuid',create=True,return_value=uid))
            spawn=st.enter_context(patch.object(launch,'spawn',side_effect=AssertionError('unexpected transport')))
            child_spawn=st.enter_context(patch.object(child.subprocess,'Popen',side_effect=AssertionError('unexpected provider')))
            cfg=SimpleNamespace(grok={},holders={'qa':SimpleNamespace(pw_uid=uid)})
            with patch.object(seats,'roster',return_value={'A':{},'B':{}}),patch.object(child,'code') as reason:
                self.assertEqual(child.main('A'),child.UNAVAILABLE)
                reason.assert_called_once_with('provider_start_personal_terminal_only')
                self.assertEqual(launch.cycle(cfg,'qa'),'personal_terminal_only')
            with patch.object(seats,'roster',side_effect=seats.Unavailable('vault_unavailable')),patch.object(child,'code'):
                self.assertEqual(child.main('A'),child.UNAVAILABLE);self.assertEqual(child.main(),child.UNAVAILABLE)
                self.assertEqual(launch.cycle(cfg,'qa'),'unavailable')
            spawn.assert_not_called();child_spawn.assert_not_called()
    def test_other_explicit_transport_keeps_its_pinned_context(self):
        cfg=SimpleNamespace(holders={'qa':SimpleNamespace(pw_uid=1107,pw_dir='/qa')},grok={'qa':{'connection':'qa-g','thread':'qa-t'}})
        class Observed(Exception):pass
        with patch.object(seats,'roster',side_effect=AssertionError('unrelated Claude profile lookup')),patch.object(launch.reg,'grok_context',side_effect=Observed) as bound,patch.object(launch,'spawn') as spawn:
            self.assertEqual(launch.cycle(cfg,'qa'),'refused')
            bound.assert_called_once_with('qa','qa-g','qa-t');spawn.assert_not_called()
if __name__=='__main__':unittest.main()
