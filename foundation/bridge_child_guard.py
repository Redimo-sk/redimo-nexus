#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Life guard of one child of the local bridge launcher (B1).

Usage (only from nexus_bridge_launcher.spawn, already under the child's own uid):
    python3 -I -B bridge_child_guard.py FD -- /absolute/program [args...]

The launcher runs as nexus-bridge-registrar without CAP_KILL, so the kernel does not deliver a parent-death
signal across uids. This guard forks one watcher under the same uid, then replaces itself with the program
(the pid stays the launcher's direct child, as local_bridge_registrar requires). The watcher holds only FD,
the read end of a pipe whose write end only the launcher holds. When the launcher stops the child or ends,
FD reads EOF and the watcher sends SIGTERM, then SIGKILL after 5 s, through a pidfd of the program
(no pid reuse). It writes nothing; stdin, stdout and stderr of the watcher are /dev/null.
"""
import os
import signal
import sys
import time


def main(argv):
    if len(argv) < 4 or argv[2] != '--' or not os.path.isabs(argv[3]):
        return 64
    fd = int(argv[1])
    program = argv[3:]
    pidfd = os.pidfd_open(os.getpid())
    pid = os.fork()
    if pid == 0:
        try:
            null = os.open(os.devnull, os.O_RDWR)
            for target in (0, 1, 2):
                os.dup2(null, target)
            low, high = sorted((fd, pidfd))
            os.closerange(3, low)
            os.closerange(low + 1, high)
            os.closerange(high + 1, 65536)
            while True:
                try:
                    if not os.read(fd, 64):
                        break
                except InterruptedError:
                    continue
                except OSError:
                    break
            for sig, pause in ((signal.SIGTERM, 5.0), (signal.SIGKILL, 0)):
                try:
                    signal.pidfd_send_signal(pidfd, sig)
                except ProcessLookupError:
                    break
                deadline = time.monotonic() + pause
                while time.monotonic() < deadline:
                    try:
                        signal.pidfd_send_signal(pidfd, 0)
                    except ProcessLookupError:
                        os._exit(0)
                    time.sleep(0.1)
        finally:
            os._exit(0)
    os.close(fd)
    os.close(pidfd)
    os.execv(program[0], program)


if __name__ == '__main__':
    sys.exit(main(sys.argv))