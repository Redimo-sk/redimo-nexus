# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""The administrator's switch for messages to AI managers, for the shared test fixtures.

V3 is installed with the switch on (root-owned 0644 file /etc/redimo-nexus/ai-manager-messages containing "on").
Suites that send messages through the shared fixture (tools/test_agent_readiness.run) run in that state. The switch
is written only as root inside a disposable test container or namespace.

Isolation and synchronisation: every run takes the same lock file (outside /etc) before it reads any state and holds
it until it has verified the restoration.
- "namespace": where the process may create a mount namespace (CAP_SYS_ADMIN, for example `unshare -m` or a
  privileged disposable container), the run holds the lock shared, moves into a private mount namespace and lays a
  throw-away overlay over /etc. Other processes never see its value; namespace runs proceed concurrently.
- "lock": otherwise the run holds the lock exclusively and changes the shared /etc. It waits for every namespace and
  lock run, and they wait for it, so no run measures or verifies the shared view while another run has changed it.

Restoration starts before the first change. The original switch is never rewritten: it is renamed aside within its
directory and renamed back, so its type (file or symbolic link and its target), inode, content, owner, mode,
extended attributes, access and modification times are kept; a directory created by the run is removed and the
access and modification times of a pre-existing directory are restored. The state is measured without reading a
symbolic link (its target is fixed by its inode) and a file is read with O_NOATIME, so measuring changes no time.

Contract on change times (RESTORED_TIMES): a "namespace" run leaves the shared view untouched, so the change time
(ctime) of the switch and of its directory is also unchanged and verified. A "lock" run renames in the shared /etc;
the kernel sets the change time of the renamed switch and of the directory, and no system call can set it back, so in
this mode ctime is NOT restored and not compared. Access and modification times are restored and compared in both.

The new value is written completely (short writes are continued) before it is published under the switch's name.
"""
from contextlib import contextmanager
import errno
import fcntl
import hashlib
import os
from pathlib import Path
import shutil
import stat as _st
import subprocess
import sys
import tempfile

SWITCH = Path("/etc/redimo-nexus/ai-manager-messages")
LOCK = Path("/run/lock") if Path("/run/lock").is_dir() else Path(tempfile.gettempdir())
LOCK_NAME = "redimo-nexus-qa-ai-switch.lock"
RESTORED_TIMES = {"namespace": ("atime", "mtime", "ctime"), "lock": ("atime", "mtime")}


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


def _state(switch=None, times=("atime", "mtime")):
    """Type, inode, owner, mode, the given times, xattrs and content of the directory and the switch.
    A symbolic link is not read: readlink(2) updates its access time; its inode and size fix its target."""
    switch = SWITCH if switch is None else Path(switch)
    out = []
    for p in (switch.parent, switch):
        try:
            st = os.lstat(p)
        except FileNotFoundError:
            out.append(None)
            continue
        if _st.S_ISLNK(st.st_mode):
            body = ("link", st.st_size)
        elif p == switch and _st.S_ISREG(st.st_mode):
            body = ("file", _content(p))
        else:
            body = ("other", None)
        stamp = tuple(getattr(st, "st_" + name + "_ns") for name in times)
        out.append((st.st_mode, st.st_uid, st.st_gid, st.st_ino, stamp, _xattrs(p), body))
    return out


@contextmanager
def _locked(exclusive):
    with open(LOCK / LOCK_NAME, "a") as held:
        fcntl.flock(held, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        yield


@contextmanager
def _private_etc():
    """Enter a private mount namespace with a throw-away overlay on /etc; yield False if that is not possible."""
    if os.environ.get("NEXUS_QA_SWITCH_SHARED") == "1":
        yield False
        return
    try:
        os.unshare(os.CLONE_NEWNS)
    except (AttributeError, OSError):
        yield False
        return
    work = tempfile.mkdtemp(prefix="qa-ai-switch-")
    try:
        subprocess.run(["mount", "--make-rprivate", "/"], check=True, capture_output=True)
        upper, scratch = Path(work, "upper"), Path(work, "work")
        upper.mkdir()
        scratch.mkdir()
        subprocess.run(["mount", "-t", "overlay", "qa-ai-switch", "-o",
                        f"lowerdir=/etc,upperdir={upper},workdir={scratch}", "/etc"], check=True, capture_output=True)
    except (OSError, subprocess.CalledProcessError):
        # Nothing was mounted: the private namespace still equals the shared one.
        shutil.rmtree(work, ignore_errors=True)
        yield False
        return
    try:
        yield True
    finally:
        subprocess.run(["umount", "-l", "/etc"], check=True, capture_output=True)
        shutil.rmtree(work, ignore_errors=True)


def _can_isolate():
    """Probe in a child process whether a private overlay on /etc is possible, without changing this process."""
    if os.environ.get("NEXUS_QA_SWITCH_SHARED") == "1":
        return False
    probe = ("import os,sys,tempfile,subprocess\n"
             "os.unshare(os.CLONE_NEWNS)\n"
             "subprocess.run(['mount','--make-rprivate','/'],check=True,capture_output=True)\n"
             "w=tempfile.mkdtemp(prefix='qa-ai-switch-probe-');u=w+'/u';k=w+'/k';os.mkdir(u);os.mkdir(k)\n"
             "r=subprocess.run(['mount','-t','overlay','qa-ai-switch-probe','-o',f'lowerdir=/etc,upperdir={u},workdir={k}','/etc'],"
             "capture_output=True).returncode\n"
             "sys.exit(r)\n")
    return subprocess.run([sys.executable, "-I", "-c", probe], capture_output=True).returncode == 0


def _write_all(fd, data):
    """Write every byte; a short write is continued, a write that makes no progress fails."""
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if not written:
            raise OSError(errno.EIO, "no progress writing the AI manager switch")
        view = view[written:]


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
            _write_all(fd, (value + "\n").encode())
            os.fchown(fd, 0, 0)
            os.fchmod(fd, 0o644)
        finally:
            os.close(fd)
        os.rename(tmp, switch)                        # published only after every byte was written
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
    Yields the isolation in use: "namespace" or "lock" (see the module description)."""
    assert value in ("on", "off")
    if os.geteuid() != 0:
        raise SystemExit("the AI manager switch of the fixture needs root in a disposable test container")
    mode = "namespace" if _can_isolate() else "lock"
    with _locked(exclusive=mode == "lock"):
        # Nothing is read before the lock is held.
        times = RESTORED_TIMES[mode]
        before = _state(times=times)
        try:
            with _private_etc() as private:
                if private != (mode == "namespace"):
                    raise SystemExit("the AI manager switch fixture could not keep its isolation mode")
                sys.stderr.write("qa_ai_switch: " + ("private mount namespace" if private else
                                                      "exclusive lock in the shared mount namespace") + "\n")
                with _applied(value, SWITCH):
                    yield mode
        finally:
            after = _state(times=times)
            if after != before:
                raise AssertionError(("the AI manager switch was not restored", mode, before, after))
