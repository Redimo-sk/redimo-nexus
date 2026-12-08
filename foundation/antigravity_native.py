# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Prepare and verify the unmodified official client. Never run vendor code as root."""
import ctypes
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile

PIN = json.loads(Path(__file__).with_name("antigravity-package.json").read_text(encoding="utf-8"))
BIN = Path(PIN["install_path"])
CACHE = Path(PIN["offline_cache"])

def require(condition):
    if not condition:
        raise ValueError("invalid_antigravity_installation")

def trusted(path, directory):
    s = path.lstat()
    require((stat.S_ISDIR if directory else stat.S_ISREG)(s.st_mode)
            and s.st_uid == 0 and not s.st_mode & 0o6022)

def trusted_parents(path):
    for p in path.parents:
        trusted(p, True)

def installed():
    try:
        trusted_parents(BIN)
        trusted(BIN, False)
        require(stat.S_IMODE(BIN.stat().st_mode) == 0o555 and BIN.stat().st_size == PIN["elf_bytes"])
        with BIN.open("rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest() == PIN["elf_sha256"]
    except (OSError, ValueError):
        return False

def unpack(source, out):
    with source.open("rb") as f:
        require(os.fstat(f.fileno()).st_size == PIN["archive_bytes"])
        require(hashlib.file_digest(f,"sha512").hexdigest() == PIN["archive_sha512"])
        f.seek(0)
        with tarfile.open(fileobj=f, mode="r:gz") as t:
            members=t.getmembers()
            require(len(members)==1 and members[0].isreg() and members[0].name==PIN["member"]
                    and members[0].size==PIN["elf_bytes"])
            with t.extractfile(members[0]) as src, out.open("xb") as dst:
                shutil.copyfileobj(src,dst)
    with out.open("rb") as f:
        require(hashlib.file_digest(f,"sha256").hexdigest()==PIN["elf_sha256"])
    out.chmod(0o555)

def install():
    require(os.geteuid()==0 and os.uname().sysname=="Linux" and os.uname().machine=="x86_64")
    target=BIN.parent
    trusted_parents(target)
    lock=os.open(target.parent, os.O_RDONLY|os.O_DIRECTORY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if os.path.lexists(target):
            require(installed())
            return
        with tempfile.TemporaryDirectory(prefix=".antigravity-", dir=target.parent) as tmp:
            work=Path(tmp)
            if os.path.lexists(CACHE):
                trusted_parents(CACHE)
                trusted(CACHE,False)
                source=CACHE
            else:
                source=work/"archive"
                subprocess.run(["/usr/bin/curl","-q","--proto","=https","--fail","--silent",
                                "--show-error","--connect-timeout","20","--max-time","300",
                                "--max-filesize",str(PIN["archive_bytes"]),"--output",str(source),PIN["url"]],
                               stdin=subprocess.DEVNULL,check=True)
            package=work/"package"
            package.mkdir(mode=0o700)
            unpack(source, package/"agy")
            package.chmod(0o755)
            # Atomic publication without replacing even an empty or raced-in existing directory.
            libc=ctypes.CDLL(None,use_errno=True)
            if libc.renameat2(-100,os.fsencode(package),-100,os.fsencode(target),1):
                raise OSError(ctypes.get_errno(),"publish refused")
    finally:
        os.close(lock)
    require(installed())

if __name__=="__main__":
    if sys.argv[1:]==["--check-installed"]:
        sys.exit(0 if installed() else 1)
    if sys.argv[1:]!=["--install"]:
        sys.exit(2)
    try:
        install()
    except (OSError,ValueError,tarfile.TarError,subprocess.SubprocessError):
        sys.exit("antigravity_install_refused")
