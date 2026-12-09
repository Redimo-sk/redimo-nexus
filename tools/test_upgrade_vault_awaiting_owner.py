#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""R6 (9. 12. 2026): the controller and a vault awaiting its owner (sys/health 501) for a class 1 change.
The rule (awaiting_owner_risk) is pure and derives from the two manifests; plan, apply, the check after the switch
and rollback use it alike. Under the exception the release record awaiting its seal is durable (file and directory
synced) before the switch and is sealed exactly once when the vault is ready. sealed, standby, configure,
unavailable and inactive refuse as before; absent and ready behave as before.
Real release directories, archive, lock, current link and releases.jsonl in a temporary directory; systemd, the
services and the vault are doubles. Runs as an ordinary user: python3 -I -B tools/test_upgrade_vault_awaiting_owner.py"""
import contextlib
import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import nexus_upgrade as u  # noqa: E402

BASE_SQL = b"CREATE TABLE t (id INT);\n"
UNITS = {"units": [{"id": "0001", "file": "base.sql", "kind": "baseline", "sha256": u.digest(BASE_SQL)}]}
BASE = {"README.md": b"readme\n", "nexus.py": b"print(1)\n", "base.sql": BASE_SQL,
        "schema-migrations.json": json.dumps(UNITS).encode(), "vault_health.py": b"pass\n",
        "redimo-nexus.service": b"[Service]\n", "redimo-nexus-k9-credential-product.conf": b"[Service]\n"}


def variant(**changes):
    files = dict(BASE)
    for name, data in changes.items():
        if data is None:
            files.pop(name, None)
        else:
            files[name] = data
    return files


def sums(files):
    return "".join(u.digest(v) + "  " + k + "\n" for k, v in sorted(files.items())).encode()


class FakeNode(u.Node):
    """Real releases, current link and state; services, systemd and the vault are doubles."""

    def __init__(self, args):
        super().__init__(args)
        self.vault = "ready"
        self.vault_after_restart = None
        self.events = []

    def services(self):
        return [u.MAIN]

    def restart(self, services):
        self.events.append(("restart", tuple(services)))
        if self.vault_after_restart:
            self.vault = self.vault_after_restart

    def start(self, services):
        self.events.append(("start", tuple(services)))
        super().start(services)

    def call(self, verb, group):
        self.events.append((verb, tuple(group)))

    def stop(self, services):
        self.events.append(("stop", tuple(services)))

    def health(self, rev, services):
        self.events.append(("health", rev))
        return {"served": rev, "state": 403, "services": services}

    def vault_state(self):
        return self.vault

    def vault_settle(self):
        self.events.append(("vault", self.vault))
        return self.vault

    def point(self, rev):
        log = self.state / "releases.jsonl"
        lines = [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []
        self.events.append(("point", rev, any(e.get("mode") == "vault_pending" and e.get("new") == rev
                                              for e in lines)))
        super().point(rev)


class Base(unittest.TestCase):
    def setUp(self):
        s = self.enterContext(contextlib.ExitStack())
        old = os.umask(0o022)
        s.callback(os.umask, old)
        self.root = Path(s.enter_context(tempfile.TemporaryDirectory()))
        os.chmod(self.root, 0o755)
        self.base, self.state = self.root / "opt", self.root / "state"
        (self.base / "releases").mkdir(parents=True)
        self.state.mkdir()
        for p in (self.base, self.base / "releases", self.state):
            os.chmod(p, 0o755)
        self.args = dict(base=str(self.base), state=str(self.state), lock=str(self.root / "lock" / "setup.lock"),
                         systemctl="/bin/false", port=1, health_seconds=1, socket="/nonexistent", db_unit="x",
                         backups=str(self.root / "backups"), vault_socket="/nonexistent", vault_wait=0,
                         owner_session=False, fenced=False, restore_backup=False, system_installed=False,
                         system_root=str(self.root / "system"), project_repository_proof=None, archive=None)
        self.node = FakeNode(types.SimpleNamespace(**self.args))
        s.enter_context(mock.patch.object(u, "Node", lambda a: self.node))
        self.syncs = []
        real_sync = u.sync_dir
        s.enter_context(mock.patch.object(u, "sync_dir", lambda p: (self.syncs.append(Path(p)),
                                                                     self.node.events.append(("sync_dir", str(p))),
                                                                     real_sync(p))[-1]))
        self.r1 = self.install(BASE)
        os.symlink(self.base / "releases" / self.r1, self.base / "current")

    def install(self, files):
        raw = sums(files)
        rev = u.digest(raw)
        d = self.base / "releases" / rev
        if not d.exists():
            d.mkdir()
            for k, v in dict(files, SHA256SUMS=raw).items():
                (d / k).write_bytes(v)
                os.chmod(d / k, 0o644)
            os.chmod(d, 0o755)
        return rev

    def archive(self, files):
        raw = sums(files)
        path = self.root / ("%s.zip" % u.digest(raw)[:12])
        with zipfile.ZipFile(path, "w") as z:
            for k, v in dict(files, SHA256SUMS=raw).items():
                z.writestr(k, v)
        return path, u.digest(raw)

    def run_mode(self, mode, approve, archive=None):
        args = types.SimpleNamespace(**dict(self.args, mode=mode, approve_manifest=approve, archive=archive))
        report = u.Report(mode)
        try:
            result = u.run(args, report)
        except u.Refused as exc:
            report.step("refused", str(exc))
            result = "refused"
        report.doc["result"] = result
        return result, report.doc

    def up(self, mode, files):
        path, rev = self.archive(files)
        return self.run_mode(mode, rev, path) + (rev,)

    def lines(self):
        log = self.state / "releases.jsonl"
        return [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []

    def pending(self):
        return [e for e in self.lines() if e.get("mode") == "vault_pending"]

    def seals(self):
        return [e for e in self.lines() if e.get("mode") == "vault_seal"]

    def current(self):
        return os.readlink(self.base / "current").rsplit("/", 1)[-1]


class Rule(unittest.TestCase):
    """awaiting_owner_risk: pure, from the two manifests, both directions."""

    def risk(self, new, old=BASE, old_units=UNITS["units"], new_units=UNITS["units"]):
        return u.awaiting_owner_risk(u.parse_sums(sums(old)), u.parse_sums(sums(new)), old_units, new_units)

    def test_code_only_change_is_low_risk(self):
        self.assertIsNone(self.risk(variant(**{"README.md": b"x\n", "nexus.py": b"print(2)\n"})))

    def test_added_or_removed_code_file_is_low_risk_both_ways(self):
        self.assertIsNone(self.risk(variant(**{"extra.js": b"1\n"})))
        self.assertIsNone(self.risk(BASE, old=variant(**{"extra.js": b"1\n"})))

    def test_vault_unit_sql_and_system_files_are_not(self):
        for name, data, word in (("vault_health.py", b"pass  \n", "vault files"),
                                 ("redimo-nexus-k9-credential-product.conf", b"[Unit]\n", "unit or system"),
                                 ("redimo-nexus.service", b"[Unit]\n", "unit or system"),
                                 ("loose.sql", b"SELECT 1;\n", "SQL"),
                                 ("schema-migrations.json", json.dumps(dict(UNITS, note=1)).encode(), "SQL")):
            with self.subTest(name=name):
                self.assertIn(word, self.risk(variant(**{name: data})) or "")
                self.assertIn(word, self.risk(BASE, old=variant(**{name: data})) or "")  # the way back too

    def test_class_2_either_way_is_not(self):
        more = UNITS["units"] + [{"id": "0002", "file": "u2.sql", "kind": "expand", "sha256": u.digest(b"x")}]
        forward = self.risk(variant(**{"u2.sql": b"x"}), new_units=more)
        self.assertIn("class 2 forward", forward)
        back = self.risk(BASE, old=variant(**{"u2.sql": b"x"}), old_units=more)
        self.assertIn("class", back or "")  # going back the unit vanishes: refused by release_class

    def test_installation_without_unit_manifest_is_not(self):
        self.assertIn("class 3", self.risk(variant(**{"README.md": b"x\n"}), old_units=None))


class AwaitingOwnerApply(Base):
    def test_clean_install_class_1_plan_and_apply_pass_with_a_durable_pending_record(self):
        self.node.vault = "awaiting_owner"
        new = variant(**{"README.md": b"new\n"})
        result, doc, rev = self.up("plan", new)
        self.assertEqual((result, doc["class"], doc["refused"], doc["vault"]), ("planned", 1, [], "awaiting_owner"))
        self.assertEqual(doc["vault_exception"]["seal"], "planned")
        self.assertEqual(self.lines(), [])  # plan only reads
        mark = len(self.node.events)
        result, doc, rev = self.up("apply", new)
        self.assertEqual(result, "ok")
        self.assertEqual(self.current(), rev)
        self.assertEqual(doc["vault"], "awaiting_owner")
        self.assertEqual(doc["health"]["vault"], "awaiting_owner")
        exc = doc["vault_exception"]
        self.assertEqual((exc["seal"], exc["low_risk"]), ("pending", True))
        pend = self.pending()
        self.assertEqual(len(pend), 1)
        self.assertEqual((pend[0]["seal_id"], pend[0]["prev"], pend[0]["new"], pend[0]["vault"]),
                         (exc["seal_id"], self.r1, rev, "awaiting_owner"))
        # durable before the switch: the line was in the file and the state directory was synced before point()
        events = self.node.events[mark:]
        point = next(i for i, e in enumerate(events) if e[0] == "point")
        self.assertTrue(events[point][2])
        self.assertIn(("sync_dir", str(self.state)), events[:point])
        # the receipt (Report.record) carries the vault state and the pending seal
        receipt = [e for e in self.lines() if e.get("mode") == "apply"][-1]
        self.assertEqual((receipt["result"], receipt["vault"], receipt["vault_exception"]["seal_id"]),
                         ("ok", "awaiting_owner", exc["seal_id"]))
        sha = u.digest(json.dumps(pend[0], sort_keys=True, ensure_ascii=False).encode())
        self.assertEqual(exc["pending_sha256"], sha)

    def test_class_2_is_refused(self):
        self.node.vault = "awaiting_owner"
        more = dict(UNITS, units=UNITS["units"] + [{"id": "0002", "file": "u2.sql", "kind": "expand",
                                                     "sha256": u.digest(b"CREATE TABLE u (id INT);\n")}])
        new = variant(**{"u2.sql": b"CREATE TABLE u (id INT);\n", "schema-migrations.json": json.dumps(more).encode()})
        for mode in ("plan", "apply"):
            result, doc, _ = self.up(mode, new)
            self.assertEqual(doc["class"], 2)
            self.assertTrue(any("awaiting_owner allows only a low-risk change" in r for r in doc["refused"]), doc)
            self.assertEqual(result, "planned" if mode == "plan" else "refused")
        self.assertEqual(self.current(), self.r1)
        self.assertEqual(self.pending(), [])
        self.assertFalse([e for e in self.node.events if e[0] in ("point", "restart", "stop", "start")])

    def test_class_1_with_unit_sql_or_vault_file_is_refused(self):
        self.node.vault = "awaiting_owner"
        for name, data in (("redimo-nexus-k9-credential-product.conf", b"[Unit]\n"),
                           ("schema-migrations.json", json.dumps(dict(UNITS, note=1)).encode()),
                           ("vault_health.py", b"pass  \n"),
                           ("redimo-nexus.service", b"[Unit]\n")):
            with self.subTest(name=name):
                result, doc, _ = self.up("apply", variant(**{name: data}))
                self.assertEqual(result, "refused")
                self.assertIn("the vault is awaiting_owner", str(doc["refused"]))
                self.assertEqual(self.current(), self.r1)
        self.assertEqual(self.pending(), [])
        self.assertFalse([e for e in self.node.events if e[0] in ("point", "restart")])

    def test_other_states_refuse_as_before(self):
        new = variant(**{"README.md": b"new\n"})
        for state in ("sealed", "standby", "configure", "unavailable", "inactive"):
            with self.subTest(state=state):
                self.node.vault = state
                result, doc, _ = self.up("plan", new)
                self.assertEqual(doc["refused"], [u.VAULT_REFUSAL % state])
                result, doc, _ = self.up("apply", new)
                self.assertEqual((result, doc["vault"]), ("refused", state))
                self.assertIn("unseals it first", doc["steps"][-1]["detail"])
                self.assertNotIn("vault_exception", doc)
                self.assertEqual(self.current(), self.r1)
        self.assertEqual(self.lines(), [])
        self.assertFalse([e for e in self.node.events if e[0] in ("point", "restart")])

    def test_ready_and_absent_unchanged(self):
        for state, text in (("ready", b"one\n"), ("absent", b"two\n")):
            with self.subTest(state=state):
                self.node.vault = state
                result, doc, rev = self.up("apply", variant(**{"README.md": text}))
                self.assertEqual((result, doc["vault"], self.current()), ("ok", state, rev))
                self.assertNotIn("vault_exception", doc)
                self.assertNotIn("vault", doc["health"])
        self.assertEqual(self.pending(), [])

    def test_ready_and_absent_still_allow_a_unit_or_sql_change_as_before(self):
        # the exception narrows nothing for a ready vault: a class 1 .conf change runs as today
        self.node.vault = "ready"
        result, doc, rev = self.up("apply", variant(**{"redimo-nexus-k9-credential-product.conf": b"[Unit]\n"}))
        self.assertEqual((result, self.current()), ("ok", rev))


class AfterSwitch(Base):
    def test_check_after_the_switch_accepts_awaiting_owner_under_the_exception(self):
        self.node.vault = "awaiting_owner"
        result, doc, rev = self.up("apply", variant(**{"README.md": b"new\n"}))
        self.assertEqual((result, doc["health"]["vault"], doc["rolled_back"]), ("ok", "awaiting_owner", False))

    def test_a_vault_that_leaves_the_exception_during_the_switch_switches_back(self):
        self.node.vault = "awaiting_owner"
        self.node.vault_after_restart = "sealed"
        result, doc, rev = self.up("apply", variant(**{"README.md": b"new\n"}))
        self.assertEqual(result, "failed_rolled_back")
        self.assertEqual(self.current(), self.r1)
        self.assertIn("exception no longer holds", str(doc["steps"]))
        self.assertEqual(len(self.pending()), 1)  # the record of the attempt is kept, not lost

    def test_without_the_exception_the_start_gate_refuses_awaiting_owner_as_before(self):
        self.node.vault = "awaiting_owner"
        with self.assertRaisesRegex(u.Failed, "the vault is awaiting_owner"):
            self.node.start([u.MAIN, "redimo-nexus-k9.service"])
        self.assertFalse([e for e in self.node.events if e[0] == "start" and len(e[1]) == 1 and e[1] != (u.MAIN,)])

    def test_ready_vault_gets_no_new_check_after_the_switch(self):
        self.node.vault = "ready"
        self.node.vault_after_restart = "sealed"  # not this tool's change; behaviour as before
        result, doc, rev = self.up("apply", variant(**{"README.md": b"new\n"}))
        self.assertEqual((result, self.current()), ("ok", rev))


class Rollback(Base):
    def applied(self, files):
        self.node.vault = "ready"
        result, doc, rev = self.up("apply", files)
        self.assertEqual(result, "ok")
        return rev

    def test_low_risk_return_is_allowed_while_awaiting_owner(self):
        rev = self.applied(variant(**{"README.md": b"new\n"}))
        self.node.vault = "awaiting_owner"
        result, doc = self.run_mode("rollback", self.r1)
        self.assertEqual((result, self.current(), doc["health"]["vault"]), ("ok", self.r1, "awaiting_owner"))
        pend = self.pending()
        self.assertEqual([(p["release_mode"], p["prev"], p["new"]) for p in pend], [("rollback", rev, self.r1)])
        self.assertEqual(doc["vault_exception"]["seal_id"], pend[0]["seal_id"])

    def test_return_with_unit_or_sql_change_is_refused(self):
        for name, data in (("redimo-nexus-k9-credential-product.conf", b"[Unit]\n"),
                           ("schema-migrations.json", json.dumps(dict(UNITS, note=1)).encode())):
            with self.subTest(name=name):
                rev = self.applied(variant(**{name: data}))
                self.node.vault = "awaiting_owner"
                result, doc = self.run_mode("rollback", self.r1)
                self.assertEqual(result, "refused")
                self.assertIn("awaiting_owner allows only a low-risk change", doc["steps"][-1]["detail"])
                self.assertEqual(self.current(), rev)
                self.assertEqual(self.pending(), [])
                # back to r1 with a ready vault for the next case
                self.node.vault = "ready"
                self.assertEqual(self.run_mode("rollback", self.r1)[0], "ok")

    def test_sealed_vault_refuses_the_return_as_before(self):
        rev = self.applied(variant(**{"README.md": b"new\n"}))
        for state in ("sealed", "standby", "configure", "unavailable"):
            self.node.vault = state
            result, doc = self.run_mode("rollback", self.r1)
            self.assertEqual(result, "refused")
            self.assertEqual(doc["steps"][-1]["detail"], u.VAULT_REFUSAL % state)
            self.assertEqual(self.current(), rev)


class Seal(Base):
    def pending_apply(self):
        self.node.vault = "awaiting_owner"
        result, doc, rev = self.up("apply", variant(**{"README.md": b"new\n"}))
        self.assertEqual(result, "ok")
        return rev, doc["vault_exception"]["seal_id"]

    def test_seal_waits_while_the_vault_awaits_its_owner(self):
        rev, sid = self.pending_apply()
        result, doc = self.run_mode("seal", rev)
        self.assertEqual((result, doc["vault_seal_waiting"]), ("unchanged", [sid]))
        self.assertEqual(self.seals(), [])

    def test_sealed_once_when_ready_and_never_again(self):
        rev, sid = self.pending_apply()
        self.node.vault = "ready"
        result, doc = self.run_mode("seal", rev)
        self.assertEqual((result, doc["vault_sealed"]), ("sealed", [sid]))
        seal = self.seals()
        self.assertEqual(len(seal), 1)
        line = next(x for x in (self.state / "releases.jsonl").read_text().splitlines()
                    if json.loads(x).get("mode") == "vault_pending")
        self.assertEqual((seal[0]["seals"], seal[0]["pending_sha256"], seal[0]["vault"]),
                         (sid, u.digest(line.encode()), "ready"))
        for _ in range(3):
            result, doc = self.run_mode("seal", rev)
            self.assertEqual(result, "unchanged")
            self.assertNotIn("vault_sealed", doc)
        self.assertEqual(len(self.seals()), 1)
        self.assertEqual(len(self.pending()), 1)  # never removed

    def test_the_next_controller_run_seals_too(self):
        rev, sid = self.pending_apply()
        self.node.vault = "ready"
        result, doc = self.run_mode("rollback", self.r1)
        self.assertEqual((result, doc["vault_sealed"]), ("ok", [sid]))
        self.run_mode("rollback", self.r1)
        self.assertEqual([s["seals"] for s in self.seals()], [sid])

    def test_plan_never_seals(self):
        rev, sid = self.pending_apply()
        self.node.vault = "ready"
        result, doc, _ = self.up("plan", variant(**{"README.md": b"other\n"}))
        self.assertEqual(result, "planned")
        self.assertEqual(self.seals(), [])

    def test_seal_after_two_pending_records_seals_each_once(self):
        rev, sid1 = self.pending_apply()
        self.node.vault = "awaiting_owner"
        result, doc = self.run_mode("rollback", self.r1)
        sid2 = doc["vault_exception"]["seal_id"]
        self.assertEqual(result, "ok")
        self.node.vault = "ready"
        self.assertEqual(self.run_mode("seal", self.r1)[0], "sealed")
        self.assertEqual(self.run_mode("seal", self.r1)[0], "unchanged")
        self.assertEqual(sorted(s["seals"] for s in self.seals()), sorted([sid1, sid2]))

    def test_seal_needs_the_running_release(self):
        rev, sid = self.pending_apply()
        self.node.vault = "ready"
        result, doc = self.run_mode("seal", self.r1)
        self.assertEqual(result, "refused")
        self.assertEqual(self.seals(), [])

    def test_a_record_that_cannot_be_made_durable_refuses_before_the_switch(self):
        self.node.vault = "awaiting_owner"
        with mock.patch.object(u, "append_durable", side_effect=OSError("disk full")):
            result, doc, rev = self.up("apply", variant(**{"README.md": b"new\n"}))
        self.assertEqual(result, "refused")
        self.assertIn("could not be made durable", doc["steps"][-1]["detail"])
        self.assertEqual(self.current(), self.r1)
        self.assertFalse((self.state / "upgrade-pending.json").exists())
        self.assertFalse([e for e in self.node.events if e[0] in ("point", "restart")])


if __name__ == "__main__":
    unittest.main(verbosity=2)
