#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Offline tests of the schema runner: manifest, unit rules and release compatibility. No database."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "foundation"))
import nexus_migrate as nm  # noqa: E402

H = "a" * 64


def unit(uid, kind="expand", sha=H, name=None, **extra):
    u = {"id": uid, "file": name or "u%s.sql" % uid, "kind": kind, "sha256": sha}
    if kind in ("expand", "contract"):
        u["rollback"] = "old release ignores the new object"
    u.update(extra)
    return u


def manifest(*units, **extra):
    doc = {"format": 1, "schema": "nexus", "units": [dict(u, seq=i) for i, u in enumerate(units, 1)]}
    doc.update(extra)
    return doc


class RepositoryManifest(unittest.TestCase):
    def test_repository_manifest_is_consistent(self):
        self.assertEqual(nm.offline_check(ROOT / "foundation"), [])

    def test_gemini_catalogue_is_expand_unit_0063(self):
        foundation = ROOT / "foundation"
        doc, _ = nm.load_manifest(foundation)
        i = next(i for i, unit in enumerate(doc["units"]) if unit["id"] == "0063")
        previous, gemini, nasledujuca = doc["units"][i - 1:i + 2]
        # B1: 0063 stands after the units of window B (0064, 0065), so their seq on a window B installation stays
        # as recorded (nexus_migrate compares file, sha256 and seq); 0067 follows
        self.assertEqual((previous["id"], nasledujuca["id"]), ("0065", "0067"))
        self.assertEqual(gemini["file"], "gemini-provider-catalog.sql")
        self.assertEqual(gemini["kind"], "expand")
        self.assertTrue(gemini["rerunnable"])
        self.assertTrue(gemini["rollback"])
        self.assertEqual(gemini["sha256"], hashlib.sha256((foundation / gemini["file"]).read_bytes()).hexdigest())

    def test_units_follow_the_clean_installation_order(self):
        doc, _ = nm.load_manifest(ROOT / "foundation")
        kinds = [u["kind"] for u in doc["units"]]
        self.assertEqual(doc["units"][0]["file"], "foundation-mariadb.sql")
        # every baseline unit precedes every later unit
        first_later = next((i for i, k in enumerate(kinds) if k in ("expand", "contract")), len(kinds))
        self.assertTrue(all(k in ("baseline", "clean_only") for k in kinds[:first_later]))
        self.assertTrue(all(k in ("expand", "contract") for k in kinds[first_later:]))

    def test_every_nexus_schema_file_of_the_installer_is_a_unit(self):
        doc, _ = nm.load_manifest(ROOT / "foundation")
        listed = {u["file"] for u in doc["units"]}
        # The optional QA workspace lives in nexus_qa and is provisioned separately.
        on_disk = {p.name for p in (ROOT / "foundation").glob("*.sql")} - {
            "schema.sql", nm.REGISTER, "qa-workspace.sql",
        }
        self.assertEqual(on_disk - listed, set())
        self.assertNotIn("qa-workspace.sql", listed)


class ManifestValidation(unittest.TestCase):
    def load(self, doc):
        with tempfile.TemporaryDirectory() as tmp:
            for u in doc["units"]:
                u.pop("seq", None)
            (Path(tmp) / nm.MANIFEST).write_text(json.dumps(doc), encoding="utf-8")
            return nm.load_manifest(tmp)

    def test_rejects_duplicate_ids(self):
        with self.assertRaises(nm.Refused):
            self.load(manifest(unit("0001", "baseline"), unit("0001", "expand", name="x.sql")))

    def test_rejects_unit_without_rollback_note(self):
        bad = unit("0002")
        del bad["rollback"]
        with self.assertRaises(nm.Refused):
            self.load(manifest(unit("0001", "baseline"), bad))

    def test_rejects_unknown_kind_and_bad_names(self):
        for bad in (unit("0002", kind="drop"), unit("0002", name="../x.sql"), unit("12", kind="baseline"),
                    unit("0002", sha="A" * 64)):
            with self.assertRaises(nm.Refused):
                self.load(manifest(unit("0001", "baseline"), bad))

    def test_rejects_unknown_field(self):
        with self.assertRaises(nm.Refused):
            self.load(manifest(unit("0001", "baseline", note="x")))

    def test_allowance_without_a_reason_is_refused(self):
        for allow in (["change of an existing column"], [{"rule": "rename"}], [{"rule": "rename", "reason": ""}],
                      [{"rule": "rename", "reason": "ok"}], [{"rule": "rename", "reason": "x y z w v", "by": "me"}],
                      {"rule": "rename", "reason": "a reason of five words"}):
            with self.assertRaises(nm.Refused, msg=repr(allow)):
                self.load(manifest(unit("0001", "baseline"), unit("0002", allow=allow)))
        self.load(manifest(unit("0001", "baseline"),
                           unit("0002", allow=[{"rule": "rename", "reason": "the old name stays as a view"}])))


class UnitRules(unittest.TestCase):
    def rules(self, sql, kind="expand", **extra):
        return nm.lint_unit(unit("0030", kind, **extra), sql)

    def test_additive_repeatable_unit_passes(self):
        sql = """USE nexus;
-- DROP TABLE in a comment is ignored
CREATE TABLE IF NOT EXISTS t (id INT PRIMARY KEY, note VARCHAR(20) DEFAULT 'DROP TABLE x');
ALTER TABLE owner_thread ADD COLUMN IF NOT EXISTS archived TINYINT(1) NOT NULL DEFAULT 0;
CREATE INDEX IF NOT EXISTS ix_t ON t (note);
CREATE ROLE IF NOT EXISTS nexus_reader;
DELIMITER //
CREATE OR REPLACE PROCEDURE p() BEGIN SELECT 1; END//
CREATE OR REPLACE TRIGGER t_ai AFTER INSERT ON t FOR EACH ROW BEGIN SET @x = 1; END//
DELIMITER ;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW v AS SELECT id FROM t;"""
        self.assertEqual(self.rules(sql), [])

    def test_removing_or_narrowing_is_refused(self):
        cases = {
            "drop table or column": "ALTER TABLE t DROP COLUMN note;",
            "rename": "RENAME TABLE t TO u;",
            "change of an existing column": "ALTER TABLE t MODIFY COLUMN note VARCHAR(10);",
            "data removal": "DELETE FROM t WHERE id = 1;",
            "revoke": "REVOKE SELECT ON nexus.t FROM r;",
        }
        for rule, sql in cases.items():
            self.assertIn(rule, self.rules(sql), sql)

    def test_binary_log_must_stay_on_in_every_unit(self):
        for kind in ("baseline", "clean_only", "expand", "contract"):
            self.assertIn("binary log switched off", self.rules("SET SESSION sql_log_bin = 0;", kind))

    def test_blocking_trigger_is_refused(self):
        sql = ("CREATE OR REPLACE TRIGGER t_bi BEFORE INSERT ON t FOR EACH ROW BEGIN "
               "IF NEW.id IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='x'; END IF; END")
        self.assertIn("blocking trigger", self.rules(sql))

    def test_not_repeatable_statements_are_refused(self):
        for sql in ("CREATE TABLE t (id INT);", "CREATE ROLE r;", "CREATE PROCEDURE p() SELECT 1;",
                    "ALTER TABLE t ADD COLUMN c INT;", "CREATE UNIQUE INDEX i ON t (id);",
                    "CREATE DEFINER=root@localhost TRIGGER x AFTER INSERT ON t FOR EACH ROW SET @a=1;"):
            self.assertTrue(self.rules(sql), sql)

    def test_explicit_allowance_is_recorded_in_the_manifest(self):
        sql = "ALTER TABLE t MODIFY COLUMN state ENUM('a','b','c');"
        allow = [{"rule": "change of an existing column", "reason": "the enum only gains a value the old code ignores"}]
        self.assertEqual(self.rules(sql, allow=allow), [])

    # Triggers: (a) on a table of the same unit, (b) refusing on an existing table, (c) not refusing.
    HANDLER = ("BEGIN DECLARE CONTINUE HANDLER FOR SQLEXCEPTION BEGIN INSERT INTO gap VALUES (1); END; "
               "INSERT INTO pending VALUES (NEW.id); END")
    REASON = [{"rule": "trigger on an existing table", "reason": "catches every error and records the gap instead"}]

    def test_trigger_on_a_table_of_the_same_unit_is_additive(self):
        sql = ("CREATE TABLE IF NOT EXISTS `fresh` (id INT PRIMARY KEY);\nDELIMITER //\n"
               "CREATE OR REPLACE TRIGGER f_bi BEFORE INSERT ON fresh FOR EACH ROW BEGIN "
               "IF NEW.id < 0 THEN SIGNAL SQLSTATE '45000'; END IF; END//\nDELIMITER ;\n")
        self.assertEqual(self.rules(sql), [])

    def test_refusing_trigger_on_an_existing_table_needs_a_fenced_contract(self):
        sql = ("DELIMITER //\nCREATE OR REPLACE TRIGGER t_bi BEFORE INSERT ON nexus.owner_thread FOR EACH ROW BEGIN "
               "IF NEW.id IS NULL THEN SIGNAL SQLSTATE '45000'; END IF; END//\nDELIMITER ;\n")
        allow = [{"rule": "blocking trigger", "reason": "an allowance cannot turn a refusal into an expand unit"}]
        self.assertIn("blocking trigger", self.rules(sql, allow=allow))
        self.assertIn("blocking trigger", self.rules(sql, "contract"))
        self.assertEqual(self.rules(sql, "contract", requires_fenced_upgrade=True), [])

    def test_trigger_that_cannot_refuse_needs_a_reason(self):
        sql = ("DELIMITER //\nCREATE OR REPLACE TRIGGER t_au AFTER UPDATE ON owner_thread FOR EACH ROW %s//\n"
               "DELIMITER ;\n" % self.HANDLER)
        self.assertEqual(self.rules(sql), ["trigger on an existing table"])
        self.assertEqual(self.rules(sql, allow=self.REASON), [])
        bare = "CREATE OR REPLACE TRIGGER t_au AFTER UPDATE ON owner_thread FOR EACH ROW SET @n = 1;"
        self.assertEqual(self.rules(bare, allow=self.REASON), ["trigger on an existing table without an error handler"])

    def test_resignal_of_a_caught_error_is_not_a_refusal(self):
        body = self.HANDLER.replace("BEGIN INSERT INTO gap", "BEGIN IF @c = 1213 THEN RESIGNAL; END IF; INSERT INTO gap")
        sql = ("DELIMITER //\nCREATE OR REPLACE TRIGGER t_ad AFTER DELETE ON owner_thread FOR EACH ROW %s//\n"
               "DELIMITER ;\n" % body)
        self.assertEqual(self.rules(sql, allow=self.REASON), [])

    def test_every_form_of_delete_is_data_removal(self):
        for sql in ("DELETE FROM t WHERE id = 1;", "delete low_priority quick ignore from t;",
                    "DELETE t FROM t JOIN u ON u.id = t.id;", "DELETE a FROM t AS a WHERE a.id = 1;",
                    "DELETE a, b FROM t a JOIN u b ON a.id = b.id;", "DELETE FROM t USING t JOIN u;",
                    "TRUNCATE TABLE t;", "TRUNCATE t;", "REPLACE INTO t (id) VALUES (1);",
                    "DELIMITER //\nDELETE `t` FROM `t`//\nDELIMITER ;\n"):
            self.assertIn("data removal", self.rules(sql), sql)

    def test_update_of_existing_rows_needs_a_reason(self):
        for sql in ("UPDATE t SET note = 'x';", "UPDATE t JOIN u ON u.id = t.id SET t.note = u.note;",
                    "INSERT INTO t (id) VALUES (1) ON DUPLICATE KEY UPDATE note = VALUES(note);"):
            self.assertEqual(self.rules(sql), ["update of existing rows"], sql)
            allow = [{"rule": "update of existing rows", "reason": "rows of this unit's own catalogue are refreshed"}]
            self.assertEqual(self.rules(sql, allow=allow), [], sql)

    def test_routine_bodies_are_not_run_during_the_upgrade(self):
        sql = ("DELIMITER //\nCREATE OR REPLACE PROCEDURE p() BEGIN DELETE FROM t WHERE id = 1; UPDATE t SET a = 1; "
               "END//\nDELIMITER ;\n")
        self.assertEqual(self.rules(sql), [])
        self.assertEqual(self.rules("CALL p();"), ["routine call during the upgrade"])

    def test_contract_unit_may_remove(self):
        self.assertEqual(self.rules("ALTER TABLE t DROP COLUMN old;", "contract"), [])


class Compatibility(unittest.TestCase):
    base = manifest(unit("0001", "baseline", name="a.sql"), unit("0002", "clean_only", name="b.sql"))

    def test_appending_expand_units_is_compatible(self):
        new = copy.deepcopy(self.base)
        new["units"].append(dict(unit("0003"), seq=3))
        self.assertEqual(nm.compatibility(self.base, new), [])

    def test_changed_or_dropped_unit_is_incompatible(self):
        changed = copy.deepcopy(self.base)
        changed["units"][0]["sha256"] = "b" * 64
        self.assertTrue(nm.compatibility(self.base, changed))
        self.assertEqual(nm.compatibility(self.base, changed, allow_prerelease=True), [])
        dropped = manifest(unit("0001", "baseline", name="a.sql"))
        self.assertTrue(nm.compatibility(self.base, dropped))
        reordered = manifest(unit("0002", "clean_only", name="b.sql"), unit("0001", "baseline", name="a.sql"))
        self.assertTrue(nm.compatibility(self.base, reordered))

    def test_contract_needs_announcement_one_release_earlier(self):
        new = copy.deepcopy(self.base)
        new["units"].append(dict(unit("0003", "contract"), seq=3))
        self.assertTrue(nm.compatibility(self.base, new))
        announced = dict(copy.deepcopy(self.base), announced_contracts=["0003"])
        self.assertEqual(nm.compatibility(announced, new), [])

    def test_upgrade_cannot_add_baseline(self):
        new = copy.deepcopy(self.base)
        new["units"].append(dict(unit("0003", "baseline"), seq=3))
        self.assertTrue(nm.compatibility(self.base, new))


class PreviousRelease(unittest.TestCase):
    """check --previous reads the running release's manifest; allowances in their old form are read, not refused."""
    OLD_FORMS = (["blocking trigger"], [{"rule": "blocking trigger"}], [{"rule": "rename", "reason": "ok"}],
                 [{"rule": "rename", "reason": ""}])

    def check(self, previous):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "previous.json"
            path.write_text(json.dumps(previous), encoding="utf-8")
            return nm.offline_check(ROOT / "foundation", str(path))

    def write(self, tmp, later):
        doc = manifest(unit("0001", "baseline"), later)
        for u in doc["units"]:
            u.pop("seq")
        (Path(tmp) / nm.MANIFEST).write_text(json.dumps(doc), encoding="utf-8")

    def repository(self):
        doc, _ = nm.load_manifest(ROOT / "foundation")
        for u in doc["units"]:
            u.pop("seq", None)
        return doc

    def test_previous_manifest_in_the_old_form_is_read(self):
        strict = self.repository()
        for allow in self.OLD_FORMS:
            old = copy.deepcopy(strict)
            for u in old["units"]:
                if "allow" in u:
                    u["allow"] = allow
            self.assertEqual(self.check(old), self.check(strict), repr(allow))
        with tempfile.TemporaryDirectory() as tmp:
            self.write(tmp, unit("0002", allow=["blocking trigger", {"rule": "rename"}]))
            doc, _ = nm.load_manifest(tmp, previous=True)
        self.assertEqual(doc["units"][1]["allow"],
                         [{"rule": "blocking trigger", "reason": ""}, {"rule": "rename", "reason": ""}])

    def test_candidate_in_the_old_form_is_still_refused(self):
        for allow in self.OLD_FORMS:
            with tempfile.TemporaryDirectory() as tmp:
                self.write(tmp, unit("0002", allow=allow))
                for load in (nm.load_manifest, nm.offline_check):
                    with self.assertRaisesRegex(nm.Refused, "unit 0002: every allowance needs a rule and a reason",
                                                msg=repr(allow)):
                        load(tmp)

    def test_unknown_form_in_the_previous_manifest_is_an_error(self):
        for allow in ([None], [3], [""], [["blocking trigger"]], [{"reason": "a reason of five words"}], [{"rule": ""}],
                      [{"rule": 1}], [{"rule": "rename", "reason": 5}], [{"rule": "rename", "by": "x"}],
                      "blocking trigger", {"rule": "rename"}):
            old = self.repository()
            old["units"][-1]["allow"] = allow
            with self.assertRaises(nm.Refused, msg=repr(allow)) as caught:
                self.check(old)
            self.assertIn("previous manifest: unit %s: unknown form" % old["units"][-1]["id"], str(caught.exception))

    def test_previous_manifest_in_the_strict_form_is_unchanged(self):
        self.assertEqual(self.check(self.repository()), [])
        older = self.repository()
        older["units"] = [u for u in older["units"] if u["id"] <= "0032"]
        later_contracts = [u["id"] for u in self.repository()["units"] if u["id"] > "0032" and u["kind"] == "contract"]
        self.assertEqual(later_contracts[:2], ["0033", "0034"])
        self.assertEqual(self.check(older), ["unit %s: contract unit was not announced by the previous release" % i
                                             for i in later_contracts])


class RegisterComparison(unittest.TestCase):
    doc = manifest(unit("0001", "baseline", name="a.sql"), unit("0002", "expand", name="b.sql"))

    def row(self, u, state="applied"):
        return {"seq": u["seq"], "file": u["file"], "sha256": u["sha256"], "kind": u["kind"], "state": state}

    def test_states(self):
        u1, u2 = self.doc["units"]
        self.assertEqual(nm.compare(self.doc, {"0001": self.row(u1), "0002": self.row(u2)}), ([], []))
        missing, problems = nm.compare(self.doc, {"0001": self.row(u1)})
        self.assertEqual(([u["id"] for u in missing], problems), (["0002"], []))
        _, problems = nm.compare(self.doc, {"0001": self.row(u1), "0002": self.row(u2, "failed")})
        self.assertTrue(problems)
        _, problems = nm.compare(self.doc, {"0001": dict(self.row(u1), sha256="c" * 64)})
        self.assertTrue(problems)

    def test_newer_expand_unit_keeps_older_release_working(self):
        u1, u2 = self.doc["units"]
        newer = {"0001": self.row(u1), "0002": self.row(u2),
                 "0003": {"seq": 3, "file": "c.sql", "sha256": H, "kind": "expand", "state": "applied"}}
        self.assertEqual(nm.compare(self.doc, newer), ([], []))
        newer["0003"]["kind"] = "contract"
        self.assertTrue(nm.compare(self.doc, newer)[1])


if __name__ == "__main__":
    unittest.main(verbosity=1)
