#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Codex R382 findings on the R5 controller, each isolated:
a) a fence another run holds survives a refused attempt (nexus_migrate.py fence/unfence --owner);
b) an interrupted physical restore is verified, never restored a second time;
c) the Git panel comes back to its prior state and is confirmed working after health.
The database and systemd are doubles; the Git panel host is the one of test_git_panel_upgrade.py."""
import contextlib
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import nexus_migrate as nm  # noqa: E402
import nexus_upgrade as u  # noqa: E402
import test_git_panel_upgrade as panel  # noqa: E402

A, B = "a" * 32, "b" * 32


class FakeDB:
    def __init__(self, accounts):
        self.locked = dict(accounts)  # (user, host) -> bool
        self.sql = []

    def value(self, sql):
        return "OFF"

    def run(self, sql):
        self.sql.append(sql)
        user, host = sql.split("'")[1], sql.split("'")[3]
        self.locked[(user, host)] = sql.endswith("ACCOUNT LOCK")


class FenceOwner(unittest.TestCase):
    def setUp(self):
        s = self.enterContext(contextlib.ExitStack())
        self.dir = Path(s.enter_context(tempfile.TemporaryDirectory()))
        self.legacy = self.dir / "legacy.fence"
        s.enter_context(mock.patch.object(nm, "FENCE_DIR", str(self.dir / "fences")))
        s.enter_context(mock.patch.object(nm, "LEGACY_FENCE", str(self.legacy)))
        s.enter_context(mock.patch.object(nm, "instance", lambda db: {"datadir": "/d", "server_id": "1", "port": "3306"}))
        s.enter_context(mock.patch.object(nm, "open_sessions", lambda db: []))
        s.enter_context(mock.patch.object(nm, "application_accounts",
                                          lambda db: [(u_, h, "true" if v else "false") for (u_, h), v in sorted(db.locked.items())]))
        self.db = FakeDB({("app", "localhost"): False, ("agent", "%"): False})
        self.record = nm.fence_path(self.db)[0]

    def test_refused_attempt_keeps_the_fence_of_another_run(self):
        first = nm.fence(self.db, A)
        before = self.record.read_bytes()
        locks = dict(self.db.locked)
        with self.assertRaises(nm.Refused):
            nm.fence(self.db, B)
        done, kept = nm.lift(self.db, [tuple(a) for a in first], B)  # even accounts named as extra stay locked
        self.assertEqual((done, kept), ([], 1))
        self.assertEqual(self.record.read_bytes(), before)
        self.assertEqual(self.db.locked, locks)
        self.assertTrue(all(locks.values()))

    def test_own_fence_is_lifted(self):
        locked = nm.fence(self.db, A)
        self.assertEqual(json.loads(self.record.read_text())["owner"], A)
        self.assertEqual(sorted(nm.unfence(self.db, locked, A)), sorted(tuple(a) for a in locked))
        self.assertFalse(self.record.exists())
        self.assertFalse(any(self.db.locked.values()))

    def test_ownerless_and_legacy_records_stay_for_an_owner_and_go_by_hand(self):
        nm.fence(self.db)  # a record of an older release carries no owner
        self.legacy.write_text(json.dumps([["agent", "%"]]), encoding="ascii")
        self.assertEqual(nm.lift(self.db, [], A), ([], 2))
        self.assertTrue(self.record.exists() and self.legacy.exists())
        self.assertTrue(all(self.db.locked.values()))
        done, kept = nm.lift(self.db)
        self.assertEqual(kept, 0)
        self.assertFalse(self.record.exists() or self.legacy.exists())
        self.assertFalse(any(self.db.locked.values()))

    def test_owner_must_be_32_hex_digits(self):
        for bad in ("A" * 32, "a" * 31, "../x"):
            with self.subTest(bad=bad), self.assertRaises(SystemExit):
                nm.main(["unfence", "--owner", bad, "--socket", "/nonexistent"])


class RefusedFenceHost(panel.Host):
    def runner(self, rev, cmd, *args):
        self.events.append(("db", cmd) + tuple(args))
        if cmd == "fence":
            raise u.Failed("nexus_migrate.py fence: REFUSED a previous fenced run left accounts locked")
        return "unlocked 0 accounts; kept 1 fence records of another run" if cmd == "unfence" else "ok"


class UpgradeKeepsForeignFence(unittest.TestCase):
    setUp, apply, command, observe = (panel.Transitions.setUp, panel.Transitions.apply, panel.Transitions.command,
                                      panel.Transitions.observe)

    def test_refused_fence_unfences_only_its_own_record(self):
        n = RefusedFenceHost(self.root, True, True, True)
        before = self.observe(n)
        self.assertEqual(self.apply(n), "failed_rolled_back")
        self.assertEqual(self.observe(n), before)
        db = [e for e in n.events if e[0] == "db"]
        fence = next(e for e in db if e[1] == "fence")
        unfence = [e for e in db if e[1] == "unfence"]
        self.assertEqual(len(unfence), 1)
        self.assertEqual(fence[2], "--owner")
        self.assertTrue(nm.OWNER.fullmatch(fence[3]))
        self.assertEqual(unfence[0][2:], ("--accounts", "[]", "--owner", fence[3]))
        self.assertNotIn("backup", [e[1] for e in db])

class RestoreHost(panel.Host):
    interrupt = False
    check_result = "ok"

    def backup_tool(self, rev, cmd, *args):
        self.events.append(("db", cmd))
        if cmd == "restore" and self.interrupt:
            raise KeyboardInterrupt("controller stopped during the physical restore")
        if cmd == "check":
            return {"id": "test", "result": self.check_result, "checks": {}}
        return {"id": "test", "result": "ok", "quiescent": True, "check": {"result": "ok"}}


class InterruptedRestore(unittest.TestCase):
    setUp, apply, command, observe = (panel.Transitions.setUp, panel.Transitions.apply, panel.Transitions.command,
                                      panel.Transitions.observe)

    def interrupted(self):
        n = RestoreHost(self.root, True, True, True)
        before = self.observe(n)
        n.bad_health = n.interrupt = True
        with self.assertRaises(KeyboardInterrupt):
            self.apply(n)
        journal = json.loads((n.state / "upgrade-pending.json").read_bytes())
        self.assertEqual(journal["phase"], "restoring")  # written before the data directory was touched
        n.interrupt = False
        return n, before

    def test_recover_checks_and_never_restores_twice(self):
        n, before = self.interrupted()
        self.assertEqual(self.command(n, "recover"), "ok")
        self.assertEqual(self.observe(n), before)
        db = [e[1] for e in n.events if e[0] == "db"]
        self.assertEqual(db.count("restore"), 1)
        self.assertGreater(db.index("check"), db.index("restore"))
        self.assertFalse((n.state / "upgrade-pending.json").exists())

    def test_unconfirmed_restore_is_refused_and_left_for_a_restore_by_hand(self):
        n, _ = self.interrupted()
        n.check_result = "failed"
        self.assertEqual(self.command(n, "recover"), "failed")
        self.assertEqual([e[1] for e in n.events if e[0] == "db"].count("restore"), 1)
        self.assertEqual(json.loads((n.state / "upgrade-pending.json").read_bytes())["phase"], "restoring")
        n.check_result = "ok"  # restored by hand: the next recover confirms and finishes
        self.assertEqual(self.command(n, "recover"), "ok")
        self.assertEqual([e[1] for e in n.events if e[0] == "db"].count("restore"), 1)


class PanelConfirmed(unittest.TestCase):
    setUp, observe = panel.Transitions.setUp, panel.Transitions.observe

    def back(self, active, enabled, listen):
        path = self.root / ("%s-%s-%s" % (active, enabled, listen))
        path.mkdir()
        n = panel.Host(path, True, active, enabled)
        n.git_listen = path / "l.sock"
        if listen:
            s = socket.socket(socket.AF_UNIX)
            self.addCleanup(s.close)
            s.bind(str(n.git_listen))
        before = self.observe(n)
        n.bad_health = True
        r = u.Report("apply")
        r.doc.update(prev=n.old, new=n.new, **{"class": 3})
        result = u.apply_db(n, r, n.old, n.new, n.files, 3, True)
        return n, before, r, result

    def test_active_panel_listens_again_after_health(self):
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                n, before, r, result = self.back(True, enabled, True)
                self.assertEqual(result, "failed_rolled_back")
                self.assertEqual(self.observe(n), before)
                self.assertEqual(r.doc["git_panel"], {"socket": "active", "enabled": enabled, "as_before": True,
                                                      "listening": True})
                names = [s["step"] for s in r.doc["steps"]]
                self.assertLess(names.index("health"), names.index("git_panel"))

    def test_inactive_panel_is_recorded_inactive(self):
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                n, before, r, result = self.back(False, enabled, False)
                self.assertEqual(result, "failed_rolled_back")
                self.assertEqual(self.observe(n), before)
                self.assertEqual(r.doc["git_panel"]["socket"], "inactive")
                self.assertIn("kept inactive", r.doc["git_panel"]["note"])

    def test_active_socket_that_does_not_listen_fails_the_return(self):
        n, _, r, result = self.back(True, True, False)
        self.assertEqual(result, "failed")
        self.assertIn("not a listening socket", json.dumps(r.doc["steps"]))


if __name__ == "__main__":
    unittest.main()