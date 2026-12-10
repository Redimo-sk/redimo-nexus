#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""R6a.3c: the Codex selection against a disposable, unnetworked MariaDB (Unix socket only).

Schema as in test_readiness_selection_change plus the Codex readiness unit. Then:
readiness_selection_change creates the chatgpt_device selection with expected NULL (the card's login);
a second creation with expected NULL conflicts; owner_codex_readiness('revoke') with a foreign CID
changes nothing (changed=0); with the own CID it removes exactly that selection.
Run: python3 tools/test_codex_selection_mariadb.py [--mariadb-prefix /usr]   (as root or an ordinary user)"""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid

TOOLS = Path(__file__).resolve().parent
FOUNDATION = TOOLS.parent / "foundation"
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(FOUNDATION))
from test_agent_readiness import DDL  # noqa: E402
import agent_readiness  # noqa: E402

UNITS = ("agent-readiness.sql", "manager-threads.sql", "readiness-selection-change.sql", "codex-personal-readiness.sql")


def lease_table():
    """Only the mcp_launch_lease table (task-book-mcp.sql) and task_now() (task-book.sql) that
    owner_codex_readiness uses; the rest of those units needs the whole task book."""
    text = (FOUNDATION / "task-book-mcp.sql").read_text()
    start = text.index("CREATE TABLE IF NOT EXISTS mcp_launch_lease")
    table = text[start:text.index(") ENGINE=InnoDB;", start) + len(") ENGINE=InnoDB;")]
    text = (FOUNDATION / "task-book.sql").read_text()
    start = text.index("CREATE OR REPLACE FUNCTION task_now()")
    function = text[start:text.index("//", start) + 2]
    return "USE nexus;\n" + table + "\nDELIMITER //\n" + function + "\nDELIMITER ;\n"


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
                for name in (*DDL, *UNITS):
                    done = sql((FOUNDATION / name).read_text(), check=False)
                    assert done.returncode == 0, (name, done.stderr[-1500:])
                done = sql(lease_table(), check=False)
                assert done.returncode == 0, done.stderr[-1500:]
                sql("""USE nexus; CALL owner_change_setup_roster(UUID(),0,'managers','1','["codex"]');
                       CALL readiness_bind_selected_managers();""")
                assert sql("SELECT COUNT(*) FROM nexus.readiness_personal_slot").stdout.strip() == "1"
                sql("""USE nexus; INSERT IGNORE INTO owner_manager_identity
                       SELECT provider_id,agent_id FROM readiness_personal_slot""")

                def connect():
                    return pymysql.connect(unix_socket=str(sock), user="root", database="nexus", autocommit=False,
                                           cursorclass=pymysql.cursors.DictCursor)

                def change(expected, cid):
                    db = connect()
                    try:
                        with db.cursor() as cur:
                            result = agent_readiness.change_selection(cur, "codex", "subscription", "chatgpt_device",
                                                                      expected, cid)
                        db.commit()
                        return result
                    finally:
                        db.close()

                def revoke(cid):
                    db = connect()
                    try:
                        with db.cursor() as cur:
                            cur.execute("CALL owner_codex_readiness(%s,%s)", ("revoke", cid))
                            result = cur.fetchone()
                        db.commit()
                        return result["changed"]
                    finally:
                        db.close()

                def state():
                    return sql("""SELECT COALESCE(GROUP_CONCAT(CONCAT(s.connection_id,'/',c.access_method)),'-'),
                        (SELECT COUNT(*) FROM nexus.readiness_connection) FROM nexus.readiness_selected s
                        JOIN nexus.readiness_connection c ON c.connection_id=s.connection_id""").stdout.strip()

                first, foreign = str(uuid.uuid4()), str(uuid.uuid4())
                assert change(None, first) is True, state()
                assert state() == first + "/chatgpt_device\t1", state()
                print("PASS Codex selection created with expected NULL", flush=True)
                before = state()
                assert change(None, str(uuid.uuid4())) is None and state() == before, state()
                print("PASS a second creation with expected NULL conflicts, no second CID", flush=True)
                assert revoke(foreign) == 0 and state() == before, state()
                print("PASS owner_codex_readiness('revoke') with a foreign CID changes nothing", flush=True)
                assert revoke(first) == 1 and state() == "-\t1", state()
                print("PASS owner_codex_readiness('revoke') with the own CID removes exactly it", flush=True)
            finally:
                server.terminate()
                server.wait(30)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mariadb-prefix", type=Path, default=Path("/usr"))
    run(parser.parse_args().mariadb_prefix)
    print("OK codex selection on MariaDB")
