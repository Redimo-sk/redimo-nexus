#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Exercise the pinned gate against a private, disposable MariaDB UNIX socket."""
import argparse
import importlib.util
import os
from pathlib import Path
import socket
import sys
import subprocess
import tempfile
import time
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("gate", Path(__file__).with_name("upgrade-single-node.py"))
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


def session_roundtrip(old, new):
    # The parent is the stable local connector. Every child uses its own release's
    # actual owner socket implementation; synthetic bearer bytes never leave pipes.
    program = """import sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from owner_access import OwnerAccess
app=OwnerAccess(Path(sys.argv[2]))
print('ready',flush=True)
for command in sys.stdin:
    name,value=command.rstrip().split(' ',1)
    if name=='exchange': print(app.exchange(value),flush=True)
    else: print(int(app.valid(value)),flush=True)
app.close()
"""
    with tempfile.TemporaryDirectory(dir="/dev/shm") as tmp:
        path = str(Path(tmp) / "owner.sock")
        token = None
        for release in (old, new, old):
            with subprocess.Popen([sys.executable, "-IB", "-c", program, str(release), path],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as actor:
                try:
                    assert actor.stdout.readline().strip()=="ready"
                    if token is None:
                        with socket.socket(socket.AF_UNIX) as connector:
                            connector.settimeout(4)
                            connector.connect(path)
                            connector.sendall(b"SESSION\n")
                            ticket=connector.makefile("rb").readline().decode().strip()
                        actor.stdin.write("exchange "+ticket+"\n")
                        actor.stdin.flush()
                        token=actor.stdout.readline().strip()
                        assert token and token!="None"
                    actor.stdin.write("valid "+token+"\n")
                    actor.stdin.flush()
                    assert actor.stdout.readline().strip()=="1"
                finally:
                    actor.stdin.close()
                    actor.wait(5)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("old", type=Path)
    parser.add_argument("new", type=Path)
    parser.add_argument("--mariadb-prefix", type=Path, default=Path("/usr"))
    args = parser.parse_args()
    prefix = args.mariadb_prefix
    env = dict(os.environ, LD_LIBRARY_PATH=str(prefix / "lib/x86_64-linux-gnu"))
    with tempfile.TemporaryDirectory(prefix="nexus-release-gate-test-") as directory:
        root = Path(directory)
        data = root / "data"
        sock = root / "qa.sock"
        sql = [str(prefix / "bin/mariadb"), "--no-defaults", "--protocol=socket", "--default-character-set=utf8mb4",
               "--socket=" + str(sock), "--user=root", "--batch", "--raw", "--skip-column-names"]
        log = root / "temporary.log"
        with log.open("wb") as stream:
            subprocess.run([prefix / "bin/mariadb-install-db", "--no-defaults", "--force", "--skip-test-db",
                            "--basedir=" + str(prefix), "--datadir=" + str(data)], stdout=stream, stderr=stream,
                           env=env, check=True)
            server = subprocess.Popen([prefix / "sbin/mariadbd", "--no-defaults", "--skip-networking",
                                       "--user=root", "--basedir=" + str(prefix), "--datadir=" + str(data),
                                       "--socket=" + str(sock), "--pid-file=" + str(root / "db.pid"),
                                       "--log-error=" + str(log)], env=env, stdout=stream, stderr=stream)
            try:
                def query(stmt, *, schema=True):
                    result = subprocess.run(sql + (["nexus"] if schema else []), input=stmt, env=env, text=True,
                                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
                    if result.returncode:
                        raise RuntimeError(result.stderr[:250])
                    return result.stdout.strip()
                for _ in range(125):
                    if server.poll() is not None:
                        raise RuntimeError("private MariaDB startup failed")
                    if sock.is_socket():
                        try:
                            query("SELECT 1", schema=False)
                            break
                        except RuntimeError:
                            pass
                    time.sleep(.08)
                query("CREATE DATABASE nexus CHARACTER SET utf8mb4;CREATE ROLE nexus_owner_console",schema=False)
                query("CREATE TABLE owner_migration_attempt(id INT PRIMARY KEY,status VARCHAR(16));"
                      "CREATE TABLE owner_console_setup(verified_nodes INT);INSERT INTO owner_console_setup VALUES(1);"
                      "INSERT INTO owner_migration_attempt VALUES(10,'answered')")
                gate.BASE = root / "app"
                gate.STATE = root / "state"
                gate.STATE.mkdir()
                releases = gate.BASE / "releases"
                releases.mkdir(parents=True)
                sources, legacy = gate.archive(args.old)
                assert legacy == gate.OLD
                old = releases / gate.OLD
                old.mkdir()
                for name, body in sources.items():
                    (old / name).write_bytes(body)
                (gate.BASE / "current").symlink_to(old)
                (gate.STATE / "revision").write_text(gate.OLD + "\n")
                files, candidate = gate.archive(args.new)
                assert candidate == gate.NEW
                gate.stage(files, gate.NEW)
                session_roundtrip(old, releases / gate.NEW)
                calls = []
                def health(rev):
                    calls.append(rev)
                    assert gate.current() == rev
                    assert gate.check_release(releases / rev, rev) == rev
                with patch.object(gate, "db", side_effect=query), patch.object(gate, "system", return_value=b"inactive"), patch.object(gate, "health",side_effect=health):
                    gate.idle()
                    gate.schema_preflight(gate.OLD,gate.NEW)
                    query("CREATE TABLE owner_public_handbook(unowned INT)")
                    try:
                        gate.schema_preflight(gate.OLD,gate.NEW)
                    except (FileNotFoundError, RuntimeError):
                        pass
                    else:
                        raise AssertionError("foreign schema not protected")
                    query("DROP TABLE owner_public_handbook")
                    gate.txn(gate.OLD, gate.NEW, "apply")
                    assert gate.trigger()
                    try:
                        query("INSERT INTO owner_migration_attempt(id,status) VALUES(11,'answered')")
                    except RuntimeError as err:
                        assert "brief_preview_changed" in str(err)
                    else:
                        raise AssertionError("candidate failed to enforce handbook")
                    query("INSERT INTO owner_migration_attempt(id,status,handbook_revision) VALUES(12,'answered',1)")
                    gate.txn(gate.OLD, gate.NEW, "rollback")
                    assert not gate.trigger()
                    query("INSERT INTO owner_migration_attempt(id,status) VALUES(13,'answered')")
                    assert query("SELECT GROUP_CONCAT(id ORDER BY id) FROM owner_migration_attempt") == "10,12,13"
                    def fail_new(rev):
                        if rev == gate.NEW:
                            raise RuntimeError("synthetic readiness failure")
                        health(rev)
                    with patch.object(gate,"health",side_effect=fail_new):
                        try:
                            gate.txn(gate.OLD,gate.NEW,"apply")
                        except RuntimeError as err:
                            assert isinstance(err,gate.Restored)
                        else:
                            raise AssertionError("candidate failure ignored")
                    assert gate.current() == gate.OLD and not gate.trigger()
                    assert not (gate.STATE / "release-gate-pending").exists()
                    gate.atomic(gate.STATE / "release-gate-pending",
                                gate.json.dumps([gate.OLD,gate.NEW]).encode())
                    gate.txn(gate.OLD,gate.NEW,"recover")
                    assert query("SELECT COUNT(*) FROM owner_migration_attempt")== "3"
                    query("INSERT INTO owner_migration_attempt(id,status) VALUES(14,'sending')")
                    try:
                        gate.idle()
                    except RuntimeError as err:
                        assert "in flight" in str(err)
                    else:
                        raise AssertionError("in-flight assignment ignored")
                    print("PASS pinned ZIPs, actual MariaDB migration, legacy + new rows preserved, "
                          "owner session across processes, manual and failed-health rollback, recovery, task guard")
            finally:
                server.terminate()
                try:
                    server.wait(12)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()
if __name__ == "__main__":
    main()
