# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""The administrator's switch for messages to AI managers, for the shared test fixtures.

V3 is installed with the switch on (root-owned 0644 file /etc/redimo-nexus/ai-manager-messages containing "on").
Suites that send messages through the shared fixture (tools/test_agent_readiness.run) run in that state. The switch
is written only as root inside a disposable test container or namespace.

Isolation: where the process may create a mount namespace (CAP_SYS_ADMIN, for example `unshare -m` or a privileged
disposable container), the fixture moves itself into a private mount namespace and lays a private overlay over /etc,
so no other process sees the change and concurrent runs cannot meet. Otherwise it holds an exclusive lock for the
whole fixture, so concurrent runs in the same mount namespace wait for each other instead of reading or restoring
each other's state.

Restoration starts before the first change. The original switch is never rewritten: it is renamed aside within its
directory and renamed back, so its type (file or symbolic link and its target), inode, content, owner, mode, times and
extended attributes are kept; a directory created by the fixture is removed and the times of a pre-existing directory
are restored. The exact previous state is verified afterwards, also after a failure.
"""
from contextlib import contextmanager
import errno
import fcntl
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

SWITCH = Path("/etc/redimo-nexus/ai-manager-messages")
LOCK = Path("/run/lock") if Path("/run/lock").is_dir() else Path(tempfile.gettempdir())


def _xattrs(path):
    try:
        names = os.listxattr(path, follow_symlinks=False)
    except OSError as err:
        if err.errno in (errno.ENOTSUP, errno.EOPNOTSUPP):
            return ()
        raise
    return tuple(sorted((n, os.getxattr(path, n, follow_symlinks=False)) for n in names))


def _content(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NOATIME | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        digest = hashlib.sha256()
        while chunk := os.read(fd, 65536):
            digest.update(chunk)
        return digest.hexdigest()
    finally:
        os.close(fd)


def _state(switch=None):
    """Type, inode, owner, mode, times, xattrs and content (or link target) of the directory and the switch."""
    switch = SWITCH if switch is None else Path(switch)
    out = []
    for p in (switch.parent, switch):
        try:
            st = os.lstat(p)
        except FileNotFoundError:
            out.append(None)
            continue
        if os.path.islink(p):
            body = ("link", os.readlink(p))
        elif p == switch and os.path.isfile(p):
            body = ("file", _content(p))
        else:
            body = ("other", None)
        times = (st.st_mtime_ns,) if p == switch.parent else (st.st_atime_ns, st.st_mtime_ns)
        out.append((st.st_mode, st.st_uid, st.st_gid, st.st_ino, times, _xattrs(p), body))
    return out


@contextmanager
def _isolated():
    """A private mount namespace with a throw-away overlay on /etc, or an exclusive lock when that is not possible."""
    if os.environ.get("NEXUS_QA_SWITCH_SHARED") != "1":
        try:
            os.unshare(os.CLONE_NEWNS)
        except (AttributeError, OSError):
            pass
        else:
            work = tempfile.mkdtemp(prefix="qa-ai-switch-")
            try:
                subprocess.run(["mount", "--make-rprivate", "/"], check=True, capture_output=True)
                upper, scratch = Path(work, "upper"), Path(work, "work")
                upper.mkdir()
                scratch.mkdir()
                subprocess.run(["mount", "-t", "overlay", "qa-ai-switch", "-o",
                                f"lowerdir=/etc,upperdir={upper},workdir={scratch}", "/etc"],
                               check=True, capture_output=True)
            except (OSError, subprocess.CalledProcessError):
                # Nothing was mounted: the private namespace still equals the shared one; use the lock below.
                shutil.rmtree(work, ignore_errors=True)
            else:
                sys.stderr.write("qa_ai_switch: private mount namespace\n")
                try:
                    yield "namespace"
                finally:
                    subprocess.run(["umount", "-l", "/etc"], check=True, capture_output=True)
                    shutil.rmtree(work, ignore_errors=True)
                return
    with open(LOCK / "redimo-nexus-qa-ai-switch.lock", "a") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        sys.stderr.write("qa_ai_switch: exclusive lock in the shared mount namespace\n")
        yield "lock"


@contextmanager
def _applied(value, switch):
    """Set the switch; undo every step taken so far, in reverse order, even when a later step fails."""
    parent = switch.parent
    aside = switch.with_name(switch.name + ".qa-original")
    tmp = switch.with_name(switch.name + ".qa")
    undo = []
    try:
        if os.path.lexists(aside) or os.path.lexists(tmp):
            raise SystemExit("leftover AI manager switch fixture files; inspect them before running again")
        try:
            dir_stat = os.lstat(parent)
        except FileNotFoundError:
            parent.mkdir(mode=0o755)
            undo.append(parent.rmdir)
            os.chown(parent, 0, 0)
            os.chmod(parent, 0o755)
        else:
            undo.append(lambda: os.utime(parent, ns=(dir_stat.st_atime_ns, dir_stat.st_mtime_ns), follow_symlinks=False))
        if os.path.lexists(switch):
            os.rename(switch, aside)                  # keeps the original inode, link, owner, mode, times and xattrs
            undo.append(lambda: os.rename(aside, switch))
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644)
        undo.append(lambda: os.path.lexists(tmp) and os.unlink(tmp))
        try:
            os.write(fd, (value + "\n").encode())
            os.fchown(fd, 0, 0)
            os.fchmod(fd, 0o644)
        finally:
            os.close(fd)
        os.rename(tmp, switch)
        undo.append(lambda: os.path.lexists(switch) and os.unlink(switch))
        yield
    finally:
        errors = []
        for step in reversed(undo):
            try:
                step()
            except OSError as err:
                errors.append(err)
        if errors:
            raise AssertionError(f"the AI manager switch was not restored: {errors}")


@contextmanager
def switch(value="on"):
    """Set the switch to `value` ("on" or "off") as the administrator does; restore the previous state on exit.
    Yields the isolation in use: "namespace" (private mount namespace) or "lock" (exclusive lock)."""
    assert value in ("on", "off")
    if os.geteuid() != 0:
        raise SystemExit("the AI manager switch of the fixture needs root in a disposable test container")
    # The shared view is measured before the namespace is entered and again after it is left. Under the lock the
    # state is measured and verified only while the lock is held, so another run cannot change it in between.
    outer = _state()
    mode = None
    try:
        with _isolated() as mode:
            before = outer if mode == "namespace" else _state()
            try:
                with _applied(value, SWITCH):
                    yield mode
            finally:
                if mode == "lock":
                    _verify(before)
    finally:
        if mode == "namespace":
            _verify(outer)


def _verify(before):
    after = _state()
    if after != before:
        raise AssertionError(("the AI manager switch was not restored", before, after))
