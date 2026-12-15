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
      ExecStartPre needs the vault socket); any other unit is a process that only waits.
      Clients of the database outside the release (tools/test-nexus-upgrade-db-clients.sh): list-units takes unit
      patterns and --all (loaded = a pid file or DIR/units/NAME); is-enabled answers DIR/NAME.enabled; daemon-reload
      succeeds; a unit with a link in DIR/masks does not start; DIR/NAME.nostart holds how many starts leave no
      process; while DIR/poke exists every call first starts the units it lists and the services of running K9
      sockets (Restart=, a timer, a client on the socket). Every call and every such start is logged to DIR/ctl.log.
"""
import fnmatch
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
ACTIVATES = {"redimo-nexus-k9-console.socket": K9, "redimo-nexus-k9-readers.socket": K9,
             "redimo-nexus-k9-lease-files.socket": "redimo-nexus-k9-lease-files.service"}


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


def log(directory, *parts):
    with open(directory / "ctl.log", "a") as f:
        f.write(" ".join(str(p) for p in parts) + "\n")


def masked(directory, name):
    return (directory / "masks" / name).is_symlink()


def poke(directory, base, port):
    """Something outside the tool starts units: the list in DIR/poke and the services of running sockets."""
    listed = directory / "poke"
    if not listed.exists():
        return
    targets = listed.read_text().split()
    for sock, service in ACTIVATES.items():
        if alive(directory / (sock + ".pid")):
            targets.append(service)
    for p in sorted(directory.glob("redimo-nexus-k9-worker@*.socket.pid")):
        if alive(p):
            targets.append(p.name[:-len(".socket.pid")] + ".service")
    for name in targets:
        pidfile = directory / (name + ".pid")
        if alive(pidfile):
            continue
        if masked(directory, name):
            log(directory, "poke", name, "masked")
            continue
        log(directory, "poke", name, "started" if start(directory, base, port, name, pidfile) == 0 else "failed")


def start(directory, base, port, name, pidfile):
    if alive(pidfile):
        return 0
    nostart = directory / (name + ".nostart")
    if nostart.exists() and int(nostart.read_text() or 0) > 0:
        nostart.write_text(str(int(nostart.read_text()) - 1))
        return 0  # systemctl start returns, the process is gone at once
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
    vanish = directory / "vanish"
    if name == MAIN and vanish.exists():  # one-shot: a path disappears while the main service (re)starts
        gone = Path(vanish.read_text().strip())
        vanish.unlink()
        gone.rename(str(gone) + ".gone")
        log(directory, "vanish", gone)
    flap, late = directory / (name + ".flap"), directory / (name + ".late")
    if flap.exists():  # one-shot: the unit runs for DIR/NAME.flap seconds, then its process ends
        seconds = float(flap.read_text() or 1)
        flap.unlink()
        command = [sys.executable, "-I", "-B", "-c", "import time; time.sleep(%r)" % seconds]
    elif late.exists():  # one-shot: the unit becomes active DIR/NAME.late seconds after its start
        seconds = float(late.read_text() or 1)
        late.unlink()
        subprocess.Popen([sys.executable, "-I", "-B", "-c", "import os, sys, time; time.sleep(float(sys.argv[2])); "
                          "open(sys.argv[1], 'w').write(str(os.getpid())); time.sleep(3600)", str(pidfile),
                          str(seconds)], start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        pidfile.unlink(missing_ok=True)
        return 0
    elif name == MAIN:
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
    poke(directory, base, port)
    rc = ctl_verb(directory, base, port, args, verb, names)
    log(directory, "ctl", verb, *names, "rc=%s" % rc)
    return rc


def ctl_verb(directory, base, port, args, verb, names):
    if verb == "daemon-reload":
        kill = directory / "kill-on-reload"  # "N [wipe]": the Nth reload kills the caller (an interrupted tool),
        if kill.exists():                    # with wipe after emptying the masks (/run lost in a reboot)
            count = directory / "reload-count"
            n = int(count.read_text()) + 1 if count.exists() else 1
            count.write_text(str(n))
            want = kill.read_text().split()
            if n == int(want[0]):
                kill.unlink()
                if "wipe" in want[1:]:
                    for mask in (directory / "masks").glob("*"):
                        mask.unlink()
                log(directory, "killed", "reload=%d" % n, *want[1:])
                os.kill(os.getppid(), signal.SIGKILL)
        return 0
    if verb == "is-enabled":
        return 0 if names and (directory / (names[0] + ".enabled")).exists() else 1
    if verb == "list-units" and (directory / "fail-list-units").exists():
        return 1  # systemd does not answer: no output
    if verb == "list-units":
        patterns = names or ["redimo-nexus*.service"]
        units = {p.name[:-4] for p in directory.glob("*.pid")}
        if "--all" in args:
            units |= {p.name for p in (directory / "units").glob("*")} if (directory / "units").is_dir() else set()
        for name in sorted(units):
            if not any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns):
                continue
            running = alive(directory / (name + ".pid"))
            if running or "--all" in args:
                print(name, "loaded", "active running" if running else "inactive dead", "fixture")
        return 0
    if verb == "show":
        if "InvocationID" in args:
            pidfile = directory / (args[-1] + ".pid")
            print(("invocation-" + pidfile.read_text().strip()) if alive(pidfile) else "")
        elif "LoadState" in args:
            loaded = (args[-1] == VAULT and (directory / "vault.unit").exists()) or (directory / "units" / args[-1]).exists()
            print("LoadState=" + ("masked" if masked(directory, args[-1]) else "loaded" if loaded else "not-found"))
            print("ActiveState=" + ("active" if loaded and alive(directory / (VAULT + ".pid")) else "inactive"))
        else:
            print("simple")
        return 0
    rc = 0
    for name in names:
        pidfile = directory / (name + ".pid")
        if verb == "is-active":
            rc = rc or (0 if alive(pidfile) else 3)
            forced = directory / (name + ".state")  # a state systemd might report once the unit is down (DIR/NAME.state)
            forced = forced if forced.exists() and not alive(pidfile) else None
            if forced:
                rc = rc or 3
            if "--quiet" not in args:
                print(forced.read_text().strip() if forced else "active" if alive(pidfile) else "inactive")
        elif verb == "stop":
            stop(pidfile)
        elif verb in ("start", "restart") and masked(directory, name):
            rc = 1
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
