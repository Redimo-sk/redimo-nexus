# SPDX-License-Identifier: AGPL-3.0-only
"""Isolated install state transitions. OS service operations are injected, never run on the host."""
from contextlib import closing
from pathlib import Path
import os
import sqlite3
import stat
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"foundation"))
import install_grokbot as g
import grokbot_bridge_probe as probe

OWN=b"NEXUS_BRANA_VLASTNIK_UID=0,1000\n"
class Services:
    def __init__(self):
        self.owner=1000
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
    def owner_uid(self):
        if self.owner is None: raise g.InstallError("owner not bound")
        return self.owner
    def dependencies(self,stage,source):
        self.dependencies_count+=1
        (stage/"venv").mkdir()
        (stage/"venv/pyvenv.cfg").write_bytes(b"fixture")
        with tempfile.TemporaryDirectory() as dest: g.wheels(source,Path(dest))
    def imports(self,*args,**kwargs): pass
    def b1_account(self):
        created=not getattr(self,"b1_user",False)
        self.b1_user=True
        return created
    def activate(self,changes,public,inside=False):
        self.changes.append(changes.copy())
        self.active.add(g.UNITS[0][1])
        if public or inside: self.active.add(g.UNITS[1][1])
        self.b1_enabled=True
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
        self.assertEqual(self.conf.read_bytes(),g.CONFIG+OWN)
        self.assertFalse(self.db.exists())
        self.conf.write_bytes(g.CONFIG.replace(b"NEXUS_BRANA_URL=\n",b"NEXUS_BRANA_URL=https://qa.example.test\n")+OWN)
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
        self.assertEqual(self.conf.read_bytes(),old+OWN)
        self.assertEqual(self.db.read_bytes(),b"previous-instance-binding-fixture")
        unit=self.root/"etc/systemd/system"/g.UNITS[0][1];unit.write_bytes(b"# owned by someone else\n")
        with self.assertRaises(g.InstallError): self.install()
        self.assertEqual(unit.read_bytes(),b"# owned by someone else\n")
    def test_b1_launcher_installed_with_account_and_unit(self):
        sysd=self.root/"etc/systemd/system"
        self.assertEqual(self.install(),"customer_https_origin_required")
        self.assertEqual((sysd/g.B1_UNIT).read_bytes(),(g.SOURCE/g.B1_SOURCE).read_bytes())
        self.assertTrue(self.ops.b1_user and self.ops.b1_enabled)
        self.assertTrue(self.ops.changes[-1]["b1"])
        # the default configuration keeps the gateway off without an HTTPS origin (unchanged K7a contract)
        self.assertNotIn(g.UNITS[1][1],self.ops.active)
        self.assertEqual(self.install(),"customer_https_origin_required")
        self.assertFalse(self.ops.changes[-1]["b1"])
        (sysd/g.B1_UNIT).write_bytes(b"# changed by someone else\n")
        with self.assertRaises(g.InstallError): self.install()
        self.assertEqual((sysd/g.B1_UNIT).read_bytes(),b"# changed by someone else\n")
    def test_new_launcher_account_restarts_the_gateway(self):
        self.conf.parent.mkdir()
        self.conf.write_bytes(g.CONFIG.replace(b"NEXUS_BRANA_URL=\n",b"NEXUS_BRANA_URL=https://qa.example.test\n"))
        self.ops.b1_user=True
        self.assertEqual(self.install(),"local_gateway_active")
        self.ops.b1_user=False   # the account disappeared and is created again: b1.sock needs a gateway restart
        self.assertEqual(self.install(),"local_gateway_active")
        self.assertEqual({k:v for k,v in self.ops.changes[-1].items()},{"most":False,"gateway":True,"b1":False})
    def test_update_from_r5_installs_current_gateway_files(self):
        import subprocess
        self.conf.parent.mkdir()
        conf=g.CONFIG.replace(b"NEXUS_BRANA_URL=\n",b"NEXUS_BRANA_URL=https://r5.example.test\n")
        self.conf.write_bytes(conf)
        old=self.root/"opt/nexus-grokbot/f46f452c";old.mkdir(parents=True)
        for dest,src in g.FILES.items():
            (old/dest).write_bytes(subprocess.check_output(["git","-C",str(ROOT),"show","b7bbaf38:foundation/"+src]))
        r5={}
        for key,name,_ in g.UNITS:
            data=subprocess.check_output(["git","-C",str(ROOT),"show","b7bbaf38:foundation/grokbot-"+key+".unit"])
            self.assertIn(g.digest(data),g.PREVIOUS[key])
            (self.root/"etc/systemd/system"/name).write_bytes(data);r5[name]=data
        before={p.name:p.read_bytes() for p in old.iterdir()}
        self.assertEqual(self.install(),"local_gateway_active")
        app=self.root/g.APP.as_posix().lstrip("/")
        for dest,src in g.FILES.items():
            self.assertEqual((app/dest).read_bytes(),(g.SOURCE/src).read_bytes())
        self.assertEqual(before,{p.name:p.read_bytes() for p in old.iterdir()})   # No-Delete: R5 bundle untouched
        for key,name,_ in g.UNITS:
            self.assertEqual((self.root/"etc/systemd/system"/name).read_bytes(),(g.SOURCE/("grokbot-"+key+".unit")).read_bytes())
        self.assertTrue(all(self.ops.changes[-1].values()))
        self.assertTrue((self.root/"etc/systemd/system"/g.B1_UNIT).exists())
        self.assertEqual(self.conf.read_bytes(),conf+OWN)
    def test_internal_gateway_only_with_explicit_setting(self):
        self.conf.parent.mkdir()
        self.conf.write_bytes(g.CONFIG+b"NEXUS_BRANA_BEZ_ADRESY=1\n")
        self.assertEqual(self.install(),"local_gateway_internal")
        self.assertIn(g.UNITS[1][1],self.ops.active)
        self.assertEqual(self.install(),"local_gateway_internal")
        for bad in (b"NEXUS_BRANA_BEZ_ADRESY=yes\n",):
            self.conf.write_bytes(g.CONFIG+bad)
            with self.assertRaises(g.InstallError): self.install()
        self.assertFalse(g.internal(g.CONFIG))
        self.assertFalse(g.internal(g.CONFIG.replace(b"NEXUS_BRANA_URL=\n",b"NEXUS_BRANA_URL=https://qa.example.test\n")+b"NEXUS_BRANA_BEZ_ADRESY=1\n"))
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
        # 2001161: the gateway files of this release, installed into a new bundle (6723a7d6 and R5's f46f452c stay)
        pins={"brana_boti.py":"b23f69b58e13cf3e106c1b530e6d96021a0b6dce9eedd6f5447066c6e40a0e61",
              "most.py":"c48d3f42f4614df597e89f0d0677df80a67fc1b3f586e11dfe1443dd4350c196",
              "texty.py":"c63e4f152cc71472c46fcafa4ca121e0bb4cb21660eca858f251ba694574553b",
              "ulozisko_brany.py":"3ac9081418ace179773a1ea144f2f7340ece213b1eb5d9d13bc7a487eee0fbca",
              "console-socket.py":"c90d7cf9f82c695488f2671f916810693d10c0420f1ee8b9016fc2bf17c1510c"}
        for k,v in pins.items(): self.assertEqual(g.digest((g.SOURCE/g.FILES[k]).read_bytes()),v)
        lines="".join("%s %s\n"%(k,pins[k]) for k in sorted(g.FILES))
        self.assertEqual(g.BUNDLE,g.digest(lines.encode())[:8])
        self.assertEqual(probe.APP,g.APP)
        for unit in ("grokbot-most.unit","grokbot-gateway.unit"):
            text=(g.SOURCE/unit).read_text("utf-8")
            self.assertIn("/opt/nexus-grokbot/"+g.BUNDLE+"/",text)
            self.assertNotIn("f46f452c",text)
        sh=(g.SOURCE/"provider-preparation.sh").read_text("utf-8")
        self.assertIn('if [[ $1 = prepare ]]',sh)
        self.assertIn('/usr/bin/python3 -IB "$target/install_grokbot.py"',sh)
        self.assertIn('bash "$target/provider-preparation.sh" "$provider_command"',(g.SOURCE/"setup-ubuntu.sh").read_text("utf-8"))
        self.assertEqual(set(probe.UNITS),{probe.BRIDGE,probe.GATEWAY})

    def test_owner_uid_in_gateway_configuration(self):
        # 2001161: "0" -> "0,<uid>", other lines and their order kept, same mode; the gateway restarts in the same step
        self.conf.parent.mkdir()
        base=g.CONFIG.replace(b"NEXUS_BRANA_URL=\n",b"NEXUS_BRANA_URL=https://qa.example.test\n")+b"# owner note\n"
        self.conf.write_bytes(base+b"NEXUS_BRANA_VLASTNIK_UID=0\nNEXUS_BRANA_LIMIT=30\n");os.chmod(self.conf,0o640)
        self.assertEqual(self.install(),"local_gateway_active")
        self.assertEqual(self.conf.read_bytes(),base+b"NEXUS_BRANA_VLASTNIK_UID=0,1000\nNEXUS_BRANA_LIMIT=30\n")
        self.assertEqual(stat.S_IMODE(self.conf.stat().st_mode),0o640)
        self.assertTrue(self.ops.changes[-1]["gateway"])
        before=self.conf.read_bytes()
        self.assertEqual(self.install(),"local_gateway_active")   # uid present: no change, no restart
        self.assertEqual((self.conf.read_bytes(),self.ops.changes[-1]["gateway"]),(before,False))
        self.conf.write_bytes(base+b"NEXUS_BRANA_VLASTNIK_UID=5,0\n")   # another value: only the owner's uid is added
        self.install()
        self.assertEqual(self.conf.read_bytes(),base+b"NEXUS_BRANA_VLASTNIK_UID=5,0,1000\n")
        self.conf.write_bytes(base+b"NEXUS_BRANA_VLASTNIK_UID=root\n")   # not a uid list: kept for the owner's check
        with self.assertRaises(g.InstallError): self.install()
        self.assertEqual(self.conf.read_bytes(),base+b"NEXUS_BRANA_VLASTNIK_UID=root\n")
    def test_owner_binding_missing_changes_nothing(self):
        # no console binding of the installation owner: preparation fails before any change (setup records "failed")
        self.ops.owner=None
        with self.assertRaises(g.InstallError): self.install()
        self.assertFalse(self.conf.exists())
        self.assertEqual((self.ops.changes,self.ops.dependencies_count),([],0))
        self.assertEqual(sorted(p.name for p in (self.root/"etc/systemd/system").iterdir()),[])
    def test_with_owner_text(self):
        c=g.CONFIG
        self.assertEqual(g.with_owner(c.rstrip(b"\n"),7),c+b"NEXUS_BRANA_VLASTNIK_UID=0,7\n")
        self.assertEqual(g.with_owner(c+b"NEXUS_BRANA_VLASTNIK_UID=0,7\n",7),c+b"NEXUS_BRANA_VLASTNIK_UID=0,7\n")
        self.assertEqual(g.with_owner(c+b"NEXUS_BRANA_VLASTNIK_UID=70\n",7),c+b"NEXUS_BRANA_VLASTNIK_UID=70,7\n")
        # numeric membership with the gateway's parser; CRLF kept; empty value -> 0 and the owner
        self.assertEqual(g.with_owner(c+b"NEXUS_BRANA_VLASTNIK_UID=0 , 7\n",7),c+b"NEXUS_BRANA_VLASTNIK_UID=0 , 7\n")
        with self.assertRaises(g.InstallError): g.with_owner(c+b"NEXUS_BRANA_VLASTNIK_UID= 0,7\n",7)   # outer spaces: kept for the owner
        self.assertEqual(g.with_owner(c+b"NEXUS_BRANA_VLASTNIK_UID=0\r\nNEXUS_BRANA_LIMIT=30\r\n",7),c+b"NEXUS_BRANA_VLASTNIK_UID=0,7\r\nNEXUS_BRANA_LIMIT=30\r\n")
        self.assertEqual(g.with_owner(c+b"NEXUS_BRANA_VLASTNIK_UID=0,7\r\n",7),c+b"NEXUS_BRANA_VLASTNIK_UID=0,7\r\n")
        self.assertEqual(g.with_owner(c+b"NEXUS_BRANA_VLASTNIK_UID=\n",7),c+b"NEXUS_BRANA_VLASTNIK_UID=0,7\n")
        self.assertEqual(g.with_owner(c+b"NEXUS_BRANA_VLASTNIK_UID=07\n",7),c+b"NEXUS_BRANA_VLASTNIK_UID=07\n")
    def test_with_owner_uid_parser_matches_gateway(self):
        src=(Path(__file__).resolve().parents[1]/"brana-botov/brana_boti.py").read_text("utf-8")
        start=src.index("def uid_zoznam(text):");end=src.index("\n\n\n",start)
        ns={};exec(src[start:end],ns)
        for x in ("","0","0,1000"," 0 , 1000 ","0,,1000","\t7","root","1-2","0x10","\u0661","2147483648","-1","1 0"):
            try: a=ns["uid_zoznam"](x)
            except ValueError: a="err"
            try: b=g.uid_zoznam(x)
            except ValueError: b="err"
            self.assertEqual(a,b,x)
    def test_clean_install_single_write_with_owner(self):
        writes=[]
        orig=g.put
        def spy(path,data,mode=0o644,owner=None):
            if Path(path)==self.conf: writes.append((data,mode))
            return orig(path,data,mode,owner)
        import contextlib,io
        out=io.StringIO()
        with patch.object(g,"put",spy),contextlib.redirect_stdout(out):
            self.install()   # clean install: no public origin yet (customer_https_origin_required)
        self.assertEqual(writes,[(g.CONFIG+OWN,0o640)])
        # R7 kolo 2 (nizky bod M5): aj cista instalacia zapise do logu doplnenie uid vlastnika
        self.assertIn("vlastník brány doplnený do %s"%g.OWNER_KEY,out.getvalue())
        self.assertIn("vlastník brány uid",out.getvalue())
        self.assertEqual(stat.S_IMODE(self.conf.stat().st_mode),0o640)
    def test_owner_looser_mode_tightened_to_0640(self):
        self.conf.parent.mkdir()
        base=g.CONFIG.replace(b"NEXUS_BRANA_URL=\n",b"NEXUS_BRANA_URL=https://qa.example.test\n")
        self.conf.write_bytes(base+OWN);os.chmod(self.conf,0o644)
        self.install()
        self.assertEqual((self.conf.read_bytes(),stat.S_IMODE(self.conf.stat().st_mode)),(base+OWN,0o640))
        self.conf.write_bytes(base+OWN);os.chmod(self.conf,0o600)   # stricter than 0640: kept
        self.install()
        self.assertEqual(stat.S_IMODE(self.conf.stat().st_mode),0o600)

@unittest.skipUnless(os.geteuid()==0,"root: real owner record checks")
class Owner(unittest.TestCase):
    """The real owner_uid(): root 0700 directory, root file without group/other write, uid>0, console binding."""
    def setUp(self):
        td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup)
        self.d=Path(td.name)/"setup";self.d.mkdir(mode=0o700);os.chmod(self.d,0o700)
        self.f=self.d/"owner";self.f.write_text("nobody\n");os.chmod(self.f,0o600)
        self.calls=[]
    def uid(self,count="1"):
        def run(args,**kw):
            self.calls.append(args)
            return SimpleNamespace(returncode=0,stdout=count+"\n")
        ops=g.Linux()
        with patch.object(g,"OWNER_DIR",self.d),patch.object(g,"OWNER_FILE",self.f),patch.object(g.subprocess,"run",run):
            return ops.owner_uid()
    def test_bound_owner(self):
        self.assertEqual(self.uid(),65534)
        self.assertIn("BINARY principal=BINARY 'unix:65534:nobody'",self.calls[-1][-1])
    def test_refusals(self):
        with self.assertRaises(g.InstallError): self.uid("0")   # not bound to the console
        os.chmod(self.f,0o620)
        with self.assertRaises(g.InstallError): self.uid()     # group-writable record
        os.chmod(self.f,0o600);os.chmod(self.d,0o750)
        with self.assertRaises(g.InstallError): self.uid()     # readable directory
        os.chmod(self.d,0o700);self.f.write_text("root\n")
        with self.assertRaises(g.InstallError): self.uid()     # root is never the owner
        self.f.write_text("x';--\n")
        with self.assertRaises(g.InstallError): self.uid()     # not an account name
        self.f.write_text("noaccount-xyz\n")
        with self.assertRaises(g.InstallError): self.uid()     # unknown account: InstallError, not KeyError
        self.f.write_text("nobody\n");os.chmod(self.d,0o701)
        with self.assertRaises(g.InstallError): self.uid()     # directory mode must be exactly 0700
        os.chmod(self.d,0o700);self.f.unlink()
        with self.assertRaises(g.InstallError): self.uid()     # missing record: InstallError, not OSError

if __name__=="__main__": unittest.main(verbosity=2)

