# SPDX-License-Identifier: AGPL-3.0-only
"""Run as the gateway user after each start. The console can traverse the directory and use only its socket."""
import os
from pathlib import Path
import socket
import stat
import subprocess
import time

base = Path("/run/redimo-nexus-brana-boti")
sock = base / "vlastnik.sock"
for _ in range(100):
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
    raise SystemExit("Local control socket did not start")
subprocess.run(["/usr/bin/setfacl", "-m", "u:nexus-console:--x", str(base)], check=True)
subprocess.run(["/usr/bin/setfacl", "-m", "u:nexus-console:rw-", str(sock)], check=True)

