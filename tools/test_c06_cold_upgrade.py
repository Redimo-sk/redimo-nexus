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


def rehearsal(old, new, prefix, root):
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

    def history():
        rows = [sql("SELECT * FROM "+name+" ORDER BY 1") for name in TABLES]
        assert all(len(row.splitlines()) == 1 for row in rows)
        return rows

    assert {name for name in set(old)|set(new) if name.endswith(".sql") and old.get(name)!=new.get(name)} == {
        "browser-first.sql", "project-import.sql"}
    assert new["browser-first.sql"].startswith(old["browser-first.sql"])
    delta = new["browser-first.sql"][len(old["browser-first.sql"]):].decode()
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
        except subprocess.CalledProcessError as error:
            raise RuntimeError(error.stderr) from error
        expected = history()
    for fail_after in (1, 2, None):
        shutil.copytree(base, candidate)
        try:
            with server(candidate):
                assert not candidate_objects(), "unowned schema object"
                for i, ddl in enumerate((delta, new["project-import.sql"].decode()),1):
                    sql(ddl)
                    assert len(candidate_objects()) == 4*i
                    if i == fail_after:
                        raise InterruptedError("synthetic validation failure with candidate writers fenced")
                assert history() == expected
                assert not sql("SELECT * FROM browser_first_open")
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
                assert not candidate_objects()
                assert not sql("SHOW TABLES LIKE 'owner_imported_project'")
                assert not sql("SHOW TABLES LIKE 'browser_owner_device'")
        shutil.rmtree(candidate)
    log.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("baseline",type=Path)
    p.add_argument("candidate",type=Path)
    p.add_argument("--mariadb-prefix",type=Path,required=True)
    args = p.parse_args()
    with tempfile.TemporaryDirectory(prefix="nexus-compat-") as work:
        rehearsal(release(args.baseline,BASELINE),release(args.candidate,CANDIDATE),
                  args.mariadb_prefix.resolve(),Path(work))
    print("PASS: baseline history, two fenced automatic DB returns, candidate import, closed enrollment")
