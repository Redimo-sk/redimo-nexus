#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""R6a.3: readiness_selection_change against a disposable, unnetworked MariaDB (Unix socket only).

The schema is loaded like test_agent_readiness (its DDL list) plus the new unit. Then:
the expected original CID matches -> the change goes through; it does not match -> conflict, nothing changes;
two concurrent changes from the same original -> one passes, the other gets the conflict; the removal of a
foreign CID changes nothing; and agent_readiness.change_selection maps the answers.
Run: python3 tools/test_readiness_selection_change.py [--mariadb-prefix /usr]   (as root or an ordinary user)"""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import uuid

TOOLS = Path(__file__).resolve().parent
FOUNDATION = TOOLS.parent / "foundation"
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(FOUNDATION))
from test_agent_readiness import DDL  # noqa: E402
import agent_readiness  # noqa: E402

UNIT = "readiness-selection-change.sql"


def binary(prefix, *names):
    return next(str(prefix / name) for name in names if (prefix / name).exists())


def run(prefix):
    import pymysql
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        root.chmod(0o755)
        data, sock = root / "db", root / "db.sock"
        as_root = os.geteuid() == 0
        with (root / "db.log").open("wb") as log:
            subprocess.run([binary(prefix, "bin/mariadb-install-db", "bin/mysql_install_db"), "--no-defaults",
                            "--auth-root-authentication-method=" + ("socket" if as_root else "normal"),
                            "--skip-test-db", "--basedir=" + str(prefix), "--datadir=" + str(data)],
                           stdout=log, stderr=log, check=True)
            server = subprocess.Popen([binary(prefix, "sbin/mariadbd", "bin/mariadbd"), "--no-defaults", "--skip-networking",
                                       *(["--user=root"] if as_root else []), "--basedir=" + str(prefix),
                                       "--datadir=" + str(data), "--socket=" + str(sock),
                                       "--pid-file=" + str(root / "pid")], stdout=log, stderr=log)
            try:
                for _ in range(300):
                    if sock.is_socket():
                        break
                    time.sleep(.1)
                client = binary(prefix, "bin/mariadb", "bin/mysql")

                def sql(query, check=True):
                    return subprocess.run([client, "--no-defaults", "--socket=" + str(sock), "--user=root", "--batch",
                                           "--skip-column-names"], input=query, text=True, capture_output=True, check=check)
                for name in (*DDL, "agent-readiness.sql", "manager-threads.sql", UNIT, UNIT):  # the unit is rerunnable
                    done = sql((FOUNDATION / name).read_text(), check=False)
                    assert done.returncode == 0, (name, done.stderr[-1500:])
                sql("""USE nexus; CALL owner_change_setup_roster(UUID(),0,'managers','1','["grok"]');
                       CALL readiness_bind_selected_managers();""")
                assert sql("SELECT COUNT(*) FROM nexus.readiness_personal_slot").stdout.strip() == "1"
                grant = sql("SHOW GRANTS FOR nexus_owner_console").stdout
                assert "readiness_selection_change" in grant, grant

                def connect():
                    return pymysql.connect(unix_socket=str(sock), user="root", database="nexus", autocommit=False,
                                           cursorclass=pymysql.cursors.DictCursor)

                def change(expected, cid, mode="subscription", method="grok_device", db=None, hold=0):
                    own = db is None
                    db = db or connect()
                    try:
                        with db.cursor() as cur:
                            result = agent_readiness.change_selection(cur, "grok", mode, method, expected, cid)
                        time.sleep(hold)  # keep owner_setup_lock while the other change waits
                        db.commit()
                        return result
                    finally:
                        if own:
                            db.close()

                def state():
                    return sql("""SELECT COALESCE(GROUP_CONCAT(CONCAT(s.connection_id,'/',c.access_method)),'-'),
                        (SELECT COUNT(*) FROM nexus.readiness_connection) FROM nexus.readiness_selected s
                        JOIN nexus.readiness_connection c ON c.connection_id=s.connection_id""").stdout.strip()

                first, second, foreign = (str(uuid.uuid4()) for _ in range(3))
                # Nothing selected: NULL is the expected original.
                assert change(first, str(uuid.uuid4())) is None and state() == "-\t0", state()
                assert change(None, first) is True, state()
                assert state() == first + "/grok_device\t1", state()
                print("PASS select with expected NULL", flush=True)
                # The original does not match: conflict, nothing changes.
                before = state()
                assert change(None, str(uuid.uuid4())) is None
                assert change(foreign, str(uuid.uuid4()), "api", "xai_api") is None
                assert state() == before, state()
                print("PASS conflict on a different original CID", flush=True)
                # Removal of a foreign CID changes nothing.
                assert change(foreign, None) is None and state() == before
                print("PASS removal of a foreign CID changes nothing", flush=True)
                # The original matches: the change goes through.
                assert change(first, second, "api", "xai_api") is True
                assert state() == second + "/xai_api\t2", state()
                print("PASS change with the matching original CID", flush=True)
                # Two concurrent changes from the same original: one passes, the other gets the conflict.
                outcomes = []
                candidates = [str(uuid.uuid4()) for _ in range(2)]

                def racer(cid, hold):
                    outcomes.append((cid, change(second, cid, hold=hold)))
                threads = [threading.Thread(target=racer, args=(candidates[0], 1.0)),
                           threading.Thread(target=racer, args=(candidates[1], 0))]
                threads[0].start()
                time.sleep(.3)
                threads[1].start()
                for t in threads:
                    t.join()
                won = [cid for cid, result in outcomes if result is True]
                lost = [cid for cid, result in outcomes if result is None]
                assert len(won) == 1 and len(lost) == 1, outcomes
                assert state() == won[0] + "/grok_device\t3", state()
                print("PASS concurrent changes: one passes, one conflicts", flush=True)
                # The own CID is removed.
                assert change(won[0], None) is False and state() == "-\t3", state()
                print("PASS removal of the own CID", flush=True)
            finally:
                server.terminate()
                server.wait(30)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mariadb-prefix", type=Path, default=Path("/usr"))
    run(parser.parse_args().mariadb_prefix)
    print("OK readiness_selection_change")
