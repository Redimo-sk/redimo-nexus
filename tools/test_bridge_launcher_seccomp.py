#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Unprivileged tests of the launcher seccomp filter. Each case runs in a forked child.

Without the filter an unprivileged process may setuid/setgid to its own id. With the filter that
call must fail with EPERM unless the id is listed or in the range. Root-only cases (setuid(0) with
CAP_SETUID, a foreign UID, a supplementary group) belong to the live boundary test on skusky-01.
"""
import ctypes
import os
import signal
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import bridge_launcher_seccomp as sc

UID, GID = os.getuid(), os.getgid()


def child(fn):
    pid = os.fork()
    if pid == 0:
        try:
            os._exit(fn() or 0)
        except BaseException:
            os._exit(99)
    _, status = os.waitpid(pid, 0)
    return status


def expect(name, status, code=None, sig=None):
    if sig is not None:
        ok = os.WIFSIGNALED(status) and os.WTERMSIG(status) == sig
    else:
        ok = os.WIFEXITED(status) and os.WEXITSTATUS(status) == code
    print(("PASS " if ok else "FAIL ") + name, flush=True)
    return ok


def eperm(call):
    try:
        call()
    except PermissionError:
        return 0
    return 1


def main():
    results = []
    other = UID + 1 if UID + 1 < 0xFFFFFFFE else UID - 1
    # 1. baseline: without the filter setuid(own) works
    results.append(expect("baseline setuid(own) succeeds", child(lambda: os.setuid(UID)), 0))
    # 2. own id not listed -> EPERM for every uid and gid call
    def denied():
        sc.install([other], [other])
        return sum((eperm(lambda: os.setuid(UID)), eperm(lambda: os.setreuid(UID, UID)),
                    eperm(lambda: os.setresuid(UID, UID, UID)), eperm(lambda: os.setgid(GID)),
                    eperm(lambda: os.setregid(GID, GID)), eperm(lambda: os.setresgid(GID, GID, GID))))
    results.append(expect("unlisted own id -> EPERM (6 calls)", child(denied), 0))
    # 3. listed id and -1 pass
    def allowed():
        sc.install([UID], [GID])
        os.setuid(UID); os.setresuid(-1, -1, -1); os.setgid(GID); os.setresgid(-1, UID and GID, -1)
        return 0
    results.append(expect("listed id and -1 allowed", child(allowed), 0))
    # 4. range admits the id, a neighbouring range does not
    results.append(expect("range admits own id", child(lambda: (sc.install([], [], [(UID, UID)], [(GID, GID)]), os.setuid(UID), os.setgid(GID)) and 0), 0))
    def outside():
        sc.install([], [], [(UID + 1, UID + 5)] if UID > 0 else [(5, 9)], [(GID + 1, GID + 5)])
        return eperm(lambda: os.setuid(UID)) + eperm(lambda: os.setgid(GID))
    results.append(expect("id outside range -> EPERM", child(outside), 0))
    # 5. setgroups: only an empty list (without CAP_SETGID the kernel also refuses; filter path counted in live test)
    def groups():
        sc.install([UID], [GID])
        return eperm(lambda: os.setgroups([GID]))
    results.append(expect("setgroups with one group -> EPERM", child(groups), 0))
    # 6. x32 system call number kills the process
    def x32():
        sc.install([UID], [GID])
        libc = ctypes.CDLL(None, use_errno=True)
        libc.syscall(ctypes.c_long(0x40000000 | 39))
        return 3
    results.append(expect("x32 call -> SIGSYS", child(x32), sig=signal.SIGSYS))
    # 7. filter is inherited by a grandchild exec
    def inherited():
        sc.install([UID + 7 if UID + 7 < 0xFFFFFFFE else 1], [GID])
        return os.spawnv(os.P_WAIT, sys.executable, [sys.executable, "-I", "-c",
                         f"import os,sys\ntry:\n os.setuid({UID})\nexcept PermissionError:\n sys.exit(0)\nsys.exit(4)"])
    results.append(expect("filter inherited by exec child", child(inherited), 0))
    # 8. invalid configuration is refused before loading
    for bad in ([0], [-1], [0xFFFFFFFF]):
        try:
            sc.program(bad, [GID]); results.append(expect(f"reject {bad}", 1 << 8, 0))
        except sc.SeccompError:
            results.append(True); print(f"PASS reject id {bad}")
    print("RESULT " + ("PASS" if all(results) else "FAIL"))
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())