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
from check_distribution import INVENTORY, distribution_bytes, executable_names, verify_archive
from check_public import load_deny


ROOT = Path(__file__).resolve().parents[1]


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args])


def build(revision, deny=()):
    commit = git("rev-parse", "--verify", "--end-of-options", revision + "^{commit}").decode().strip()
    # Archive the committed LF bytes even when building from a Windows checkout.
    tree = git("-c", "core.autocrlf=false", "archive", "--format=tar", commit + ":foundation")
    files = {}
    with tarfile.open(fileobj=io.BytesIO(tree)) as archive:
        for item in archive:
            if not item.isfile() or not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9._-]*", item.name):
                raise ValueError(f"Unexpected installer entry: {item.name}")
            files[item.name] = archive.extractfile(item).read()
    # git records exactly two file modes. The release carries the 100755 names in EXECUTABLES (covered by
    # SHA256SUMS); it must list exactly those of this commit. A commit without the list keeps the old format.
    executable = set()
    for record in git("ls-tree", "-z", commit + ":foundation").split(b"\0"):
        if record:
            meta, name = record.split(b"\t", 1)
            mode = meta.split()[0]
            if mode not in (b"100644", b"100755"):
                raise ValueError(f"Unexpected installer mode: {name.decode()}")
            if mode == b"100755":
                executable.add(name.decode())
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
    if "EXECUTABLES" in files:
        if executable_names(files) != executable:
            raise ValueError("EXECUTABLES differs from the committed file modes")
    else:
        executable = set()
    result = distribution_bytes(files, executable)
    # Older commits predate the public inventory and can contain a subset of its files.
    # Their own committed SHA256SUMS still has to match every byte.
    inventoried = git("ls-tree", "--name-only", commit, "--", "tools/public-foundation-files.txt")
    inventory = git("show", commit + ":tools/public-foundation-files.txt").decode("ascii") if inventoried else INVENTORY
    verify_archive(io.BytesIO(result), deny, inventory, exact_inventory=bool(inventoried), executable=executable)
    return commit, result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--revision", default="HEAD")
    parser.add_argument("--provenance-out", type=Path,
                        help="Also write a manifest-to-commit record for the release manager outside the ZIP")
    parser.add_argument("--deny-file", type=Path, action="append", default=[],
                        help="Private term list used for release review, kept outside the ZIP")
    args = parser.parse_args()
    commit, data = build(args.revision, load_deny(args.deny_file))
    with args.output.open("xb") as target:
        target.write(data)
    if args.provenance_out:
        manifest = hashlib.sha256(git("show", commit + ":foundation/SHA256SUMS")).hexdigest()
        with args.provenance_out.open("x", encoding="ascii") as target:
            target.write(json.dumps({"manifest":manifest, "commit":commit}, sort_keys=True) + "\n")
    print(f"{commit}  {hashlib.sha256(data).hexdigest()}  {args.output}")
