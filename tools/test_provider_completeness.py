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
        values[bridge.GATEWAY]="not_prepared"
        with patch.object(bridge,"installed_result",return_value="customer_https_origin_required"):
            report = prep.assemble(values,"2026-01-01T00:00:00Z")
        c = report["coverage"]
        self.assertEqual(c["verified"],9)
        self.assertEqual(set(c["incomplete"]),{"claude","grokbot","gemini","deepseek"})
        self.assertEqual(c["skipped"],["claude"])
        self.assertEqual(report["providers"]["grokbot"]["state"],"partial")
        # The agent wizard explains this owner step under the reason it already knows.
        self.assertEqual(report["providers"]["grokbot"]["reason"],"external_gateway_required")
        self.assertEqual(prep.outcome(report,()),4)
        self.assertEqual(prep.outcome(report,["deepseek"]),3)
        with patch.object(bridge,"installed_result",return_value="manual_gateway_kept"):
            row = prep.assemble(values,"2026-01-01T00:00:00Z")["providers"]["grokbot"]
        self.assertEqual((row["state"],row["reason"]),("unavailable","manual_gateway_kept"))

    def test_local_bridge(self):
        self.assertTrue(os.geteuid()==0 and os.stat("/proc/self/ns/mnt").st_ino != os.stat("/proc/1/ns/mnt").st_ino)
        subprocess.run(["mount","--make-rprivate","/"],check=True)
        subprocess.run(["mount","-t","tmpfs","-o","size=4M,mode=755","tmpfs","/opt"],check=True)
        with tempfile.TemporaryDirectory(dir="/opt") as tmp, subprocess.Popen(["sleep","30"]) as process:
            try:
                d=Path(tmp); src=d/"bridge.py"; unit=d/"bridge.service"; procs=d/"cgroup.procs"
                src.write_bytes(b"# synthetic code\n");unit.write_bytes(b"[Unit]\n");procs.write_text(str(process.pid))
                info={"LoadState":"loaded","ActiveState":"active","SubState":"running","User":"redimo-nexus-brana",
                      "FragmentPath":str(unit),"NeedDaemonReload":"no","DropInPaths":"","MainPID":str(process.pid)}
                expected=d/"expected";expected.write_bytes(src.read_bytes())
                template=d/"bridge.unit";template.write_bytes(unit.read_bytes())
                rel=d/"release";rel.mkdir(mode=0o755);sums=rel/"SHA256SUMS"
                def pin():
                    sums.write_text("".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in (template,expected)))
                    os.chmod(sums,0o644)
                pin()
                with patch.object(bridge,"pairs",return_value=[(unit,template),(src,expected)]), patch.object(bridge,"procs",return_value=procs), patch.object(bridge,"service_state",return_value=info), patch.object(bridge,"SOURCE",rel):
                    self.assertTrue(bridge.verified())
                    info["ActiveState"]="inactive"; self.assertFalse(bridge.verified())
                    info["ActiveState"]="active"; info["MainPID"]="2"; self.assertFalse(bridge.verified())
                    info["MainPID"]=str(process.pid); self.assertTrue(bridge.verified())
                    # Each refusal below is isolated from the effective-version check; a positive control follows each.
                    with patch.object(bridge,"current",return_value=True):
                        # Pins come from the release SHA256SUMS, not only from the template next to it.
                        sums.write_text(f"{'0'*64}  expected\n{hashlib.sha256(template.read_bytes()).hexdigest()}  bridge.unit\n")
                        self.assertFalse(bridge.verified()); pin(); self.assertTrue(bridge.verified())
                        os.chmod(sums,0o666); self.assertFalse(bridge.verified()); os.chmod(sums,0o644); self.assertTrue(bridge.verified())
                        # A link on the path that leads out of the sealed root-owned tree, here into a directory any user can write.
                        open_dir=d/"open";open_dir.mkdir();os.chmod(open_dir,0o777)
                        (open_dir/"bridge.py").write_bytes(src.read_bytes())
                        link=d/"aktivna";link.symlink_to(open_dir)
                        with patch.object(bridge,"pairs",return_value=[(unit,template),(link/"bridge.py",expected)]):
                            self.assertFalse(bridge.verified())
                            self.assertIsNone(bridge.generation())
                        # The same when the link points to a root-owned directory: no link is accepted on the path.
                        sealed=d/"r-0123456789ab";sealed.mkdir(mode=0o755);(sealed/"bridge.py").write_bytes(src.read_bytes())
                        link.unlink();link.symlink_to(sealed)
                        with patch.object(bridge,"pairs",return_value=[(unit,template),(link/"bridge.py",expected)]):
                            self.assertFalse(bridge.verified())
                        with patch.object(bridge,"pairs",return_value=[(unit,template),(sealed/"bridge.py",expected)]):
                            self.assertTrue(bridge.verified())
                        # The file itself replaced by a link to a user-writable copy.
                        saved=src.read_bytes();src.unlink();src.symlink_to(open_dir/"bridge.py")
                        self.assertFalse(bridge.verified())
                        src.unlink();src.write_bytes(saved);self.assertTrue(bridge.verified())
                        # A unit whose ExecStart leads outside the root-owned release directory: it differs from the
                        # release template and its pin, also after the release pins are rewritten.
                        good=unit.read_bytes()
                        unit.write_bytes(b"[Service]\nExecStart=/home/user/venv/bin/python /home/user/most.py\n")
                        self.assertFalse(bridge.verified()); pin(); self.assertFalse(bridge.verified())
                        unit.write_bytes(good); pin(); self.assertTrue(bridge.verified())
                        # An installed file that any user may rewrite.
                        os.chmod(src,0o666); self.assertFalse(bridge.verified()); os.chmod(src,0o644); self.assertTrue(bridge.verified())
                        os.chown(src,65534,65534); self.assertFalse(bridge.verified()); os.chown(src,0,0); self.assertTrue(bridge.verified())
                        # A parent directory writable by others.
                        mode=d.stat().st_mode & 0o777;os.chmod(d,0o777);self.assertFalse(bridge.verified())
                        os.chmod(d,mode);self.assertTrue(bridge.verified())
                    # Restore an effective version for the stale-version case below.
                    process.terminate();process.wait()
                    process=subprocess.Popen(["sleep","30"]);procs.write_text(str(process.pid));info["MainPID"]=str(process.pid)
                    self.assertTrue(bridge.verified())
                    # Same bytes rewritten after the process started: the running version is stale until a restart.
                    time.sleep(1.5); src.write_bytes(src.read_bytes()); self.assertFalse(bridge.verified())
                    src.write_bytes(b"changed"); self.assertFalse(bridge.verified())
                    with patch.object(bridge,"service_state",side_effect=AssertionError):
                        self.assertIsNotNone(bridge.generation())
            finally:
                process.terminate()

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
