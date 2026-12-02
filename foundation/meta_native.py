# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Install and identify Meta's native agent. This module has no model or login route."""
import hashlib
import os
from pathlib import Path
import platform
import stat
import subprocess
import tempfile

VERSION = "1.4.25-R9361.1"
SIZE = 468724056
SHA256 = "c1b728fb9732503c5e1869e3ad2f2c9bdb5b2638fb4cf398d6e2c46aa6d8f94a"
URL = ("https://lookaside.facebook.com/lookaside/muse/download/"
       f"?channel=muse&version={VERSION}&file=muse-x86-linux")
BINARY = Path("/opt/redimo-nexus/providers") / f"muse-{VERSION}"


def _verified(file):
    digest = hashlib.sha256()
    size = 0
    while block := file.read(1024 * 1024):
        size += len(block)
        if size > SIZE:
            return False
        digest.update(block)
    return size == SIZE and digest.hexdigest() == SHA256


def installed():
    """Explicit local integrity check. Do not run during UI polling."""
    try:
        fd = os.open(BINARY, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return False
    with os.fdopen(fd, "rb") as file:
        meta = os.fstat(file.fileno())
        return (stat.S_ISREG(meta.st_mode) and meta.st_uid == 0
                and stat.S_IMODE(meta.st_mode) == 0o755 and meta.st_size == SIZE
                and _verified(file))


def install():
    if os.geteuid() != 0 or platform.system() != "Linux" or platform.machine() != "x86_64":
        raise RuntimeError("Vyžaduje sa správca na zariadení Linux x86-64.")
    for directory in reversed(BINARY.parents):
        directory.mkdir(mode=0o755, exist_ok=True)
        meta = directory.lstat()
        if not stat.S_ISDIR(meta.st_mode) or meta.st_uid != 0 or meta.st_mode & 0o022:
            raise RuntimeError("Skontroluj vlastníka a práva cieľového adresára.")
    if BINARY.is_symlink() or BINARY.exists():
        if installed():
            return
        raise RuntimeError("Existujúci súbor nezodpovedá schválenej verzii.")

    with tempfile.NamedTemporaryFile(dir=BINARY.parent, prefix=".muse-") as tmp:
        # curl reads no user configuration and follows no redirects. A total deadline
        # and a minimum sustained rate bound stalls even on slow proxy paths.
        fetch = subprocess.run(
            ["/usr/bin/curl", "-q", "--proto", "=https", "--tlsv1.2", "--fail", "--silent",
             "--connect-timeout", "20", "--max-time", "600", "--speed-limit", "32768",
             "--speed-time", "45", "--max-filesize", str(SIZE), URL],
            env={"PATH": "/usr/bin:/bin", "LANG": "C"}, stdin=subprocess.DEVNULL,
            stdout=tmp, stderr=subprocess.DEVNULL, timeout=610)
        if fetch.returncode:
            raise RuntimeError("Stiahnutie aplikácie Meta zlyhalo. Inštaláciu možno zopakovať.")
        tmp.seek(0)
        if not _verified(tmp):
            raise RuntimeError("Odtlačok aplikácie nesúhlasí s overeným vydaním Meta.")
        os.fchmod(tmp.fileno(), 0o755)
        os.fsync(tmp.fileno())
        try:
            os.link(tmp.name, BINARY)
        except FileExistsError:
            if not installed():
                raise RuntimeError("Súbežne vznikol neoverený cieľový súbor.") from None


if __name__ == "__main__":
    import sys
    if sys.argv[1:] != ["--install"]:
        raise SystemExit("Použitie: meta_native.py --install")
    install()
