#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md
"""An owner opens a second tab while the first is still showing an old selection."""
import unittest
from unittest.mock import patch
import test_codex_selection_only as codex
import test_grok_selection_only as grok
from owner_setup import SetupConflict


class TwoTabs(unittest.TestCase):
    def examine(self, mod, case):
        base = mod.Base()
        row = dict(mod.DEVICE, connection_id=mod.CID)
        other = dict(mod.DEVICE, connection_id=mod.OTHER)
        start_empty = case in ('create', 'after_empty', 'removed', 'disconnect_removed', 'disconnect_no_account')
        base.selected = None if start_empty else row
        base.setUp()
        self.addCleanup(base.tearDown)
        ob = mod.card(base.db)
        name = 'codex' if mod is codex else 'grok'
        device = ob.codex_holder_login if mod is codex else ob.holder_login
        act = 'disconnect' if case.startswith('disconnect') else 'login'
        body = dict(mod.CODEX if mod is codex else mod.GROK, action=act, connection_id=mod.CID)
        if case in ('create', 'after_empty', 'empty_changed', 'disconnect_null'):
            body['connection_id'] = None
        if case in ('disconnect_old', 'login_old', 'disconnect_no_account'):
            del body['connection_id']
        if case in ('stale', 'login_old', 'disconnect_stale', 'empty_changed', 'disconnect_null', 'disconnect_old'):
            base.db.selected = other
        original = ob.selection
        observations = []
        def select(provider):
            selected = original(provider)
            observations.append(selected)
            if ((case == 'after_empty' and not selected) or
                    (case == 'during' and selected == row)):
                base.db.selected = other
            return selected
        def bind(*args):
            base.db.binds.append(args[0])
            if case == 'after_bind':
                base.db.selected = other
            return 'bound'
        outcome = None
        denial = False
        with patch.object(device, 'begin', return_value={'ready':False, 'login_state':'pending'}) as begin, \
             patch.object(device, 'cancel') as cancel, patch.object(ob, 'selection', side_effect=select), \
             patch.object(ob, 'bridge_bind', side_effect=bind):
            try:
                outcome = ob.invoke(body, owner_session='synthetic-owner')
            except SetupConflict as exc:
                self.assertEqual(str(exc),'agent_connection_changed')
                denial = True
        if case == 'correct':
            self.assertFalse(denial)
            self.assertEqual(outcome['connection_id'],mod.CID)
            self.assertEqual(begin.call_count,1)
            self.assertEqual(begin.call_args.args[1],mod.CID)
            cancel.assert_not_called()
            return
        begin.assert_not_called()
        if case == 'disconnect_correct':
            self.assertFalse(denial)
            self.assertIsNone(base.db.selected)
            cancel.assert_called_once_with(mod.CID)
            return
        cancel.assert_not_called()
        if case == 'create':
            self.assertFalse(denial)
            self.assertEqual(outcome['connection_id'],base.db.selected['connection_id'])
            self.assertEqual(base.db.binds,[outcome['connection_id']])
            return
        if case == 'after_empty' and mod is grok:
            # The Grok path obtains the first snapshot under the provider lock.
            self.assertTrue(observations)
        self.assertEqual(base.db.selected,None if case in ('removed','disconnect_removed','disconnect_no_account') else other)
        self.assertNotIn(mod.OTHER,base.db.binds)
        self.assertEqual(base.db.changes,[])
        self.assertTrue(denial)


for name,mod in [('codex',codex),('grok',grok)]:
    for case in ('correct','login_old','create','stale','removed','empty_changed','during','after_empty',
                 'after_bind','disconnect_correct','disconnect_stale','disconnect_old','disconnect_null','disconnect_removed','disconnect_no_account'):
        setattr(TwoTabs,'test_'+name+'_'+case,
                lambda self,m=mod,c=case:self.examine(m,c))

if __name__ == '__main__':
    unittest.main(verbosity=2)
