# SPDX-License-Identifier: AGPL-3.0-only
"""Check the real offline README link, Slovak guide, and source pointer.

Run without arguments for the current committed tree, or pass a built ZIP and its revision.
"""
import argparse
import hashlib
import io
import re
import subprocess
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUIDE = "git-github.sk.md"


def source(revision, name):
    return subprocess.check_output(["git", "-C", str(ROOT), "show", f"{revision}:{name}"])


def has_link(text, target):
    return re.search(r"\[[^]\n]+\]\(" + re.escape(target) + r"\)", text) is not None


def verify(archive, revision):
    with zipfile.ZipFile(archive) as release:
        if release.namelist().count(GUIDE) != 1:
            raise ValueError("Installer must contain exactly one copy of the Slovak Git guide")
        if not has_link(release.read("README.md").decode("utf-8"), GUIDE):
            raise ValueError("Installer README must link to the local Git guide")
        guide = release.read(GUIDE)
        if guide != source(revision, f"foundation/{GUIDE}"):
            raise ValueError("Installed Git guide must match the committed source")
        if not all(term in guide.decode("utf-8") for term in ("GitHub App", "Prvý commit", "approved_mirror")):
            raise ValueError("The installed guide must cover local Git and configuring GitHub App")
        sums = release.read("SHA256SUMS").decode("ascii").splitlines()
        if f"{hashlib.sha256(guide).hexdigest()}  {GUIDE}" not in sums:
            raise ValueError("Missing or incorrect SHA-256 for the installed guide")
    if not has_link(source(revision, f"docs/{GUIDE}").decode("utf-8"), f"../foundation/{GUIDE}"):
        raise ValueError("The original documentation path must lead to the maintained guide")


class PackagedGitGuideTest(unittest.TestCase):
    def test_committed_installer(self):
        from build_foundation import build
        commit, package = build("HEAD")
        verify(io.BytesIO(package), commit)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", nargs="?", type=Path)
    parser.add_argument("--revision", default="HEAD")
    args = parser.parse_args()
    if args.archive is None:
        unittest.main(argv=[__file__])
    else:
        verify(args.archive, args.revision)
        print("PASS: packaged README, Slovak Git/GitHub App guide, SHA-256 and source pointer")
