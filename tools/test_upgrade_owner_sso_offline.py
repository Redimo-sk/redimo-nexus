# SPDX-License-Identifier: AGPL-3.0-only
"""Integration with both genuine archives; OS admission, process health and reboots are simulated."""
import hashlib
import os
import subprocess
import importlib.util
from pathlib import Path
import sys
import tempfile
import types
import unittest

here=Path(__file__).resolve().parent
def load(path):
    spec=importlib.util.spec_from_file_location(path.stem,path)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

g=load(here.parent/"foundation/nexus_upgrade.py")
w=load(here/"upgrade_owner_sso_offline.py")
old,new=map(Path,sys.argv[1:3])
del sys.argv[1:3]

class Fixture(w.Host):
    def __init__(self,node):
        super().__init__(g,node)
        self.active=False
        self.interrupt=None
        self.external={key:node.state/key for key in w.RESOURCES}
        for name,path in self.external.items():
            path.write_bytes((node.base/"releases"/w.OLD/name).read_bytes())
    def cold(self):
        w.require(not self.active,"fixture still active")
    def topology(self): pass
    def resources(self,revs):
        for name,dest in self.external.items():
            w.require(any(dest.read_bytes()==(self.node.base/"releases"/r/name).read_bytes() for r in revs),"foreign artifact")
    def stage(self,desired):
        for name,path in self.external.items():
            if self.interrupt and name==w.HELPER:
                failure,self.interrupt=self.interrupt,None
                raise failure()
            g.atomic(path,(self.node.base/"releases"/desired/name).read_bytes())
    def verify(self,rev):
        w.require(self.active and self.node.current()==rev,"fixture health failed")

class CommandLine(unittest.TestCase):
    def test_denied_operator_reports_reason(self):
        identity = {"user": 65534, "group": 65534, "extra_groups": []} if os.geteuid() == 0 else {}
        result = subprocess.run(
            [sys.executable, "-IB", str(here/"upgrade_owner_sso_offline.py"),
             "plan", "--approve-manifest", w.NEW],
            capture_output=True, timeout=5, **identity)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(result.stderr, b"Offline SSO upgrade stopped: root operator required\n")


class Transition(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base=Path(temp.name)
        self.n=g.Node(types.SimpleNamespace(base=base,state=base/"state",systemctl=None,port=0,lock=base/"lock",
                            health_seconds=0,socket=None,db_unit=None,backups=None))
        self.n.state.mkdir()
        (base/"releases").mkdir()
        self.assertEqual(hashlib.sha256(old.read_bytes()).hexdigest(),"c1bbf412c0d7366598f9efae9182522350696fcf8484ac8a98f03afd1d6ce3bb")
        files,rev=g.read_archive(old)
        self.assertEqual(rev,w.OLD)
        self.n.stage(files,rev)
        (base/"current").symlink_to(base/"releases"/rev)
        (self.n.state/"revision").write_text(rev+"\n")
        self.h=Fixture(self.n)
    def use(self,mode,target):
        return w.workflow(g,self.n,self.h,mode,target,new)
    def test_roundtrip(self):
        sock=str(self.n.state/"tmux.sock")
        def tmux(*args):
            return subprocess.check_output(["tmux","-f","/dev/null","-S",sock,*args],text=True).strip()
        tmux("new-session","-d","-s","synthetic")
        self.addCleanup(tmux,"kill-server")
        pid=tmux("display-message","-p","-t","synthetic","#{pane_pid}")
        self.use("plan",w.NEW)
        self.h.active=True
        with self.assertRaises(RuntimeError): self.use("apply",w.NEW)
        self.h.active=False
        self.use("apply",w.NEW)
        with self.assertRaises(RuntimeError): self.use("verify",w.NEW)
        self.h.active=True
        self.use("verify",w.NEW)
        with self.assertRaises(RuntimeError): self.use("rollback",w.OLD)
        self.h.active=False
        self.use("rollback",w.OLD)
        self.h.active=True
        self.use("verify",w.OLD)
        self.h.resources((w.OLD,))
        self.assertEqual(tmux("display-message","-p","-t","synthetic","#{pane_pid}"),pid)
    def test_partial_and_interrupted(self):
        for failure in (RuntimeError,KeyboardInterrupt):
            self.h.interrupt=failure
            with self.assertRaises(failure): self.use("apply",w.NEW)
            self.use("recover",w.OLD)
            self.h.active=True
            self.use("verify",w.OLD)
            self.h.active=False
            self.h.resources((w.OLD,))
    def test_wrong_state(self):
        self.h.external[w.HELPER].write_text("foreign")
        with self.assertRaises(RuntimeError): self.use("apply",w.NEW)
        self.assertFalse((self.n.state/"upgrade-pending.json").exists())
        self.assertEqual(self.n.current(),w.OLD)

if __name__=="__main__": unittest.main()
