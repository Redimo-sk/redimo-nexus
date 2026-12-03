#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Build a reproducible installation ZIP from a committed foundation tree."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import tarfile

from studio_library import verify_studio_library
from check_distribution import archive_exact, distribution_bytes, verify_archive
from check_public import PIN_FILES, load_deny, parse_exact, read_pin


ROOT = Path(__file__).resolve().parents[1]


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args])


def build(revision, deny, pin):
    if not deny:
        raise ValueError("A release needs the private deny list (--deny-file)")
    commit =git("rev-parse", "--verify", "--end-of-options", revision + "^{commit}").decode().strip()
    # Archive the committed LF bytes even when building from a Windows checkout.
    tree = git("-c", "core.autocrlf=false", "archive", "--format=tar", commit + ":foundation")
    files = {}
    with tarfile.open(fileobj=io.BytesIO(tree)) as archive:
        for item in archive:
            if not item.isfile() or not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9._-]*", item.name):
                raise ValueError(f"Unexpected installer entry: {item.name}")
            files[item.name] = archive.extractfile(item).read()
    manifest = files["SHA256SUMS"].decode("ascii").splitlines()
    actual = {name: hashlib.sha256(data).hexdigest() for name, data in files.items() if name != "SHA256SUMS"}
    expected = {}
    for line in manifest:
        digest, name = line.split(maxsplit=1)
        if name in expected:
            raise ValueError("Duplicate manifest entry")
        expected[name] = digest
    if expected != actual:
        raise ValueError("Committed installer manifest does not match the files")
    if git("ls-tree", "--name-only", commit, "--", "tools/render_m1_register.py"):
        from render_m1_register import BASELINE, render as render_register

        if files[BASELINE] != render_register(lambda path: git("show", commit + ":" + path)):
            raise ValueError("Installer register differs from M1 sources. Run tools/render_m1_register.py.")
    verify_studio_library(files)
    if "RedimoStudioWindow.ps1" in files:
        native_pin = json.loads(git("show", commit + ":tools/redimo-studio-windows.lock.json"))
        native_files = {name: actual.get(name) for name in ("RedimoStudioWindow.ps1", "RedimoStudio.ico")}
        if native_pin["files"] != native_files:
            raise ValueError("Windows controls differ from the pinned Redimo Studio component")
    if "START.html" in files:
        from render_start import render
        if any(files.get(name) != page for name, page in render(files).items()):
            raise ValueError("Offline guides differ from their source. Run tools/render_start.py.")
    if "guide-controls.js" in files:
        from render_guide_controls import render_controls, source_index
        if files["guide-controls.js"] != render_controls(files) or files["guide-source.html"] != source_index(files):
            raise ValueError("Shared header controls or source guide are stale")
    if "guide-scene-offline.js" in files:
        from build_guide_scene import build as build_scene
        if files["guide-scene-offline.js"] != build_scene(files):
            raise ValueError("Offline scene differs from its Studio assets")
    result = distribution_bytes(files)
    # The inventory and the reviewed allow list come from the commit, so the commit alone cannot vouch for
    # them: their digests must equal the release pin the release owner keeps outside the public tree.
    # A commit without an inventory or an allow list is not releasable.
    reviewed = {}
    for key, rel in PIN_FILES:
        if not git("ls-tree", "--name-only", commit, "--", rel):
            raise ValueError(f"The commit has no {rel}; it cannot be released")
        reviewed[key] = git("show", commit + ":" + rel)
        if hashlib.sha256(reviewed[key]).hexdigest() != pin[key]:
            raise ValueError(f"{rel} differs from the release pin")
    allow = {}
    for line in reviewed["allow"].decode("utf-8").splitlines():
        if line.strip() and not line.startswith("#") and not line.startswith("file "):
            digest, _, where = line.strip().partition(" ")
            allow[digest] = where
    exact = archive_exact(parse_exact(reviewed["allow"].decode("utf-8")))
    verify_archive(io.BytesIO(result), deny, reviewed["inventory"].decode("ascii"), allow=allow, exact=exact)
    return commit, result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--revision", default="HEAD")
    parser.add_argument("--deny-file", type=Path, action="append", required=True,
                        help="Private term list used for release review, kept outside the public tree")
    parser.add_argument("--pin", type=Path, required=True,
                        help="Release pin kept outside the public tree: 'inventory', 'allow' and 'binaries' with their sha256")
    args = parser.parse_args()
    commit, data = build(args.revision, load_deny(args.deny_file), read_pin(args.pin))
    with args.output.open("xb") as target:
        target.write(data)
    print(f"{commit}  {hashlib.sha256(data).hexdigest()}  {args.output}")
