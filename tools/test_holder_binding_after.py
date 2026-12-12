#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Deterministic card selection changes while the local login reader waits.
No network, no real login, no profile access. Run in tools/ with the two
subscription selection fixtures. There are no provider calls.
"""
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_codex_selection_only as codex
import test_grok_selection_only as grok
from owner_setup import SetupConflict

class ChangeWhileWaiting(unittest.TestCase):
    def examine(self, mod, action, change):
        base = mod.Base()
        base.selected = dict(mod.DEVICE, connection_id=mod.CID)
        base.setUp()
        try:
            ob = mod.card(base.db)
            holder = ob.codex_holder_login if mod is codex else ob.holder_login
            request = dict(mod.CODEX if mod is codex else mod.GROK, action=action)
            if action == 'login':
                request['connection_id'] = mod.CID
            entered = []
            def read(owner, cid, gen, *, observed=None):
                self.assertEqual(cid,mod.CID)
                entered.append(1)
                if change == 'revoke':
                    base.db.selected = None
                if change == 'replace':
                    base.db.selected = dict(mod.DEVICE, connection_id=mod.OTHER)
                if change == 'generation':
                    ob.dispatch.sessions[request['provider']] = SimpleNamespace(
                        mode='subscription', method=mod.DEVICE['access_method'],
                        generation=mod.OTHER, confirmed_action=False)
                if action == 'login':
                    return dict(ready=False, login_state='pending', holder_verified=False,
                                url='https://invalid.test/', code='TEST-ONLY')
                return dict(ready=True, login_state='ready', holder_verified=True)
            def adopt(*_):
                if change == 'during_adoption':
                    base.db.selected = dict(mod.DEVICE, connection_id=mod.OTHER)
            with patch.object(holder, 'status' if action == 'status' else 'begin', side_effect=read), \
                 patch.object(ob,'_adopt_from_card',side_effect=adopt) as adopted:
                try:
                    result = ob.invoke(request, owner_session='qa-owner')
                except SetupConflict as exc:
                    self.assertEqual(entered,[1])
                    self.assertNotEqual(change, 'unchanged')
                    self.assertEqual(str(exc),'agent_connection_changed')
                    if change != 'during_adoption':
                        adopted.assert_not_called()
                    return
            self.assertEqual(entered,[1])
            if change == 'unchanged':
                self.assertEqual(result['connection_id'],mod.CID)
                self.assertEqual(result.get('ready'),action=='status')
                self.assertEqual('code' in result,action=='login')
                self.assertEqual(adopted.call_count,int(action=='status'))
            else:
                self.assertFalse(result.get('ready') or result.get('holder_verified') or 'code' in result or 'url' in result,
                                 'old selection returned after '+change)
        finally:
            base.tearDown()

def case(mod, action, change):
    return lambda test: test.examine(mod,action,change)

for name,mod in [('codex',codex),('grok',grok)]:
    for action in ['status','login']:
        for change in ['unchanged','revoke','replace','generation'] + (['during_adoption'] if action=='status' else []):
            setattr(ChangeWhileWaiting,'test_'+name+'_'+action+'_'+change,case(mod,action,change))

if __name__ == '__main__':
    unittest.main(verbosity=2)
