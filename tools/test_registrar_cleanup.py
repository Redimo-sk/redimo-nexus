#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Small fault/lifecycle tests. No external process, account, database or network."""
from contextlib import ExitStack
from pathlib import Path
import os
import socket
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'foundation'))
import local_bridge_registrar as gate


class Cleanup(unittest.TestCase):
    def setUp(self):
        stack=self.enter=ExitStack()
        self.addCleanup(stack.close)
        self.start=gate.ApprovedStart('claude','confirmed-project-lease',1,'18e65910-9923-485f-9909-4ad034759302',
             2,1,4,'holder','worker','34da89a3-d79c-412d-8aaf-3696dd7baa2e')
        self.reg=12345
        self.pair=lambda: self._pair(stack)
        peer,server=self.pair(); self.server=server
        self.db=mock.Mock(); self.db._sock=peer;cur=mock.MagicMock();cur.nextset.return_value=False
        self.db.cursor.return_value=mock.MagicMock();self.db.cursor.return_value.__enter__.return_value=cur
        self.db.close.side_effect=peer.close
        self.p=object(); self.w=types.SimpleNamespace();r,w=os.pipe()
        self.w.stderr=stack.enter_context(os.fdopen(r,'rb',buffering=0)); self.err=stack.enter_context(os.fdopen(w,'wb',buffering=0))
        def watch(*_):
            fd,other=self.pair(); return fd.fileno()
        for target,attr,kwargs in [
           (gate.os,'getuid',{'return_value':self.reg}),(gate.os,'geteuid',{'return_value':self.reg}),
           (gate.pwd,'getpwuid',{'return_value':types.SimpleNamespace(pw_name=gate.REGISTRAR)}),
           (gate.pwd,'getpwnam',{'side_effect':lambda n:types.SimpleNamespace(pw_uid={'holder':12121,'worker':13131}[n])}),
           (gate,'watch_child',{'side_effect':watch}),(gate,'_connect',{'return_value':self.db})]:
            stack.enter_context(mock.patch.object(target,attr,**kwargs))
        self.hello=b'bridge_peer 4242 34da89a3-d79c-412d-8aaf-3696dd7baa2e\n'

    def _pair(self,stack):
        a,b=socket.socketpair();stack.callback(a.close);stack.callback(b.close);return a,b

    def test_pipe_allocation_failure_closes_issuer(self):
        self.err.write(self.hello)
        with mock.patch.object(gate.os,'pipe',side_effect=OSError('fixture allocation')),self.assertRaises(OSError):
            with gate.registered(self.start,self.p,self.w):self.fail('missing pipe accepted')
        self.db.close.assert_called_once()

    def test_optional_single_reader_drain_preserves_frame_and_observes_disconnect(self):
        self.err.write(self.hello+b'synthetic diagnostic\n')
        with gate.registered(self.start,self.p,self.w,discard_worker_stderr=True) as ended:
            import threading
            block=b'x'*8192
            def output():
                for _ in range(32):self.err.write(block)
            t=threading.Thread(target=output,daemon=True);t.start();t.join(3);self.assertFalse(t.is_alive())
            self.server.close();self.assertTrue(ended.wait(2))
        self.db.close.assert_called_once()

    def test_unknown_local_user_rejected_without_database(self):
        with mock.patch.object(gate.pwd,'getpwnam',side_effect=KeyError('fixture')):
            with self.assertRaises(gate.Unavailable):
                with gate.registered(self.start,self.p,self.w):self.fail('unknown user')
        gate._connect.assert_not_called()


if __name__=='__main__':unittest.main(verbosity=2)
