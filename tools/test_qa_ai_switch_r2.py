# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""R7 round 2 findings on the AI manager switch fixture (tools/qa_ai_switch.py), one check per finding.

  QA_DISPOSABLE_CONTAINER=1 python3 -B tools/test_qa_ai_switch_r2.py [F1 F2 F3 F4]

Root in a disposable test container only; F2 needs a container that can create a private mount namespace
(privileged). Every selected check runs and each failure is reported; exit status 1 when any failed.
  F1  under the lock nothing is read before the lock is held
  F2  a namespace run and a lock run at the same time: no false restoration failure, original state afterwards
  F3  measuring does not change the access time of a symbolic link; times restored per the RESTORED_TIMES contract
  F3S F3 on an /etc that records every access time (tmpfs strictatime; privileged container)
  F4  a short write is completed before the value is published; a write without progress publishes nothing
"""
import contextlib
import fcntl
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qa_ai_switch as qa  # noqa: E402

SW = qa.SWITCH
DIR = SW.parent
FAILED = []
OLD_A, OLD_M = 1_500_000_000_111_111_111, 1_600_000_000_222_222_222   # atime older than mtime: relatime would update


def report(name, fn):
    try:
        fn()
    except BaseException as err:  # noqa: BLE001 - report every case, including SystemExit from the fixture
        import traceback
        where = [fr.lineno for fr in traceback.extract_tb(err.__traceback__) if fr.filename == __file__]
        FAILED.append(name)
        print(f"FAIL {name}: {type(err).__name__}: {err} (line {where[-1] if where else '?'})"[:700])
    else:
        print(f"PASS {name}")
    finally:
        reset()


def reset():
    if os.path.islink(DIR) or os.path.isfile(DIR):
        os.unlink(DIR)
    elif os.path.lexists(DIR):
        shutil.rmtree(DIR)


@contextlib.contextmanager
def env(**values):
    saved = {k: os.environ.get(k) for k in values}
    os.environ.update({k: v for k, v in values.items() if v is not None})
    for k, v in values.items():
        if v is None:
            os.environ.pop(k, None)
    try:
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def regular(content="qa-original\n"):
    DIR.mkdir(mode=0o755)
    SW.write_text(content)
    os.utime(SW, ns=(OLD_A, OLD_M))


def read_now():
    return SW.read_text() if SW.is_file() else None


def f1_no_read_before_lock():
    regular()
    held = {"lock": False}
    real_flock, real_state = fcntl.flock, qa._state
    def flock(fd, op):
        real_flock(fd, op)
        if op & (fcntl.LOCK_EX | fcntl.LOCK_SH) and not op & fcntl.LOCK_UN:
            held["lock"] = True
    def state(*args, **kwargs):
        assert held["lock"], "the switch state was read before the lock was held"
        return real_state(*args, **kwargs)
    fcntl.flock, qa._state = flock, state
    try:
        with env(NEXUS_QA_SWITCH_SHARED="1"):
            with qa.switch("off"):
                assert read_now() == "off\n"
    finally:
        fcntl.flock, qa._state = real_flock, real_state


def child(value, shared):
    extra = {"NEXUS_QA_SWITCH_SHARED": "1"} if shared else {}
    return subprocess.Popen([sys.executable, "-B", __file__, "--hold", value], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=dict(os.environ, **extra))


def f2_mixed_modes():
    regular()
    before = qa._state()
    ns = child("on", shared=False)
    first = ns.stdout.readline().split()
    assert first[:2] == ["in", "namespace"], ("this check needs a private mount namespace", first, ns.stderr.read()[-300:])
    lk = child("off", shared=True)           # changes the shared /etc while the namespace run is active
    time.sleep(1.5)
    ns.stdin.write("go\n"); ns.stdin.flush()
    ns_rc = ns.wait(60)
    ns_err = ns.stderr.read()
    second = lk.stdout.readline().split()
    lk.stdin.write("go\n"); lk.stdin.flush()
    lk_rc = lk.wait(60)
    lk_err = lk.stderr.read()
    assert ns_rc == 0, ("the namespace run reported a failure", ns_err[-500:])
    assert second[:2] == ["in", "lock"] and lk_rc == 0, (second, lk_err[-500:])
    assert qa._state() == before and read_now() == "qa-original\n"


def f3_times():
    DIR.mkdir(mode=0o755)
    os.symlink("/srv/elsewhere/switch-target", SW)
    os.utime(SW, ns=(OLD_A, OLD_M), follow_symlinks=False)
    first = os.lstat(SW)
    qa._state()                                    # measuring alone must not touch the link
    second = os.lstat(SW)
    assert second.st_atime_ns == first.st_atime_ns == OLD_A, ("measuring changed the link's access time",
                                                              first.st_atime_ns, second.st_atime_ns)
    with qa.switch("on") as mode:
        assert read_now() == "on\n"
    after = os.lstat(SW)
    assert os.path.islink(SW)
    assert (after.st_atime_ns, after.st_mtime_ns) == (OLD_A, OLD_M), ("times not restored", after.st_atime_ns, after.st_mtime_ns)
    assert os.readlink(SW) == "/srv/elsewhere/switch-target"
    # Contract: ctime is kept and verified in a private namespace; under the lock it is documented as not restored.
    contract = qa.RESTORED_TIMES
    assert contract["namespace"] == ("atime", "mtime", "ctime") and contract["lock"] == ("atime", "mtime"), contract
    assert "ctime" in (qa.__doc__ or "") and "NOT restored" in (qa.__doc__ or "")
    if mode == "namespace":
        assert after.st_ctime_ns == first.st_ctime_ns, "a namespace run changed the shared change time"
    print(f"  F3 mode {mode}: atime/mtime restored exactly; ctime "
          + ("unchanged" if after.st_ctime_ns == first.st_ctime_ns else "changed (lock mode, per contract)"))


def f3_strict_atime():
    """F3 again on an /etc that records every access (tmpfs, strictatime) in a private mount namespace of a child,
    since a disposable container's /etc may be on a file system mounted noatime, where readlink(2) changes nothing."""
    script = ("set -e; mount --make-rprivate /; d=$(mktemp -d); cp -a /etc/. \"$d\"/; "
              "mount -t tmpfs -o strictatime,mode=755 qa-strict-etc /etc; cp -a \"$d\"/. /etc/; "
              "grep -q ' /etc tmpfs .*strictatime' /proc/mounts || grep -q ' /etc tmpfs ' /proc/mounts; "
              f"exec {sys.executable} -B {__file__} --inner F3")
    done = subprocess.run(["unshare", "-m", "--", "sh", "-c", script], capture_output=True, text=True,
                          env=dict(os.environ, QA_DISPOSABLE_CONTAINER="1"))
    sys.stdout.write("".join("  [strictatime /etc] " + line + "\n" for line in done.stdout.splitlines()))
    assert done.returncode == 0, ("F3 on a strictatime /etc failed", done.stdout[-400:], done.stderr[-300:])


def f4_short_write():
    regular()
    before = qa._state()
    real_write = os.write
    calls = []
    def short(fd, data):
        calls.append(len(data))
        if len(calls) == 1:
            return real_write(fd, bytes(data)[:2])  # the kernel may write fewer bytes than asked
        return real_write(fd, data)
    os.write = short
    try:
        with qa.switch("off"):
            seen = read_now()
    finally:
        os.write = real_write
    assert seen == "off\n", ("the body saw a partially written value", seen)
    assert qa._state() == before
    # A write that never makes progress: nothing is published and the body does not run.
    os.write = lambda fd, data: 0
    ran = []
    try:
        with contextlib.suppress(OSError):
            with qa.switch("off"):
                ran.append(read_now())
    finally:
        os.write = real_write
    assert not ran, ("the body ran with an incomplete value", ran)
    assert qa._state() == before and sorted(os.listdir(DIR)) == [SW.name], sorted(os.listdir(DIR))


def hold():
    try:
        with qa.switch(sys.argv[2]) as mode:
            print("in", mode, repr(read_now()), flush=True)
            sys.stdin.readline()
    except BaseException as err:  # noqa: BLE001
        print("error", type(err).__name__, str(err)[:300], file=sys.stderr, flush=True)
        sys.exit(1)


def main():
    if os.geteuid() != 0 or os.environ.get("QA_DISPOSABLE_CONTAINER") != "1":
        raise SystemExit("run as root in a disposable test container with QA_DISPOSABLE_CONTAINER=1")
    if os.path.lexists(DIR):
        raise SystemExit("this container already has /etc/redimo-nexus; use a fresh disposable container")
    cases = {"F1": ("F1 nothing is read before the lock is held (tools/qa_ai_switch.py:165)", f1_no_read_before_lock),
             "F2": ("F2 namespace and lock runs together: no false failure, original kept (:107,178)", f2_mixed_modes),
             "F3": ("F3 measuring keeps a symbolic link's access time; times per contract (:67,132)", f3_times),
             "F3S": ("F3 on an /etc that records every access time (tmpfs strictatime)", f3_strict_atime),
             "F4": ("F4 short write completed before publishing; no progress publishes nothing (:137)", f4_short_write)}
    for key in (sys.argv[1:] or list(cases)):
        report(*cases[key])
    print(f"RESULT {'FAIL ' + str(len(FAILED)) if FAILED else 'PASS'}")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--hold"]:
        hold()
    elif sys.argv[1:2] == ["--inner"]:
        report("F3 inner", f3_times)
        sys.exit(1 if FAILED else 0)
    else:
        main()
