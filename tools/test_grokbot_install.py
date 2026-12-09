# SPDX-License-Identifier: AGPL-3.0-only
"""Isolated install state transitions. OS service operations are injected, never run on the host."""
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"foundation"))
import install_grokbot as g
import grokbot_bridge_probe as probe

class Services:
    def __init__(self):
        self.active=set()
        self.changes=[]
        self.dependencies_count=0
        self.block_port=False
    def guard(self,*args): pass
    def port(self,num,owned):
        if self.block_port and not owned: raise g.InstallError("port")
    def run(self,*args,ok=True):
        return SimpleNamespace(returncode=0 if args[-1] in self.active else 3)
    def account(self,*args): pass
    def dependencies(self,stage,source):
        self.dependencies_count+=1
        (stage/"venv").mkdir()
        (stage/"venv/pyvenv.cfg").write_bytes(b"fixture")
        with tempfile.TemporaryDirectory() as dest: g.wheels(source,Path(dest))
    def imports(self,*args,**kwargs): pass
    def activate(self,changes,public):
        self.changes.append(changes.copy())
        self.active.add(g.UNITS[0][1])
        if public: self.active.add(g.UNITS[1][1])
class Install(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup)
        self.root=Path(td.name);self.ops=Services()
        for d in ("etc/systemd/system","opt","var/lib/redimo-nexus-brana-boti"):
            (self.root/d).mkdir(parents=True)
        self.conf=self.root/g.CONF.as_posix().lstrip("/")
        self.db=self.root/"var/lib/redimo-nexus-brana-boti/brana.sqlite"
    def validate(self,p,directory=False):
        self.assertFalse(p.is_symlink())
        self.assertTrue(p.is_dir() if directory else p.is_file())
    def install(self):
        return g.install(self.root,g.SOURCE,self.ops,self.validate)
    def test_clean_repeat_and_instance_binding_preservation(self):
        self.assertEqual(self.install(),"customer_https_origin_required")
        self.assertEqual(self.ops.active,{g.UNITS[0][1]})
        self.assertEqual(self.conf.read_bytes(),g.CONFIG)
        self.assertFalse(self.db.exists())
        self.conf.write_bytes(g.CONFIG.replace(b"NEXUS_BRANA_URL=\n",b"NEXUS_BRANA_URL=https://qa.example.test\n"))
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("create table bindings(conn text primary key, generation text)")
            db.executemany("insert into bindings values(?,?)",[("qa-a","generation-a"),("qa-b","generation-b")])
            db.commit()
        hashes=[g.digest(p.read_bytes()) for p in (self.conf,self.db)]
        self.assertEqual(self.install(),"local_gateway_active")
        self.assertEqual(self.install(),"local_gateway_active")
        self.assertEqual(self.ops.active,{r[1] for r in g.UNITS})
        self.assertEqual(self.ops.dependencies_count,1)
        self.assertFalse(any(self.ops.changes[-1].values()))
        self.assertEqual(hashes,[g.digest(p.read_bytes()) for p in (self.conf,self.db)])
        with closing(sqlite3.connect(self.db)) as db: self.assertEqual(db.execute("select count(*) from bindings").fetchone()[0],2)
        self.conf.write_bytes(self.conf.read_bytes().replace(b"qa.example.test",b"other.example.test"))
        with self.assertRaises(g.InstallError): self.install()
        self.assertEqual(len(self.ops.changes),3)
    def test_supported_predecessor_and_custom_unit(self):
        import subprocess
        self.conf.parent.mkdir()
        old=g.CONFIG.replace(b"NEXUS_BRANA_URL=\n",b"NEXUS_BRANA_URL=https://owned.example.test\n")
        self.conf.write_bytes(old)
        self.db.write_bytes(b"previous-instance-binding-fixture")
        for key,name,oldhash in g.UNITS:
            data=subprocess.check_output(["git","-C",str(ROOT),"show","HEAD:brana-botov/systemd/"+name])
            self.assertEqual(g.digest(data),oldhash)
            (self.root/"etc/systemd/system"/name).write_bytes(data)
        # A gateway installed before this release (VM 119 by hand) is kept untouched without the owner's step.
        units={name:(self.root/"etc/systemd/system"/name).read_bytes() for _,name,_ in g.UNITS}
        self.assertEqual(self.install(),"manual_gateway_kept")
        self.assertEqual(self.ops.changes,[]); self.assertEqual(self.ops.dependencies_count,0)
        self.assertFalse((self.root/g.APP.as_posix().lstrip("/")).exists())
        self.assertEqual(units,{name:(self.root/"etc/systemd/system"/name).read_bytes() for name in units})
        self.assertEqual(self.conf.read_bytes(),old)
        (self.conf.parent/g.CONVERT).write_bytes(b"")
        self.assertEqual(self.install(),"local_gateway_active")
        self.assertTrue(all(self.ops.changes[-1].values()))
        self.assertEqual(self.conf.read_bytes(),old)
        self.assertEqual(self.db.read_bytes(),b"previous-instance-binding-fixture")
        unit=self.root/"etc/systemd/system"/g.UNITS[0][1];unit.write_bytes(b"# owned by someone else\n")
        with self.assertRaises(g.InstallError): self.install()
        self.assertEqual(unit.read_bytes(),b"# owned by someone else\n")
    def test_manual_directory_without_units(self):
        # The hand-installed code directory alone (units removed or renamed) keeps preparation off it as well.
        manual=self.root/g.MANUAL.lstrip("/");manual.mkdir(parents=True)
        (manual/"brana_boti.py").write_bytes(b"# hand-installed fixture\n")
        self.assertEqual(self.install(),"manual_gateway_kept")
        self.assertEqual((self.ops.changes,self.ops.dependencies_count),([],0))
        self.assertFalse(self.conf.exists())
        self.assertEqual(sorted(p.name for p in (self.root/"etc/systemd/system").iterdir()),[])
        self.assertEqual((manual/"brana_boti.py").read_bytes(),b"# hand-installed fixture\n")
    def test_occupied_port_and_other_storage(self):
        self.ops.block_port=True
        with self.assertRaises(g.InstallError): self.install()
        self.assertFalse(self.conf.exists())
        self.ops.block_port=False;self.conf.parent.mkdir()
        self.conf.write_bytes(b"NEXUS_MOST_ULOZISKO=sqlite\n")
        with self.assertRaises(g.InstallError): self.install()
        self.assertEqual(self.conf.read_bytes(),b"NEXUS_MOST_ULOZISKO=sqlite\n")
    def test_origin_and_loopback_contract(self):
        for v in ("http://example.test","https://example.test/p/code","https://user@example.test","https://example.test?route=elsewhere","https://127.0.0.1","https://example.test:0"):
            with self.subTest(v=v), self.assertRaises(g.InstallError): g.origin(v)
        with self.assertRaises(g.InstallError): g.configuration(g.CONFIG+b"NEXUS_BRANA_MOST=https://other.example.test\n")
        self.assertEqual(g.origin("https://QA.example.test:443/"),"https://qa.example.test")
    def test_payload_and_prepare_entry(self):
        pins={"brana_boti.py":"35f8b0a85daa4f4489b711352bc00776d54c763d0801fd62a8ee688d8f1707ca",
              "most.py":"34fb12628f5d7a3ef8e9bcbd192c9b9c825a1a9546133280f8eed72192011f79",
              "texty.py":"86a5228920fb952e7ab02d16114249556ef939fcdbe18d36909bb7954cece239",
              "ulozisko_brany.py":"bb8aa70e1536ef38ddbbf8b14489c3ca5569c665889a708aab9ae6c1d2f5d36c"}
        for k,v in pins.items(): self.assertEqual(g.digest((g.SOURCE/g.FILES[k]).read_bytes()),v)
        sh=(g.SOURCE/"provider-preparation.sh").read_text("utf-8")
        self.assertIn('if [[ $1 = prepare ]]',sh)
        self.assertIn('/usr/bin/python3 -IB "$target/install_grokbot.py"',sh)
        self.assertIn('bash "$target/provider-preparation.sh" "$provider_command"',(g.SOURCE/"setup-ubuntu.sh").read_text("utf-8"))
        self.assertEqual(set(probe.UNITS),{probe.BRIDGE,probe.GATEWAY})

if __name__=="__main__": unittest.main(verbosity=2)

