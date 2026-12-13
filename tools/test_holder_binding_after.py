#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Deterministic card selection changes while the local login reader waits.
No network, no real login, no profile access. Run in tools/ with the two
subscription selection fixtures. There are no provider calls.
"""
from pathlib import Path
import socket
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_codex_selection_only as codex
import test_grok_selection_only as grok
import grok_holder_login as login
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
            def read(owner, cid, gen, *, observed=None, creator=None):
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
                    self.assertEqual(base.db.changes, [])
                    if action == 'status':
                        self.assertEqual(base.db.binds, [])
                    if change == 'revoke':
                        self.assertIsNone(base.db.selected)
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


class PostBegin(unittest.TestCase):
    """Run the real begin and its reader. Only the local launcher and the selection store are fixtures."""

    def examine(self, mod, change):
        base = mod.Base()
        base.selected = dict(mod.DEVICE, connection_id=mod.CID)
        base.setUp()
        self.addCleanup(base.tearDown)
        ob = mod.card(base.db)
        holder = ob.codex_holder_login if mod is codex else ob.holder_login
        read = 'codex_binding' if mod is codex else 'holder_binding'
        original = getattr(ob, read)
        owner = 'qa-local'
        event = dict(url=login.CODEX_VERIFY_URL, code='TEST-ONLY', seconds=180) if mod is codex else dict(
            url=grok.URL, code=grok.MARKER, seconds=180)
        peers = []
        keep = []

        def ask(path, op, cid, seconds):
            self.assertEqual((op, cid), ('login', mod.CID))
            client, peer = socket.socketpair()
            peer.settimeout(2)
            peers.append(peer)
            self.addCleanup(peer.close)
            return client, event

        first = True

        def binding(*args, **kwargs):
            nonlocal first
            if first:
                first = False
                return original(*args, **kwargs)
            self.assertEqual(len(peers), 1)
            if change == 'revoke':
                base.db.selected = None
                return original(*args, **kwargs)
            if change == 'generation':
                return mod.CID, mod.OTHER
            if change == 'read_error':
                raise OSError('fixture')
            if change == 'newer':
                # Another call replaced the attempt with the very same owner, CID and generation.
                holder.cancel(mod.CID)
                holder.begin(owner, mod.CID, mod.CID)
                keep.append(holder.attempt)
            raise SetupConflict('agent_connection_changed')

        with patch.object(login, '_ask', side_effect=ask), patch.object(holder, 'state', return_value=False):
            try:
                if change == 'reused':
                    holder.begin(owner, mod.CID, mod.CID)
                    keep.append(holder.attempt)
                with patch.object(ob, read, side_effect=binding):
                    with self.assertRaises(OSError if change == 'read_error' else SetupConflict):
                        if mod is codex:
                            ob.codex_device('login', owner, expected=mod.CID)
                        else:
                            ob.holder_device('login', {'connection_id': mod.CID}, owner)
                self.assertEqual(len(peers), 2 if change == 'newer' else 1)
                if keep:
                    self.assertIs(holder.attempt, keep[0])
                    peers[-1].setblocking(False)
                    with self.assertRaises(BlockingIOError):
                        peers[-1].recv(1)
                else:
                    self.assertIsNone(holder.attempt)
                if change != 'reused':
                    self.assertEqual(peers[0].recv(1), b'')
                self.assertEqual(base.db.changes, [])
                self.assertEqual(base.db.binds, [])
                if change == 'revoke':
                    self.assertIsNone(base.db.selected)
            finally:
                holder.cancel()


def case(mod, action, change):
    return lambda test: test.examine(mod,action,change)

for name,mod in [('codex',codex),('grok',grok)]:
    for change in ('revoke', 'generation', 'read_error', 'newer', 'reused'):
        setattr(PostBegin, 'test_'+name+'_'+change, lambda test, m=mod, c=change: test.examine(m,c))
    for action in ['status','login']:
        for change in ['unchanged','revoke','replace','generation'] + (['during_adoption'] if action=='status' else []):
            setattr(ChangeWhileWaiting,'test_'+name+'_'+action+'_'+change,case(mod,action,change))

if __name__ == '__main__':
    unittest.main(verbosity=2)
