#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""2001242: unit owner-thread-members-lean.sql keeps every row and column of owner_console_thread_members and opens far
fewer tables.

Disposable, unnetworked MariaDB (Unix socket only, --default-time-zone=+00:00); the real clean installation of this
tree (the lean view included); the console account as init-owner-db.sh creates it. The previous definition (0087,
holder-bridge-codex.sql) is created next to it as owner_console_thread_members_0087. At every stage the two views
must return the same multiset of (thread_id, provider_key, display_name, grok_bridge_ready):
  1. the owner's terms and setup (Codex and Grok managers);
  2. the Codex card's login and install-canonical-thread.sh (owner_codex_bridge_bind bound);
  3. the Grok card's login (owner_grok_bridge_bind);
  4. a second, ambiguous Grok bridge row in the canonical thread (bridge branch and readiness flag must both drop);
  5. the Grok agent's scope for the canonical thread ended.
The console role reads the lean view (as k9_xai_slot_issue does, also FOR UPDATE). Expansion: after FLUSH TABLES,
LOCK TABLES <view> READ, the session's Opened_tables delta for the old and the lean view, and EXPLAIN row counts.
No network, no credentials, no native application.
Run as an ordinary (non-root) user: python3 -B tools/test_owner_thread_members_lean_mariadb.py [--mariadb-prefix /usr]"""
import argparse
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch
import uuid

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
import test_codex_ready_holder_mariadb as base  # noqa: E402  (shared fixture helpers, unchanged)
from test_codex_ready_holder_mariadb import FOUNDATION, UNITS, HOLDER, CARD, SLOT, check, binary, unit_text, FakeLauncher  # noqa: E402

COLUMNS = "thread_id,provider_key,display_name,grok_bridge_ready"


def old_definition():
    text = (FOUNDATION / "holder-bridge-codex.sql").read_text()
    found = re.search(r"CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_thread_members AS.*?;\n", text, re.S)
    assert found, "0087 definition not found"
    return found.group(0).replace("VIEW owner_console_thread_members AS", "VIEW owner_console_thread_members_0087 AS")


def run(prefix):
    from maria_owner import OwnerStore
    from onboarding import Onboarding
    from owner_setup import OwnerSetup
    import grok_holder_login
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
        bindir = root / "bin"
        bindir.mkdir()
        (bindir / "mariadb").symlink_to(shim)
        units = []
        for commit, path in UNITS:
            target = root / Path(path).name
            target.write_text(unit_text(commit, path))
            units.append(target)
        with (root / "db.log").open("wb") as log:
            subprocess.run([binary(prefix, "bin/mariadb-install-db", "bin/mysql_install_db"), "--no-defaults",
                            "--auth-root-authentication-method=normal", "--skip-test-db", "--basedir=" + str(prefix),
                            "--datadir=" + str(data)], stdout=log, stderr=log, check=True)
            server = subprocess.Popen([binary(prefix, "sbin/mariadbd", "bin/mariadbd"), "--no-defaults",
                                       "--skip-networking", "--default-time-zone=+00:00", "--basedir=" + str(prefix),
                                       "--datadir=" + str(data), "--socket=" + str(sock),
                                       "--pid-file=" + str(root / "pid")], stdout=log, stderr=log)
            launcher = None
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
                pkg = root / "pkg"
                shutil.copytree(FOUNDATION, pkg, ignore=shutil.ignore_patterns("__pycache__"))
                subprocess.run(["sha256sum", "--strict", "-c", "SHA256SUMS"], cwd=pkg, check=True, stdout=subprocess.DEVNULL)
                release = subprocess.run(["sha256sum", "SHA256SUMS"], cwd=pkg, check=True, capture_output=True,
                                         text=True).stdout.split()[0]
                done = subprocess.run([sys.executable, "-I", "-B", "nexus_migrate.py", "apply", "--clean", "--socket",
                                       str(sock), "--release", release, "--client", str(shim)], cwd=pkg,
                                      capture_output=True, text=True)
                assert done.returncode == 0, (done.stdout[-1500:], done.stderr[-1500:])
                listed = [entry["file"] for entry in json.loads((pkg / "schema-migrations.json").read_text())["units"]]
                check("owner-thread-members-lean.sql" in listed, "the release carries the lean view unit")
                for unit in units:
                    if unit.name not in listed:
                        sql(unit.read_text())
                sql("USE nexus;\n" + old_definition())
                principal = f"unix:{os.getuid()}:{console}"
                sql(f"""CREATE USER '{console}'@'localhost' IDENTIFIED VIA unix_socket;
                        GRANT nexus_owner_console TO '{console}'@'localhost';
                        SET DEFAULT ROLE nexus_owner_console FOR '{console}'@'localhost';
                        USE nexus;
                        INSERT INTO risk_owner_install(singleton,instance_id,owner_id,principal)
                        SELECT 1,UUID(),owner_id,'{principal}' FROM owner_thread WHERE thread_key='first'""")
                cols = sql("""SELECT GROUP_CONCAT(CONCAT(COLUMN_NAME,':',COLUMN_TYPE) ORDER BY ORDINAL_POSITION)
                    FROM information_schema.COLUMNS WHERE TABLE_SCHEMA='nexus' AND TABLE_NAME='{}'""".format("owner_console_thread_members"))
                cols_old = sql("""SELECT GROUP_CONCAT(CONCAT(COLUMN_NAME,':',COLUMN_TYPE) ORDER BY ORDINAL_POSITION)
                    FROM information_schema.COLUMNS WHERE TABLE_SCHEMA='nexus' AND TABLE_NAME='owner_console_thread_members_0087'""")
                print(f"EVIDENCE columns lean={cols} old={cols_old}", flush=True)
                check([c.split(":")[0] for c in cols.split(",")] == COLUMNS.split(","),
                      "the lean view keeps the column names and order", cols)
                check(cols == cols_old, "the lean view keeps the column types of 0087", (cols, cols_old))

                def same(stage):
                    q = f"USE nexus; SELECT {COLUMNS} FROM %s ORDER BY thread_id,provider_key,display_name,grok_bridge_ready"
                    new, old = sql(q % "owner_console_thread_members"), sql(q % "owner_console_thread_members_0087")
                    print(f"EVIDENCE {stage}: rows={len(new.splitlines()) if new else 0} {new.replace(chr(10), ' ; ')!r}", flush=True)
                    check(new == old, f"{stage}: the lean view returns exactly the rows of the 0087 view", (new, old))
                    return new

                def lock_profile(statement):
                    """R7 kolo 2: the base-table rows (by primary key) that a second session cannot lock while the first
                    holds `statement` in an open transaction. Only error 1205 (lock wait timeout) counts as a conflict."""
                    import pymysql
                    probe = pymysql.connect(unix_socket=str(sock), user="root", database="nexus", autocommit=False)
                    keys = {}
                    with probe.cursor() as cur:
                        cur.execute("""SELECT k.TABLE_NAME,k.COLUMN_NAME FROM information_schema.KEY_COLUMN_USAGE k
                            JOIN information_schema.TABLES t ON t.TABLE_SCHEMA=k.TABLE_SCHEMA AND t.TABLE_NAME=k.TABLE_NAME
                            WHERE k.TABLE_SCHEMA='nexus' AND k.CONSTRAINT_NAME='PRIMARY' AND t.TABLE_TYPE='BASE TABLE'
                              AND t.ENGINE='InnoDB' ORDER BY k.TABLE_NAME,k.ORDINAL_POSITION""")
                        for table, column in cur.fetchall():
                            keys.setdefault(table, []).append(column)
                        rows = {}
                        for table, columns in keys.items():
                            cur.execute(f"SELECT {','.join('`%s`' % c for c in columns)} FROM `{table}`")
                            rows[table] = cur.fetchall()
                        probe.rollback()
                        cur.execute("SET SESSION innodb_lock_wait_timeout=1")
                    holder = subprocess.Popen([str(shim), "--no-defaults", "--socket=" + str(sock), "--batch",
                                               "--unbuffered", "--skip-column-names", "nexus"], stdin=subprocess.PIPE,
                                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                    holder.stdin.write(f"START TRANSACTION; {statement}; SELECT 'held';\n")
                    holder.stdin.flush()
                    while holder.stdout.readline().strip() != "held":
                        assert holder.poll() is None, holder.stderr.read()
                    blocked, probed = set(), 0
                    try:
                        with probe.cursor() as cur:
                            for table, columns in keys.items():
                                where = " AND ".join("`%s`<=>%%s" % c for c in columns)
                                for key in rows[table]:
                                    probed += 1
                                    try:
                                        cur.execute(f"SELECT 1 FROM `{table}` WHERE {where} FOR UPDATE", key)
                                        cur.fetchall()
                                    except pymysql.err.OperationalError as err:
                                        if err.args[0] != 1205:
                                            raise
                                        blocked.add((table,) + tuple(key))
                                    finally:
                                        probe.rollback()
                    finally:
                        holder.stdin.write("ROLLBACK;\n")
                        holder.stdin.close()
                        holder.wait(timeout=30)
                        probe.close()
                    return blocked, probed

                store = OwnerStore(str(sock))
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
                same("1. setup")
                launcher = FakeLauncher(root / "login.sock", stav="OVERENE")
                grok_holder_login.CODEX_LOGIN_SOCKET = str(root / "no-codex-quota.sock")

                def forbidden(*args, **kwargs):
                    raise AssertionError("provider or native application reached")
                grok_slot = {"provider_key": "grok", "app_installed": True, "modes": ["subscription"],
                             "access": {"methods": [{"id": "grok_device", "nexus_mode": "subscription",
                                                     "app_installed": True, "flow": "device"}]}}
                grok_card = dict(action="login", provider="grok", mode="subscription", access_method="grok_device")
                with patch("onboarding.catalogue", return_value=[SLOT, grok_slot]), \
                        patch.object(grok_holder_login, "LOGIN_SOCKET", launcher.path), \
                        patch("grok_account.begin", side_effect=forbidden), \
                        patch("codex_adapter.begin", side_effect=forbidden), \
                        patch("codex_adapter.login_state", side_effect=forbidden), \
                        patch("codex_adapter.plan", side_effect=forbidden):
                    ob = Onboarding(store)
                    ob.codex_holder_login = grok_holder_login.HolderLogin(launcher.path, provider="codex")
                    ob.holder_login = grok_holder_login.HolderLogin(launcher.path)
                    ob.invoke(dict(CARD), owner_session="owner-a")
                    sql(f"USE nexus; INSERT INTO bridge_grok_holder(login_name) VALUES('{HOLDER}')")
                    steps = root / "canonical-state"
                    steps.mkdir(mode=0o700)
                    env = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}")
                    done = subprocess.run(["sh", str(FOUNDATION / "install-canonical-thread.sh"), str(sock), str(steps)],
                                          env=env, capture_output=True, text=True)
                    check(done.returncode == 0, "install-canonical-thread.sh succeeded", done.stderr[-800:])
                    ob.invoke(dict(CARD), owner_session="owner-a")
                    rows = same("2. Codex bound in the canonical thread")
                    check(any(r.split("\t")[1] == "codex" and r.endswith("\t1") for r in rows.splitlines()),
                          "2. Codex is bridge-ready somewhere (the stage is not trivial)", rows)
                    g = ob.invoke(dict(grok_card), owner_session="owner-a")
                    gcid = g.get("connection_id")
                    rows = same("3. Grok bound")
                    # Positive control: one deliberately locked row must be the only conflict the probe reports.
                    grok_id = int(sql("USE nexus; SELECT id FROM provider WHERE provider_key='grok'"))
                    control, probed = lock_profile("SELECT id FROM provider WHERE id=%d FOR UPDATE" % grok_id)
                    print(f"EVIDENCE lock probe control: probed rows={probed} blocked={sorted(control)}", flush=True)
                    check(control == {("provider", grok_id)}, "3. the row probe catches exactly one deliberately locked row",
                          control)
                    locks = {v: lock_profile(f"SELECT COUNT(*) FROM (SELECT * FROM {v} FOR UPDATE) x")[0]
                             for v in ("owner_console_thread_members_0087", "owner_console_thread_members")}
                    print(f"EVIDENCE lock profile (rows by primary key a second session cannot lock while a FOR UPDATE "
                          f"read of the view is held): old={sorted(locks['owner_console_thread_members_0087'])} "
                          f"lean={sorted(locks['owner_console_thread_members'])}", flush=True)
                    check(locks["owner_console_thread_members_0087"] == locks["owner_console_thread_members"],
                          "3. a FOR UPDATE read of the lean view locks the same base-table rows as 0087",
                          locks["owner_console_thread_members_0087"] ^ locks["owner_console_thread_members"])
                    # A bridge row of a provider other than Grok and Codex (reviewer's counterexample): 0087 reports 1.
                    other = sql("USE nexus; SELECT id FROM provider WHERE provider_key NOT IN ('grok','codex') AND is_active=1 ORDER BY id LIMIT 1")
                    sql(f"""USE nexus; RENAME TABLE bridge_grok_launch TO qa_bridge_grok_launch;
                        CREATE VIEW bridge_grok_launch AS SELECT * FROM qa_bridge_grok_launch UNION ALL
                        SELECT l.login_name,l.agent_id,l.connection_id,l.generation,l.project_id,l.owner_id,l.thread_id,
                               l.canonical_generation,l.canonical_scope_epoch,l.access_mode,{other},l.principal,l.consent_digest,
                               l.end_by,l.issuer_lock,l.provider_key
                        FROM qa_bridge_grok_launch l WHERE l.provider_key='grok'""")
                    sql("FLUSH TABLES")
                    rows = same("3b. one bridge row of another provider")
                    check(any(r.endswith("\t1") and r.split("\t")[1] not in ("grok", "codex") for r in rows.splitlines()),
                          "3b. the other provider's bridge row is present and ready (the stage is not trivial)", rows)
                    sql("USE nexus; DROP VIEW bridge_grok_launch; RENAME TABLE qa_bridge_grok_launch TO bridge_grok_launch; FLUSH TABLES")
                    check(any(r.split("\t")[1] == "grok" and r.endswith("\t1") for r in rows.splitlines()),
                          "3. Grok is bridge-ready somewhere (the stage is not trivial)", rows)
                    thread, agent = sql(f"""USE nexus; SELECT CONCAT_WS('|',thread_id,agent_id) FROM bridge_grok_launch
                        WHERE provider_key='grok' AND connection_id='{gcid}'""").split("|")
                    # 4. a second scope row of another Grok agent in the same thread is not created here (it would need
                    # a second seat); an ambiguous pair is made by a second task_agent_binding of the same agent.
                    sql(f"""USE nexus; INSERT INTO task_agent_binding(agent_id,login_name,valid_from)
                        SELECT agent_id,CONCAT(login_name,'-2'),valid_from FROM task_agent_binding WHERE agent_id={agent} LIMIT 1""")
                    n = sql(f"USE nexus; SELECT COUNT(*) FROM bridge_grok_launch WHERE thread_id={thread} AND provider_key='grok'")
                    print(f"EVIDENCE 4. Grok bridge rows in thread {thread}: {n}", flush=True)
                    same(f"4. ambiguous Grok bridge ({n} rows)")
                    sql(f"USE nexus; DELETE FROM task_agent_binding WHERE agent_id={agent} AND login_name LIKE '%-2'")
                    sql(f"USE nexus; DELETE FROM task_agent_scope WHERE agent_id={agent} AND thread_id={thread}")
                    same("5. Grok scope ended")
                with store.cursor() as cur:
                    cur.execute("SELECT COUNT(*) AS n FROM owner_console_thread_members")
                    seen = cur.fetchone()["n"]
                    cur.execute("SELECT thread_id,provider_key FROM owner_console_thread_members WHERE provider_key='codex' FOR UPDATE")
                    locked = cur.fetchall()
                check(seen >= 1 and len(locked) >= 1, "the console role reads the lean view, also FOR UPDATE", (seen, locked))

                def opened(view):
                    out = sql(f"""USE nexus; FLUSH TABLES; SELECT VARIABLE_VALUE FROM information_schema.SESSION_STATUS WHERE VARIABLE_NAME='OPENED_TABLES';
                        LOCK TABLES {view} READ; SELECT VARIABLE_VALUE FROM information_schema.SESSION_STATUS WHERE VARIABLE_NAME='OPENED_TABLES';
                        UNLOCK TABLES; SELECT COUNT(*) FROM (SELECT 1) x""").split()
                    return int(out[1]) - int(out[0])

                def explained(view):
                    return len(sql(f"USE nexus; EXPLAIN SELECT * FROM {view}").splitlines())
                old_open, new_open = opened("owner_console_thread_members_0087"), opened("owner_console_thread_members")
                old_plan, new_plan = explained("owner_console_thread_members_0087"), explained("owner_console_thread_members")
                print(f"EVIDENCE expansion: LOCK TABLES opened tables old={old_open} lean={new_open}; EXPLAIN rows old={old_plan} lean={new_plan}", flush=True)
                check(new_open < old_open and new_plan < old_plan, "the lean view opens fewer tables and plans fewer steps",
                      (old_open, new_open, old_plan, new_plan))
            finally:
                if launcher:
                    launcher.close()
                server.terminate()
                server.wait(timeout=60)
    print(f"RESULT PASS={base.RESULTS['PASS']} FAIL={base.RESULTS['FAIL']}", flush=True)
    return 1 if base.RESULTS["FAIL"] else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mariadb-prefix", default="/usr")
    sys.exit(run(Path(parser.parse_args().mariadb_prefix)))
