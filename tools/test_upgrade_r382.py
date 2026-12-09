#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Codex R382 and R386 findings on the R5 controller, each isolated:
a) only the fence of this run is lifted (nexus_migrate.py --owner); an account another record holds stays locked;
   a return without an owner id or with tools that cannot lift by owner stops before anything is stopped;
   apply --fence-held checks the owner and the effective locks, and an apply whose runner cannot check a held
   fence by owner stops before its journal;
b) an interrupted physical restore moves on only with the completion record of the same attempt and backup, is
   never run a second time, and without the record the fence stays; the record is published only after the
   put-back decision is final, appears whole or not at all, and a torn record is never ok (R386/2);
c) an active Git socket is confirmed by a real connection and the read-only answer of the worker; a socket bound
   without listen() and a wrong answer fail the return.
The database and systemd are doubles; the Git panel host is the one of test_git_panel_upgrade.py. Sockets are real."""
import contextlib
import io
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import nexus_backup as nb  # noqa: E402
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

    def test_account_shared_with_a_kept_record_stays_locked(self):
        nm.fence(self.db, A)  # this run's record names both accounts
        self.legacy.write_text(json.dumps([["agent", "%"]]), encoding="ascii")  # another fence holds one of them
        done, kept = nm.lift(self.db, [["agent", "%"], ["app", "localhost"]], A)
        self.assertEqual((done, kept), ([("app", "localhost")], 1))
        self.assertEqual(self.db.locked, {("app", "localhost"): False, ("agent", "%"): True})
        self.assertFalse(self.record.exists())
        self.assertTrue(self.legacy.exists())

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

    def test_fence_held_checks_owner_and_effective_locks(self):
        nm.fence(self.db, A)
        nm.fence_held(self.db, A)
        nm.fence_held(self.db)  # by hand: the record and the locks
        with self.assertRaisesRegex(nm.Refused, "not held by this run"):
            nm.fence_held(self.db, B)
        self.db.locked[("app", "localhost")] = False  # unlocked while the command lock was not held
        for owner in (A, None):
            with self.subTest(owner=owner), self.assertRaisesRegex(nm.Refused, "not locked under the fence"):
                nm.fence_held(self.db, owner)
        self.db.locked[("app", "localhost")] = True
        self.legacy.write_text("[]", encoding="ascii")
        with self.assertRaisesRegex(nm.Refused, "not held by this run"):
            nm.fence_held(self.db, A)

    def test_fence_held_without_record_is_refused(self):
        with self.assertRaisesRegex(nm.Refused, "no fence is held"):
            nm.fence_held(self.db, A)

    def test_owner_must_be_32_hex_digits(self):
        for bad in ("A" * 32, "a" * 31, "../x"):
            with self.subTest(bad=bad), self.assertRaises(SystemExit):
                nm.main(["unfence", "--owner", bad, "--socket", "/nonexistent"])

    def test_capabilities_need_no_database(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(nm.main(["capabilities"]), 0)
        self.assertEqual(json.loads(out.getvalue())["fence_owner"], 1)


class RestoreRecord(unittest.TestCase):
    """nexus_backup.py: the completion record is written only after the check and read back against the backup."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        copy = self.root / "20261209T080000Z"
        (copy / "data").mkdir(parents=True)
        (copy / "files.sha256").write_bytes(b"x  y\n")
        (copy / "backup.json").write_text(json.dumps({"datadir": str(self.root / "mysql")}), encoding="utf-8")
        (self.root / "mysql").mkdir()
        self.copy = copy
        s = self.enterContext(contextlib.ExitStack())
        s.enter_context(mock.patch.object(nb, "verified", lambda c: True))
        s.enter_context(mock.patch.object(nb, "check_files", lambda c: None))
        s.enter_context(mock.patch.object(nb, "server", lambda *a: None))
        s.enter_context(mock.patch.object(os, "chown", lambda *a, **k: None))
        self.result = "ok"
        s.enter_context(mock.patch.object(nb, "check", lambda r, i, so: {"id": i, "result": self.result, "checks": {}}))

    def test_record_only_after_a_passed_check(self):
        out = nb.restore(str(self.root), self.copy.name, "/s", attempt=A)
        self.assertEqual(out["completion"], A)
        self.assertEqual(nb.restored(str(self.root), self.copy.name, A)["result"], "ok")
        self.assertEqual(nb.restored(str(self.root), self.copy.name, B)["result"], "absent")
        (self.copy / "files.sha256").write_bytes(b"other  y\n")  # the backup is no longer the one restored
        self.assertEqual(nb.restored(str(self.root), self.copy.name, A)["result"], "mismatch")

    def test_failed_check_writes_no_record(self):
        self.result = "failed"
        with self.assertRaises(nb.Refused):
            nb.restore(str(self.root), self.copy.name, "/s", attempt=A)
        self.assertEqual(nb.restored(str(self.root), self.copy.name, A)["result"], "absent")

    def test_attempt_id_is_validated(self):
        for bad in ("A" * 32, "../" + "a" * 29):
            with self.subTest(bad=bad), self.assertRaises(nb.Refused):
                nb.restored(str(self.root), self.copy.name, bad)


class RecordingHost(panel.Host):
    old_tools = False

    def runner(self, rev, cmd, *args):
        self.events.append(("db", cmd) + tuple(args))
        return json.dumps({"locked": [["qa", "%"]]}) if cmd == "fence" else "ok"

    def caps(self, rev):
        return {} if self.old_tools else super().caps(rev)


class NoHeldOwnerHost(RecordingHost):
    def caps(self, rev):  # an earlier runner: fences by owner, cannot check a held fence by owner
        return {"fence_owner": 1, "restore_attempt": 1}


class RefusedFenceHost(RecordingHost):
    def runner(self, rev, cmd, *args):
        self.events.append(("db", cmd) + tuple(args))
        if cmd == "fence":
            raise u.Failed("nexus_migrate.py fence: REFUSED a previous fenced run left accounts locked")
        return "unlocked 0 accounts; kept 1 fence records of another run" if cmd == "unfence" else "ok"


def journal(n):
    return json.loads((n.state / "upgrade-pending.json").read_bytes())


class OwnerGate(unittest.TestCase):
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

    def test_apply_under_the_fence_names_its_owner(self):
        n = RecordingHost(self.root, True, True, True)
        self.assertEqual(self.apply(n), "ok")
        db = [e for e in n.events if e[0] == "db"]
        owner = next(e for e in db if e[1] == "fence")[3]
        applied = next(e for e in db if e[1] == "apply")
        self.assertEqual(applied[applied.index("--fence-held"):applied.index("--fence-held") + 3],
                         ("--fence-held", "--owner", owner))

    def test_journal_without_owner_stops_before_anything_is_stopped(self):
        n = RecordingHost(self.root, True, True, True)
        n.bad_health = True
        with mock.patch.object(u, "return_to", lambda node, report, pending: False):
            self.assertEqual(self.apply(n), "failed")  # leaves the journal in "switching"
        doc = journal(n)
        self.assertEqual(doc["phase"], "switching")
        del doc["fence_owner"]  # as an earlier controller wrote it
        (n.state / "upgrade-pending.json").write_text(json.dumps(doc), encoding="ascii")
        mark = len(n.events)
        self.assertEqual(self.command(n, "recover"), "failed")
        later = n.events[mark:]
        self.assertNotIn(("portal", "stop"), later)
        self.assertFalse([e for e in later if e[0] == "db"])
        self.assertFalse([e for e in later if e[0] == "ctl" and e[1] in ("stop", "start", "daemon-reload")])
        self.assertEqual(journal(n), doc)

    def test_rollback_with_tools_that_cannot_lift_by_owner_is_refused_first(self):
        n = RecordingHost(self.root, True, True, True)
        self.assertEqual(self.apply(n), "ok")
        state = self.observe(n)
        n.old_tools = True  # the running release's nexus_migrate.py and nexus_backup.py know no --owner/--attempt
        mark = len(n.events)
        with self.assertRaisesRegex(u.Refused, "cannot lift only this run's fence"):
            self.command(n, "rollback")
        self.assertEqual(self.observe(n), state)
        self.assertFalse((n.state / "upgrade-pending.json").exists())
        self.assertFalse([e for e in n.events[mark:] if e[0] in ("db", "portal", "point")])

    def test_apply_with_tools_that_cannot_fence_by_owner_is_refused_first(self):
        n = RecordingHost(self.root, True, True, True)
        before = self.observe(n)
        n.old_tools = True
        with self.assertRaisesRegex(u.Refused, "cannot fence by owner"):
            self.apply(n)
        self.assertEqual(self.observe(n), before)
        self.assertFalse((n.state / "upgrade-pending.json").exists())
        self.assertFalse([e for e in n.events if e[0] in ("db", "portal", "point")])


    def test_apply_with_a_runner_that_cannot_check_a_held_fence_by_owner_is_refused_first(self):
        n = NoHeldOwnerHost(self.root, True, True, True)
        before = self.observe(n)
        with self.assertRaisesRegex(u.Refused, "check a held fence by owner"):
            self.apply(n)
        self.assertEqual(self.observe(n), before)
        self.assertFalse((n.state / "upgrade-pending.json").exists())
        self.assertFalse([e for e in n.events if e[0] in ("db", "portal", "point")])


class RestoreHost(RecordingHost):
    interrupt = False
    finished = False  # the backup tool had written its completion record when the controller stopped

    def __init__(self, *a):
        super().__init__(*a)
        self.records = set()

    def backup_tool(self, rev, cmd, *args):
        opts = dict(zip(args[::2], args[1::2]))
        self.events.append(("db", cmd, opts.get("--attempt")))
        if cmd == "restore":
            if self.finished:
                self.records.add(opts["--attempt"])
            if self.interrupt:
                raise KeyboardInterrupt("controller stopped during the physical restore")
            self.records.add(opts["--attempt"])
            return {"id": "test", "check": {"result": "ok"}, "completion": opts["--attempt"]}
        if cmd == "restored":
            return {"id": "test", "attempt": opts["--attempt"],
                    "result": "ok" if opts["--attempt"] in self.records else "absent"}
        if cmd == "check":  # equal counts and schema: never enough on their own
            return {"id": "test", "result": "ok", "checks": {}}
        return {"id": "test", "result": "ok", "quiescent": True, "check": {"result": "ok"}}


class InterruptedRestore(unittest.TestCase):
    setUp, apply, command, observe = (panel.Transitions.setUp, panel.Transitions.apply, panel.Transitions.command,
                                      panel.Transitions.observe)

    def interrupted(self, finished):
        n = RestoreHost(self.root, True, True, True)
        before = self.observe(n)
        n.bad_health = n.interrupt = True
        n.finished = finished
        with self.assertRaises(KeyboardInterrupt):
            self.apply(n)
        doc = journal(n)
        self.assertEqual(doc["phase"], "restoring")  # written before the data directory was touched
        self.assertTrue(u.RUN_ID.fullmatch(doc["restore_attempt"]))
        n.interrupt = False
        return n, before, doc["restore_attempt"]

    def db(self, n, name):
        return [e for e in n.events if e[0] == "db" and e[1] == name]

    def test_completion_record_of_the_attempt_finishes_without_a_second_restore(self):
        n, before, attempt = self.interrupted(finished=True)
        unfenced = len(self.db(n, "unfence"))  # the apply lifted its fence once before the late failure
        self.assertEqual(self.command(n, "recover"), "ok")
        self.assertEqual(self.observe(n), before)
        self.assertEqual(len(self.db(n, "restore")), 1)
        self.assertEqual(self.db(n, "restored"), [("db", "restored", attempt)])
        self.assertFalse(self.db(n, "check"))
        self.assertEqual(len(self.db(n, "unfence")), unfenced + 1)
        self.assertFalse((n.state / "upgrade-pending.json").exists())

    def test_without_the_record_the_fence_stays_and_nothing_is_restored_again(self):
        n, _, attempt = self.interrupted(finished=False)
        unfenced = len(self.db(n, "unfence"))
        self.assertEqual(self.command(n, "recover"), "failed")
        self.assertEqual(len(self.db(n, "restore")), 1)
        self.assertEqual(len(self.db(n, "unfence")), unfenced)  # the fence stays
        self.assertFalse(self.db(n, "check"))  # equal counts are not asked for, let alone trusted
        self.assertEqual(journal(n)["phase"], "restoring")
        self.assertEqual(journal(n)["restore_attempt"], attempt)
        n.records.add("c" * 32)  # a record of another attempt proves nothing
        self.assertEqual(self.command(n, "recover"), "failed")
        n.records.add(attempt)  # the operator restored by hand with --attempt
        self.assertEqual(self.command(n, "recover"), "ok")
        self.assertEqual(len(self.db(n, "restore")), 1)
        self.assertEqual(len(self.db(n, "unfence")), unfenced + 1)

    def test_journal_without_attempt_id_is_left_for_the_operator(self):
        n, _, _ = self.interrupted(finished=True)
        doc = journal(n)
        del doc["restore_attempt"]
        (n.state / "upgrade-pending.json").write_text(json.dumps(doc), encoding="ascii")
        self.assertEqual(self.command(n, "recover"), "failed")
        self.assertEqual(len(self.db(n, "restore")), 1)
        self.assertFalse(self.db(n, "restored"))


class BoundaryHost(RestoreHost):
    """The completion record recover reads is the one the real nexus_backup.py published (or did not)."""
    real = None  # (root, backup id) of the real restore

    def backup_tool(self, rev, cmd, *args):
        if cmd != "restored" or self.real is None:
            return super().backup_tool(rev, cmd, *args)
        opts = dict(zip(args[::2], args[1::2]))
        self.events.append(("db", cmd, opts.get("--attempt")))
        return dict(nb.restored(self.real[0], self.real[1], opts["--attempt"]), id="test")  # the journal's id


class PublishBoundary(unittest.TestCase):
    """R386/2 b): the real nexus_backup.restore, stopped around the publication of its completion record. Two
    content markers tell the original data from the backup; recover runs on the journal of a controller that
    stopped during that restore."""
    apply, command, observe = panel.Transitions.apply, panel.Transitions.command, panel.Transitions.observe
    db = InterruptedRestore.db

    def setUp(self):
        panel.Transitions.setUp(self)
        self.nbroot = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.copy = self.nbroot / "20261209T080000Z"
        (self.copy / "data").mkdir(parents=True)
        (self.copy / "data" / "marker").write_bytes(b"backup")
        (self.copy / "files.sha256").write_bytes(b"x  y\n")
        (self.copy / "backup.json").write_text(json.dumps({"datadir": str(self.nbroot / "mysql")}), encoding="utf-8")
        (self.nbroot / "mysql").mkdir()
        (self.nbroot / "mysql" / "marker").write_bytes(b"original")
        s = self.enterContext(contextlib.ExitStack())
        s.enter_context(mock.patch.object(nb, "verified", lambda c: True))
        s.enter_context(mock.patch.object(nb, "check_files", lambda c: None))
        s.enter_context(mock.patch.object(nb, "server", lambda *a: None))
        s.enter_context(mock.patch.object(nb.os, "chown", lambda *a, **k: None))
        self.checked = {"id": "x", "result": "ok", "checks": {}}
        s.enter_context(mock.patch.object(nb, "check", lambda r, i, so: self.checked))

    def controller_stopped(self):
        n = BoundaryHost(self.root, True, True, True)
        n.bad_health = n.interrupt = True
        with self.assertRaises(KeyboardInterrupt):
            self.apply(n)
        n.interrupt = False
        n.real = (str(self.nbroot), self.copy.name)
        self.assertEqual(journal(n)["phase"], "restoring")
        return n, journal(n)["restore_attempt"], len(self.db(n, "unfence"))

    def restore_stopped(self, attempt, when):
        real = nb.publish_record

        def publish(path, data):
            if when == "before":
                raise KeyboardInterrupt("stopped just before publication")
            if when == "rename":  # whole and synced under the temporary name, the rename never happened
                with mock.patch.object(nb.os, "replace", side_effect=KeyboardInterrupt("stopped at the rename")):
                    real(path, data)
            real(path, data)
            raise KeyboardInterrupt("stopped just after publication")
        with mock.patch.object(nb, "publish_record", publish), self.assertRaises(KeyboardInterrupt):
            nb.restore(str(self.nbroot), self.copy.name, "/s", attempt=attempt)

    def state(self, attempt):
        return ((self.nbroot / "mysql" / "marker").read_bytes(),
                (self.copy / ("restored-" + attempt + ".json")).exists(),
                nb.restored(str(self.nbroot), self.copy.name, attempt)["result"])

    def left_to_operator(self, n, attempt, unfenced):
        self.assertEqual(self.command(n, "recover"), "failed")
        self.assertEqual(len(self.db(n, "restore")), 1)  # never a second physical restore
        self.assertEqual(len(self.db(n, "unfence")), unfenced)  # the fence stays
        self.assertEqual((journal(n)["phase"], journal(n)["restore_attempt"]), ("restoring", attempt))

    def test_stopped_during_the_check_puts_the_original_back_and_publishes_nothing(self):
        n, attempt, unfenced = self.controller_stopped()
        with mock.patch.object(nb, "check", side_effect=KeyboardInterrupt("stopped during the check")), \
                self.assertRaises(KeyboardInterrupt):
            nb.restore(str(self.nbroot), self.copy.name, "/s", attempt=attempt)
        self.assertEqual(self.state(attempt), (b"original", False, "absent"))
        self.assertEqual(len(list(self.nbroot.glob("mysql.failed-restore-*"))), 1)  # the partial copy, kept aside
        self.left_to_operator(n, attempt, unfenced)

    def test_stopped_just_before_publication_keeps_the_restored_data_and_no_record(self):
        n, attempt, unfenced = self.controller_stopped()
        self.restore_stopped(attempt, "before")
        self.assertEqual(self.state(attempt), (b"backup", False, "absent"))
        self.assertFalse(list(self.nbroot.glob("mysql.failed-restore-*")))  # nothing was put back
        self.left_to_operator(n, attempt, unfenced)

    def test_stopped_at_the_rename_leaves_only_the_temporary_file(self):
        n, attempt, unfenced = self.controller_stopped()
        self.restore_stopped(attempt, "rename")
        self.assertEqual(self.state(attempt), (b"backup", False, "absent"))
        self.assertTrue((self.copy / ("restored-" + attempt + ".json.partial")).is_file())
        self.left_to_operator(n, attempt, unfenced)

    def test_stopped_just_after_publication_keeps_the_restored_data_and_its_record(self):
        n, attempt, unfenced = self.controller_stopped()
        self.restore_stopped(attempt, "after")
        self.assertEqual(self.state(attempt), (b"backup", True, "ok"))
        self.assertFalse(list(self.nbroot.glob("mysql.failed-restore-*")))
        self.assertEqual(self.command(n, "recover"), "ok")
        self.assertEqual(len(self.db(n, "restore")), 1)
        self.assertEqual(self.db(n, "restored"), [("db", "restored", attempt)])
        self.assertEqual(len(self.db(n, "unfence")), unfenced + 1)
        self.assertFalse((n.state / "upgrade-pending.json").exists())

    def test_a_torn_record_is_never_ok(self):
        n, attempt, unfenced = self.controller_stopped()
        out = nb.restore(str(self.nbroot), self.copy.name, "/s", attempt=attempt)
        path = self.copy / ("restored-" + attempt + ".json")
        whole = path.read_bytes()
        for torn in (whole[:len(whole) // 2], b"", whole[:-1], b"\xff" + whole[1:]):
            with self.subTest(torn=torn[:12]):
                path.write_bytes(torn)
                self.assertEqual(nb.restored(str(self.nbroot), self.copy.name, attempt)["result"], "mismatch")
        self.left_to_operator(n, attempt, unfenced)
        self.assertEqual(out["completion"], attempt)

    def test_an_existing_record_of_the_attempt_refuses_before_anything_stops(self):
        attempt = A
        (self.copy / ("restored-" + attempt + ".json")).write_bytes(b"{}")
        with mock.patch.object(nb, "server", side_effect=AssertionError("stopped")), self.assertRaises(nb.Refused):
            nb.restore(str(self.nbroot), self.copy.name, "/s", attempt=attempt)
        self.assertEqual((self.nbroot / "mysql" / "marker").read_bytes(), b"original")


class Worker:
    """A real Unix socket: serve answers like github_worker.py, wrong answers otherwise, bind never listens."""

    def __init__(self, path, mode):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(str(path))
        self.requests = []
        if mode == "bind":
            return
        self.sock.listen(4)
        answer = b'{"ok":false,"error":"github_invalid_request"}\n' if mode == "serve" else b'{"ok":true,"result":null}\n'
        def serve():
            while True:
                try:
                    conn, _ = self.sock.accept()
                except OSError:
                    return
                with conn:
                    data = b""
                    while not data.endswith(b"\n"):
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                    self.requests.append(data)
                    conn.sendall(answer)
        threading.Thread(target=serve, daemon=True).start()

    def close(self):
        self.sock.close()


class ProbeHost(panel.Host):
    def git_probe(self):
        self.probed = getattr(self, "probed", 0) + 1
        return u.git_probe(self.git_listen, timeout=5)


class PanelConfirmed(unittest.TestCase):
    setUp, observe = panel.Transitions.setUp, panel.Transitions.observe

    def back(self, active, enabled, mode):
        path = Path(tempfile.mkdtemp(prefix="p", dir="/tmp" if os.name != "nt" else None))  # short socket path
        self.addCleanup(lambda: __import__("shutil").rmtree(path, ignore_errors=True))
        n = ProbeHost(path, True, active, enabled)
        n.git_listen = path / "l.sock"
        worker = None
        if mode:
            worker = Worker(n.git_listen, mode)
            self.addCleanup(worker.close)
        before = self.observe(n)
        n.bad_health = True
        r = u.Report("apply")
        r.doc.update(prev=n.old, new=n.new, **{"class": 3})
        result = u.apply_db(n, r, n.old, n.new, n.files, 3, True)
        return n, before, r, result, worker

    def test_active_panel_accepts_and_its_worker_answers_after_health(self):
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                n, before, r, result, worker = self.back(True, enabled, "serve")
                self.assertEqual(result, "failed_rolled_back")
                self.assertEqual(self.observe(n), before)  # Git data and units as before
                self.assertEqual(r.doc["git_panel"], {"socket": "active", "enabled": enabled, "as_before": True,
                                                      "listening": True, "worker": "answered"})
                self.assertEqual(worker.requests, [u.GIT_PROBE])  # one read-only request, nothing else
                names = [s["step"] for s in r.doc["steps"]]
                self.assertLess(names.index("health"), names.index("git_panel"))

    def test_inactive_panel_is_recorded_inactive_and_not_probed(self):
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                n, before, r, result, _ = self.back(False, enabled, None)
                self.assertEqual(result, "failed_rolled_back")
                self.assertEqual(self.observe(n), before)
                self.assertEqual(r.doc["git_panel"]["socket"], "inactive")
                self.assertIn("kept inactive", r.doc["git_panel"]["note"])
                self.assertEqual(getattr(n, "probed", 0), 0)

    def test_socket_bound_without_listen_fails_the_return(self):
        n, _, r, result, _ = self.back(True, True, "bind")
        self.assertEqual(result, "failed")
        self.assertIn("does not accept a connection", json.dumps(r.doc["steps"]))

    def test_missing_socket_fails_the_return(self):
        n, _, r, result, _ = self.back(True, True, None)
        self.assertEqual(result, "failed")
        self.assertIn("does not accept a connection", json.dumps(r.doc["steps"]))

    def test_wrong_answer_fails_the_return(self):
        n, _, r, result, _ = self.back(True, True, "wrong")
        self.assertEqual(result, "failed")
        self.assertIn("read-only answer", json.dumps(r.doc["steps"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)