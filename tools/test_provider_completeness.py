#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Strict preparation gate and a real local process; no provider service or account required."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"foundation"))
import grokbot_bridge_probe as bridge
import provider_bootstrap as prep
from ssh_install_stage import verify_partial_setup


class Coverage(unittest.TestCase):
    def test_exact_roster(self):
        actual = set(prep.CATALOG)
        self.assertEqual(len(actual),13)
        self.assertEqual(actual,set(prep.REQUIRED_PROVIDERS))
        self.assertEqual(prep.completeness({})["outcome"],"incomplete")
        # A future independently verified gateway could replace its unmet prerequisite.
        rows = {k: {"state":"verified","reason":None,"components":{c:"verified" for c in spec["components"]}}
                for k,spec in prep.CATALOG.items()}
        self.assertEqual(prep.completeness(rows)["verified"],13)
        self.assertEqual(prep.completeness(rows)["outcome"],"complete")
        rows["gemini"]["components"] = {}
        self.assertEqual(prep.completeness(rows)["incomplete"],["gemini"])

    def test_failed_or_false_available(self):
        class Backend:
            @staticmethod
            def packaged(_): return True
            @staticmethod
            def request_install(k): return "failed" if k == "deepseek" else "available"
        for key in ("deepseek","gemini"):
            self.assertEqual(prep.component(key,True,set(),backend=Backend,verify=lambda k:False),"failed")
        values = {c:"verified" for c in prep.COMPONENTS}
        values.update(deepseek="failed",gemini="failed",claude="skipped")
        report = prep.assemble(values,"2026-01-01T00:00:00Z")
        c = report["coverage"]
        # A verified local probe covers the gateway with its public address, so Grok Bots count as verified.
        self.assertEqual(c["verified"],10)
        self.assertEqual(set(c["incomplete"]),{"claude","gemini","deepseek"})
        self.assertEqual(c["skipped"],["claude"])
        self.assertEqual(report["providers"]["grokbot"]["state"],"verified")
        self.assertIsNone(report["providers"]["grokbot"]["reason"])
        self.assertEqual(prep.outcome(report,()),4)
        self.assertEqual(prep.outcome(report,["deepseek"]),3)
        for bridge_state, state in (("not_prepared","unavailable"),("failed","unavailable"),("skipped","unavailable")):
            values[prep.LOCAL_BRIDGE] = bridge_state
            row = prep.assemble(values,"2026-01-01T00:00:00Z")["providers"]["grokbot"]
            self.assertEqual((row["state"],row["reason"]),(state,"external_gateway_required"))

    def test_local_bridge(self):
        self.assertTrue(os.geteuid()==0 and os.stat("/proc/self/ns/mnt").st_ino != os.stat("/proc/1/ns/mnt").st_ino)
        subprocess.run(["mount","--make-rprivate","/"],check=True)
        subprocess.run(["mount","-t","tmpfs","-o","size=4M,mode=755","tmpfs","/opt"],check=True)
        with tempfile.TemporaryDirectory(dir="/opt") as tmp:
            os.chmod(tmp,0o755)
            d=Path(tmp); base=d/"brana"; systemd=d/"systemd"; cgroup=d/"cgroup"; env=d/"brana.env"; sums=d/"SHA256SUMS"
            rev=base/"r-0123456789ab"; rev.mkdir(parents=True); systemd.mkdir()
            content={n:("# synthetic %s\n" % n).encode() for n in bridge.FILES}
            for n,data in content.items(): (rev/n).write_bytes(data)
            # Files first, processes after them: the effective version is current.
            processes={u:subprocess.Popen(["sleep","30"]) for u in bridge.UNITS}
            try:
                for u,p in processes.items():
                    (systemd/u).write_bytes(("[Unit]\nDescription=%s\n" % u).encode())
                    (cgroup/u).mkdir(parents=True); (cgroup/u/"cgroup.procs").write_text(str(p.pid))
                env.write_text("NEXUS_BRANA_PORT=8766\nNEXUS_BRANA_URL=https://bots.k7.test\n")
                def write_sums():
                    sums.write_text("".join("%s  %s\n" % (hashlib.sha256(data).hexdigest(),n) for n,data in content.items()) +
                                    "".join("%s  %s\n" % (hashlib.sha256((systemd/u).read_bytes()).hexdigest(),u) for u in bridge.UNITS) +
                                    "%s  other.py\n" % ("0"*64))
                write_sums()
                (base/"aktivna").symlink_to("r-0123456789ab")
                for n in bridge.FILES: (base/n).symlink_to("aktivna/"+n)
                info={u:{"LoadState":"loaded","ActiveState":"active","SubState":"running","User":"redimo-nexus-brana",
                         "FragmentPath":str(systemd/u),"NeedDaemonReload":"no","DropInPaths":"","MainPID":str(p.pid)}
                      for u,p in processes.items()}
                with patch.multiple(bridge,BASE=base,SYSTEMD=systemd,CGROUP=cgroup,ENV=env,SUMS=sums), \
                        patch.object(bridge,"service_state",side_effect=lambda u: dict(info[u])):
                    # managed layout: fixed links -> aktivna -> sealed revision
                    self.assertTrue(bridge.verified())
                    gate=info["redimo-nexus-brana-boti.service"]
                    gate["ActiveState"]="inactive"; self.assertFalse(bridge.verified())
                    gate["ActiveState"]="active"; gate["MainPID"]="2"; self.assertFalse(bridge.verified())
                    gate["MainPID"]=str(processes["redimo-nexus-brana-boti.service"].pid); self.assertTrue(bridge.verified())
                    # no public address: the gateway is off by design, Grok Bots stay behind the prerequisite
                    env.write_text("NEXUS_BRANA_PORT=8766\n#NEXUS_BRANA_URL=https://...\n"); self.assertFalse(bridge.verified())
                    env.write_text("NEXUS_BRANA_URL=https://brana.example.org\n"); self.assertFalse(bridge.verified())
                    env.write_text("NEXUS_BRANA_URL=http://bots.k7.test\n"); self.assertFalse(bridge.verified())
                    env.write_text("NEXUS_BRANA_URL=https://bots.k7.test/p\n"); self.assertFalse(bridge.verified())
                    env.write_text("NEXUS_BRANA_URL=https://bots.k7.test\n"); self.assertTrue(bridge.verified())
                    # a link with a foreign target or a foreign revision name
                    (base/"texty.py").unlink(); (base/"texty.py").symlink_to(rev/"texty.py"); self.assertFalse(bridge.verified())
                    (base/"texty.py").unlink(); (base/"texty.py").symlink_to("aktivna/texty.py"); self.assertTrue(bridge.verified())
                    # a file that differs from the release pin
                    (rev/"texty.py").write_bytes(b"changed"); self.assertFalse(bridge.verified())
                    (rev/"texty.py").write_bytes(content["texty.py"]); self.assertTrue(bridge.verified())
                    # a unit that differs from the release
                    unit=systemd/"redimo-nexus-most.service"; good=unit.read_bytes()
                    unit.write_bytes(good+b"#"); self.assertFalse(bridge.verified()); unit.write_bytes(good)
                    # a release without gateway pins
                    sums.write_text("%s  other.py\n" % ("0"*64)); self.assertFalse(bridge.verified()); write_sums()
                    self.assertTrue(bridge.verified())
                    with patch.object(bridge,"service_state",side_effect=AssertionError):
                        self.assertIsNotNone(bridge.generation())
                    # files written after the processes started: the running version is stale until a restart
                    time.sleep(1.2); (rev/"most.py").write_bytes(content["most.py"]); time.sleep(1.2)
                    self.assertFalse(bridge.verified())
                    # manual layout: root-owned regular files at the fixed paths, processes started after them
                    for n in bridge.FILES:
                        (base/n).unlink(); (base/n).write_bytes(content[n])
                    (base/"aktivna").unlink()
                    for u,p in processes.items():
                        p.terminate(); p.wait()
                        processes[u]=subprocess.Popen(["sleep","30"]); info[u]["MainPID"]=str(processes[u].pid)
                        (cgroup/u/"cgroup.procs").write_text(str(processes[u].pid))
                    self.assertTrue(bridge.verified())
            finally:
                for p in processes.values():
                    p.terminate()

    def test_ssh_receipt(self):
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/"receipt"; rev="a"*64
            f.write_text(json.dumps({"release":rev,"coverage":{"total":13,"outcome":"incomplete","incomplete":["grokbot"]}}))
            self.assertIsNone(verify_partial_setup(f,rev,0))
            with self.assertRaises(ValueError): verify_partial_setup(f,"b"*64,0)
            with self.assertRaises(ValueError): verify_partial_setup(f,rev,f.stat().st_ctime_ns+1)

    def test_utf8_and_exit_after_portal(self):
        s=(ROOT/"foundation/setup-ubuntu.sh").read_text(encoding="utf-8")
        for text in ("Potrebné je Ubuntu Server", "Služba nevytvorila súkromný vstup.", "Príprava výslovne", "Portál je pripravený"):
            self.assertIn(text,s)
        self.assertNotIn("\u0102",s)
        self.assertLess(s.index("Služba nevytvorila súkromný vstup"),s.index('bash "$target/provider-preparation.sh" "$provider_command"'))
        self.assertLess(s.index('"$target/lan_tls_setup.py" status'),s.index("exit 4"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
