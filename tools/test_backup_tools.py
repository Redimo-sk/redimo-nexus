#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""The programs nexus_backup.py needs are listed once (TOOLS) and checked before anything changes.

No database: PATH holds stand-in executables, so the check sees exactly which programs exist.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

FOUNDATION = Path(__file__).resolve().parents[1] / "foundation"
sys.path.insert(0, str(FOUNDATION))
import nexus_backup  # noqa: E402
import nexus_upgrade  # noqa: E402


def stand_ins(folder, names):
    for name in names:
        path = Path(folder) / name
        path.write_text("#!/bin/sh\nexit 0\n")
        path.chmod(0o755)


class BackupTools(unittest.TestCase):
    def test_one_list(self):
        self.assertEqual(set(nexus_backup.TOOLS), {"mariadb-backup", "mariadbd", "mariadb"})
        self.assertIn("mariabackup", nexus_backup.TOOLS["mariadb-backup"])
        source = (FOUNDATION / "nexus_backup.py").read_text()
        # tool() takes only roles of TOOLS; no other place names a program to look up.
        self.assertEqual(source.count("shutil.which"), 2)
        self.assertNotIn("missing tool", (FOUNDATION / "nexus_upgrade.py").read_text())

    def test_missing_and_present(self):
        with tempfile.TemporaryDirectory() as folder:
            stand_ins(folder, ["mariadbd", "mariadb"])
            with patch.dict(os.environ, {"PATH": folder}):
                with self.assertRaises(nexus_backup.Refused) as refused:
                    nexus_backup.tools()
                self.assertIn("missing tool: mariadb-backup", str(refused.exception))
                self.assertIn("mariadb-backup", str(refused.exception).split("(")[1])
                # The backup refuses before it creates its root or takes the runner's lock.
                root = Path(folder) / "backups"
                with self.assertRaises(nexus_backup.Refused):
                    nexus_backup.backup("/nonexistent.sock", str(root))
                self.assertFalse(root.exists())
            stand_ins(folder, ["mariabackup"])
            with patch.dict(os.environ, {"PATH": folder}):
                found = nexus_backup.tools()
                self.assertEqual(found["result"], "ok")
                self.assertEqual(Path(found["tools"]["mariadb-backup"]).name, "mariabackup")

    def test_upgrade_asks_the_new_release(self):
        files = {name: (FOUNDATION / name).read_bytes() for name in nexus_upgrade.DB_TOOLS}
        with tempfile.TemporaryDirectory() as folder:
            stand_ins(folder, ["mariadbd", "mariadb"])
            env = {"PATH": folder}  # the interpreter is started by its absolute path
            with patch.dict(os.environ, env):
                answer = nexus_upgrade.backup_tools(files)
            self.assertIsNotNone(answer)
            self.assertIn("missing tool: mariadb-backup", answer)
            stand_ins(folder, ["mariadb-backup"])
            with patch.dict(os.environ, env):
                self.assertIsNone(nexus_upgrade.backup_tools(files))
        self.assertIn("carries no", nexus_upgrade.backup_tools({"nexus_backup.py": files["nexus_backup.py"]}))

    def test_cli(self):
        with tempfile.TemporaryDirectory() as folder:
            stand_ins(folder, ["mariadbd", "mariadb"])
            done = subprocess.run([sys.executable, "-I", "-B", str(FOUNDATION / "nexus_backup.py"), "tools"],
                                  env={"PATH": folder}, capture_output=True, text=True, check=False)
            out = json.loads(done.stdout.strip().splitlines()[-1])
            # tools only looks programs up, so it answers without root as well.
            self.assertEqual((done.returncode, out["result"]), (1, "refused"))
            self.assertIn("missing tool: mariadb-backup", out["error"])


if __name__ == "__main__":
    unittest.main()
