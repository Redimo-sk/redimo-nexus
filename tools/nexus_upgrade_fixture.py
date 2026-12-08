#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Simulated node for tools/test-nexus-upgrade.sh and tools/test-nexus-upgrade-db.sh: a stand-in for systemctl,
for the Nexus service and for the database service.

  nexus_upgrade_fixture.py service BASE PORT DIR    serve the release BASE/current points to at start:
      GET /source -> ZIP with its SHA256SUMS; GET /state -> 403 while the schema gate would be open, 503 when the
      release holds health-probe-fail or, with a database (DIR/db.json), when the runner of the release does not
      report state ok (as the closed schema gate of the store answers)
  nexus_upgrade_fixture.py ctl DIR BASE PORT ARGS   the systemctl subset nexus_upgrade.py and nexus_backup.py use
      (list-units, show, is-active, start, stop, restart, several units per call); mariadb.service runs mariadbd
      with DIR/db.json; with DIR/vault.unit the vault unit is loaded: it starts sealed (DIR/vault.sealed, removed by
      the test as its owner would unseal it) and answers GET /v1/sys/seal-status and, unsealed, the KV v2 mount
      "nexus/" on /v1/sys/internal/ui/mounts on DIR/bao.sock; /v1/sys/health answers 503 sealed, 429 while
      DIR/vault.standby exists, else 200; show -p InvocationID names the running process; the K9 broker
      (redimo-nexus-k9.service) does not start without a running unsealed vault or while DIR/k9.fail exists (its
      ExecStartPre needs the vault socket); any other unit is a process that only waits
"""
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import zipfile

DB_UNIT = "mariadb.service"
MAIN = "redimo-nexus.service"
VAULT = "redimo-nexus-vault.service"
K9 = "redimo-nexus-k9.service"


def gate_open(release, directory):
    config = Path(directory) / "db.json"
    runner = release / "nexus_migrate.py"
    if not config.is_file() or not runner.is_file():
        return True  # no database in this test, or a release before the runner (it had no schema gate)
    socket = json.loads(config.read_text())["socket"]
    done = subprocess.run([sys.executable, "-I", "-B", str(runner), "status", "--socket", socket],
                          capture_output=True, check=False, timeout=60)
    try:
        return done.returncode == 0 and json.loads(done.stdout)["state"] == "ok"
    except ValueError:
        return False


def service(base, port, directory):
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
                body, status = b"{}", 503 if closed or not gate_open(release, directory) else 403
            else:
                body, status = b"{}", 404
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    HTTPServer(("127.0.0.1", int(port)), Handler).serve_forever()


def vault(directory):
    import socketserver
    directory = Path(directory)
    path = directory / "bao.sock"
    path.unlink(missing_ok=True)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def address_string(self):
            return "unix"

        def do_GET(self):
            sealed = (directory / "vault.sealed").exists()
            standby = (directory / "vault.standby").exists()  # unsealed, storage still read only
            if self.path == "/v1/sys/seal-status":
                status, doc = 200, {"initialized": True, "sealed": sealed}
            elif self.path == "/v1/sys/health":
                status = 503 if sealed else 429 if standby else 200
                doc = {"initialized": True, "sealed": sealed, "standby": standby}
            elif self.path == "/v1/sys/internal/ui/mounts" and not sealed:
                status, doc = 200, {"data": {"secret": {"nexus/": {"type": "kv", "options": {"version": "2"}}}}}
            else:
                status, doc = (503 if sealed else 404), {"errors": []}
            body = json.dumps(doc).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    socketserver.UnixStreamServer(str(path), Handler).serve_forever()


def alive(pidfile):
    try:
        os.kill(int(pidfile.read_text()), 0)
        return True
    except (OSError, ValueError):
        return False


def stop(pidfile):
    if not alive(pidfile):
        return
    pid = int(pidfile.read_text())
    os.kill(pid, signal.SIGTERM)
    for _ in range(1200):  # the container runs with --init, which reaps the stopped process
        try:
            os.kill(pid, 0)
        except OSError:
            return
        time.sleep(.05)
    os.kill(pid, signal.SIGKILL)


def start(directory, base, port, name, pidfile):
    if alive(pidfile):
        return 0
    if name == DB_UNIT:
        db = json.loads((directory / "db.json").read_text())
        proc = subprocess.Popen(["mariadbd", "--no-defaults", "--user=mysql", "--datadir=" + db["datadir"],
                                 "--socket=" + db["socket"], "--pid-file=" + db["datadir"] + ".pid",
                                 "--skip-networking", "--log-bin=" + db["binlog"], "--binlog-format=ROW",
                                 "--server-id=1", "--log-error=" + db["log"]],
                                start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        pidfile.write_text(str(proc.pid))
        for _ in range(300):  # as Type=notify: started once the server answers
            if subprocess.run(["mariadb", "--no-defaults", "--socket=" + db["socket"], "-N", "-e", "SELECT 1"],
                              capture_output=True, check=False).returncode == 0:
                return 0
            if proc.poll() is not None:
                return 1
            time.sleep(.2)
        return 1
    if name == VAULT:
        (directory / "vault.sealed").write_text("sealed\n")  # OpenBao starts sealed
        (directory / "bao.sock").unlink(missing_ok=True)
        proc = subprocess.Popen([sys.executable, "-I", "-B", __file__, "vault", str(directory)],
                                start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        pidfile.write_text(str(proc.pid))
        for _ in range(100):
            if (directory / "bao.sock").is_socket():
                return 0
            time.sleep(.05)
        return 1
    if name == K9 and (not alive(directory / (VAULT + ".pid")) or (directory / "vault.sealed").exists()
                       or (directory / "k9.fail").exists()):
        return 1
    if name == MAIN:
        command = [sys.executable, "-I", "-B", __file__, "service", base, port, str(directory)]
    else:
        command = [sys.executable, "-I", "-B", __file__, "wait", str(directory)]
    proc = subprocess.Popen(command, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    pidfile.write_text(str(proc.pid))
    return 0


def ctl(directory, base, port, args):
    directory = Path(directory)
    verb = args[0] if args else ""
    names = [a for a in args[1:] if not a.startswith("-")]
    if verb == "list-units":
        for p in sorted(directory.glob("redimo-nexus*.service.pid")):
            if alive(p):
                print(p.name[:-4], "loaded active running fixture")
        return 0
    if verb == "show":
        if "InvocationID" in args:
            pidfile = directory / (args[-1] + ".pid")
            print(("invocation-" + pidfile.read_text().strip()) if alive(pidfile) else "")
        elif "LoadState" in args:
            loaded = args[-1] == VAULT and (directory / "vault.unit").exists()
            print("LoadState=" + ("loaded" if loaded else "not-found"))
            print("ActiveState=" + ("active" if loaded and alive(directory / (VAULT + ".pid")) else "inactive"))
        else:
            print("simple")
        return 0
    rc = 0
    for name in names:
        pidfile = directory / (name + ".pid")
        if verb == "is-active":
            rc = rc or (0 if alive(pidfile) else 3)
        elif verb == "stop":
            stop(pidfile)
        elif verb == "start":
            rc = start(directory, base, port, name, pidfile) or rc
        elif verb == "restart":
            stop(pidfile)
            rc = start(directory, base, port, name, pidfile) or rc
        else:
            return 1
    return rc if names else 1


if __name__ == "__main__":
    if sys.argv[1] == "service":
        service(sys.argv[2], sys.argv[3], sys.argv[4])
    elif sys.argv[1] == "vault":
        vault(sys.argv[2])
    elif sys.argv[1] == "wait":
        signal.pause()
    else:
        sys.exit(ctl(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5:]))
