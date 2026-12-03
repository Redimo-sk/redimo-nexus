#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Tests of tools/check_public.py: what the public tree check finds and what it cannot be talked out of.

Every private value below is assembled at run time, so this file itself stays clean for the check."""
import base64
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_public  # noqa: E402

PRIVATE_IP = ".".join(["10", "20", "30", "40"])
MARK = "check-public" + ": allow"
MAIL = "someone" + "@" + "corp-mail.eu"
HOST = "printer." + "local"
TAILNET = "node-1." + "ts" + ".net"
# tokens of an anonymizing gateway, assembled so that this file stays clean
TOKENS = ["Os" + "oba 146", "Zamest" + "nanec 3", "Úč" + "et 12", "Fir" + "ma 7", "[" + "e-mail" + "]",
          "[" + "IP adresa" + "]", "[" + "osobny-udaj" + "]", "[" + "IČO/DIČ" + "]"]
GIT_ENV = {"GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.org",
           "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.org",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull, "HOME": "/nonexistent"}


def digest(line):
    return hashlib.sha256(line.strip().encode()).hexdigest()


class Tree(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "tools").mkdir()
        (self.root / "tools" / "check-public-allow.txt").write_text("# reviewed lines\n")
        (self.root / "tools" / "public-foundation-files.txt").write_text("SHA256SUMS\n")
        (self.root / "tools" / "public-binaries.txt").write_text("# reviewed binaries\n")

    def write(self, rel, data):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        (p.write_bytes if isinstance(data, bytes) else p.write_text)(data)

    def allow(self, *lines, history=()):
        text = "".join("%s %s\n" % (digest(l), "src/a.py") for l in lines)
        text += "".join("%s history:src/old.py\n" % digest(l) for l in history)
        self.write("tools/check-public-allow.txt", text)

    def approve(self, *rels):
        lines = "".join("%s %s\n" % (hashlib.sha256((self.root / r).read_bytes()).hexdigest(), r) for r in rels)
        with open(self.root / "tools" / "public-binaries.txt", "a") as f:
            f.write(lines)

    def exact(self, rel, no, rule="deny-list", sha=None):
        sha = sha or hashlib.sha256((self.root / rel).read_bytes()).hexdigest()
        with open(self.root / "tools" / "check-public-allow.txt", "a") as f:
            f.write("file %s %s:%d %s (reviewed example)\n" % (sha, rel, no, rule))

    def run_check(self, *extra, deny=None):
        args = ["--root", str(self.root), "--json", *extra]
        if deny is not None:
            self.write("deny.txt", deny)
            args += ["--deny-file", str(self.root / "deny.txt")]
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            rc = check_public.main(args)
        return rc, (json.loads(out.getvalue())["findings"] if out.getvalue().strip().startswith("{") else [])

    def rules(self, findings, path=None):
        return sorted({f["rule"] for f in findings if path is None or f["file"].endswith(path)})

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True,
                       env={**os.environ, **GIT_ENV})


class Markers(Tree):
    def test_clean_tree(self):
        self.write("src/a.py", "x = 'example.org'\n")
        self.assertEqual(self.run_check(), (0, []))

    def test_reviewed_marker_excuses_private_ip(self):
        line = "NET = '%s'  # %s private-ip (fixture)" % (PRIVATE_IP, MARK)
        self.write("src/a.py", line + "\n")
        self.allow(line)
        self.assertEqual(self.run_check(), (0, []))

    def test_unreviewed_marker_is_a_finding_and_excuses_nothing(self):
        self.write("src/a.py", "NET = '%s'  # %s private-ip (fixture)\n" % (PRIVATE_IP, MARK))
        rc, f = self.run_check()
        self.assertEqual(rc, 1)
        self.assertEqual(self.rules(f), ["allow-marker", "private-ip"])

    def test_marker_cannot_excuse_other_rules_even_when_listed(self):
        for rule, value in (("email", MAIL), ("deny-list", "acme-intranet"), ("token", "ghp_" + "A" * 30)):
            with self.subTest(rule=rule):
                line = "v = '%s'  # %s %s (reason)" % (value, MARK, rule)
                self.write("src/a.py", line + "\n")
                self.allow(line)
                rc, f = self.run_check(deny="acme-intranet\n")
                self.assertEqual(rc, 1)
                self.assertIn("allow-marker", self.rules(f))
                self.assertIn(rule, self.rules(f))

    def test_changed_reviewed_line_needs_a_new_review(self):
        line = "NET = '%s'  # %s private-ip (fixture)" % (PRIVATE_IP, MARK)
        self.allow(line)
        self.write("src/a.py", line.replace("NET", "NET2") + "\n")
        rc, f = self.run_check()
        self.assertEqual(self.rules(f), ["allow-marker", "allow-stale", "private-ip"])

    def test_exact_exception_needs_path_line_and_file_digest(self):
        deny = "acme-intranet\n"

        def rules():  # the deny list itself lies in the tree of the test and is always a finding
            return sorted({f["rule"] for f in self.run_check(deny=deny)[1] if f["file"] != "deny.txt"})
        sql = "-- one\n-- module acme-intranet\n"
        self.write("db/a.sql", sql)
        self.assertEqual(rules(), ["deny-list"])
        self.exact("db/a.sql", 2)
        self.assertEqual(rules(), [])
        with self.subTest("changed file"):
            self.write("db/a.sql", sql + "-- two\n")
            self.assertEqual(rules(), ["allow-stale", "deny-list"])
            self.write("db/a.sql", sql)
        with self.subTest("same content on another path"):
            self.write("db/b.sql", sql)
            self.assertEqual(rules(), ["deny-list"])
            os.remove(self.root / "db" / "b.sql")
        with self.subTest("another line"):
            self.write("db/a.sql", "-- module acme-intranet\n-- one\n")
            self.write("tools/check-public-allow.txt", "")
            self.exact("db/a.sql", 2)
            self.assertEqual(rules(), ["allow-stale", "deny-list"])

    def test_exact_exception_only_for_deny_list(self):
        self.write("src/a.py", "to = '%s'\n" % MAIL)
        for rule in ("email", "private-ip", "token"):
            with self.subTest(rule=rule):
                self.write("tools/check-public-allow.txt", "")
                self.exact("src/a.py", 1, rule=rule)
                self.assertEqual(self.run_check()[0], 2)

    def test_anonymization_tokens_are_findings(self):
        for token in TOKENS:
            with self.subTest(token=token):
                self.write("docs/a.md", "Ponuku schválil %s včera.\n" % token)
                self.assertEqual(self.rules(self.run_check()[1]), ["anonymization-token"])

    def test_anonymization_token_look_alikes_are_clean(self):
        for text in ("Osoba a firma", "Osoba146", "Firma 2026-12", "Účet 3a", "[" + "e-mails" + "]", "[" + "port" + "s]",
                     "osoba 146", "port 8443"):
            with self.subTest(text=text):
                self.write("docs/a.md", text + "\n")
                self.assertEqual(self.run_check(), (0, []))

    def test_anonymization_token_cannot_be_excused(self):
        line = "x = '%s'  # %s anonymization-token (fixture)" % (TOKENS[0], MARK)
        self.write("src/a.py", line + "\n")
        self.allow(line)
        self.assertEqual(self.rules(self.run_check()[1]), ["allow-marker", "allow-stale", "anonymization-token"])
        self.write("src/a.py", "x = '%s'\n" % TOKENS[0])
        self.write("tools/check-public-allow.txt", "")
        self.exact("src/a.py", 1, rule="anonymization-token")
        self.assertEqual(self.run_check()[0], 2)

    def test_stale_allow_entry(self):
        self.allow("gone = 1  # %s private-ip (old)" % MARK)
        self.write("src/a.py", "x = 1\n")
        self.assertEqual(self.rules(self.run_check()[1]), ["allow-stale"])


class BlindSpots(Tree):
    def test_private_host_names(self):
        for host in (HOST, TAILNET, "db." + "localdomain"):
            with self.subTest(host=host):
                self.write("src/a.py", "URL = 'https://%s/'\n" % host)
                self.assertEqual(self.rules(self.run_check()[1]), ["private-host"])

    def test_nul_byte_in_a_text_file(self):
        self.write("src/a.py", b"x = 1\n\0" + MAIL.encode())
        self.assertEqual(self.rules(self.run_check()[1]), ["binary-in-text", "email"])

    def test_media_metadata_is_read(self):
        self.write("img/a.webp", b"RIFF\0\0\0\0WEBPVP8 " + bytes(range(256)) + b"XMP author " + MAIL.encode() + b"\0")
        self.approve("img/a.webp")
        self.assertEqual(self.rules(self.run_check()[1]), ["email"])

    def test_address_look_alikes_in_audio_frames_are_noise(self):
        self.write("snd/a.mp3", b"ID3\x03\0" + b"\xff\xfb" * 20 + b"LAME3.100 C" + b"@BL.Bi xx" + b"\0" * 8)
        self.approve("snd/a.mp3")
        self.assertEqual(self.run_check(), (0, []))

    def test_binaries_need_exact_path_and_digest(self):
        font = b"wOF2" + bytes(range(64))
        self.write("fonts/a.woff2", font)
        self.assertEqual(self.rules(self.run_check()[1]), ["unreviewed-binary"])
        self.approve("fonts/a.woff2")
        self.assertEqual(self.run_check(), (0, []))
        self.write("fonts/a.woff2", font + b"x")
        self.assertEqual(self.rules(self.run_check()[1]), ["binaries-stale", "unreviewed-binary"])
        self.write("fonts/a.woff2", font)
        os.rename(self.root / "fonts" / "a.woff2", self.root / "fonts" / "b.woff2")
        self.assertEqual(self.rules(self.run_check()[1]), ["binaries-stale", "unreviewed-binary"])

    def test_symlink(self):
        self.write("src/a.py", "x = 1\n")
        os.symlink("a.py", self.root / "src" / "b.py")
        self.assertEqual(self.rules(self.run_check()[1]), ["symlink"])

    def test_other_executables(self):
        for name, data in (("bin/tool", b"\x7fELF\x02\x01\x01" + b"\0" * 40), ("bin/a.exe", b"MZ" + b"\0" * 40),
                           ("bin/m.so", b"\xcf\xfa\xed\xfe" + b"\0" * 40)):
            with self.subTest(name=name):
                for p in (self.root / "bin").glob("*") if (self.root / "bin").exists() else ():
                    p.unlink()
                self.write(name, data)
                self.assertEqual(self.rules(self.run_check()[1]), ["unreviewed-executable"])

    def test_archives_are_not_reviewable(self):
        self.write("doc/a.zip", b"PK\x03\x04" + b"\0" * 30)
        self.assertEqual(self.rules(self.run_check()[1]), ["container"])

    def test_base64_is_decoded(self):
        hidden = base64.b64encode(("config: host %s owner %s padding" % (PRIVATE_IP, MAIL)).encode()).decode()
        self.write("src/a.js", "const blob = '%s';\n" % hidden)
        self.assertEqual(self.rules(self.run_check()[1]), ["email", "private-ip"])

    def test_base64_media_strings_are_read(self):
        media = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) + b"tEXtAuthor " + MAIL.encode() + b"\0" * 8
        self.write("src/a.js", "const img = 'data:image/png;base64,%s';\n" % base64.b64encode(media).decode())
        self.assertEqual(self.rules(self.run_check()[1]), ["email"])

    def test_deny_match_is_never_printed(self):
        self.write("src/a.py", "name = 'acme-intranet-01'\n")
        rc, f = self.run_check(deny="acme-intranet\n")
        self.assertEqual(rc, 1)
        self.assertNotIn("acme", json.dumps(f))


class HistoryAndRelease(Tree):
    def test_deleted_file_in_history(self):
        self.git("init", "-q")
        self.write("src/a.py", "x = 1\n")
        self.write("src/old.py", "OWNER = '%s'\n" % MAIL)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "first")
        self.git("rm", "-q", "src/old.py")
        self.git("commit", "-q", "-m", "second")
        self.assertEqual(self.run_check("--git")[0], 0)
        rc, f = self.run_check("--history")
        self.assertEqual(rc, 1)
        self.assertEqual(self.rules(f), ["email"])
        self.assertTrue(f[0]["file"].startswith("history "))

    def test_history_marker_needs_review_too(self):
        self.git("init", "-q")
        old = "NET = '%s'  # %s private-ip (old fixture)" % (PRIVATE_IP, MARK)
        self.write("src/old.py", old + "\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "first")
        self.git("rm", "-q", "src/old.py")
        self.git("commit", "-q", "-m", "second")
        self.assertEqual(self.rules(self.run_check("--history")[1]), ["allow-marker", "private-ip"])
        self.allow(history=[old])
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "review")
        self.assertEqual(self.run_check("--history"), (0, []))

    def test_release_needs_deny_list_and_pin(self):
        self.write("src/a.py", "x = 1\n")
        self.assertEqual(self.run_check("--release")[0], 2)
        self.assertEqual(self.run_check("--release", deny="acme\n")[0], 2)

    def test_release_pin_must_match(self):
        self.git("init", "-q")
        self.write("src/a.py", "x = 1\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "first")
        pins = check_public.pin_digests(str(self.root))
        self.write("../pin-%s.txt" % self.root.name, "inventory %s\nallow %s\nbinaries %s\n" % (
            pins["inventory"], pins["allow"], pins["binaries"]))
        pin = str(self.root.parent / ("pin-%s.txt" % self.root.name))
        self.addCleanup(os.unlink, pin)
        self.assertEqual(self.run_check("--release", "--pin", pin, deny="acme\n")[0], 0)
        for rel, text in (("tools/public-foundation-files.txt", "SHA256SUMS\nextra.js\n"),
                          ("tools/public-binaries.txt", "# reviewed binaries, changed\n")):
            with self.subTest(rel=rel):
                old = (self.root / rel).read_text()
                self.write(rel, text)
                rc, f = self.run_check("--release", "--pin", pin, deny="acme\n")
                self.assertEqual((rc, self.rules(f)), (1, ["release-pin"]))
                self.write(rel, old)

    def test_older_versions_of_binaries_need_review_too(self):
        self.git("init", "-q")
        self.write("img/a.png", b"\x89PNG\r\n\x1a\n" + bytes(range(64)))
        self.approve("img/a.png")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "first")
        self.write("img/a.png", b"\x89PNG\r\n\x1a\n" + bytes(range(65)))
        self.write("tools/public-binaries.txt", "# reviewed binaries\n")
        self.approve("img/a.png")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "second")
        self.assertEqual(self.run_check("--git"), (0, []))
        self.assertEqual(self.rules(self.run_check("--history")[1]), ["unreviewed-binary"])


class RealTree(unittest.TestCase):
    def test_every_marker_in_the_repository_is_reviewed(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        allow = check_public.load_allow(os.path.join(root, "tools", "check-public-allow.txt"))
        for digest_, where in allow.items():
            self.assertRegex(where, r"^(history:)?(tools|foundation)/", "excused lines live only in tools/ or foundation/")


if __name__ == "__main__":
    unittest.main(verbosity=1)
