# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""The administrator's switch for messages to AI managers, for the shared test fixtures.

V3 is installed with the switch on (root-owned 0644 file /etc/redimo-nexus/ai-manager-messages containing "on").
Suites that send messages through the shared fixture (tools/test_agent_readiness.run) run in that state. The switch
is written only as root inside a disposable test container or namespace, and the exact previous state of the file and
its directory is restored afterwards, also after a failure.
"""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path

SWITCH = Path("/etc/redimo-nexus/ai-manager-messages")


def _state():
    out = []
    for p in (SWITCH.parent, SWITCH):
        try:
            st = os.lstat(p)
            data = p.read_bytes() if p == SWITCH and os.path.isfile(p) and not os.path.islink(p) else b""
            out.append((st.st_mode, st.st_uid, st.st_gid, hashlib.sha256(data).hexdigest()))
        except FileNotFoundError:
            out.append(None)
    return out


@contextmanager
def switch(value="on"):
    """Set the switch to `value` ("on" or "off") as the administrator does; restore the previous state on exit."""
    assert value in ("on", "off")
    if os.geteuid() != 0:
        raise SystemExit("the AI manager switch of the fixture needs root in a disposable test container")
    before = _state()
    previous = SWITCH.read_bytes() if before[1] is not None and not SWITCH.is_symlink() else None
    previous_stat = os.lstat(SWITCH) if before[1] is not None else None
    created_dir = before[0] is None
    if created_dir:
        SWITCH.parent.mkdir(mode=0o755)
        os.chown(SWITCH.parent, 0, 0)
    tmp = SWITCH.with_name(SWITCH.name + ".qa")
    tmp.write_text(value + "\n")
    os.chown(tmp, 0, 0)
    tmp.chmod(0o644)
    os.replace(tmp, SWITCH)
    try:
        yield
    finally:
        if previous is None:
            if SWITCH.exists() or SWITCH.is_symlink():
                SWITCH.unlink()
        else:
            SWITCH.write_bytes(previous)
            os.chown(SWITCH, previous_stat.st_uid, previous_stat.st_gid)
            SWITCH.chmod(previous_stat.st_mode & 0o7777)
        if created_dir:
            SWITCH.parent.rmdir()
        assert _state() == before, "the AI manager switch was not restored"
