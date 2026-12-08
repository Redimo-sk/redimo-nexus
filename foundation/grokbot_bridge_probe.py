# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Read-only, credential-free check of the reviewed local K7 bridge (aa5e81df)."""
import hashlib
import json
from pathlib import Path
import stat
import subprocess

UNIT = "redimo-nexus-most.service"
SERVICE = Path("/etc/systemd/system") / UNIT
SCRIPT = Path("/opt/redimo-nexus-brana-boti/most.py")
PROCS = Path("/sys/fs/cgroup/system.slice") / UNIT / "cgroup.procs"
UNIT_SHA256 = "ec54d80f1b575e7e35570c4c2c26e5e84f724fcf963de4d61fb337498f04076d"
SCRIPT_SHA256 = "a1f7fe1f6fbf682d6df95f7def29cd706a64ef7b460bb22e516cf52a941d47d1"


def _owned(path):
    for parent in path.parents:
        s = parent.lstat()
        if not stat.S_ISDIR(s.st_mode) or s.st_uid or s.st_mode & 0o022:
            raise ValueError("untrusted path")
    s = path.lstat()
    if not stat.S_ISREG(s.st_mode) or s.st_uid or s.st_mode & 0o022 or not 0 < s.st_size <= 1024*1024:
        raise ValueError("untrusted file")
    return (s.st_dev, s.st_ino, s.st_size, s.st_ctime_ns)


def _members():
    # cgroup v2 is part of the supported Ubuntu target. Never read proc cmdline/environ.
    with PROCS.open("rb") as f:
        data = f.read(1025)
    if len(data) > 1024:
        raise ValueError("unexpected process count")
    ids = sorted(set(map(int,data.split())))
    if not 0 < len(ids) <= 16 or min(ids) <= 1:
        raise ValueError("no bridge process")
    return [(pid,Path("/proc",str(pid),"stat").read_bytes().rsplit(b")",1)[1].split()[19].decode("ascii")) for pid in ids]


def generation():
    try:
        # Fixed small metadata only. No systemctl or source hashes on a portal GET.
        return hashlib.sha256(json.dumps([_owned(SCRIPT),_owned(SERVICE),_members()]).encode("ascii")).hexdigest()
    except (OSError,ValueError,IndexError):
        return None


def service_state():
    properties = ("LoadState","ActiveState","SubState","MainPID","User","FragmentPath","NeedDaemonReload","DropInPaths")
    done = subprocess.run(["/usr/bin/systemctl","--system","show",UNIT,*("--property="+p for p in properties)],
                          cwd="/", env={"PATH":"/usr/bin:/bin","LANG":"C"}, stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=5, check=False)
    if done.returncode:
        return {}
    return dict(line.split("=",1) for line in done.stdout.decode("utf-8").splitlines() if "=" in line)


def verified():
    try:
        before = generation()
        if not before:
            return False
        for path, digest in ((SCRIPT,SCRIPT_SHA256),(SERVICE,UNIT_SHA256)):
            if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                return False
        s = service_state()
        return (s.get("LoadState") == "loaded" and s.get("ActiveState") == "active" and
                s.get("SubState") == "running" and s.get("User") == "redimo-nexus-brana" and
                s.get("FragmentPath") == str(SERVICE) and s.get("NeedDaemonReload") == "no" and
                s.get("DropInPaths") == "" and int(s.get("MainPID","0")) in {p for p,_ in _members()} and
                generation() == before)
    except (OSError,IndexError,ValueError,subprocess.SubprocessError):
        return False
