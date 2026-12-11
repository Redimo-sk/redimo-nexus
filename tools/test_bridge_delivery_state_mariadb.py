#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""R7 F7 over a real MariaDB: OwnerStore.state(participants=True) of the console account marks a message with
bridge_delivery only from that message's own holder-bridge delivery (owner_bridge_history, task_id NULL).

Disposable, unnetworked MariaDB (Unix socket only, --default-time-zone=+00:00); the real clean installation
(nexus_migrate.py apply --clean, the whole release including 0087/0088); the console account exactly as
init-owner-db.sh creates it (unix_socket, role nexus_owner_console). The owner's setup (Codex and Grok managers)
and the Codex selection go through the real procedures; messages, recipients and bridge deliveries are fixture rows
written by root (the launcher and the delivery trigger are tested elsewhere). Checks:
- one addressee delivered over the bridge (Codex, Grok): bridge_delivery = its provider;
- two addressees, one of them delivered over the bridge: no mark;
- one addressee without a bridge delivery: no mark;
- without the owner_bridge_history view: bridge_deliveries() == {} and state() works, no mark anywhere.
Run as an ordinary (non-root) user: python3 -B tools/test_bridge_delivery_state_mariadb.py [--mariadb-prefix /usr]"""
import argparse
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch
import uuid

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
FOUNDATION = ROOT / "foundation"
sys.path.insert(0, str(FOUNDATION))
RESULTS = {"PASS": 0, "FAIL": 0}


def check(condition, label, detail=""):
    RESULTS["PASS" if condition else "FAIL"] += 1
    print(("PASS " if condition else "FAIL ") + label + (("  " + str(detail)) if detail and not condition else ""),
          flush=True)
    return condition


def binary(prefix, *names):
    return next(str(prefix / name) for name in names if (prefix / name).exists())


def run(prefix):
    from maria_owner import OwnerStore
    from owner_setup import OwnerSetup
    console = pwd.getpwuid(os.getuid()).pw_name
    assert os.getuid() != 0, "run as an ordinary user: the console account must not be root"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        root.chmod(0o755)
        data, sock = root / "db", root / "db.sock"
        client = binary(prefix, "bin/mariadb", "bin/mysql")
        shim = root / "admin-client"
        shim.write_text(f'#!/bin/sh\n[ "$1" = --no-defaults ] && shift\nexec {client} --no-defaults --user=root "$@"\n')
        shim.chmod(0o700)
        with (root / "db.log").open("wb") as log:
            subprocess.run([binary(prefix, "bin/mariadb-install-db", "bin/mysql_install_db"), "--no-defaults",
                            "--auth-root-authentication-method=normal", "--skip-test-db", "--basedir=" + str(prefix),
                            "--datadir=" + str(data)], stdout=log, stderr=log, check=True)
            server = subprocess.Popen([binary(prefix, "sbin/mariadbd", "bin/mariadbd"), "--no-defaults",
                                       "--skip-networking", "--default-time-zone=+00:00", "--basedir=" + str(prefix),
                                       "--datadir=" + str(data), "--socket=" + str(sock),
                                       "--pid-file=" + str(root / "pid")], stdout=log, stderr=log)
            try:
                for _ in range(300):
                    if sock.is_socket():
                        break
                    time.sleep(.1)

                def sql(query):
                    done = subprocess.run([str(shim), "--no-defaults", "--socket=" + str(sock), "--batch",
                                           "--skip-column-names"], input=query, text=True, capture_output=True)
                    assert done.returncode == 0, done.stderr[-1500:]
                    return done.stdout.strip()
                assert sql("SELECT @@skip_networking") == "1"
                pkg = root / "pkg"
                shutil.copytree(FOUNDATION, pkg, ignore=shutil.ignore_patterns("__pycache__"))
                subprocess.run(["sha256sum", "--strict", "-c", "SHA256SUMS"], cwd=pkg, check=True,
                               stdout=subprocess.DEVNULL)
                release = subprocess.run(["sha256sum", "SHA256SUMS"], cwd=pkg, check=True, capture_output=True,
                                         text=True).stdout.split()[0]
                done = subprocess.run([sys.executable, "-I", "-B", "nexus_migrate.py", "apply", "--clean", "--socket",
                                       str(sock), "--release", release, "--client", str(shim)], cwd=pkg,
                                      capture_output=True, text=True)
                assert done.returncode == 0, (done.stdout[-1500:], done.stderr[-1500:])
                principal = f"unix:{os.getuid()}:{console}"
                sql(f"""CREATE USER '{console}'@'localhost' IDENTIFIED VIA unix_socket;
                        GRANT nexus_owner_console TO '{console}'@'localhost';
                        SET DEFAULT ROLE nexus_owner_console FOR '{console}'@'localhost';
                        USE nexus;
                        INSERT INTO risk_owner_install(singleton,instance_id,owner_id,principal)
                        SELECT 1,UUID(),owner_id,'{principal}' FROM owner_thread WHERE thread_key='first'""")
                store = OwnerStore(str(sock))
                with store.cursor() as cur:
                    cur.execute("SELECT USER() AS u, CURRENT_ROLE() AS r")
                    who = cur.fetchone()
                check(who["u"] == console + "@localhost" and who["r"] == "nexus_owner_console",
                      "console connects as its own unix_socket account with role nexus_owner_console", who)
                text = "fixture terms"
                with store.cursor() as cur:
                    cur.execute("CALL risk_owner_decide(%s,SHA2(%s,256),%s,1,0)", (principal, text, text))
                setup = OwnerSetup(store)
                with patch("owner_setup.provider_states", return_value={}):
                    for n, (step, value, extra) in enumerate((("manager_count", 2, {}),
                                                              ("manager_slot", 1, {"provider": "codex"}),
                                                              ("manager_slot", 2, {"provider": "grok"}),
                                                              ("nodes", 1, {}), ("path", "migration", {}))):
                        setup.change(dict(step=step, expected_revision=n, value=value, request_id=str(uuid.uuid4()),
                                          **extra))
                # The Codex card's selection (real procedure, as the console): a Codex readiness_connection.
                codex_cid = str(uuid.uuid4())
                with store.cursor() as cur:
                    cur.execute("CALL readiness_personal_transition('codex','subscription','chatgpt_device',%s)",
                                (codex_cid,))
                    while cur.nextset():
                        pass
                check(sql(f"USE nexus; SELECT COUNT(*) FROM readiness_connection WHERE connection_id='{codex_cid}'")
                      == "1", "Codex selection through the real procedure")
                grok_cid = str(uuid.uuid4())  # no readiness row: owner_bridge_history names it 'grok'
                first = sql("USE nexus; SELECT id FROM owner_thread WHERE thread_key='first'")
                sha = "a" * 64
                # Fixture rows (root): four messages and their recipients; deliveries for three of them.
                sql(f"""USE nexus; SET FOREIGN_KEY_CHECKS=0;
                    INSERT INTO owner_message(thread_id,request_id,body) VALUES
                      ({first},UUID(),'codex bridged'),({first},UUID(),'grok bridged'),
                      ({first},UUID(),'two addressees'),({first},UUID(),'codex plain');
                    SET @m=(SELECT MIN(id) FROM owner_message WHERE body='codex bridged');
                    SET @codex=(SELECT id FROM provider WHERE provider_key='codex');
                    SET @grok=(SELECT id FROM provider WHERE provider_key='grok');
                    INSERT INTO owner_message_recipient VALUES (@m,@codex),(@m+1,@grok),(@m+2,@codex),(@m+2,@grok),(@m+3,@codex);
                    INSERT INTO bridge_grok_delivery(message_id,connection_id,route_key,consent_digest,source_sha) VALUES
                      (@m,'{codex_cid}','r1','{sha}','{sha}'),(@m+1,'{grok_cid}','r2','{sha}','{sha}'),
                      (@m+2,'{codex_cid}','r3','{sha}','{sha}');
                    SET FOREIGN_KEY_CHECKS=1""")
                history = sql("USE nexus; SELECT GROUP_CONCAT(CONCAT(message,':',provider,':',IFNULL(task_id,'-')) "
                              "ORDER BY message) FROM owner_bridge_history")
                print("EVIDENCE owner_bridge_history (as root): %s" % history, flush=True)

                def marks():
                    state = OwnerStore(str(sock)).state(participants=True)
                    return {m["body"]: (m["recipients"], m.get("bridge_delivery")) for m in state["message"]
                            if m["body"] in ("codex bridged", "grok bridged", "two addressees", "codex plain")}
                got = marks()
                print("EVIDENCE state() as the console: %r" % (got,), flush=True)
                check(got.get("codex bridged") == (["codex"], "codex"),
                      "one addressee (Codex) delivered over the bridge: bridge_delivery codex", got)
                check(got.get("grok bridged") == (["grok"], "grok"),
                      "one addressee (Grok) delivered over the bridge: bridge_delivery grok", got)
                check(got.get("two addressees") == (["codex", "grok"], None),
                      "two addressees, one delivered over the bridge: no mark", got)
                check(got.get("codex plain") == (["codex"], None), "one addressee without a bridge delivery: no mark",
                      got)
                # --- an older schema without the view ------------------------------------------------------------
                sql("USE nexus; DROP VIEW owner_bridge_history")
                with OwnerStore(str(sock)).cursor() as cur:
                    found = OwnerStore(str(sock)).bridge_deliveries(cur)
                check(found == {}, "without owner_bridge_history: bridge_deliveries() == {}", found)
                error = None
                try:
                    got = marks()
                except Exception as exc:  # pragma: no cover - reported as a failure
                    error = exc
                check(error is None and all(mark is None for _, mark in got.values()) and len(got) == 4,
                      "without the view: state() works and marks nothing", (error, got))
            finally:
                server.terminate()
                server.wait(30)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mariadb-prefix", type=Path, default=Path("/usr"))
    run(parser.parse_args().mariadb_prefix)
    print("RESULT PASS=%d FAIL=%d" % (RESULTS["PASS"], RESULTS["FAIL"]))
    sys.exit(1 if RESULTS["FAIL"] else 0)
