#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Integration with real release bytes, journal, enable link and dirty Git project.
Systemd, DB and the separate installer are deterministic boundary doubles.
Unix permissions and directory fsync are emulated only on Windows."""
import contextlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

if os.name == "nt":
    sys.modules.setdefault("fcntl", types.ModuleType("fcntl"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import nexus_upgrade as u

S = u.GIT_SOCKET
MAIN, _, WORKER = u.GIT_UNITS


class Host:
    def __init__(self, path, prior, active, enabled):
        self.base = path / "app"
        self.state = path / "state"
        self.state.mkdir()
        self.system_root = path / "system"
        self.units = u.installed_path(self.system_root, S).parent
        self.units.mkdir(parents=True)
        self.wants = self.units / "sockets.target.wants"
        self.wants.mkdir()
        self.link = self.wants / S
        self.git_proof = path / "proof"
        self.lock = path / "lock"
        self.events = []
        self.active = active
        self.busy = False
        self.bad_health = False
        self.bad_prepare = False
        self.fragment = None
        self.git = path / "project"
        self.git.mkdir()
        self.gitcmd("init", "--quiet")
        (self.git / "version").write_bytes(b"committed\n")
        self.gitcmd("add", "version")
        self.gitcmd("-c", "user.name=QA", "-c", "user.email=qa@localhost", "commit", "--quiet", "-m", "baseline")
        (self.git / "version").write_bytes(b"uncommitted\n")
        (self.git / "draft").write_bytes(b"untracked\n")
        self.oldfiles = {MAIN: b"old main\n"}
        if prior:
            self.oldfiles.update({S: b"old socket\n", WORKER: b"old worker\n", "github_worker.py": b"pass\n"})
        self.old, self.oldfiles = self.release(self.oldfiles)
        self.new, self.files = self.release({MAIN: b"new main\n", S: b"new socket\n", WORKER: b"new worker\n",
                                              "github_worker.py": b"pass\n", "install-project-repository.sh": b"true\n"})
        self.revision = self.old
        for name in u.GIT_UNITS:
            if name in self.oldfiles:
                self.unit(name).write_bytes(self.oldfiles[name])
        if enabled:
            self.link.symlink_to(Path("..") / S)

    def release(self, files):
        files.update({n: b"pass\n" for n in u.DB_TOOLS})
        sums = "".join(u.digest(v) + "  " + k + "\n" for k, v in sorted(files.items())).encode()
        rev = u.digest(sums)
        files["SHA256SUMS"] = sums
        d = self.base / "releases" / rev
        d.mkdir(parents=True)
        for n, b in files.items():
            (d / n).write_bytes(b)
        return rev, files

    def unit(self, name):
        return u.installed_path(self.system_root, name)

    def gitcmd(self, *args):
        return subprocess.check_output(["git", "-c", "core.autocrlf=false", "-c", "core.hooksPath=" + os.devnull, "-C", str(self.git), *args])

    def gitstate(self):
        return (self.gitcmd("rev-parse", "HEAD"), self.gitcmd("status", "--porcelain"),
                (self.git / "version").read_bytes(), (self.git / "draft").read_bytes())

    def stage(self, files, rev):
        u.check_release(self.base / "releases" / rev, rev)

    def current(self):
        return self.revision

    def point(self, rev):
        self.events.append(("point", rev))
        self.revision = rev

    def systemctl(self, *args, check=True):
        self.events.append(("ctl", args[0]))
        if args[0] == "list-units":
            return 0, "redimo-nexus-github@busy.service" if self.busy else ""
        if args[0] == "show":
            exists = self.unit(S).exists()
            return (0 if exists else 4), "\n".join(["LoadState=" + ("loaded" if exists else "not-found"),
                     "UnitFileState=" + ("enabled" if self.link.is_symlink() else "disabled" if exists else ""),
                     "FragmentPath=" + (self.fragment or (str(self.unit(S)) if exists else "")),
                     "ActiveState=" + ("active" if self.active else "inactive")])
        if args[0] in ("start", "stop"):
            assert args[1] == S
            self.active = args[0] == "start"
            if self.active:
                assert self.revision == self.old
        else:
            assert args == ("daemon-reload",)
        return 0, ""

    def install(self, rev, mode, proof=None):
        self.events.append(("install", mode))
        assert not self.busy and rev == self.new
        if mode == "prepare":
            assert self.revision == self.old and proof == self.git_proof and not self.active
            for name in u.GIT_UNITS:
                self.unit(name).write_bytes(self.files[name])
                if self.bad_prepare:
                    raise u.Failed("partial prepare")
        else:
            assert mode == "activate" and self.revision == self.new
            if not self.link.is_symlink():
                self.link.symlink_to(Path("..") / S)
            self.active = True

    def services(self):
        return [MAIN]

    def vault_state(self):
        return "absent"

    def vault_settle(self):
        return "absent"

    def stop(self, services):
        self.events.append(("portal", "stop"))

    def start(self, services):
        self.events.append(("portal", "start"))

    def health(self, rev, services):
        if self.bad_health and rev == self.new:
            raise u.Failed("new health")
        return {"served": rev}

    def db_state(self, rev):
        return "ok"

    def runner(self, rev, cmd, *args):
        self.events.append(("db", cmd))
        return json.dumps({"locked": ["qa"]}) if cmd == "fence" else "ok"

    def backup_tool(self, rev, cmd, *args):
        self.events.append(("db", cmd))
        opts = dict(zip(args[::2], args[1::2]))
        out = {"id": "test", "result": "ok", "quiescent": True, "check": {"result": "ok"}}
        if cmd == "restore":
            out["completion"] = opts.get("--attempt")  # nexus_backup.py writes the record after its check
        elif cmd == "restored":
            out["attempt"] = opts.get("--attempt")
        return out

    def caps(self, rev):
        return {"fence_owner": 1, "fence_held_owner": 1, "restore_attempt": 1}

    def git_probe(self):
        # boundary double: an active socket accepts and its worker answers (tools/test_upgrade_r382.py runs the
        # real probe against real sockets)
        return {"listening": self.active, "worker": self.active}


class Transitions(unittest.TestCase):
    def setUp(self):
        s = self.enterContext(contextlib.ExitStack())
        self.root = Path(s.enter_context(tempfile.TemporaryDirectory()))
        if os.name == "nt":
            s.enter_context(mock.patch.object(os, "geteuid", lambda: 0, create=True))
            s.enter_context(mock.patch.object(u, "secure", lambda p, k: u.require(k(p.lstat().st_mode), "unexpected type")))
            s.enter_context(mock.patch.object(u, "sync_dir", lambda p: None))
            s.enter_context(mock.patch.object(u, "atomic", lambda p, b: p.write_bytes(b)))
            def unit_info(p):
                if not os.path.lexists(p):
                    return None
                u.secure(p, stat.S_ISREG)
                return u.digest(p.read_bytes())
            s.enter_context(mock.patch.object(u, "git_unit_info", unit_info))
        elif os.getegid() != 0:
            self.skipTest("run in a disposable user namespace with uid/gid 0")
        s.enter_context(mock.patch.object(u, "git_install", lambda n, *a: n.install(*a)))
        s.enter_context(mock.patch.object(u, "locked", lambda p: contextlib.nullcontext()))

    def apply(self, n):
        r = u.Report("apply")
        r.doc.update(prev=n.old, new=n.new, **{"class": 3})
        return u.apply_db(n, r, n.old, n.new, n.files, 3, True)

    def command(self, n, mode):
        args = types.SimpleNamespace(mode=mode, approve_manifest=n.old, restore_backup=True, owner_session=False)
        with mock.patch.object(u, "Node", lambda a: n):
            return u.run(args, u.Report(mode))

    def observe(self, n):
        return (n.revision, tuple(n.unit(k).read_bytes() if n.unit(k).exists() else None for k in u.GIT_UNITS),
                os.readlink(n.link) if n.link.is_symlink() else None, n.active, n.gitstate())

    def test_late_health_failure_removes_new_units_and_preserves_work(self):
        n = Host(self.root, False, False, False)
        before = self.observe(n)
        n.bad_health = True
        self.assertEqual(self.apply(n), "failed_rolled_back")
        self.assertEqual(self.observe(n), before)
        self.assertFalse((n.state / "upgrade-pending.json").exists())
        self.assertLess(n.events.index(("point", n.new)), n.events.index(("install", "activate")))
        self.assertLess(n.events.index(("ctl", "stop")), n.events.index(("ctl", "daemon-reload")))
        self.assertLess(n.events.index(("ctl", "daemon-reload")), n.events.index(("point", n.old)))

    def test_partial_prepare_restores_before_database_is_touched(self):
        n = Host(self.root, True, True, True)
        before = self.observe(n)
        n.bad_prepare = True
        self.assertEqual(self.apply(n), "failed_rolled_back")
        self.assertEqual(self.observe(n), before)
        self.assertFalse(any(k == "db" for k, v in n.events))

    def test_completed_apply_restores_all_prior_enablement_and_liveness_combinations(self):
        for active in (True, False):
            for enabled in (True, False):
                with self.subTest(active=active, enabled=enabled):
                    path = self.root / str((active, enabled))
                    path.mkdir()
                    n = Host(path, True, active, enabled)
                    before = self.observe(n)
                    self.assertEqual(self.apply(n), "ok")
                    self.assertTrue(n.active and n.link.is_symlink())
                    (n.git / "version").write_bytes(b"work after activation\n")
                    dirty = n.gitstate()
                    self.assertEqual(self.command(n, "rollback"), "ok")
                    self.assertEqual(self.observe(n), (*before[:-1], dirty))

    def test_manual_rollback_conflict_then_interrupted_recovery(self):
        n = Host(self.root, True, True, True)
        before = self.observe(n)
        self.assertEqual(self.apply(n), "ok")
        n.unit(WORKER).write_bytes(b"independent change")
        self.assertEqual(self.command(n, "rollback"), "failed")
        self.assertEqual(n.unit(WORKER).read_bytes(), b"independent change")
        pending = json.loads((n.state / "upgrade-pending.json").read_bytes())
        self.assertEqual(pending["direction"], "return")
        self.assertEqual(n.revision, n.new)
        n.unit(WORKER).write_bytes(n.files[WORKER])
        self.assertEqual(self.command(n, "recover"), "ok")
        self.assertEqual(self.observe(n), before)
        self.assertFalse((n.state / "upgrade-pending.json").exists())

    def test_prior_worker_and_vendor_fragment_refused_before_any_mutation(self):
        n = Host(self.root, True, True, True)
        before = self.observe(n)
        for attr, value in (("busy", True), ("fragment", "/usr/lib/systemd/system/" + S)):
            with self.subTest(attr=attr):
                old = getattr(n, attr)
                setattr(n, attr, value)
                with self.assertRaises((u.Refused, u.Failed)):
                    self.apply(n)
                self.assertEqual(self.observe(n), before)
                self.assertFalse((n.state / "upgrade-pending.json").exists())
                setattr(n, attr, old)


if __name__ == "__main__":
    unittest.main(verbosity=2)
