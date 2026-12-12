# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Every path that packs a release gives the git modes: 100755 for listed files, 100644 for the rest."""
import hashlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "foundation"))
from distribution_archive import EXECUTABLES, distribution_bytes, executable_names, installed_distribution


def sums(files):
    return "".join(hashlib.sha256(data).hexdigest() + "  " + name + "\n"
                   for name, data in sorted(files.items()) if name != "SHA256SUMS").encode()


def modes(archive):
    with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
        return {entry.filename: entry.external_attr >> 16 for entry in zipped.infolist()}


class ReleaseModes(unittest.TestCase):
    def files(self, listed=b"run.sh\n"):
        files = {"run.sh": b"#!/bin/sh\n", "README": b"text", EXECUTABLES: listed}
        files["SHA256SUMS"] = sums(files)
        return files

    def test_listed_file_is_executable_and_the_rest_is_not(self):
        got = modes(distribution_bytes(self.files()))
        self.assertEqual(got["run.sh"], 0o100755)
        self.assertEqual({name for name, mode in got.items() if mode != 0o100644}, {"run.sh"})

    def test_release_without_list_keeps_the_old_format(self):
        files = {"run.sh": b"#!/bin/sh\n"}
        files["SHA256SUMS"] = sums(files)
        self.assertEqual(set(modes(distribution_bytes(files)).values()), {0o100644})

    def test_invalid_lists_are_refused(self):
        for listed in (b"missing.sh\n", b"run.sh", b"run.sh\nrun.sh\n", b"run.sh\nREADME\n", b"SHA256SUMS\n",
                       b"EXECUTABLES\n", b"../run.sh\n", b"\n", b"run.sh\n\n"):
            with self.subTest(listed=listed), self.assertRaisesRegex(ValueError, "executable"):
                distribution_bytes(self.files(listed))

    def test_source_route_gives_the_same_bytes_from_a_0644_installation(self):
        files = self.files()
        with tempfile.TemporaryDirectory() as folder:
            for name, data in files.items():
                (Path(folder) / name).write_bytes(data)
                (Path(folder) / name).chmod(0o644)
            served = installed_distribution(Path(folder))
        self.assertEqual(served, distribution_bytes(files))
        self.assertEqual(modes(served)["run.sh"], 0o100755)

    def test_list_matches_the_git_modes_of_this_commit(self):
        out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-s", "foundation"],
                             capture_output=True, text=True, check=True).stdout
        git = sorted(line.split("\t")[1].removeprefix("foundation/") for line in out.splitlines()
                     if line.startswith("100755 "))
        listed = (ROOT / "foundation" / EXECUTABLES).read_bytes()
        self.assertEqual(listed.decode("ascii").splitlines(), git)
        shipped = {path.name: path.read_bytes() for path in (ROOT / "foundation").iterdir() if path.is_file()}
        self.assertEqual(executable_names(shipped), frozenset(git))
        self.assertIn("instalovat.sh", git)


if __name__ == "__main__":
    unittest.main()
