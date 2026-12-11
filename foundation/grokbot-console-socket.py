# SPDX-License-Identifier: AGPL-3.0-only
"""Run as the gateway user after each start. The console can traverse the directory and use only its socket.

The gateway needs 8-12 s to open its sockets when services start together (imports and its database).
This step waits up to WAIT_S seconds in total, ends at once with a non-zero code when the gateway's main
process ends meanwhile ($MAINPID, set by systemd for ExecStartPost), and never ends silently without the ACL."""
import os
from pathlib import Path
import pwd
import socket
import stat
import subprocess
import sys
import time

WAIT_S = 60
base = Path("/run/redimo-nexus-brana-boti")
start = time.monotonic()
deadline = start + WAIT_S
try:
    main_pid = int(os.environ.get("MAINPID", ""))
except ValueError:
    main_pid = None


def fail(text, code):
    print("console-socket: %s after %.1f s" % (text, time.monotonic() - start), file=sys.stderr, flush=True)
    raise SystemExit(code)


def gateway_alive():
    if main_pid is None:
        return True
    try:
        os.kill(main_pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def wait_listening(sock, name):
    """Return once sock is this start's listening socket of the gateway user; a stale socket after a crash is not."""
    while True:
        try:
            s = sock.lstat()
            if stat.S_ISSOCK(s.st_mode) and s.st_uid == os.getuid():
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                    client.settimeout(.2)
                    client.connect(str(sock))
                if sock.lstat().st_ino == s.st_ino:
                    return
        except (FileNotFoundError, ConnectionRefusedError, TimeoutError):
            pass
        if not gateway_alive():
            fail("the gateway process ended before %s was ready" % name, 3)
        if time.monotonic() >= deadline:
            fail("%s did not start within %d s" % (name, WAIT_S), 4)
        time.sleep(.1)


sock = base / "vlastnik.sock"
wait_listening(sock, "vlastnik.sock")
subprocess.run(["/usr/bin/setfacl", "-m", "u:nexus-console:--x", str(base)], check=True)
subprocess.run(["/usr/bin/setfacl", "-m", "u:nexus-console:rw-", str(sock)], check=True)
granted = ["vlastnik.sock"]

# B1: the grok-nexus launcher traverses the directory and uses only b1.sock. ExecStartPost has the service's
# environment, so the gateway's own rule decides (brana_boti.py: NEXUS_BRANA_B1_SPUSTAC_UID, default the account
# nexus-grok-nexus in nexus mode, "off" = none). When the gateway opens b1.sock, a missing socket fails; otherwise
# nothing changes.
def b1_launcher_uid():
    value = os.environ.get("NEXUS_BRANA_B1_SPUSTAC_UID", "").strip()
    if value == "off":
        return None
    if value:
        return int(value) if value.isdigit() else None   # the gateway itself refuses an invalid value at start
    if os.environ.get("NEXUS_MOST_ULOZISKO") != "nexus":
        return None
    try:
        return pwd.getpwnam("nexus-grok-nexus").pw_uid
    except KeyError:
        return None


b1_uid = b1_launcher_uid()
if b1_uid is not None:
    b1 = base / "b1.sock"
    wait_listening(b1, "b1.sock")
    subprocess.run(["/usr/bin/setfacl", "-m", "u:%d:--x" % b1_uid, str(base)], check=True)
    subprocess.run(["/usr/bin/setfacl", "-m", "u:%d:rw-" % b1_uid, str(b1)], check=True)
    granted.append("b1.sock")
print("console-socket: ACL set on %s after %.1f s of waiting (limit %d s)" % (", ".join(granted), time.monotonic() - start, WAIT_S),
      flush=True)
