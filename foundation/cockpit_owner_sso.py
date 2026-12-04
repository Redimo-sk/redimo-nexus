# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Recognise the local Cockpit login profile that also requires the Nexus owner's Unix password."""
import datetime
import hashlib
from pathlib import Path
import re
import stat
import subprocess

SOURCE = Path(__file__).resolve().parent
PRIVATE = Path("/run/redimo-nexus-cockpit")
UNITS = Path("/etc/systemd/system")
SERVICE = "redimo-nexus-cockpit.service"
SOCKET = "redimo-nexus-cockpit.socket"
# Ubuntu Noble cockpit-ws 314-1 primary PAM service. Unknown policies use normal Nexus login.
STOCK_PAM = "e757f705f8a1911e5417541d07a60537c8082d29172d055c3fcd918523acdf29"
EXTRA = b"\nauth required pam_unix.so use_first_pass\naccount required pam_unix.so\n"
BINDINGS = ("/run/redimo-nexus-cockpit/pam:/etc/pam.d/cockpit:rbind",
            "/run/redimo-nexus-cockpit/config:/etc/cockpit/cockpit.conf:rbind")


def read_config(path):
    for entry in (path, *path.parents):
        info = entry.lstat()
        valid = stat.S_ISREG(info.st_mode) if entry == path else stat.S_ISDIR(info.st_mode)
        if not valid or info.st_uid != 0 or info.st_mode & 0o022:
            raise OSError("untrusted configuration path")
    if path.stat().st_size > 65536:
        raise ValueError("configuration too large")
    return path.read_bytes()


def command(argv):
    return subprocess.check_output(argv, timeout=1.5, stdin=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, text=True,
                                   env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"})


def unit(unit_name):
    fields = ("Id,InvocationID,ActiveState,SubState,NeedDaemonReload,MainPID,FragmentPath,"
              "DropInPaths,InactiveExitTimestamp,BindReadOnlyPaths,Listen,Accept,User")
    output = command(["/usr/bin/systemctl", "show", unit_name, "--timestamp=us+utc",
                      "--property=" + fields])
    values = dict(line.split("=", 1) for line in output.splitlines())
    if (values["Id"] != unit_name or values["ActiveState"] != "active"
            or values["NeedDaemonReload"] != "no" or values["DropInPaths"]
            or values["FragmentPath"] != str(UNITS / unit_name)
            or not re.fullmatch(r"[a-f0-9]{32}", values["InvocationID"])):
        raise ValueError("unexpected systemd unit")
    if read_config(UNITS / unit_name) != read_config(SOURCE / unit_name):
        raise ValueError("unit differs from release")
    return values


def verified_policy(name):
    """Return a short-lived before/after comparison value or decline this optional login mode."""
    try:
        if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,30}", name):
            return None
        service = unit(SERVICE)
        listener = unit(SOCKET)
        if (service["User"] != "cockpit-wsinstance" or service["SubState"] != "running"
                or int(service["MainPID"]) < 2 or set(service["BindReadOnlyPaths"].split()) != set(BINDINGS)
                or listener["Listen"] != "/run/redimo-nexus-cockpit.sock (Stream)"
                or listener["Accept"] != "no" or listener["SubState"] != "running"):
            return None
        stock = read_config(Path("/etc/pam.d/cockpit"))
        private_pam = read_config(PRIVATE / "pam")
        guard = f"requisite pam_succeed_if.so quiet user = {name}\n".encode("ascii")
        if (hashlib.sha256(stock).hexdigest() != STOCK_PAM
                or private_pam != b"#%PAM-1.0\nauth " + guard + b"account " + guard + stock + EXTRA
                or read_config(Path("/etc/pam.d/redimo-nexus-owner"))
                != read_config(SOURCE / "redimo-nexus-owner.pam")):
            return None
        config = read_config(PRIVATE / "config")
        expected = (b"[WebService]\nOrigins=http://localhost\nLoginTo=false\n"
                    b"AllowUnencrypted=true\n\n[Session]\nIdleTimeout=0\n\n")
        if config != expected:
            return None
        # systemd bind mounts the files before exec. Refuse replaced or edited mount
        # sources, including their parent directory, until systemd starts a fresh unit.
        ts = datetime.datetime.strptime(service["InactiveExitTimestamp"], "%a %Y-%m-%d %H:%M:%S.%f UTC")
        epoch = datetime.datetime(1970, 1, 1)
        elapsed = ts - epoch
        start_ns = ((elapsed.days * 86400 + elapsed.seconds) * 1000000 + elapsed.microseconds) * 1000
        if any(f.stat().st_ctime_ns >= start_ns for f in (PRIVATE, PRIVATE / "pam", PRIVATE / "config", UNITS / SERVICE)):
            return None
        return (service["InvocationID"], int(service["MainPID"]), listener["InvocationID"],
                (PRIVATE / "pam").stat().st_ino,
                (PRIVATE / "config").stat().st_ino)
    except (OSError, KeyError, ValueError, UnicodeError, subprocess.SubprocessError):
        return None
