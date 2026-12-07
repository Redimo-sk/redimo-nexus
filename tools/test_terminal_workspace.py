# SPDX-License-Identifier: AGPL-3.0-only
"""Personal-window identity, local control and transport lifetime are separate."""
from concurrent.futures import ThreadPoolExecutor
from email.message import Message
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
from terminal_access import LocalControls, Terminal, session_proof, sha
from terminal_workspace import ATTACH_HELPER, WorkspaceStore, WorkspaceError
from wsproto.events import TextMessage


class Controller:
    def __init__(self):
        self.live = {}
        self.calls = []
        self.online = True

    def enrolled(self, uid):
        return self.online

    def request(self, uid, op, id=None, purpose=None):
        if op == "enumerate":
            return {"ok":True,"windows":[{"id":key,"purpose":kind} for (user,key),kind in self.live.items() if user==uid]}
        self.calls.append((uid, op, id))
        if not self.online:
            raise OSError("test controller offline")
        key = uid, id
        if op == "create":
            if key in self.live and self.live[key] != purpose:
                raise WorkspaceError(409, "purpose_mismatch")
            state = "existing" if key in self.live else "created"
            self.live[key] = purpose
            return dict(ok=True, state=state, id=id, purpose=purpose)
        if key not in self.live:
            raise WorkspaceError(409, "unknown_window")
        del self.live[key]
        return dict(ok=True, state="closed", id=id)


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.control = Controller()
        self.store = WorkspaceStore(self.directory, self.control)
        self.terminal = Terminal(lambda owner: True, self.store)
        self.owner = 21001
        self.a, self.b = "a"*32, "b"*32
        self.assertEqual(self.store.read(self.owner)["revision"], 0)

    def call(self, path, body=None, token="owner", uid=None):
        headers = Message()
        headers["Host"] = "console.test"
        headers["Origin"] = "https://console.test"
        headers["X-Nexus-Key"] = token
        raw = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
        headers["Content-Length"] = str(len(raw))
        h = SimpleNamespace(command="GET" if body is None else "POST", path=path,
                            client_address=("127.0.0.1", 12345),
                            server=SimpleNamespace(terminal_origin="https://terminal.test"),
                            headers=headers, rfile=io.BytesIO(raw), owner_uid=lambda:uid or self.owner,
                            respond=lambda code, result:(code, json.loads(result)))
        with patch("terminal_access.installed",return_value=True):
            return self.terminal.control(h)

    def edit(self, action, revision, **kwargs):
        code, result = self.call("/terminal/workspace", dict(action=action, revision=revision, **kwargs))
        self.assertEqual(code, 200, result)
        return result["workspace"]

    def grant(self, stable, token):
        code, result = self.call("/terminal/open", {"workspace":stable}, token)
        self.assertEqual(code, 200, result)
        digest = sha(token)
        _, transient, lease = self.terminal.enter(result["proof"], "127.0.0.1", session_proof(digest, result["proof"]))
        return lease, lease.windows[transient]

    def channel(self, window):
        data = {"command":"open","payload":"stream","pty":True,"channel":"1:4",
                "spawn":["/bin/bash"], "directory":"/tmp","environ":["IGNORED=1"]}
        frame = LocalControls(window).event(TextMessage(data="\n"+json.dumps(data)))
        return json.loads(frame.data[1:])

    def test_detach_restore_then_close_one_window(self):
        self.edit("create",0,id=self.a,purpose=None)
        with patch("terminal_access.manager_launcher",return_value="/fixture/claude-manager.sh"):
            self.edit("create",1,id=self.b,purpose="claude_manager")
        self.edit("rename",2,id=self.a,title="Moja práca")
        self.edit("visibility",3,visible=True)
        self.assertEqual(self.control.calls,[])  # Creating a tab cannot execute a program before PAM.
        first, wa = self.grant(self.a,"first-session")
        with patch("terminal_access.manager_launcher",return_value="/fixture/claude-manager.sh"):
            _, wb = self.grant(self.b,"first-session")
        self.assertEqual(self.control.calls,[])
        for w in (wa, wb):
            op = self.channel(w)
            self.assertEqual(op["spawn"],["/usr/bin/python3","-I",ATTACH_HELPER,"attach-existing",w.workspace_id,str(self.owner)])
            self.assertEqual(op["environ"],["TERM=xterm-256color"])
            self.assertNotIn("directory",op)
        self.assertEqual(self.control.live,{(self.owner,self.a):"shell",(self.owner,self.b):"claude_manager"})
        snapshot=self.store.read(self.owner)
        self.terminal.discard(first.owner)
        self.assertTrue(wa.stopped.is_set() and wb.stopped.is_set())
        self.terminal=Terminal(lambda owner:True, WorkspaceStore(self.directory,self.control))
        self.assertEqual(self.call("/terminal/status")[1]["workspace"], snapshot)
        _, wr = self.grant(self.a,"second-session")
        self.assertNotEqual(wr.id,wa.id)
        self.channel(wr)
        self.assertEqual(len(self.control.calls),2)
        renamed=self.edit("close",4,id=self.b)
        self.assertEqual([x["title"] for x in renamed["windows"]],["Moja práca"])
        self.assertEqual(renamed["active"], self.a)
        self.assertEqual(self.control.live, {(self.owner,self.a):"shell"})
        self.assertFalse(wr.stopped.is_set())
        self.assertEqual(self.call("/terminal/open",{"workspace":self.b})[0],409)
        self.edit("close",5,id=self.a)
        self.assertTrue(wr.stopped.is_set())
        self.assertEqual(self.store.read(self.owner),dict(windows=[],active=None,visible=False,revision=6))
        self.assertEqual(self.call("/terminal/workspace",dict(action="create",id=self.a,purpose=None,revision=6))[0],409)

    def test_live_tmux_windows_can_be_rediscovered_after_service_runtime_is_cleared(self):
        self.control.live[(self.owner,self.a)]="claude_manager"
        self.control.live[(22000,self.b)]="shell"
        with tempfile.TemporaryDirectory() as runtime:
            reopened=WorkspaceStore(Path(runtime),self.control)
            self.assertEqual(reopened.read(self.owner)["windows"],[{"id":self.a,"purpose":"claude_manager","title":""}])
            reopened.attach(self.owner,self.a,"claude_manager")
            self.assertEqual(self.control.calls,[])

    def test_cross_account_and_stale_updates_fail_closed(self):
        self.edit("create",0,id=self.a,purpose=None)
        self.assertEqual(self.call("/terminal/status",uid=22000)[1]["workspace"]["windows"],[])
        self.assertEqual(self.call("/terminal/open",{"workspace":self.a},uid=22000)[0],409)
        self.assertEqual(self.call("/terminal/workspace",dict(action="close",id=self.a,revision=0),uid=22000)[0],409)
        self.assertEqual(self.call("/terminal/workspace",dict(action="close",id=self.a,revision=0))[0],409)
        for extra in [dict(action="rename",id=self.a,title="bad\n"),dict(action="create",id=self.b,purpose="other"),
                      dict(action="select",id="../x"),dict(action="visibility",visible=1)]:
            self.assertEqual(self.call("/terminal/workspace",dict(revision=1,**extra))[0],400)
        self.assertEqual(self.control.calls,[])
        self.control.online=False
        self.assertEqual(self.call("/terminal/status")[0],503)
        self.assertEqual(self.call("/terminal/open",{"workspace":self.a})[0],503)
        self.assertEqual(self.store.read(self.owner)["revision"],1)

    def test_one_concurrent_create_and_no_execution_after_close(self):
        create = dict(action="create",id=self.a,purpose=None,revision=0)
        with ThreadPoolExecutor(max_workers=2) as pool:
            def attempt(_):
                try:
                    self.store.change(self.owner, create)
                    return 200
                except WorkspaceError as denied:
                    return denied.status
            self.assertEqual(sorted(pool.map(attempt,range(2))),[200,409])
        _, w = self.grant(self.a,"one")
        self.edit("close",1,id=self.a)
        with self.assertRaisesRegex(WorkspaceError,"unknown_window"):
            self.channel(w)
        self.assertEqual(self.control.live,{})

    def test_ambiguous_controller_close_does_not_forget_a_session(self):
        self.edit("create",0,id=self.a,purpose=None)
        _, w=self.grant(self.a,"one")
        self.channel(w)
        with patch.object(self.control,"request",side_effect=TimeoutError()):
            code,_=self.call("/terminal/workspace",dict(action="close",id=self.a,revision=1))
        self.assertEqual(code,503)
        self.assertEqual(self.store.read(self.owner)["active"],self.a)
        self.assertFalse(w.stopped.is_set())
        self.edit("close",1,id=self.a)
        self.assertTrue(w.stopped.is_set())


if __name__ == "__main__":
    unittest.main()
