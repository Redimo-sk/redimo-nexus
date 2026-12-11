# SPDX-License-Identifier: AGPL-3.0-only
"""Run as the gateway user after each start. The console can traverse the directory and use only its socket."""
import os
from pathlib import Path
import socket
import stat
import subprocess
import time

# The gateway can need longer than 10 s to listen (after a boot or an upgrade restart of all Nexus services, 10. and
# 11. 12. 2026); systemd allows 90 s for the whole start, so this waits up to 60 s.
WAIT_SECONDS = 60
base = Path("/run/redimo-nexus-brana-boti")
sock = base / "vlastnik.sock"
started = time.monotonic()
while time.monotonic() - started < WAIT_SECONDS:
    try:
        s = sock.lstat()
        if stat.S_ISSOCK(s.st_mode) and s.st_uid == os.getuid():
            # A stale socket can remain after a crash. Only a listening socket belongs to this start.
            with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
                client.settimeout(.2)
                client.connect(str(sock))
            if sock.lstat().st_ino==s.st_ino:
                break
    except (FileNotFoundError,ConnectionRefusedError,TimeoutError):
        pass
    time.sleep(.1)
else:
    raise SystemExit("Local control socket did not start within %d s (waited %.1f s)" % (WAIT_SECONDS, time.monotonic() - started))
subprocess.run(["/usr/bin/setfacl", "-m", "u:nexus-console:--x", str(base)], check=True)
subprocess.run(["/usr/bin/setfacl", "-m", "u:nexus-console:rw-", str(sock)], check=True)

