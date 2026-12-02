# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Verify the Studio library inside the committed installer without network access."""
import hashlib
import json
import re

MANIFEST = "redimo-studio.lock.json"

def verify_studio_library(files):
    lock = json.loads(files[MANIFEST])
    if lock["schema"] != 1 or lock["library"] != "redimo-studio":
        raise ValueError("Unexpected Studio library")
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?", lock["version"]):
        raise ValueError("Invalid Studio version")
    if not re.fullmatch(r"[0-9a-f]{40}", lock["revision"]):
        raise ValueError("Invalid Studio source revision")
    entries = lock["files"]
    if not entries or not {"site-light.js", "odlesk-ovladania.css", "ziva-hudba.js"} <= entries.keys():
        raise ValueError("Incomplete Studio library")
    for name, digest in entries.items():
        if not re.fullmatch(r"[a-zA-Z0-9_-]+\.(?:js|css|webp|svg|woff2)", name):
            raise ValueError("Invalid Studio asset name")
        if name not in files or hashlib.sha256(files[name]).hexdigest() != digest:
            raise ValueError("Missing or modified Studio asset: " + name)
    return lock["version"], lock["revision"]
