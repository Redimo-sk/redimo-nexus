#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Pause A immediately after the binding read and start B before A acquires the login lock."""
import socket
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch

import test_codex_selection_only as codex
import test_grok_selection_only as grok
import grok_holder_login as login
from owner_setup import SetupConflict


class InterleavedSelection(unittest.TestCase):
    def examine(self, mod, action, previous, switch):
        base = mod.Base()
        base.selected = dict(mod.DEVICE, connection_id=mod.CID)
        base.setUp()
        self.addCleanup(base.tearDown)
        ob = mod.card(base.db)
        name = 'codex' if mod is codex else 'grok'
        holder = ob.codex_holder_login if mod is codex else ob.holder_login
        read = 'codex_binding' if mod is codex else 'holder_binding'
        original = getattr(ob, read)
        owner = 'qa-local'
        event = dict(url=login.CODEX_VERIFY_URL, code='TEST-ONLY', seconds=180) if mod is codex else dict(
            url=grok.URL, code=grok.MARKER, seconds=180)
        sockets = []
        calls = []
        interrupted = []
        cid = mod.OTHER if switch == 'connection' else mod.CID
        generation = mod.OTHER

        def ask(path, op, connection, timeout):
            self.assertEqual(op, 'login')
            calls.append(connection)
            client, peer = socket.socketpair()
            sockets.append(peer)
            return client, event

        def select_b():
            base.db.selected = dict(mod.DEVICE, connection_id=cid)
            if switch == 'generation':
                ob.dispatch.sessions[name] = SimpleNamespace(
                    mode='subscription', method=mod.DEVICE['access_method'],
                    generation=generation, confirmed_action=False)

        def delayed(*args, **kwargs):
            binding = original(*args, **kwargs)
            if not interrupted:
                self.assertEqual(binding, (mod.CID, mod.CID))
                select_b()
                state = holder.begin(owner, cid, generation)
                self.assertEqual(state['login_state'], 'pending')
                interrupted.append(holder.attempt)
            return binding

        def invoke():
            return ob.codex_device(action, owner) if mod is codex else ob.holder_device(action, {}, owner)

        with ExitStack() as stack:
            stack.enter_context(patch.object(login, '_ask', side_effect=ask))
            stack.enter_context(patch.object(holder, 'state', return_value=False))
            try:
                if previous:
                    holder.begin(owner, mod.CID, mod.CID)
                if switch == 'control':
                    # A is still pending when the console reads the new selection.
                    base.db.selected = dict(mod.DEVICE, connection_id=mod.OTHER)
                    old = holder.attempt
                    self.assertIsNotNone(old)
                    result = invoke()
                    self.assertIsNone(old.conn)
                    self.assertEqual(result['connection_id'], mod.OTHER)
                    self.assertEqual(result['login_state'], 'idle' if action == 'status' else 'pending')
                    return
                with patch.object(ob, read, side_effect=delayed):
                    with self.assertRaisesRegex(SetupConflict, 'agent_connection_changed'):
                        invoke()
                self.assertEqual(len(interrupted), 1)
                self.assertIs(holder.attempt, interrupted[0], 'late A closed or replaced B')
                self.assertEqual(calls, ([mod.CID] if previous else []) + [cid])
                self.assertIsNotNone(holder.attempt.conn)
                sockets[-1].setblocking(False)
                with self.assertRaises(BlockingIOError):
                    sockets[-1].recv(1)
                self.assertNotIn('code', holder.status('other-session', cid, generation))
                self.assertEqual(holder.status(owner, cid, generation)['code'], event['code'])
            finally:
                holder.cancel()
                for peer in sockets:
                    peer.close()


def case(mod, action, previous, switch):
    return lambda test: test.examine(mod, action, previous, switch)


for name, mod in [('codex', codex), ('grok', grok)]:
    for action in ('status', 'login'):
        for previous in (False, True):
            for switch in ('generation', 'connection', 'control'):
                if switch == 'control' and not previous:
                    continue
                setattr(InterleavedSelection, f'test_{name}_{action}_{int(previous)}_{switch}',
                        case(mod, action, previous, switch))

if __name__ == '__main__':
    unittest.main(verbosity=2)
