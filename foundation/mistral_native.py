# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Integrity inspection only. Vibe 3.2.0 advertised tools in the restricted profile."""
import functools
import hashlib
import os
from pathlib import Path
import stat

ROOT = Path("/opt/redimo-nexus/providers/mistral-vibe-3.2.0")
BINARY = ROOT / "bin/vibe"
NATIVE = ROOT / "lib/python3.12/site-packages/vibe/_bin/vibe-rs"
DIGEST = "e62e7e397ef2e83196a155644d0130f07658884ade2f971975de0b69d7dda635"


@functools.lru_cache(maxsize=4)
def _digest(device, inode, size, ctime):
    fd = os.open(NATIVE, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as file:
        st = os.fstat(file.fileno())
        if (st.st_dev, st.st_ino, st.st_size, st.st_ctime_ns) != (device, inode, size, ctime):
            return None
        return hashlib.file_digest(file, "sha256").hexdigest()


def installed():
    """Explicit local validation of the root-owned upstream executable."""
    try:
        for directory in NATIVE.parents:
            info = directory.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
                return False
        for path in (BINARY, NATIVE):
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
                return False
        return _digest(info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns) == DIGEST
    except OSError:
        return False


def available():
    """No executable first-task route until the effective outbound toolset is empty."""
    return False
