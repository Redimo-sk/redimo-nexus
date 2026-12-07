# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""The AI manager switch fixture (tools/qa_ai_switch.py) restores /etc exactly and isolates concurrent runs.

Runs as root only in a disposable test container (QA_DISPOSABLE_CONTAINER=1). Every check runs and each failure is
reported; the exit status is 1 when any check failed.
  python3 -B tools/test_qa_ai_switch.py            # private mount namespace where possible, else the lock
  NEXUS_QA_SWITCH_SHARED=1 python3 -B tools/test_qa_ai_switch.py   # force the lock path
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


def check(name, fn):
    try:
        fn()
    except BaseException as err:  # noqa: BLE001 - report every case, including SystemExit from the fixture
        FAILED.append(name)
        import traceback
        where = [fr.lineno for fr in traceback.extract_tb(err.__traceback__) if fr.filename == __file__]
        print(f"FAIL {name}: {type(err).__name__}: {err} (line {where[-1] if where else '?'})"[:600])
    else:
        print(f"PASS {name}")
    finally:
        reset()


def reset():
    if os.path.lexists(DIR) and not os.path.islink(DIR):
        shutil.rmtree(DIR)
    elif os.path.lexists(DIR):
        os.unlink(DIR)


def leftovers():
    return sorted(p.name for p in DIR.iterdir() if p.name != SW.name) if DIR.is_dir() else []


def read_now():
    if not SW.is_file():
        return None
    # The observer also reads the untouched original while another process measures its atime.
    fd = os.open(SW, os.O_RDONLY | os.O_NOATIME | os.O_NOFOLLOW)
    with os.fdopen(fd, encoding="utf-8") as stream:
        return stream.read()


def regular_file():
    DIR.mkdir(mode=0o750)
    SW.write_text("off\n")
    os.chown(SW, 1, 2)
    os.chmod(SW, 0o600)
    os.setxattr(SW, "user.qa", b"original", follow_symlinks=False)
    os.utime(SW, ns=(1_600_000_000_123_456_789, 1_500_000_000_987_654_321))
    os.utime(DIR, ns=(1_400_000_000_000_000_001, 1_400_000_000_000_000_002))


def case_regular_file():
    regular_file()
    before = qa._state()
    with qa.switch("on"):
        assert read_now() == "on\n", read_now()
    assert qa._state() == before, (before, qa._state())
    st = os.lstat(SW)
    assert (st.st_uid, st.st_gid, st.st_mode & 0o7777) == (1, 2, 0o600)
    assert os.getxattr(SW, "user.qa") == b"original"
    assert (st.st_atime_ns, st.st_mtime_ns) == (1_600_000_000_123_456_789, 1_500_000_000_987_654_321)
    assert os.lstat(DIR).st_mtime_ns == 1_400_000_000_000_000_002
    assert leftovers() == [], leftovers()


def case_symlink():
    DIR.mkdir(mode=0o755)
    os.symlink("/srv/elsewhere/switch-target", SW)
    os.chown(SW, 3, 4, follow_symlinks=False)
    before = qa._state()
    with qa.switch("on"):
        assert read_now() == "on\n" and not SW.is_symlink()
    assert SW.is_symlink()
    assert (os.lstat(SW).st_uid, os.lstat(SW).st_gid) == (3, 4)
    assert qa._state() == before
    # readlink may update atime; check the target after all metadata assertions.
    assert os.readlink(SW) == "/srv/elsewhere/switch-target"


def case_absent_directory():
    assert not os.path.lexists(DIR)
    with qa.switch("off"):
        assert read_now() == "off\n"
    assert not os.path.lexists(DIR)


def _broken(*args, **kwargs):
    raise OSError(28, "No space left on device (injected)")


@contextlib.contextmanager
def failing_writes():
    """Every way the fixture may write the new value fails (os.write, Path.write_text, Path.write_bytes)."""
    saved = os.write, Path.write_text, Path.write_bytes
    os.write, Path.write_text, Path.write_bytes = _broken, _broken, _broken
    try:
        yield
    finally:
        os.write, Path.write_text, Path.write_bytes = saved


def case_failure_during_setup():
    # The value write fails after the directory was created and the original was moved aside.
    regular_file()
    before = qa._state()
    with contextlib.suppress(OSError):
        with failing_writes():
            with qa.switch("on"):
                raise AssertionError("the body ran although setup failed")
    assert qa._state() == before and leftovers() == [], (qa._state(), leftovers())
    # The same failure without a directory leaves no directory behind.
    reset()
    with contextlib.suppress(OSError):
        with failing_writes():
            with qa.switch("on"):
                raise AssertionError("the body ran although setup failed")
    assert not os.path.lexists(DIR), sorted(os.listdir(DIR))


def case_failure_in_body():
    regular_file()
    before = qa._state()
    with contextlib.suppress(RuntimeError):
        with qa.switch("on"):
            raise RuntimeError("test body failed")
    assert qa._state() == before and leftovers() == []


def helper():
    """Child started before the parent's fixture: wait for 'go', then report what it sees ('observe'), or run the
    fixture itself with the given value, report its view and the seconds it waited, and again after 'go'."""
    sys.stdin.readline()
    if sys.argv[2] == "observe":
        print(read_now(), flush=True)
        return
    started = time.monotonic()
    with qa.switch(sys.argv[2].split(":", 1)[1]):
        print(f"{read_now()!r} {time.monotonic() - started:.2f}", flush=True)
        sys.stdin.readline()
        print(repr(read_now()), flush=True)


def child(mode):
    return subprocess.Popen([sys.executable, "-B", __file__, "--helper", mode], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, text=True)


def go(proc):
    proc.stdin.write("go\n")
    proc.stdin.flush()


def case_isolation():
    regular_file()
    SW.write_text("qa-original\n")
    before = qa._state()
    # Both siblings start in the shared view before this run's fixture: one only looks, one runs its own fixture.
    outside, other = child("observe"), child("run:off")
    with qa.switch("on") as mode:
        assert read_now() == "on\n"
        go(other)
        if mode == "namespace":
            first = other.stdout.readline().split()
            assert first and first[0] == repr("off\n"), first          # its own value, at once
            assert read_now() == "on\n"                                # ours is untouched
            go(outside)
            assert outside.stdout.readline().strip() == "qa-original", "an outside process saw a fixture's switch"
        else:
            time.sleep(1.0)
            assert other.poll() is None                                  # it waits for our lock
            with open(qa.LOCK / "redimo-nexus-qa-ai-switch.lock", "a") as probe:
                try:
                    fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    pass
                else:
                    raise AssertionError("the fixture holds no lock")
            assert read_now() == "on\n"
    if mode == "lock":
        first = other.stdout.readline().split()
        assert first and first[0] == repr("off\n") and float(first[1]) >= 0.9, first   # only after our restore
    go(other)
    assert other.stdout.readline().strip() == repr("off\n")
    assert other.wait(30) == 0
    if mode == "lock":
        # In the shared view an outside process sees the original again once the other run has restored it.
        go(outside)
        assert outside.stdout.readline().strip() == "qa-original", "the other run did not restore the original"
    assert outside.wait(30) == 0
    assert qa._state() == before
    print(f"  isolation mode: {mode}")


def main():
    if os.geteuid() != 0 or os.environ.get("QA_DISPOSABLE_CONTAINER") != "1":
        raise SystemExit("run as root in a disposable test container with QA_DISPOSABLE_CONTAINER=1")
    if os.path.lexists(DIR):
        raise SystemExit("this container already has /etc/redimo-nexus; use a fresh disposable container")
    for name, fn in (("regular file: content, inode, owner, mode, times, xattr and directory time restored", case_regular_file),
                     ("symbolic link kept with its target and owner", case_symlink),
                     ("absent directory created and removed", case_absent_directory),
                     ("failure during setup leaves no directory or temporary file", case_failure_during_setup),
                     ("failure in the test body restores the switch", case_failure_in_body),
                     ("concurrent runs isolated", case_isolation)):
        check(name, fn)
    print(f"RESULT {'FAIL ' + str(len(FAILED)) if FAILED else 'PASS'} mode="
          f"{'lock' if os.environ.get('NEXUS_QA_SWITCH_SHARED') == '1' else 'auto'}")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--helper"]:
        helper()
    else:
        main()
