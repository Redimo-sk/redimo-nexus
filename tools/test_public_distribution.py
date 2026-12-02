# SPDX-License-Identifier: AGPL-3.0-only
import hashlib
import io
from pathlib import Path
import tempfile
import unittest
import zipfile

from check_distribution import distribution_bytes, verify_archive
from check_public import load_deny
from distribution_archive import installed_distribution


class PublicDistributionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.inventory = Path(temp.name) / "inventory.txt"
        self.files = {"START.html": b"Welcome", "cover.webp": b"reviewed art"}
        approved = hashlib.sha256(self.files["cover.webp"]).hexdigest()
        self.inventory.write_text("SHA256SUMS\nSTART.html\ncover.webp " + approved + "\n")

    def build(self):
        files = self.files.copy()
        files["SHA256SUMS"] = "".join(hashlib.sha256(data).hexdigest() + "  " + name + "\n"
                                      for name, data in sorted(files.items())).encode()
        return distribution_bytes(files)

    def verify(self, archive=None, deny=()):
        return verify_archive(io.BytesIO(self.build() if archive is None else archive),
                              deny=deny, inventory=self.inventory)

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
