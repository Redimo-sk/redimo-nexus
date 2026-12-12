# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""An upgrade keeps the git modes of the release ZIP, so /source stays byte-identical to the build."""
import hashlib
import io
from pathlib import Path
import stat
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "foundation"))
import nexus_upgrade as up
from distribution_archive import distribution_bytes, installed_distribution


def release(executable=("run.sh",)):
    files = {"run.sh": b"#!/bin/sh\n", "README": b"text"}
    files["SHA256SUMS"] = "".join(hashlib.sha256(data).hexdigest() + "  " + name + "\n"
                                  for name, data in sorted(files.items())).encode()
    return files, distribution_bytes(files, executable)




class UpgradeModes(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.dir.chmod(0o755)

    def archive(self, data):
        path = self.dir / "release.zip"
        path.write_bytes(data)
        return path

    def test_archive_remembers_executable_names(self):
        files, data = release()
        read, rev = up.read_archive(self.archive(data))
        self.assertEqual(read.executable, frozenset({"run.sh"}))
        self.assertEqual(dict(read), files)

    def test_other_modes_are_refused(self):
        files, _ = release()
        for mode in (0o100664, 0o100775, 0o100600, 0o120777):
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as bundle:
                for name in sorted(files):
                    entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                    entry.create_system = 3
                    entry.external_attr = (mode if name == "run.sh" else 0o100644) << 16
                    bundle.writestr(entry, files[name])
            with self.subTest(mode=oct(mode)), self.assertRaises(up.Refused):
                up.read_archive(self.archive(buffer.getvalue()))

    def test_staged_release_serves_the_same_zip(self):
        files, data = release()
        read, rev = up.read_archive(self.archive(data))
        base = self.dir / "base"
        (base / "releases").mkdir(parents=True, mode=0o755)
        node = up.Node.__new__(up.Node)
        node.base = base
        node.stage(read, rev)
        target = base / "releases" / rev
        self.assertEqual(stat.S_IMODE((target / "run.sh").stat().st_mode), 0o755)
        self.assertEqual(stat.S_IMODE((target / "README").stat().st_mode), 0o644)
        self.assertEqual(installed_distribution(target), data)

    def test_plain_dict_keeps_the_old_0644_staging(self):
        files, _ = release()
        rev = up.digest(files["SHA256SUMS"])
        base = self.dir / "old"
        (base / "releases").mkdir(parents=True, mode=0o755)
        node = up.Node.__new__(up.Node)
        node.base = base
        node.stage(dict(files), rev)
        self.assertEqual(stat.S_IMODE((base / "releases" / rev / "run.sh").stat().st_mode), 0o644)


if __name__ == "__main__":
    unittest.main()
