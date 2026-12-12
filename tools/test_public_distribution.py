# SPDX-License-Identifier: AGPL-3.0-only
import hashlib
import io
from pathlib import Path
import tempfile
import unittest
import zipfile

from check_distribution import distribution_bytes, verify_archive
from check_public import load_deny
from distribution_archive import archive_executables, installed_distribution


class PublicDistributionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.inventory = Path(temp.name) / "inventory.txt"
        self.files = {"START.html": b"Welcome", "cover.webp": b"reviewed art"}
        self.executable = set()
        approved = hashlib.sha256(self.files["cover.webp"]).hexdigest()
        self.inventory.write_text("SHA256SUMS\nSTART.html\ncover.webp " + approved + "\n")

    def build(self):
        files = self.files.copy()
        files["SHA256SUMS"] = "".join(hashlib.sha256(data).hexdigest() + "  " + name + "\n"
                                      for name, data in sorted(files.items())).encode()
        return distribution_bytes(files, self.executable)

    def verify(self, archive=None, deny=(), executable=None):
        return verify_archive(io.BytesIO(self.build() if archive is None else archive),
                              deny=deny, inventory=self.inventory, executable=executable)

    def add_installer(self):
        self.files["instalovat.sh"] = b"#!/bin/sh\nexit 0\n"
        self.files["EXECUTABLES"] = b"instalovat.sh\n"
        self.executable = {"instalovat.sh"}
        self.inventory.write_text(self.inventory.read_text() + "instalovat.sh\nEXECUTABLES\n")

    def modes(self, archive):
        with zipfile.ZipFile(io.BytesIO(archive)) as opened:
            return {entry.filename: entry.external_attr >> 16 for entry in opened.infolist()}

    def repack(self, archive, changed):
        buffer = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(archive)) as source, zipfile.ZipFile(buffer, "w") as target:
            for entry in source.infolist():
                copy = zipfile.ZipInfo(entry.filename, date_time=entry.date_time)
                copy.create_system = 3
                copy.external_attr = changed.get(entry.filename, entry.external_attr >> 16) << 16
                target.writestr(copy, source.read(entry), compress_type=zipfile.ZIP_STORED)
        return buffer.getvalue()

    def test_git_modes_are_kept(self):
        self.add_installer()
        archive = self.build()
        self.assertEqual(self.modes(archive), {"SHA256SUMS": 0o100644, "START.html": 0o100644, "EXECUTABLES": 0o100644,
                                               "cover.webp": 0o100644, "instalovat.sh": 0o100755})
        self.assertEqual(self.verify(archive, executable={"instalovat.sh"})["entries"], 5)

    def test_lost_executable_mode_is_refused(self):
        self.add_installer()
        with self.assertRaisesRegex(ValueError, "Executable modes"):
            self.verify(self.repack(self.build(), {"instalovat.sh": 0o100644}))

    def test_extra_executable_mode_is_refused(self):
        self.add_installer()
        with self.assertRaisesRegex(ValueError, "Executable modes"):
            self.verify(self.repack(self.build(), {"START.html": 0o100755}))

    def test_list_that_differs_from_the_commit_is_refused(self):
        self.add_installer()
        with self.assertRaisesRegex(ValueError, "committed tree"):
            self.verify(executable=set())

    def test_filesystem_modes_are_refused(self):
        self.add_installer()
        archive = self.repack(self.build(), {name: 0o100664 for name in self.files} | {"instalovat.sh": 0o100775,
                                                                                         "SHA256SUMS": 0o100664})
        with self.assertRaisesRegex(ValueError, "mode"):
            self.verify(archive)
        with zipfile.ZipFile(io.BytesIO(archive)) as opened, self.assertRaises(ValueError):
            archive_executables(opened)

    def test_installed_source_takes_modes_from_the_list_not_the_disk(self):
        self.add_installer()
        release = self.inventory.parent / "release-x"
        release.mkdir()
        original = self.build()
        with zipfile.ZipFile(io.BytesIO(original)) as archive:
            archive.extractall(release)
        for path in release.iterdir():
            path.chmod(0o644)
        self.assertEqual(installed_distribution(release), original)
        (release / "START.html").chmod(0o755)
        self.assertEqual(installed_distribution(release), original)

    def test_exact_package(self):
        self.assertEqual(self.verify(), {"entries": 3, "text_scanned": 2, "media_hashes_verified": 1})

    def test_sidecar_is_rejected_even_with_valid_checksums(self):
        self.files["notes.txt"] = b"unreviewed"
        with self.assertRaises(ValueError):
            self.verify()

    def test_missing_entry(self):
        del self.files["START.html"]
        with self.assertRaises(ValueError):
            self.verify()

    def test_changed_media_with_refreshed_manifest(self):
        self.files["cover.webp"] += b"new metadata"
        with self.assertRaisesRegex(ValueError, "media"):
            self.verify()

    def test_appended_bytes(self):
        with self.assertRaisesRegex(ValueError, "reproducible"):
            self.verify(self.build() + b"hidden extra bytes")

    def test_executable_cannot_be_reviewed_as_media(self):
        executable = b"MZ" + b"x" * 24
        self.files["cover.webp"] = executable
        self.inventory.write_text("SHA256SUMS\nSTART.html\ncover.webp " + hashlib.sha256(executable).hexdigest())
        with self.assertRaisesRegex(ValueError, "executable"):
            self.verify()

    def test_installed_download_has_no_runtime_files_or_timestamps(self):
        release = self.inventory.parent / "release"
        release.mkdir()
        original = self.build()
        with zipfile.ZipFile(io.BytesIO(original)) as archive:
            archive.extractall(release)
        (release / "runtime.txt").write_text("private fixture")
        self.assertEqual(installed_distribution(release), original)
        (release / "START.html").write_text("changed after installation")
        with self.assertRaisesRegex(ValueError, "differs"):
            installed_distribution(release)

    def test_installed_source_rejects_parent_paths(self):
        (self.inventory.parent / "SHA256SUMS").write_text("0" * 64 + "  ../unrelated\n")
        with self.assertRaisesRegex(ValueError, "entry"):
            installed_distribution(self.inventory.parent)

    def test_private_terms_stay_out_of_error_messages(self):
        deny_path = self.inventory.with_name("deny.txt")
        deny_path.write_text("internal-test-marker\n")
        self.files["START.html"] += b" internal-test-marker"
        with self.assertRaisesRegex(ValueError, "deny-list") as exc:
            self.verify(deny=load_deny([deny_path]))
        self.assertNotIn("internal-test-marker", str(exc.exception))


if __name__ == "__main__":
    unittest.main()
