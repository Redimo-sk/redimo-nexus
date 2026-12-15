# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run only on disposable Linux, as root inside a private mount and network namespace.

Use a root-only working directory below a trusted path, e.g. a private tmpfs
on /tmp mounted with mode=0700. All writes are under a fresh temporary directory.
No host configuration or installed provider is read by this test.
"""

import fcntl
import hashlib
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import nexus_k9_adapters as adapters

KIMI = "kimi_vault_api"
DEEP = "deepseek_vault_api"
PAUSED = "openai_vault_api"
EXTRA = "older_vault_api"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def source(root, method):
    return root / ("k9-adapter-" + method + ".py")


def release(path, items):
    path.mkdir()
    manifest = b""
    for method, content in items.items():
        p = source(path, method)
        p.write_bytes(content)
        manifest += (sha(content) + "  " + p.name + "\n").encode()
    (path / "SHA256SUMS").write_bytes(manifest)
    return path, sha(manifest)


class Reconcile(unittest.TestCase):
    def setUp(self):
        self.assertEqual(os.geteuid(), 0)
        temp = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.dest = self.root / "installed"
        self.data = {DEEP: b"current\n", KIMI: b"second\n"}
        self.current = release(self.root / "current", self.data)
        self.old = release(self.root / "old", {DEEP: b"previous\n", EXTRA: b"old\n"})

    def check(self, rev=None, verify=False, suspended=()):
        return adapters.reconcile(*(rev or self.current), target=self.dest,
                                  suspended=suspended, verify_only=verify)

    def verify_files(self):
        for name, value in self.data.items():
            f = self.dest / name
            s = f.stat()
            self.assertEqual((s.st_uid, s.st_gid, stat.S_IMODE(s.st_mode)), (0, 0, 0o755))
            self.assertEqual(f.read_bytes(), value)
        self.assertEqual(self.check(verify=True)["changed"], [])

    def test_missing_and_idempotent(self):
        with self.assertRaises(adapters.AdapterError):
            self.check(verify=True)
        self.assertFalse(self.dest.exists())
        self.assertEqual(set(self.check()["changed"]), set(self.data))
        ino = (self.dest / KIMI).stat().st_ino
        self.assertEqual(self.check()["changed"], [])
        self.assertEqual((self.dest / KIMI).stat().st_ino, ino)
        (self.dest / DEEP).unlink()
        with self.assertRaisesRegex(adapters.AdapterError, "missing:"):
            self.check(verify=True)
        self.assertEqual(self.check()["changed"], [DEEP])
        self.verify_files()

    def test_metadata_and_digest(self):
        self.check()
        f = self.dest / DEEP
        for reason, damage in (("mode", lambda: f.chmod(0o4755)),
                               ("owner", lambda: os.chown(f, 65534, 0)),
                               ("owner", lambda: os.chown(f, 0, 65534)),
                               ("digest", lambda: f.write_bytes(b"corrupt\n"))):
            with self.subTest(reason=reason):
                damage()
                before = f.stat()
                with self.assertRaisesRegex(adapters.AdapterError, reason + ":"):
                    self.check(verify=True)
                self.assertEqual(before.st_ino, f.stat().st_ino)
                self.assertEqual(self.check()["changed"], [DEEP])
                self.verify_files()

    def test_paused_and_extra(self):
        rev = release(self.root / "with-paused", {**self.data, PAUSED: b"not enabled\n"})
        self.assertIn("suspended:" + PAUSED, self.check(suspended=[PAUSED])["warnings"])
        self.assertFalse((self.dest / PAUSED).exists())
        source(rev[0], PAUSED).unlink()
        for name in (PAUSED, EXTRA):
            (self.dest / name).write_bytes(b"leave alone")
        for verify in (False, True):
            result = self.check(rev, verify, [PAUSED])
            self.assertEqual(set(result["warnings"]), {"suspended:" + PAUSED, "extra:" + EXTRA})
            for name in (PAUSED, EXTRA):
                self.assertEqual((self.dest / name).read_bytes(), b"leave alone")
        for policy in (None, PAUSED, [1], ["../wrong"]):
            with self.assertRaises(adapters.AdapterError):
                self.check(suspended=policy)

    def test_rollback_restores_previous_set_keeps_extra(self):
        self.check(self.old)
        self.check()
        self.verify_files()
        (self.dest / EXTRA).chmod(0o600)
        receipt = self.check(self.old)
        self.assertEqual(receipt["warnings"], ["extra:" + KIMI])
        self.assertEqual((self.dest / DEEP).read_bytes(), b"previous\n")
        self.assertEqual((self.dest / KIMI).read_bytes(), self.data[KIMI])
        self.check(self.old, verify=True)

    def test_preflight_bad_release(self):
        self.check(self.old)
        d, digest = self.current
        p = d / "SHA256SUMS"
        old = p.read_bytes()
        for bad in (old + old, old.replace(b"k9-adapter-", b"k9-adapter-../"),
                    old.replace(b".py", b".txt"), old[:4], b""):
            p.write_bytes(bad)
            with self.assertRaises(adapters.AdapterError):
                self.check((d, sha(bad)))
        p.write_bytes(old)
        with self.assertRaisesRegex(adapters.AdapterError, "manifest_mismatch"):
            self.check((d, "0" * 64))
        f = source(d, KIMI)
        f.write_bytes(b"tamper")
        with self.assertRaisesRegex(adapters.AdapterError, "source_mismatch"):
            self.check()
        f.unlink()
        with self.assertRaises(adapters.AdapterError):
            self.check()
        f.symlink_to(source(d, DEEP))
        with self.assertRaises(adapters.AdapterError):
            self.check()
        self.check(self.old, verify=True)

    def test_unsafe_targets_before_replacement(self):
        self.check(self.old)
        k = self.dest / KIMI
        k.symlink_to(self.dest / EXTRA)
        with self.assertRaises(adapters.AdapterError):
            self.check()
        k.unlink()
        os.link(self.dest / EXTRA, k)
        with self.assertRaises(adapters.AdapterError):
            self.check()
        k.unlink()
        os.mkfifo(k)
        with self.assertRaises(adapters.AdapterError):
            self.check()
        k.unlink()
        self.check(self.old, verify=True)
        self.dest.chmod(0o777)
        with self.assertRaises(adapters.AdapterError):
            self.check()
        self.dest.chmod(0o755)
        other = self.root / "other"
        self.dest.rename(other)
        self.dest.symlink_to(other)
        with self.assertRaises(adapters.AdapterError):
            self.check()
        self.assertEqual((other / DEEP).read_bytes(), b"previous\n")

    def test_conflicting_writer(self):
        self.check(self.old)
        fd = os.open(self.dest, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            with self.assertRaises(adapters.AdapterError):
                self.check()
        finally:
            os.close(fd)
        self.check(self.old, verify=True)

    def test_interruption_and_recovery(self):
        self.check(self.old)
        real = os.replace

        def interrupted(src, dst, **kw):
            if dst == KIMI:
                raise OSError(5, "simulated failure")
            self.assertEqual((self.dest / dst).read_bytes(), b"previous\n")
            self.assertEqual((self.dest / src).read_bytes(), self.data[dst])
            return real(src, dst, **kw)

        with patch.object(adapters.os, "replace", interrupted):
            with self.assertRaises(adapters.AdapterError) as failure:
                self.check()
        self.assertEqual(failure.exception.changed, (DEEP,))
        self.assertEqual(set(os.listdir(self.dest)), {DEEP, EXTRA})
        self.assertEqual(self.check(self.old)["changed"], [DEEP])
        self.check(self.old, verify=True)

    def test_failed_directory_sync_after_rename(self):
        self.check(self.old)
        real = os.fsync

        def fail_on_dir(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                raise OSError(5, "simulated sync failure")
            return real(fd)

        with patch.object(adapters.os, "fsync", fail_on_dir):
            with self.assertRaises(adapters.AdapterError) as failure:
                self.check()
        self.assertEqual(failure.exception.changed, ())
        self.assertEqual((self.dest / DEEP).read_bytes(), self.data[DEEP])
        self.assertEqual(self.check(self.old)["changed"], [DEEP])
        self.check(self.old, verify=True)

    def test_post_install_verification(self):
        real = os.replace

        def drift(src, dst, **kw):
            real(src, dst, **kw)
            (self.dest / dst).chmod(0o700)

        with patch.object(adapters.os, "replace", drift):
            with self.assertRaisesRegex(adapters.AdapterError, "verification_failed"):
                self.check()
        self.check()
        self.verify_files()


if __name__ == "__main__":
    unittest.main(verbosity=2)
