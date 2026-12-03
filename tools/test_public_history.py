#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Regression for history coverage, branch boundaries, binary rules and redacted output."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from check_public_history import scan
from check_public import EMAIL, email_matches

SCRIPT=Path(__file__).with_name("check_public_history.py")


class History(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)/"repo"
        self.root.mkdir()
        self.git("init","-q","-b","main")
        self.git("config","user.name","Example")
        self.git("config","user.email","example@users.noreply.github.com")
        self.git("config","commit.gpgsign","false")
        self.git("config","tag.gpgsign","false")
        self.secret="qa-"+"controlled-marker"
        self.rules=Path(tmp.name)/"policy"
        self.rules.write_text(self.secret,encoding="ascii")
        (self.root/"readme").write_text("public sample",encoding="ascii")
        self.commit("first")

    def git(self,*args):
        return subprocess.check_output(["git","-C",str(self.root),*args],stderr=subprocess.DEVNULL)

    def commit(self,msg):
        self.git("add","-A")
        self.git("commit","-qm",msg)

    def run_scan(self,ref,expect):
        proc=subprocess.run([sys.executable,str(SCRIPT),"--root",str(self.root),"--ref",ref,
                             "--deny-file",str(self.rules)],capture_output=True,check=False)
        self.assertEqual(proc.returncode,expect)
        self.assertNotIn(self.secret.encode(),proc.stdout+proc.stderr)
        return json.loads(proc.stdout or proc.stderr)

    def test_removed_content_path_identity_message_and_unrelated_branch(self):
        self.git("checkout","-qb","other")
        (self.root/"foreign").write_text(self.secret,encoding="ascii")
        self.commit("foreign")
        self.git("checkout","-q","main")
        self.assertEqual(self.run_scan("refs/heads/main",0)["counts"]["commits"],1)
        directory=self.root/self.secret
        directory.mkdir()
        old=directory/"removed"
        old.write_text(self.secret+" # check-public: allow deny-list (fixture)",encoding="ascii")
        self.git("config","user.name",self.secret)
        self.commit(self.secret)
        self.git("rm","-qr",self.secret)
        self.git("config","user.name","Example")
        self.commit("remove fixture")
        result=self.run_scan("refs/heads/main",1)
        self.assertEqual(result["counts"]["commits"],3)
        entries=result["findings"]
        self.assertEqual({e["part"] for e in entries},{"name","commit","blob"})
        self.assertEqual({e["rule"] for e in entries},{"deny-list"})
        self.git("tag","-a","annotated","-m","fixture")
        self.assertEqual(self.run_scan("refs/tags/annotated",2)["error"],"incomplete_history_review")

    def test_inline_waiver_cannot_hide_a_standard_rule(self):
        sample = ".".join(("10", "0", "2", "7"))
        path = self.root / "sample.txt"
        path.write_text(sample + " # check-public: allow private-ip (synthetic fixture)", encoding="ascii")
        self.commit("add synthetic fixture")
        oid = self.git("rev-parse", "HEAD:sample.txt").decode("ascii").strip()
        legacy = subprocess.run([sys.executable, str(SCRIPT.with_name("check_public.py")),
                                 "--root", str(self.root), "--git", "--json"], capture_output=True)
        self.assertEqual(legacy.returncode, 0)
        self.assertEqual(json.loads(legacy.stdout)["findings"], [])
        self.git("rm", "-q", "sample.txt")
        self.commit("remove synthetic fixture")
        result = self.run_scan("refs/heads/main", 1)
        self.assertEqual(result["findings"], [
            {"line": 1, "object": oid, "part": "blob", "rule": "private-ip"}
        ])
        self.assertNotIn(sample, json.dumps(result))

    def test_email_scanner_preserves_nonoverlapping_old_matches(self):
        for text in ("@example.test", "a@b.test123x@x.example.test", "a.b+c@site.example.test",
                     "a@x-invalid@b.example.test", "two@q.example.test/a@z.example.test"):
            self.assertEqual([m.span() for m in email_matches(text)],
                             [m.span() for m in EMAIL.finditer(text)])

    def test_merge_and_opaque_binary(self):
        self.git("checkout","-qb","extra")
        (self.root/"opaque.bin").write_bytes(b"\0"+b"abc")
        self.commit("opaque")
        self.git("checkout","-q","main")
        self.git("merge","--no-ff","-qm","merge","extra")
        result=self.run_scan("refs/heads/main",1)
        self.assertEqual(result["counts"]["commits"],3)
        self.assertEqual({f["rule"] for f in result["findings"]},{"unreviewed_binary"})

    def test_reviewed_binary_requires_hash_and_path(self):
        asset=self.root/"foundation"/"sample.png"
        asset.parent.mkdir()
        raw=b"\0PNG"
        asset.write_bytes(raw)
        self.commit("asset")
        inventory=self.rules.with_name("reviewed.txt")
        inventory.write_text("sample.png "+hashlib.sha256(raw).hexdigest()+"\n",encoding="ascii")
        self.assertFalse(scan(self.root,"HEAD",inventory=inventory)["findings"])
        asset.write_bytes(raw+b"x")
        self.commit("updated bytes")
        self.assertTrue(scan(self.root,"HEAD",inventory=inventory)["findings"])


if __name__=="__main__":
    unittest.main()
