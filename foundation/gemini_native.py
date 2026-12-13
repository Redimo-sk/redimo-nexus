# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Verify the official Gemini CLI for use in a personal terminal.

Gemini CLI ships each release as gemini-cli-bundle.zip (an entry gemini.js plus its chunks and
data). The installer checks the zip against SHA256 and unpacks it to ROOT/cli; installed()
checks every unpacked file against TREE_SHA256, a digest of the sorted list of
"<relative path>\\0<file SHA-256>\\n" lines, so a changed, added or removed file is detected.
"""
from functools import lru_cache
import hashlib
import os
from pathlib import Path
import re
import stat

VERSION = "0.72.1"
# gemini-cli-bundle.zip of release v0.72.1, as published by GitHub for the release asset.
SHA256 = "e63faaa417d43660f58202e9c298ad86c25bb221e38fbb90f208e1dedb131361"
# tree_digest() of that zip unpacked; recompute with --tree-digest <dir> when changing VERSION.
TREE_SHA256 = "541ea336c4e1dfed65ac911b6be6b07e71926b0334748b4886ba68c986ac261b"
ROOT = Path("/opt/redimo-nexus/providers/gemini-cli")
ENTRY = Path("cli") / "gemini.js"
# Same Node.js 24.23.0 Linux x64 binary as DeepSeek Harness.
NODE_SHA256 = "20cde0b1c49e2e26eb1807a4db216f18b015dd4c94e7a04fcab6b1bbaed35ec7"


def pinned():
    return bool(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", VERSION)
                and all(re.fullmatch(r"[0-9a-f]{64}", value) for value in (SHA256, TREE_SHA256)))


@lru_cache(maxsize=4096)
def _digest(path, device, inode, ctime):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _trusted(info, kind):
    return kind(info.st_mode) and not info.st_uid and not info.st_mode & 0o022


def tree_digest(top: Path, *, require_root: bool = True) -> str | None:
    """Digest of all regular files below `top`; None for a link, a special file or (with
    require_root) anything not owned by root or writable by group or others."""
    lines = []
    for directory, subdirs, files in os.walk(top):
        subdirs.sort()
        here = Path(directory)
        info = here.lstat()
        if not stat.S_ISDIR(info.st_mode) or (require_root and not _trusted(info, stat.S_ISDIR)):
            return None
        for name in subdirs:
            if stat.S_ISLNK((here / name).lstat().st_mode):
                return None
        for name in files:
            path = here / name
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or (require_root and not _trusted(info, stat.S_ISREG)):
                return None
            digest = _digest(path, info.st_dev, info.st_ino, info.st_ctime_ns)
            lines.append(f"{path.relative_to(top).as_posix()}\0{digest}\n")
    return hashlib.sha256("".join(sorted(lines)).encode()).hexdigest()


def _verified_cli():
    if not pinned():
        return False
    try:
        for directory in (ROOT, *ROOT.parents):
            if not _trusted(directory.lstat(), stat.S_ISDIR):
                return False
        node = ROOT / "node"
        info = node.lstat()
        if not _trusted(info, stat.S_ISREG) or _digest(node, info.st_dev, info.st_ino, info.st_ctime_ns) != NODE_SHA256:
            return False
        if tree_digest(ROOT / "cli") != TREE_SHA256 or not (ROOT / ENTRY).is_file():
            return False
        return os.access(node, os.X_OK)
    except OSError:
        return False


# Gemini reads system defaults before the user's own privacy preferences.
# Keep this setting scoped to our command, outside both HOME and the pinned tree.
DEFAULTS = ROOT / "system-defaults.json"
DEFAULT_BYTES = b'{"privacy":{"usageStatisticsEnabled":false}}\n'


def _valid_defaults():
    try:
        info = DEFAULTS.lstat()
        return (_trusted(info, stat.S_ISREG) and info.st_nlink == 1
                and stat.S_IMODE(info.st_mode) == 0o644 and info.st_size == len(DEFAULT_BYTES)
                and DEFAULTS.read_bytes() == DEFAULT_BYTES)
    except OSError:
        return False


def installed():
    return _verified_cli() and _valid_defaults()


def ensure_defaults():
    """Initialize a pinned installation without overwriting existing files."""
    import tempfile

    if os.geteuid() != 0 or not _verified_cli():
        return False
    if not os.path.lexists(DEFAULTS):
        with tempfile.NamedTemporaryFile(dir=ROOT) as temp:
            temp.write(DEFAULT_BYTES)
            temp.flush()
            os.fchmod(temp.fileno(), 0o644)
            os.fsync(temp.fileno())
            try:
                os.link(temp.name, DEFAULTS)
            except FileExistsError:
                pass
    return _valid_defaults()


if __name__ == "__main__":
    import sys

    if sys.argv[1:2] == ["--tree-digest"] and len(sys.argv) == 3:
        print(tree_digest(Path(sys.argv[2]), require_root=False))
        sys.exit(0)
    if not pinned():
        sys.exit("Fill in the reviewed Gemini CLI version, bundle and tree SHA-256 in gemini_native.py.")
    if sys.argv[1:] == ["--pin"]:
        print(VERSION, SHA256, TREE_SHA256)
    elif sys.argv[1:] == ["--ensure-defaults"]:
        sys.exit(0 if ensure_defaults() else 1)
    elif sys.argv[1:] == ["--check-installed"]:
        sys.exit(0 if installed() else 1)
    else:
        sys.exit(2)
