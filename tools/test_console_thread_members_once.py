#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""0091: owner_console_thread_members reads every helper view once and keeps 0087's columns and rows.

A. Equivalence: on a disposable, unnetworked MariaDB the 0087 body (holder-bridge-codex.sql) and the 0091 body run over
   stand-in tables for their nine sources; random rounds (duplicates, inactive or missing providers, letter case,
   threads outside the console, launch rows alone or not, nominated or not) must give the same rows, counted.
B. Clean installation (nexus_migrate.py apply --clean, the manifest's units): the view's column types equal those of
   0087; its expansion (base tables after expanding views) and that of every view on it go down; re-applying 0091 is
   idempotent; the first SELECT COUNT(*) of p4_chat_work opens fewer tables.
Run as an ordinary user: python3 -B tools/test_console_thread_members_once.py [--rounds N] [--mariadb-prefix /usr]"""
import argparse
import json
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent.parent
FOUNDATION = ROOT / "foundation"
VIEW = "owner_console_thread_members"


def body(path):
    text = (FOUNDATION / path).read_text()
    start = text.index(f"CREATE OR REPLACE SQL SECURITY DEFINER VIEW {VIEW} AS")
    return text[start:text.index(";\n", start) + 1]


def binary(prefix, *names):
    return next(str(prefix / name) for name in names if (prefix / name).exists())


STAND_INS = """
CREATE TABLE owner_thread(id INT PRIMARY KEY,thread_key VARCHAR(40) NOT NULL,project_id INT NULL);
CREATE TABLE owner_console_threads(id INT PRIMARY KEY);
CREATE TABLE owner_setup_commits(revision INT NOT NULL,start_revision INT NOT NULL);
CREATE TABLE owner_setup_members(start_revision INT NOT NULL,provider_id INT NOT NULL);
CREATE TABLE provider(id INT PRIMARY KEY,provider_key VARCHAR(40) NOT NULL,display_name VARCHAR(80) NOT NULL,
                      is_active TINYINT(1) NOT NULL);
CREATE TABLE owner_project_manager_members(thread_id INT NOT NULL,provider_id INT NOT NULL);
CREATE TABLE owner_manager_thread_live(thread_id INT NOT NULL,provider_key VARCHAR(40) NOT NULL);
CREATE TABLE canonical_unique_manager(thread INT NOT NULL,provider_id INT NOT NULL,provider_key VARCHAR(40) NOT NULL,
                                      display_name VARCHAR(80) NOT NULL,PRIMARY KEY(thread,provider_id));
CREATE TABLE bridge_grok_launch(thread_id INT NOT NULL,provider_id INT NOT NULL);
"""
TABLES = ("owner_thread", "owner_console_threads", "owner_setup_commits", "owner_setup_members", "provider",
          "owner_project_manager_members", "owner_manager_thread_live", "canonical_unique_manager",
          "bridge_grok_launch")


def fill(rng):
    """One random state of the nine sources (values in SQL)."""
    threads = list(range(1, rng.randint(2, 7)))
    keys = ["grok", "codex", "claude", "mistral", "Grok", "CODEX"]
    providers = rng.sample(range(1, 7), rng.randint(1, 5))
    rows = {t: [] for t in TABLES}
    for t in threads:
        rows["owner_thread"].append((t, repr(rng.choice(["first", "first", "mgr-a", "p-1", "x"])),
                                     rng.choice(["NULL", "NULL", "1", "2"])))
        if rng.random() < .7:
            rows["owner_console_threads"].append((t,))
    used = set()
    for pid in providers:
        key = rng.choice(keys)
        while key.lower() in used and len(used) < 4:
            key = rng.choice(keys)
        used.add(key.lower())
        rows["provider"].append((pid, repr(key), repr("Name %d" % pid), rng.choice([1, 1, 1, 0])))
    for rev in range(1, rng.randint(1, 4)):
        rows["owner_setup_commits"].append((rev, rng.randint(1, rev)))
    ids = providers + [9]
    for _ in range(rng.randint(0, 6)):
        rows["owner_setup_members"].append((rng.randint(1, 3), rng.choice(ids)))
    ghosts = threads + [8]
    for _ in range(rng.randint(0, 5)):
        rows["owner_project_manager_members"].append((rng.choice(ghosts), rng.choice(ids)))
    for _ in range(rng.randint(0, 4)):
        rows["owner_manager_thread_live"].append((rng.choice(ghosts), repr(rng.choice(keys + ["kimi"]))))
    pairs = set()
    for _ in range(rng.randint(0, 4)):
        pair = (rng.choice(ghosts), rng.choice(ids))
        if pair not in pairs:
            pairs.add(pair)
            rows["canonical_unique_manager"].append((*pair, repr(rng.choice(keys)), repr("Nominated %d" % pair[1])))
    for _ in range(rng.randint(0, 7)):
        rows["bridge_grok_launch"].append((rng.choice(ghosts), rng.choice(ids)))
    script = ["DELETE FROM %s;" % t for t in TABLES]
    for table, values in rows.items():
        if values:
            script.append("INSERT INTO %s VALUES %s;" % (table, ",".join(
                "(" + ",".join(str(v) for v in row) + ")" for row in values)))
    return "\n".join(script)


PROBE = ("SELECT CONCAT_WS('|',IFNULL(thread_id,'N'),IFNULL(HEX(provider_key),'N'),IFNULL(HEX(display_name),'N'),"
         "IFNULL(grok_bridge_ready,'N')) FROM {v} ORDER BY 1;")


def expansion(sql):
    """Base tables of every view after expanding the views it reads, counted per reference."""
    rows = sql("SELECT TABLE_NAME,VIEW_DEFINITION FROM information_schema.VIEWS WHERE TABLE_SCHEMA='nexus'")
    views = {}
    for line in rows.splitlines():
        name, _, definition = line.partition("\t")
        views[name] = re.findall(r"`nexus`\.`([A-Za-z0-9_]+)`", definition.replace("\\`", "`"))
    memo = {}

    def size(name, path=()):
        if name not in views:
            return 1
        if name in memo:
            return memo[name]
        assert name not in path, path
        memo[name] = sum(size(ref, path + (name,)) for ref in views[name])
        return memo[name]
    return {name: size(name) for name in views}, views


def dependents(views, name):
    found, todo = set(), [name]
    while todo:
        current = todo.pop()
        for view, refs in views.items():
            if current in refs and view not in found:
                found.add(view)
                todo.append(view)
    return found


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, default=600)
    parser.add_argument("--mariadb-prefix", default="/usr")
    args = parser.parse_args()
    prefix = Path(args.mariadb_prefix)
    assert os.getuid() != 0
    old, new = body("holder-bridge-codex.sql"), body("console-thread-members-once.sql")
    report = {}
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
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

                def sql(query, database=""):
                    done = subprocess.run([str(shim), "--no-defaults", "--socket=" + str(sock), "--batch",
                                           "--skip-column-names", "--raw"] + ([database] if database else []),
                                          input=query, text=True, capture_output=True)
                    assert done.returncode == 0, done.stderr[-1500:]
                    return done.stdout.strip("\n")
                assert sql("SELECT @@skip_networking") == "1"
                # ---- A: equivalence over stand-in sources ------------------------------------------------------
                sql("CREATE DATABASE fz")
                sql(STAND_INS, "fz")
                sql(old.replace(VIEW, "v0087", 1) + "\n" + new.replace(VIEW, "v0091", 1), "fz")
                rng, listed, ready, launch_rows = random.Random(20261212), 0, 0, 0
                for round_no in range(args.rounds):
                    out = sql(fill(rng) + "\n" + PROBE.format(v="v0087") + "SELECT '--';" + PROBE.format(v="v0091"),
                              "fz")
                    before, _, after = out.partition("--")
                    before, after = before.split(), after.split()
                    assert before == after, (round_no, before, after)
                    listed += len(before)
                    ready += sum(row.endswith("|1") for row in before)
                assert args.rounds == 0 or (listed > args.rounds and ready > 0), (listed, ready)
                report["equivalence"] = {"rounds": args.rounds, "rows_compared": listed, "ready_rows": ready}
                print("OK A: 0087 and 0091 give the same rows in %d random rounds (%d rows, %d ready)"
                      % (args.rounds, listed, ready), flush=True)
                # ---- B: clean installation ---------------------------------------------------------------------
                pkg = root / "pkg"
                shutil.copytree(FOUNDATION, pkg, ignore=shutil.ignore_patterns("__pycache__"))
                release = subprocess.run(["sha256sum", "SHA256SUMS"], cwd=pkg, check=True, capture_output=True,
                                         text=True).stdout.split()[0]
                # The real migrator; only its host-wide lock file is moved into the disposable directory (the
                # workshop's /run/lock file belongs to another user).
                runner = ("import sys;sys.path.insert(0,'.');import nexus_migrate as m;m.LOCK=sys.argv[1];"
                          "sys.argv=['nexus_migrate.py']+sys.argv[2:];sys.exit(m.main())")
                done = subprocess.run([sys.executable, "-I", "-B", "-c", runner, str(root / "migrate.lock"), "apply",
                                       "--clean", "--socket", str(sock), "--release", release, "--client", str(shim)],
                                      cwd=pkg, capture_output=True, text=True)
                assert done.returncode == 0, (done.stdout[-1500:], done.stderr[-1500:])
                print("clean installation applied", flush=True)
                last = sql("SELECT CONCAT(unit_id,' ',file_name,' ',state) FROM schema_migration ORDER BY seq DESC "
                           "LIMIT 1", "nexus")
                manifest = json.loads((pkg / "schema-migrations.json").read_text())["units"]
                assert last == "%s console-thread-members-once.sql applied" % manifest[-1]["id"], last
                columns = ("SELECT COLUMN_NAME,COLUMN_TYPE,IS_NULLABLE,IFNULL(CHARACTER_SET_NAME,''),"
                           "IFNULL(COLLATION_NAME,'') FROM information_schema.COLUMNS WHERE TABLE_SCHEMA='nexus' "
                           "AND TABLE_NAME='{v}' ORDER BY ORDINAL_POSITION")
                after_cols = sql(columns.format(v=VIEW))
                after_size, views = expansion(sql)
                print("expansion 0091 %s; sources %s" % (after_size[VIEW], json.dumps(
                    {ref: after_size.get(ref, 1) for ref in views[VIEW]})), flush=True)
                deps = sorted(dependents(views, VIEW))
                count = "FLUSH TABLES; FLUSH STATUS; SELECT COUNT(*) FROM p4_chat_work; " \
                        "SHOW SESSION STATUS LIKE 'Opened_tables';"
                opened_after = sql(count, "nexus").split()[-1]
                rows_after = sql(PROBE.format(v=VIEW), "nexus")
                sql(old, "nexus")                      # the 0087 body again, for the comparison
                before_cols = sql(columns.format(v=VIEW))
                before_size, _ = expansion(sql)
                opened_before = sql(count, "nexus").split()[-1]
                rows_before = sql(PROBE.format(v=VIEW), "nexus")
                sql((FOUNDATION / "console-thread-members-once.sql").read_text(), "nexus")   # re-applied
                again_size, _ = expansion(sql)
                assert before_cols == after_cols, (before_cols, after_cols)
                assert rows_before == rows_after
                assert again_size == after_size
                total = lambda sizes: sum(sizes[v] for v in deps + [VIEW])
                report["expansion"] = {VIEW: [before_size[VIEW], after_size[VIEW]],
                                       "dependents": len(deps), "sum_with_dependents": [total(before_size),
                                                                                       total(after_size)],
                                       "all_views_sum": [sum(before_size.values()), sum(after_size.values())],
                                       "largest": {v: [before_size[v], after_size[v]] for v in
                                                   sorted(deps, key=lambda v: -before_size[v])[:6]},
                                       "p4_chat_work_opened_tables": [int(opened_before), int(opened_after)]}
                report["expansion"]["sources_0091"] = {ref: after_size.get(ref, 1) for ref in views[VIEW]}
                print("MEASURED %s" % json.dumps(report["expansion"]), flush=True)
                # Each large helper view is read exactly once (0087 read bridge_grok_launch five and
                # canonical_unique_manager two times); the expansion is then the sum of the sources. Only the small
                # owner_setup_commits (join and MAX subquery, as in 0087) and the tables owner_thread and provider are
                # read twice. Its floor while the rows stay those of 0087: the personal manager thread (0084) and the
                # canonical manager need their two helper views.
                for helper in ("bridge_grok_launch", "canonical_unique_manager", "owner_manager_thread_live",
                               "owner_console_threads", "owner_project_manager_members", "owner_setup_members"):
                    assert views[VIEW].count(helper) == 1, (helper, views[VIEW])
                assert after_size[VIEW] == sum(after_size.get(ref, 1) for ref in views[VIEW])
                assert after_size[VIEW] < before_size[VIEW] / 2, (before_size[VIEW], after_size[VIEW])
                assert total(after_size) < total(before_size) * .6
                assert all(after_size[v] <= before_size[v] for v in deps)
                assert int(opened_after) < int(opened_before)
                print("OK B: same column types and rows on the clean installation", flush=True)
            finally:
                server.terminate()
                server.wait(30)
    print(json.dumps({"result": "ok", **report}))


if __name__ == "__main__":
    main()
