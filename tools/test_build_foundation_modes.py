# SPDX-License-Identifier: AGPL-3.0-only
"""build_foundation refuses a release whose EXECUTABLES differs from the git modes of the built commit."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
ENV = dict(os.environ, GIT_AUTHOR_NAME="test", GIT_AUTHOR_EMAIL="test@nexus.test",
           GIT_COMMITTER_NAME="test", GIT_COMMITTER_EMAIL="test@nexus.test")


class BuildFoundationModesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.repo = Path(cls.temp.name) / "repo"
        subprocess.check_call(["git", "clone", "-q", "--no-hardlinks", "--no-checkout", str(ROOT), str(cls.repo)])
        head = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"]).decode().strip()
        subprocess.check_call(["git", "-C", str(cls.repo), "checkout", "-q", "--detach", head])
        cls.base = head

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def build_with_mode(self, name, flag):
        subprocess.check_call(["git", "-C", str(self.repo), "reset", "-q", "--hard", self.base])
        if name:
            subprocess.check_call(["git", "-C", str(self.repo), "update-index", "--chmod=" + flag, "foundation/" + name])
            subprocess.check_call(["git", "-C", str(self.repo), "commit", "-q", "-m", "mode " + flag + " " + name], env=ENV)
        out = Path(self.temp.name) / ("out-%s%s.zip" % (name or "base", flag))
        out.unlink(missing_ok=True)
        return subprocess.run([sys.executable, "-B", str(self.repo / "tools" / "build_foundation.py"), str(out),
                               "--revision", "HEAD"], cwd=self.repo, capture_output=True, text=True)

    def test_committed_modes_build(self):
        self.assertEqual(self.build_with_mode(None, "").returncode, 0)

    def test_new_executable_missing_from_list_is_refused(self):
        result = self.build_with_mode("README.md", "+x")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("EXECUTABLES differs", result.stderr)

    def test_listed_file_without_git_mode_is_refused(self):
        result = self.build_with_mode("instalovat.sh", "-x")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("EXECUTABLES differs", result.stderr)


if __name__ == "__main__":
    unittest.main()
