#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Simulated node for tools/test-nexus-upgrade.sh: a stand-in for systemctl and for the Nexus service.

  nexus_upgrade_fixture.py service BASE PORT        serve the release BASE/current points to at start:
      GET /source -> ZIP with its SHA256SUMS, GET /state -> 403 (503 when the release holds health-probe-fail,
      as a closed schema gate would answer)
  nexus_upgrade_fixture.py ctl DIR BASE PORT ARGS   the systemctl subset nexus_upgrade.py uses; pids in DIR
"""
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import zipfile


def service(base, port):
    release = (Path(base) / "current").resolve(strict=True)
    sums = (release / "SHA256SUMS").read_bytes()
    closed = (release / "health-probe-fail").exists()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path == "/source":
                out = io.BytesIO()
                with zipfile.ZipFile(out, "w") as z:
                    z.writestr("SHA256SUMS", sums)
                body, status = out.getvalue(), 200
            elif self.path == "/state":
                body, status = b"{}", 503 if closed else 403
            else:
                body, status = b"{}", 404
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    HTTPServer(("127.0.0.1", int(port)), Handler).serve_forever()


def alive(pidfile):
    try:
        os.kill(int(pidfile.read_text()), 0)
        return True
    except (OSError, ValueError):
        return False


def ctl(directory, base, port, args):
    directory = Path(directory)
    name = args[-1] if args else ""
    pidfile = directory / (name + ".pid")
    if args[0] == "list-units":
        for p in sorted(directory.glob("*.service.pid")):
            if alive(p):
                print(p.name[:-4], "loaded active running fixture")
        return 0
    if args[0] == "show":
        print("simple")
        return 0
    if args[0] == "is-active":
        return 0 if alive(pidfile) else 3
    if args[0] == "restart":
        if alive(pidfile):
            pid = int(pidfile.read_text())
            os.kill(pid, signal.SIGTERM)
            for _ in range(200):  # the container runs with --init, which reaps the stopped service
                try:
                    os.kill(pid, 0)
                except OSError:
                    break
                time.sleep(.05)
        proc = subprocess.Popen([sys.executable, "-I", "-B", __file__, "service", base, port],
                                start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        pidfile.write_text(str(proc.pid))
        return 0
    return 1


if __name__ == "__main__":
    if sys.argv[1] == "service":
        service(sys.argv[2], sys.argv[3])
    else:
        sys.exit(ctl(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5:]))
