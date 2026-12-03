#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Cold-copy compatibility rehearsal. Accepts only release inputs, never a live database."""
import argparse
import contextlib
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
import zipfile

BASELINE = "efb45e87322f3836dc17390f2a89c1f53551d57feffb85d9bb3021f181097417"
CANDIDATE = "dbf7168553bbba30553a6f2b4ee7a6b8a062edbea284deb4aec67e3f85faff26"
GUI_CANDIDATE = "71cf088a7bad83effa554f8ecf7c1cf19cba2df77825bc18c6ae73bad038f9e4"
TABLES = ("risk_owner_decision", "owner_setup_decision", "owner_migration_attempt", "browser_first_install")


def release(path, expected):
    with zipfile.ZipFile(path) as archive:
        prefix = "" if "SHA256SUMS" in archive.namelist() else "foundation/"
        manifest = archive.read(prefix + "SHA256SUMS")
        assert hashlib.sha256(manifest).hexdigest() == expected
        result = {}
        # Read only files named by the expected manifest. Never extract the archive.
        for line in manifest.decode("ascii").splitlines():
            digest, name = line.split("  ")
            data = archive.read(prefix + name)
            assert hashlib.sha256(data).hexdigest() == digest
            result[name] = data
        assert len(archive.infolist()) == len(result) + 1 + int(bool(prefix))
        return result


SEED = """
SET @owner=(SELECT id FROM person WHERE person_key='foundation-owner'), @inst=UUID();
INSERT INTO browser_first_install(singleton,consumed_at) VALUES(1,UTC_TIMESTAMP(6));
INSERT INTO risk_owner_install VALUES(1,@inst,@owner,'fixture-owner');
INSERT INTO risk_owner_terms VALUES(SHA2('synthetic',256),'synthetic');
INSERT INTO risk_owner_decision(instance_id,owner_id,digest,accepted) VALUES(@inst,@owner,SHA2('synthetic',256),1);
INSERT INTO owner_setup_decision(revision,owner_id,request_id,step,choice) VALUES(1,@owner,UUID(),'path','migration');
INSERT INTO owner_migration_attempt(request_id,thread_id,provider_id,attempt_no,run_id,status,reply,handbook_revision,runtime_app)
SELECT UUID(),t.id,p.id,1,UUID(),'answered','synthetic reply',1,'fixture' FROM owner_thread t JOIN provider p ON p.provider_key='codex' WHERE t.thread_key='first';
"""


def migration_groups(old, new, gui):
    changed = {n for n in set(old) | set(new) if n.endswith(".sql") and old.get(n) != new.get(n)}
    names = {"browser-first.sql", "project-import.sql"}
    if gui:
        names.update({"agent-readiness.sql", "subscription-calendar.sql"})
    assert changed == names
    baseline = old["browser-first.sql"]
    assert new["browser-first.sql"].startswith(baseline)
    steps = [new["browser-first.sql"][len(baseline):], new["project-import.sql"]]
    if gui:
        # Only the ALTER and its new triggers changed in this pinned readiness schema.
        name = "agent-readiness.sql"
        marker = b"ALTER TABLE owner_migration_attempt"
        tail = b"-- Appending an enum keeps previous wire values"
        before, previous = old[name].split(marker, 1)
        after, revised = new[name].split(marker, 1)
        original, rest = previous.split(tail, 1)
        additional, unchanged = revised.split(tail, 1)
        assert before == after and rest == unchanged
        assert b"plan_claimed" not in original and b"protect_cluster_plan" in additional
        steps.extend([marker + additional, new["subscription-calendar.sql"]])
    return [step.decode() for step in steps]


def rehearsal(old, new, prefix, root, gui):
    env = dict(os.environ, LD_LIBRARY_PATH=str(prefix / "lib/x86_64-linux-gnu"))
    root.chmod(0o711)  # The private socket is tested using a second Unix identity.
    base = root / "baseline"
    candidate = root / "candidate"
    sock = root / "m.sock"
    log = (root / "log").open("wb")

    def sql(statement, schema=True, user="root"):
        args = [prefix/"bin/mariadb", "--no-defaults", "--protocol=socket", "--socket="+str(sock),
                "--user="+user, "--batch", "--skip-column-names"]
        if schema:
            args.append("nexus")
        if user != "root":
            args = ["runuser","-u",user,"--","env","LD_LIBRARY_PATH="+env["LD_LIBRARY_PATH"],*args]
        return subprocess.run(args, input=statement, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env=env, text=True, check=True, timeout=30).stdout

    @contextlib.contextmanager
    def server(directory):
        process = subprocess.Popen([prefix/"sbin/mariadbd", "--no-defaults", "--skip-networking", "--user=root",
            "--basedir="+str(prefix), "--datadir="+str(directory), "--socket="+str(sock),
            "--pid-file="+str(root/"pid")], env=env, stdout=log, stderr=log)
        try:
            for _ in range(150):
                if process.poll() is not None:
                    raise RuntimeError("private database startup failed")
                if sock.is_socket():
                    try:
                        sql("SELECT 1", False)
                        break
                    except subprocess.CalledProcessError:
                        pass
                time.sleep(.1)
            else:
                raise RuntimeError("private database timed out")
            yield
        finally:
            process.terminate()
            process.wait(30)
            assert not sock.exists()

    def candidate_objects():
        return sql("""SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE()
          AND TABLE_NAME IN ('browser_owner_device','browser_owner_device_current',
            'owner_imported_project','owner_console_project_import')
          UNION ALL SELECT ROUTINE_NAME FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA=DATABASE()
          AND ROUTINE_NAME IN ('browser_owner_device_forget','browser_owner_device_remember',
            'owner_import_project_row','owner_lock_project_import')""").splitlines()

    history_columns = {}
    def history():
        # A migration may append columns. Compare all previously stored columns.
        return {name: sql(f"SELECT {columns} FROM {name} ORDER BY 1") for name, columns in history_columns.items()}

    def cluster_objects():
        return sql("""SELECT COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE()
          AND TABLE_NAME='owner_migration_attempt' AND COLUMN_NAME IN ('plan_claimed','plan_cluster_uuid')
          UNION ALL SELECT TRIGGER_NAME FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA=DATABASE()
          AND TRIGGER_NAME IN ('qualify_cluster_plan','protect_cluster_plan')""").splitlines()

    def calendar_objects():
        return sql("""SELECT TABLE_NAME FROM information_schema.VIEWS WHERE TABLE_SCHEMA=DATABASE()
          AND TABLE_NAME IN ('owner_calendar_subscriptions','owner_calendar_charges','owner_calendar_agents','owner_calendar_providers')
          UNION ALL SELECT ROUTINE_NAME FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA=DATABASE()
          AND ROUTINE_NAME='owner_save_schedule'""").splitlines()

    steps = migration_groups(old, new, gui)
    for name in set(old)|set(new):
        if name.endswith((".service",".socket",".timer",".conf")) or name.startswith("lan_tls"):
            assert old.get(name) == new.get(name), name
    subprocess.run([prefix/"bin/mariadb-install-db","--no-defaults","--force","--skip-test-db",
                    "--basedir="+str(prefix),"--datadir="+str(base)], env=env, stdout=log, stderr=log, check=True)
    with server(base):
        for name in re.findall(r"^db < ([\w-]+\.sql)$",old["init-owner-db.sh"].decode(),re.M):
            sql(old[name].decode(),False)
        sql("CREATE USER nobody@localhost IDENTIFIED VIA unix_socket; GRANT nexus_owner_console TO nobody@localhost; SET DEFAULT ROLE nexus_owner_console FOR nobody@localhost;")
        try:
            sql(SEED)
            sql(Path(__file__).with_name("test_calendar_fixture.sql").read_text())
            for name in (*TABLES,"subscription","payment_event","seat","seat_limit_window","agent"):
                columns = [row.split()[0] for row in sql("SHOW COLUMNS FROM "+name).splitlines()]
                assert columns and all(re.fullmatch(r"[a-z0-9_]+", col) for col in columns)
                history_columns[name] = ",".join(chr(96)+col+chr(96) for col in columns)
        except subprocess.CalledProcessError as error:
            raise RuntimeError(error.stderr) from error
        expected = history()
        assert all(rows.strip() for rows in expected.values())
    for fail_after in [*range(1, len(steps)+1), None]:
        shutil.copytree(base, candidate)
        try:
            with server(candidate):
                assert not candidate_objects(), "unowned schema object"
                for i, ddl in enumerate(steps,1):
                    sql(ddl)
                    assert len(candidate_objects()) == 4*min(i,2)
                    assert len(cluster_objects()) == (4 if i>=3 else 0)
                    assert len(calendar_objects()) == (5 if i>=4 else 0)
                    if i == fail_after:
                        raise InterruptedError("synthetic validation failure with candidate writers fenced")
                assert history() == expected
                assert not sql("SELECT * FROM browser_first_open")
                if gui:
                    assert sql("SELECT plan_name FROM owner_calendar_subscriptions",user="nobody").strip()=="Fixture plan"
                    assert sql("SELECT COUNT(*) FROM owner_calendar_charges WHERE currency='EUR' AND amount=4.00",user="nobody").strip()=="1"
                    assert sql("SELECT COUNT(*) FROM owner_migration_attempt WHERE plan_cluster_uuid IS NULL AND plan_claimed=0").strip()=="1"
                for table in ("browser_owner_device", "owner_imported_project"):
                    try:
                        sql("SELECT * FROM "+table, user="nobody")
                    except subprocess.CalledProcessError as error:
                        assert "1142" in error.stderr
                    else:
                        raise AssertionError("unexpected base table access")
                sql("SELECT * FROM browser_owner_device_current", user="nobody")
                sql("CALL owner_import_project_row('sample','Synthetic project',NULL,SHA2('sample',256));", user="nobody")
                assert sql("SELECT COUNT(*) FROM owner_imported_project").strip() == "1"
        except InterruptedError:
            assert fail_after is not None
            # This is the pre-admission return only. Start the unchanged store after candidate is down.
            with server(base):
                assert history() == expected
                assert not candidate_objects() and not cluster_objects() and not calendar_objects()
                assert not sql("SHOW TABLES LIKE 'owner_imported_project'")
                assert not sql("SHOW TABLES LIKE 'browser_owner_device'")
        shutil.rmtree(candidate)
    log.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("baseline",type=Path)
    p.add_argument("candidate",type=Path)
    p.add_argument("--mariadb-prefix",type=Path,required=True)
    p.add_argument("--gui-release", action="store_true", help="Exercise the pinned Windows GUI and calendar release schema")
    args = p.parse_args()
    pin = GUI_CANDIDATE if args.gui_release else CANDIDATE
    with tempfile.TemporaryDirectory(prefix="nexus-compat-") as work:
        rehearsal(release(args.baseline,BASELINE),release(args.candidate,pin),
                  args.mariadb_prefix.resolve(),Path(work),args.gui_release)
    print(f"PASS: baseline history, {4 if args.gui_release else 2} fenced DB returns, candidate import, closed enrollment")
