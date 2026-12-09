# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Read-only, credential-free check of the bot gateway and its bridge installed from this release.

The pins are not in this file: brana_boti.py, most.py, texty.py and both units must match the SHA256SUMS of the
release this module belongs to, so every release brings its own. Two layouts are accepted:
- managed (install-brana-botov.sh): /opt/redimo-nexus-brana-boti/<name> -> aktivna/<name>, aktivna -> r-<12 hex>;
- manual: a root-owned regular file at the fixed path.
Verified means: the files and units match, both services run as redimo-nexus-brana from the current unit files, each
main process started after the files it runs were written (the effective version), and the gateway has a public
https address. Without a public address the gateway is off by design, so Grok Bots stay behind
external_gateway_required.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
from urllib.parse import urlsplit

BASE = Path("/opt/redimo-nexus-brana-boti")
SYSTEMD = Path("/etc/systemd/system")
CGROUP = Path("/sys/fs/cgroup/system.slice")
ENV = Path("/etc/redimo-nexus-brana-boti/brana.env")
SUMS = Path(__file__).resolve().with_name("SHA256SUMS")
FILES = ("brana_boti.py", "most.py", "texty.py")
UNITS = ("redimo-nexus-most.service", "redimo-nexus-brana-boti.service")
REVISION = re.compile(r"r-[0-9a-f]{12}")
PLACEHOLDERS = ("brana.example.org", "example.org", "localhost", "127.0.0.1", "::1")


def _owned(path, limit=1024 * 1024):
    for parent in path.parents:
        s = parent.lstat()
        if not stat.S_ISDIR(s.st_mode) or s.st_uid or s.st_mode & 0o022:
            raise ValueError("untrusted path")
    s = path.lstat()
    if not stat.S_ISREG(s.st_mode) or s.st_uid or s.st_mode & 0o022 or not 0 < s.st_size <= limit:
        raise ValueError("untrusted file")
    return (s.st_dev, s.st_ino, s.st_size, s.st_ctime_ns)


def _resolve(name):
    """(real file, ctime of the switch that made it active or 0) for a fixed path."""
    fixed = BASE / name
    s = fixed.lstat()
    if stat.S_ISREG(s.st_mode):
        return fixed, 0
    if not stat.S_ISLNK(s.st_mode) or os.readlink(fixed) != "aktivna/" + name:
        raise ValueError("foreign fixed path")
    active = BASE / "aktivna"
    a = active.lstat()
    target = os.readlink(active)
    if not stat.S_ISLNK(a.st_mode) or a.st_uid or not REVISION.fullmatch(target):
        raise ValueError("foreign active revision")
    return BASE / target / name, a.st_ctime_ns


def _pins():
    _owned(SUMS)
    pins = {}
    for line in SUMS.read_text(encoding="ascii").splitlines():
        digest, _, name = line.partition("  ")
        if name in FILES + UNITS and re.fullmatch(r"[0-9a-f]{64}", digest):
            pins[name] = digest
    if set(pins) != set(FILES + UNITS):
        raise ValueError("release without gateway pins")
    return pins


def _members(unit):
    # cgroup v2 is part of the supported Ubuntu target. Never read proc cmdline/environ.
    with (CGROUP / unit / "cgroup.procs").open("rb") as f:
        data = f.read(1025)
    if len(data) > 1024:
        raise ValueError("unexpected process count")
    ids = sorted(set(map(int, data.split())))
    if not 0 < len(ids) <= 16 or min(ids) <= 1:
        raise ValueError("no process")
    return [(pid, _started(pid)) for pid in ids]


def _started(pid):
    """Start of a process in clock ticks since boot (field 22 of /proc/<pid>/stat)."""
    return int(Path("/proc", str(pid), "stat").read_bytes().rsplit(b")", 1)[1].split()[19])


def _env_meta():
    s = ENV.lstat()
    if not stat.S_ISREG(s.st_mode) or s.st_uid or s.st_mode & 0o022:
        raise ValueError("untrusted settings")
    return (s.st_dev, s.st_ino, s.st_size, s.st_ctime_ns)


def generation():
    try:
        # Fixed small metadata only. No systemctl, source hashes or file contents on a portal GET.
        files = []
        for name in FILES:
            real, switched = _resolve(name)
            files.append([_owned(real), switched])
        units = [_owned(SYSTEMD / unit, 65536) for unit in UNITS]
        return hashlib.sha256(json.dumps([files, units, _env_meta(), [_members(u) for u in UNITS]]).encode("ascii")).hexdigest()
    except (OSError, ValueError, IndexError):
        return None


def service_state(unit):
    properties = ("LoadState", "ActiveState", "SubState", "MainPID", "User", "FragmentPath", "NeedDaemonReload", "DropInPaths")
    done = subprocess.run(["/usr/bin/systemctl", "--system", "show", unit, *("--property=" + p for p in properties)],
                          cwd="/", env={"PATH": "/usr/bin:/bin", "LANG": "C"}, stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=5, check=False)
    if done.returncode:
        return {}
    return dict(line.split("=", 1) for line in done.stdout.decode("utf-8").splitlines() if "=" in line)


def public_address():
    """The gateway's public https origin from its settings, or None (no secret lives in this file)."""
    _env_meta()
    url = None
    for line in ENV.read_text(encoding="utf-8").splitlines():
        if line.startswith("NEXUS_BRANA_URL="):
            url = line.split("=", 1)[1].strip().strip("'\"")
    if not url:
        return None
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if (parts.scheme != "https" or not host or "." not in host or host in PLACEHOLDERS or parts.path not in ("", "/")
            or parts.query or parts.fragment or parts.username or parts.password):
        return None
    return url.rstrip("/")


def _boot_ticks():
    for line in Path("/proc/stat").read_text(encoding="ascii").splitlines():
        if line.startswith("btime "):
            return int(line.split()[1]), os.sysconf("SC_CLK_TCK")
    raise ValueError("no boot time")


def verified():
    try:
        before = generation()
        if not before:
            return False
        pins = _pins()
        newest = 0
        for name in FILES:
            real, switched = _resolve(name)
            if hashlib.sha256(real.read_bytes()).hexdigest() != pins[name]:
                return False
            newest = max(newest, real.lstat().st_ctime_ns, switched)
        for unit in UNITS:
            if hashlib.sha256((SYSTEMD / unit).read_bytes()).hexdigest() != pins[unit]:
                return False
        if not public_address():
            return False
        btime, hz = _boot_ticks()
        for unit in UNITS:
            s = service_state(unit)
            members = dict(_members(unit))
            main = int(s.get("MainPID", "0"))
            if not (s.get("LoadState") == "loaded" and s.get("ActiveState") == "active" and
                    s.get("SubState") == "running" and s.get("User") == "redimo-nexus-brana" and
                    s.get("FragmentPath") == str(SYSTEMD / unit) and s.get("NeedDaemonReload") == "no" and
                    s.get("DropInPaths") == "" and main in members):
                return False
            # The effective version: the main process started after the files it runs were written or switched.
            if (btime + members[main] / hz) * 1e9 < newest - 1e9:
                return False
        return generation() == before
    except (OSError, IndexError, ValueError, KeyError, subprocess.SubprocessError):
        return False
