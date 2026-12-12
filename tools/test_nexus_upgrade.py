#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""release_class of foundation/nexus_upgrade.py: the class of a change from two manifests alone (shared with the
operator's build). tools/test-nexus-upgrade.sh runs the tool on a simulated node."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
from nexus_upgrade import release_class, system_refusal  # noqa: E402

A = "a" * 64
B = "b" * 64
SUMS = {"nexus.py": A, "app.js": A, "owner-chat.sql": A, "redimo-nexus.service": A, "schema-migrations.json": A}
UNITS = [{"id": "0001", "file": "owner-chat.sql", "kind": "baseline", "sha256": A}]


def unit(uid, kind="expand", **extra):
    return dict({"id": uid, "file": "u%s.sql" % uid, "kind": kind, "sha256": B}, **extra)


def changed(**files):
    return dict(SUMS, **files)


class ReleaseClass(unittest.TestCase):
    def test_same_release(self):
        self.assertEqual(release_class(SUMS, SUMS, UNITS, UNITS), {"class": 1, "reasons": ["same release"], "refused": []})

    def test_code_only_is_class_1(self):
        v = release_class(SUMS, changed(**{"nexus.py": B, "new-module.py": B}), UNITS, UNITS)
        self.assertEqual((v["class"], v["refused"]), (1, []))

    def test_new_expand_unit_is_class_2(self):
        new = UNITS + [unit("0002")]
        v = release_class(SUMS, changed(**{"u0002.sql": B, "schema-migrations.json": B}), UNITS, new)
        self.assertEqual((v["class"], v["refused"]), (2, []))
        self.assertIn("new expand unit 0002 (u0002.sql)", v["reasons"])

    def test_clean_only_unit_still_needs_the_runner(self):
        v = release_class(SUMS, SUMS, UNITS, UNITS + [unit("0002", "clean_only")])
        self.assertEqual(v["class"], 2)

    def test_fenced_or_contract_unit_is_class_3(self):
        self.assertEqual(release_class(SUMS, SUMS, UNITS, UNITS + [unit("0002", "contract", requires_fenced_upgrade=True)])["class"], 3)
        self.assertEqual(release_class(SUMS, SUMS, UNITS, UNITS + [unit("0002", "contract")])["class"], 3)

    def test_system_files_are_class_3(self):
        for name in ("redimo-nexus.service", "redimo-nexus-task-core.service", "x.timer", "x.socket", "redimo-nexus-speech.slice", "lan-tls.conf"):
            v = release_class(SUMS, changed(**{name: B}), UNITS, UNITS)
            self.assertEqual(v["class"], 3, name)

    def test_system_files_need_the_installed_copies(self):
        import hashlib, tempfile
        from pathlib import Path
        new_unit, new_prep = b"[Unit]\nnew\n", b"[Unit]\nprep\n"
        h = lambda b: hashlib.sha256(b).hexdigest()
        new = changed(**{"redimo-nexus-bridge-launcher.service": h(new_unit),
                         "redimo-nexus-prepare-worker.service": h(new_prep)})
        with tempfile.TemporaryDirectory() as root:
            self.assertIsNone(system_refusal(root, SUMS, SUMS, False))
            self.assertIn("--system-installed", system_refusal(root, SUMS, new, False))
            text = system_refusal(root, SUMS, new, True)
            self.assertIn("redimo-nexus-bridge-launcher.service (not installed", text)
            self.assertIn("redimo-nexus-prepare@.service", text)  # installed under its setup-ubuntu.sh name
            units = Path(root, "etc/systemd/system"); units.mkdir(parents=True)
            (units / "redimo-nexus-bridge-launcher.service").write_bytes(b"[Unit]\nold\n")
            (units / "redimo-nexus-prepare@.service").write_bytes(new_prep)
            text = system_refusal(root, SUMS, new, True)
            self.assertIn("redimo-nexus-bridge-launcher.service (installed copy", text)
            self.assertNotIn("prepare-worker", text)
            (units / "redimo-nexus-bridge-launcher.service").write_bytes(new_unit)
            self.assertIsNone(system_refusal(root, SUMS, new, True))
            dropped = dict(SUMS, **{"x.timer": B})
            (units / "x.timer").write_bytes(b"t")
            self.assertIn("x.timer (dropped by the release", system_refusal(root, dropped, SUMS, True))
            (units / "x.timer").unlink()
            self.assertIsNone(system_refusal(root, dropped, SUMS, True))

    def test_loose_sql_is_at_least_class_2(self):
        self.assertEqual(release_class(SUMS, changed(**{"fixture.sql": B}), UNITS, UNITS)["class"], 2)

    def test_release_before_the_runner_is_class_3(self):
        v = release_class(SUMS, SUMS, None, UNITS + [unit("0002", "clean_only"), unit("0003")])
        self.assertEqual((v["class"], v["refused"]), (3, []))  # its baseline was installed: adopted, not new
        self.assertNotIn("new clean_only unit 0002 (u0002.sql)", v["reasons"])
        self.assertIn("new expand unit 0003 (u0003.sql)", v["reasons"])

    def test_changed_or_missing_unit_is_refused(self):
        edited = [dict(UNITS[0], sha256=B)]
        self.assertTrue(release_class(SUMS, changed(**{"owner-chat.sql": B}), UNITS, edited)["refused"])
        self.assertTrue(release_class(SUMS, SUMS, UNITS + [unit("0002")], UNITS)["refused"])
        self.assertTrue(release_class(SUMS, SUMS, UNITS, UNITS + [unit("0002", "baseline")])["refused"])


if __name__ == "__main__":
    unittest.main()
