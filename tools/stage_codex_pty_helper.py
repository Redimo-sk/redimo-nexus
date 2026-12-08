# SPDX-License-Identifier: AGPL-3.0-only
"""Resource step for a fenced Nexus release transaction. No standalone root CLI."""
import os
import re
import stat
from pathlib import Path

NAME = "attach-personal-terminal.py"
INSTALLED = Path("/usr/lib/redimo-nexus") / NAME
OLD = "d8ba8a8155a5c9139b0ce988405ad0ffbc915c3a088d073fa9a4687ef9f69667"
NEW = "b48149517cff0b0118b24ac99c3041c1d30007476be6f0dbcd283ba682be5979"

AGY = 'be1ad6d8cfb235d4ef731fec781d44b763ce5be7576ab9486213472e679b2124'
APPROVED_PAIRS = ((OLD, NEW), (NEW, AGY))


def trusted_tree(gate, directory):
    for parent in (*reversed(directory.parents), directory):
        gate.secure(parent, stat.S_ISDIR)
        gate.require(not any(
            x.startswith("system.posix_acl_") for x in os.listxattr(parent, follow_symlinks=False)
        ), "unexpected access rules on helper path")


def check_file(gate, path):
    gate.secure(path, stat.S_ISREG)
    info = path.lstat()
    gate.require(info.st_gid == 0 and stat.S_IMODE(info.st_mode) == 0o644 and info.st_nlink == 1
                 and not os.listxattr(path, follow_symlinks=False), "unexpected helper metadata")
    return path.read_bytes()


def stage(gate, node, previous, candidate, *, rollback=False):
    """Call under the outer release lock with verified release IDs, before reopening admission."""
    gate.require(os.geteuid() == 0 and all(re.fullmatch("[0-9a-f]{64}", r) for r in (previous, candidate)),
                 "verified release pair required")
    trusted_tree(gate, INSTALLED.parent)
    slots = node.base / "releases"
    trusted_tree(gate, slots)
    selected = None
    pins = tuple(gate.check_release(slots / rev, rev).get(NAME) for rev in (previous, candidate))
    gate.require(pins in APPROVED_PAIRS, "release has an unrecognized PTY helper pair")
    for rev, pin in zip((previous, candidate), pins):
        slot = slots / rev
        if rev == (previous if rollback else candidate):
            selected = check_file(gate, slot / NAME)
            gate.require(gate.digest(selected) == pin, "source helper changed")
    for unit in (gate.MAIN, "redimo-nexus-cockpit.socket", "redimo-nexus-cockpit.service"):
        gate.require(node.systemctl("show", "-p", "ActiveState", "--value", unit)[1].strip() == "inactive",
                     "release admission must be closed")
    # Old control services import Python once and keep it resident. Their sockets activate them.
    running = node.systemctl("list-units", "--state=active,activating,deactivating,reloading",
                             "--no-legend", "--plain", "redimo-nexus-pty-control@*.socket",
                             "redimo-nexus-pty-control@*.service")[1]
    gate.require(not running.strip(), "quiesce personal control sockets and services before staging")
    current = check_file(gate, INSTALLED)
    gate.require(gate.digest(current) in pins, "unrecognized installed PTY helper")
    if current != selected:
        gate.atomic(INSTALLED, selected)
    gate.require(check_file(gate, INSTALLED) == selected, "installed PTY helper verification failed")
