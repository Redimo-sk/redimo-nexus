# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Recognise the local Cockpit login profile that also requires the Nexus owner's Unix password."""
import datetime
import errno
import hashlib
import os
import pwd
import struct
import sys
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


# Linux UAPI linux/posix_acl_xattr.h: uid 0 receives write (connect); the group
# permissions remain empty. stat(2) reports the ACL mask in the group bits.
SOCKET_PATH = Path("/run/redimo-nexus-cockpit.sock")
ACL_XATTR = "system.posix_acl_access"
ACL_ROOT_CONNECT = struct.pack("<I", 2) + b"".join(
    struct.pack("<HHI", tag, permission, identifier) for tag, permission, identifier in (
        (1, 6, 0xffffffff), (2, 2, 0), (4, 0, 0xffffffff), (16, 2, 0xffffffff), (32, 0, 0xffffffff)))


def socket_access(path, uid, *, legacy_ok=False):
    """Match the complete ACL, not just its group mask."""
    info = path.lstat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != uid or info.st_gid != 0 or info.st_nlink != 1:
        return False
    mode = stat.S_IMODE(info.st_mode)
    try:
        acl = os.getxattr(path, ACL_XATTR, follow_symlinks=False)
    except OSError as err:
        if err.errno != errno.ENODATA:
            raise
        return legacy_ok and mode == 0o600
    return mode == 0o620 and acl == ACL_ROOT_CONNECT


def configure_socket():
    """systemd ExecStartPost for the private socket; no selectable destination."""
    uid = pwd.getpwnam("nexus-console").pw_uid
    run = SOCKET_PATH.parent.lstat()
    if os.geteuid() != 0 or uid == 0 or run.st_uid != 0 or not stat.S_ISDIR(run.st_mode) or run.st_mode & 0o022:
        raise OSError("Untrusted socket directory or owner")
    before = SOCKET_PATH.lstat()
    if not socket_access(SOCKET_PATH, uid, legacy_ok=True):
        raise OSError("Unexpected private socket access")
    os.setxattr(SOCKET_PATH, ACL_XATTR, ACL_ROOT_CONNECT, follow_symlinks=False)
    if not os.path.samestat(before, SOCKET_PATH.lstat()) or not socket_access(SOCKET_PATH, uid):
        raise OSError("Socket access not applied")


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


if __name__ == "__main__":
    if sys.argv[1:] == ["--configure-socket"]:
        configure_socket()
    elif sys.argv[1:] == ["--verify-socket"]:
        sys.exit(0 if socket_access(SOCKET_PATH, pwd.getpwnam("nexus-console").pw_uid) else 1)
    else:
        sys.exit(2)
