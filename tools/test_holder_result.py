#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Synthetic socketpair checks of the common login reader. No external I/O."""
from pathlib import Path
import socket
import sys
import threading
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'foundation'))
import grok_holder_login as login

class HolderResult(unittest.TestCase):
    def make(self, provider):
        holder = login.HolderLogin(provider=provider)
        code = 'TEST-0000'
        url = login.CODEX_VERIFY_URL if provider == 'codex' else 'https://accounts.x.ai/oauth2/device?user_code=' + code
        challenge = dict(url=url, code=code, seconds=120)
        self.assertIsNotNone(holder.check(challenge))
        return holder, challenge

    def lost(self, provider, payload):
        holder,challenge = self.make(provider)
        faults = []
        client, server = socket.socketpair()
        again, other = socket.socketpair()
        originals = threading.Thread.start
        workers = []
        def start(worker):
            workers.append(worker)
            originals(worker)
        try:
            with patch.object(threading, 'excepthook', lambda a: faults.append(a.exc_type.__name__)), \
                 patch.object(threading.Thread, 'start', start), \
                 patch.object(holder, 'state', return_value=False), \
                 patch.object(login, '_ask', side_effect=[(client,challenge), (again,challenge)]) as ask:
                first = holder.begin('owner', 'A', 1)
                self.assertEqual('pending', first['login_state'])
                attempt = holder.attempt
                if payload:
                    server.sendall(payload)
                server.close()
                workers[0].join(3)
                self.assertFalse(workers[0].is_alive())
                seen = holder.status('owner', 'A', 1)
                self.assertEqual(([], 'idle', False, None, False, -1),
                                 (faults, seen['login_state'], 'code' in seen, holder.verified,
                                  bool(attempt.challenge), client.fileno()))
                self.assertIsNone(holder.attempt)
                self.assertEqual({'stav':'NEOVERENE','dovod':'zlyhanie'}, attempt.result)
                self.assertEqual('pending', holder.begin('another', 'A', 1)['login_state'])
                self.assertEqual(2, ask.call_count)
                other.sendall(b'{"stav":"OVERENE","dovod":"ok"}' + b'\n')
                workers[1].join(3)
                self.assertFalse(workers[1].is_alive())
                self.assertEqual(('A',1),holder.verified[:2])
                self.assertFalse(faults)
        finally:
            holder.cancel()
            for sock in (client,server,again,other):
                sock.close()
            for worker in workers:
                worker.join(3)

    def test_eof_grok(self):
        self.lost('grok', b'')

    def test_eof_codex(self):
        self.lost('codex', b'')

    def test_truncated(self):
        self.lost('grok', b'{"stav":"OVER')

    def test_oversize(self):
        self.lost('codex', b'x'*1025 + b'\n')

    def test_unexpected_json_type(self):
        self.lost('grok', b'[]\n')

    def test_bad_json(self):
        self.lost('codex', b'x\n')

    def race(self, event):
        holder, challenge = self.make('grok')
        c1,s1 = socket.socketpair()
        c2,s2 = socket.socketpair()
        try:
            a = login.Attempt('owner','A',1,c1,challenge,120)
            b = login.Attempt('owner','B',2,c2,challenge,120)
            holder.attempt = a
            def race(conn):
                self.assertIs(c1,conn)
                holder.cancel('A')
                with holder.lock:
                    holder.attempt = b
                if event is None:
                    raise login.Unavailable('grok_holder_unavailable')
                return event
            with patch.object(login,'_line',race):
                holder._finish(a)
            self.assertIs(holder.attempt,b)
            self.assertIsNotNone(b.challenge)
            self.assertIsNone(a.result)
            self.assertIsNone(holder.verified)
            self.assertIsNone(holder.last)
            self.assertNotEqual(c2.fileno(),-1)
        finally:
            holder.cancel()
            for sock in (c1,s1,c2,s2):
                sock.close()

    def test_retired_eof(self):
        self.race(None)

    def test_retired_success(self):
        self.race(dict(stav='OVERENE',dovod='ok'))

    def test_multiple_lines_in_one_send(self):
        import json
        from unittest.mock import Mock
        _, event = self.make('grok')
        verdict = {'stav':'OVERENE','dovod':'ok'}
        client,server = socket.socketpair()
        with client,server:
            server.sendall(b''.join(json.dumps(obj).encode() + b'\n' for obj in (event, verdict)))
            server.shutdown(socket.SHUT_WR)
            local = Mock(wraps=client)
            local.connect = Mock()
            with patch.object(login.socket,'socket',return_value=local):
                conn, first = login._ask('unused','login','A',2)
            self.assertEqual(first, event)
            self.assertEqual(login._line(conn),verdict)

if __name__ == '__main__':
    unittest.main(verbosity=2)
