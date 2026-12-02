#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Build a reproducible installation ZIP from a committed foundation tree."""
import argparse
import hashlib
import io
from pathlib import Path
import re
import subprocess
import tarfile
import zipfile

from studio_library import verify_studio_library


ROOT = Path(__file__).resolve().parents[1]


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args])


def build(revision):
    commit = git("rev-parse", "--verify", "--end-of-options", revision + "^{commit}").decode().strip()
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
    verify_studio_library(files)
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
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for name in sorted(files):
            entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, files[name], compress_type=zipfile.ZIP_STORED)
    return commit, buf.getvalue()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--revision", default="HEAD")
    args = parser.parse_args()
    commit, data = build(args.revision)
    with args.output.open("xb") as target:
        target.write(data)
    print(f"{commit}  {hashlib.sha256(data).hexdigest()}  {args.output}")
