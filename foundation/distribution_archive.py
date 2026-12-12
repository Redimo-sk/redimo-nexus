# SPDX-License-Identifier: AGPL-3.0-only
"""Reproduce the public release without embedding any filesystem metadata."""
import hashlib
import io
from pathlib import Path
import re
import zipfile


FILE_MODE = 0o100644
EXECUTABLE_MODE = 0o100755


def distribution_bytes(files, executable=()):
    """The only two permission modes are the ones git records: 100755 for the names in
    `executable`, 100644 for every other file. Nothing else from the filesystem is kept."""
    executable = frozenset(executable)
    if not executable <= set(files):
        raise ValueError("Executable entry missing from the release")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in sorted(files):
            entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = (EXECUTABLE_MODE if name in executable else FILE_MODE) << 16
            archive.writestr(entry, files[name], compress_type=zipfile.ZIP_STORED)
    return buffer.getvalue()


def archive_executables(archive):
    """Names marked executable in a release ZIP; any mode other than the two git modes is refused."""
    executable = set()
    for entry in archive.infolist():
        mode = entry.external_attr >> 16
        if mode not in (FILE_MODE, EXECUTABLE_MODE):
            raise ValueError("Unexpected file mode in the release: " + entry.filename)
        if mode == EXECUTABLE_MODE:
            executable.add(entry.filename)
    return executable


def installed_distribution(root: Path):
    manifest = root / "SHA256SUMS"
    if manifest.is_symlink() or not manifest.is_file() or manifest.stat().st_size > 256 * 1024:
        raise ValueError("Invalid release manifest")
    files = {"SHA256SUMS": manifest.read_bytes()}
    executable = set()
    remaining = 32 * 1024 * 1024 - len(files["SHA256SUMS"])
    for line in files["SHA256SUMS"].decode("ascii").splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  ([a-zA-Z0-9_-][a-zA-Z0-9_.-]*)", line)
        if not match or match[2] in files:
            raise ValueError("Invalid release entry")
        path = root / match[2]
        if path.is_symlink() or not path.is_file() or path.stat().st_size > remaining:
            raise ValueError("Invalid release file")
        data = path.read_bytes()
        remaining -= len(data)
        if remaining < 0 or hashlib.sha256(data).hexdigest() != match[1]:
            raise ValueError("Release file differs from its manifest")
        files[match[2]] = data
        # The installer keeps the release's own modes; owner execute marks an executable entry.
        if path.stat().st_mode & 0o100:
            executable.add(match[2])
    return distribution_bytes(files, executable)
