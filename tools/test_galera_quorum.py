#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
"""Ubuntu 24.04 Galera trial. Bootstrap and kill only disposable, namespace-local servers."""

import concurrent.futures
import hashlib
import os
import pwd
from pathlib import Path
import select
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid

B = Path(os.environ.get("B", "/usr")).resolve()
PROVIDER = Path(os.environ.get("GALERA_PROVIDER", "/usr/lib/galera/libgalera_smm.so")).resolve()
FOUNDATION = Path(__file__).resolve().parents[1] / "foundation"


def run(*args, **kwargs):
    return subprocess.run(args, check=True, timeout=90, **kwargs)


class Node:
    def __init__(self, root, number):
        self.home = root / str(number)
        self.home.mkdir()
        self.addr = "127.0.0.1"
        self.sql_port = 33060 + number
        self.port = 4600 + number
        self.sock = self.home / "db.sock"
        self.process = None
        self.config = self.home / "node.cnf"
        self.config.write_text(f"""[mysqld]
basedir={B}
datadir={self.home}/data
user=nobody
socket={self.sock}
pid-file={self.home}/db.pid
log-error={self.home}/db.log
lc-messages-dir={B}/share/mysql
bind-address={self.addr}
port={self.sql_port}
skip-name-resolve
innodb-buffer-pool-size=64M
innodb-autoinc-lock-mode=2
binlog-format=ROW
default-storage-engine=InnoDB
wsrep-on=ON
wsrep-provider={root}/galera.so
wsrep-cluster-name=nexus-disposable
wsrep-cluster-address=gcomm://127.0.0.1:4601
wsrep-node-name=test-{number}
wsrep-node-incoming-address={self.addr}:{self.sql_port}
wsrep-node-address={self.addr}:{self.port}
wsrep-provider-options=gmcast.listen_addr=tcp://{self.addr}:{self.port};ist.recv_addr={self.addr}:{4700 + number};gcache.size=16M
wsrep-sst-method=rsync
wsrep-sst-receive-address={self.addr}:{4800 + number}
""")

    def start(self, bootstrap=False):
        args = [B / "sbin/mariadbd", f"--defaults-file={self.config}"]
        if bootstrap:
            args.append("--wsrep-new-cluster")
        self.process = subprocess.Popen(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )

    def client(self):
        return [
            B / "bin/mariadb",
            "--no-defaults",
            "--protocol=socket",
            f"--socket={self.sock}",
            "-uroot",
            "--batch",
            "--skip-column-names",
        ]

    def sql(self, statement, check=True):
        result = subprocess.run(
            [*self.client(), "-e", statement], capture_output=True, text=True, timeout=12
        )
        if check:
            result.check_returncode()
        return result

    def stop(self, crash=False):
        if self.process is None:
            return
        if self.process.poll() is None:
            if crash:
                self.process.kill()
            else:
                self.process.terminate()
        self.process.wait(timeout=45)
        self.process = None

    def wait(self, size, primary=True):
        want = ("Primary" if primary else "non-Primary", str(size), "ON" if primary else "OFF")
        deadline = time.monotonic() + 65
        while time.monotonic() < deadline and self.process.poll() is None:
            state = self.sql(
                "SHOW GLOBAL STATUS WHERE Variable_name IN ('wsrep_cluster_status','wsrep_cluster_size','wsrep_ready','wsrep_local_state_comment')",
                False,
            )
            vals = dict(line.split("\t", 1) for line in state.stdout.splitlines() if "\t" in line)
            if tuple(
                vals.get(key)
                for key in ("wsrep_cluster_status", "wsrep_cluster_size", "wsrep_ready")
            ) == want and (not primary or vals.get("wsrep_local_state_comment") == "Synced"):
                return
            time.sleep(0.15)
        log = (self.home / "db.log").read_text(errors="replace").splitlines()
        raise RuntimeError(
            f"{self.home.name}: expected {want}: "
            + "\n".join([l for l in log if "ERROR" in l or "WSREP_SST" in l][-12:] + log[-4:])
        )


def witness_trial(root, a, b):
    """Count database copies separately from arbitration votes."""
    garbd = os.environ.get("GARBD", "garbd")
    with (root / "arbitrator.log").open("wb") as log:
        proc = subprocess.Popen([garbd, "--group", "nexus-disposable",
            "--address", "gcomm://127.0.0.1:4601", "--options",
            "gmcast.listen_addr=tcp://127.0.0.1:4604"],
            cwd=root, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        try:
            a.wait(3)
            b.wait(3)
            addresses = a.sql("SHOW GLOBAL STATUS LIKE 'wsrep_incoming_addresses'").stdout.strip().split("\t")[1]
            assert set(addresses.split(",")) == {"", *(f"{node.addr}:{node.sql_port}" for node in (a, b))}
            sys.path.insert(0, str(FOUNDATION))
            sys.path.insert(0, str(B / "lib/python3/dist-packages"))
            import pymysql
            from agent_dispatch import ClusterDispatchUnavailable, first_plan_cluster
            with pymysql.connect(unix_socket=str(a.sock),user="root",cursorclass=pymysql.cursors.DictCursor) as db:
                with db.cursor() as cur:
                    try:
                        first_plan_cluster(cur,"mistral","api","mistral_agents_api")
                    except ClusterDispatchUnavailable:
                        pass
                    else:
                        raise AssertionError("witness qualified as a third database")
            print("Two SQL endpoints, three votes: first-plan admission refused.", flush=True)
            a.sql("CREATE DATABASE trial; CREATE TABLE trial.records(id INT PRIMARY KEY) ENGINE=InnoDB; INSERT INTO trial.records VALUES (1)")
            assert b.sql("SET SESSION wsrep_sync_wait=1; SELECT id FROM trial.records").stdout.strip()=="1"
            b.stop(crash=True)
            a.wait(2)
            a.sql("INSERT INTO trial.records VALUES (2)")
            print("Two database copies plus witness: surviving database and witness committed a new row.", flush=True)
            proc.kill()
            proc.wait(timeout=10)
            a.wait(1, False)
            denied = a.sql("INSERT INTO trial.records VALUES (3)", False)
            assert denied.returncode and "1047" in denied.stderr
            print("Lone database after witness failure: write fenced with 1047.", flush=True)
        finally:
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=10)


def test(root, witness=False):
    root.chmod(0o711)
    shutil.copyfile(PROVIDER, root / "galera.so")
    (root / "galera.so").chmod(0o644)
    nodes = [Node(root, i) for i in ((1, 2) if witness else (1, 2, 3))]
    clean = root / "template"
    run(
        B / "bin/mariadb-install-db",
        "--no-defaults",
        f"--basedir={B}",
        f"--datadir={clean}",
        "--user=root",
        "--auth-root-authentication-method=normal",
        stdout=subprocess.DEVNULL,
    )
    uid = pwd.getpwnam("nobody").pw_uid
    for n in nodes:
        shutil.copytree(clean, n.home / "data")
        for path in [n.home, *n.home.rglob("*")]:
            os.chown(path, uid, -1)
    try:
        for i, n in enumerate(nodes, 1):
            n.start(i == 1)
            n.wait(i)
        if witness:
            witness_trial(root, *nodes)
            return
        a, b, c = nodes
        for n in nodes:
            n.wait(3)
        pkg = root / "package"
        pkg.mkdir()
        for src in [*FOUNDATION.glob("*.sql"), FOUNDATION / "init-owner-db.sh", FOUNDATION / "nexus_migrate.py", FOUNDATION / "schema-migrations.json"]:
            shutil.copy(src, pkg)
        (pkg / "SHA256SUMS").write_text(
            "".join(
                f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n"
                for p in sorted(pkg.iterdir())
            )
        )
        run("sh", pkg / "init-owner-db.sh", a.sock, "nobody")
        version = a.sql(
            "SELECT VERSION();SHOW GLOBAL STATUS LIKE 'wsrep_provider_version'"
        ).stdout.strip()
        engines = a.sql(
            "SELECT ENGINE,COUNT(*) FROM information_schema.tables WHERE table_schema='nexus' AND table_type='BASE TABLE' GROUP BY ENGINE"
        ).stdout.strip()
        nopk = a.sql(
            "SELECT table_name FROM information_schema.tables t WHERE table_schema='nexus' AND table_type='BASE TABLE' AND NOT EXISTS (SELECT 1 FROM information_schema.table_constraints c WHERE c.table_schema=t.table_schema AND c.table_name=t.table_name AND c.constraint_type='PRIMARY KEY')"
        ).stdout.strip()
        assert not nopk and {row.split("\t")[0] for row in engines.splitlines()} == {"InnoDB"}
        for n in nodes:
            grant = run(
                "runuser",
                "-u",
                "nobody",
                "--",
                B / "bin/mariadb",
                "--no-defaults",
                "--protocol=socket",
                f"--socket={n.sock}",
                "-Ns",
                "nexus",
                "-e",
                "SELECT revision FROM owner_console_setup",
                capture_output=True,
                text=True,
            )
            assert grant.stdout.strip() == "0"
        print(
            f"versions={version}; engines={engines}; tables_without_pk={nopk or 'none'}", flush=True
        )

        run(
            "runuser", "-u", "nobody", "--", "env", f"PYTHONPATH={B}/lib/python3/dist-packages",
            sys.executable, "-B", Path(__file__).with_name("test_galera_provider_dispatch.py"),
            a.sock, b.sock, c.sock,
        )

        a.sql("""USE nexus; INSERT INTO risk_owner_install(singleton,instance_id,owner_id,principal)
                 SELECT 1,UUID(),owner_id,'unix:65534:nobody' FROM owner_thread WHERE thread_key='first';
                 CALL owner_change_setup_roster(UUID(),3,'managers','1',JSON_ARRAY('mistral'));
                 CALL owner_change_setup(UUID(),4,'nodes','3');
                 CALL owner_change_setup(UUID(),5,'path','migration');""")
        for n in nodes:
            status = n.sql("""SET SESSION wsrep_sync_wait=1;
                SELECT nodes_target, verified_nodes IS NULL,
                    (SELECT status FROM nexus.owner_console_notifications
                     WHERE notification_type='single-node' AND module_key='nexus-topology')
                FROM nexus.owner_console_setup""")
            assert status.stdout.strip() == "3\t1\tactive"
        print("Three actual DB members and target=3: independent topology evidence absent, single-node warning active.", flush=True)
        # The synthetic owner records a provider-specific policy for an API whose
        # exact numeric credit is unpublished. The normal fresh model-ack gate still applies.
        a.sql("""USE nexus; CALL readiness_bind_selected_managers();
            CALL readiness_personal_transition('mistral','api','mistral_agents_api',UUID());
            SET @p=(SELECT id FROM provider WHERE provider_key='mistral');
            INSERT INTO provider_rule(provider_id,product,usage_mode,decision,source_url,source_checked_at,source,created_by)
            VALUES(@p,'mistral_agents_api','api_worker','allowed','https://fixture.invalid',UTC_TIMESTAMP(),'fixture','fixture');
            UPDATE seat SET allowed_rule_id=LAST_INSERT_ID() WHERE provider_id=@p AND product='mistral_agents_api';
            UPDATE readiness_personal_seat SET required_windows='',quota_policy='official_api_unpublished'
            WHERE provider_id=@p AND access_method='mistral_agents_api'""")
        old_writer=a.sql("""USE nexus; INSERT INTO owner_migration_attempt
            (request_id,thread_id,provider_id,attempt_no,run_id,status,runtime_app,access_method,access_mode,handbook_revision)
            SELECT UUID(),t.id,p.id,1,UUID(),'sending','Mistral Agents CLI','mistral_agents_api','api',1
            FROM owner_thread t JOIN provider p ON p.provider_key='mistral' WHERE t.thread_key='first'""",False)
        assert old_writer.returncode and "cluster_dispatch_unavailable" in old_writer.stderr
        def plan_test(case,*peers):
            run("runuser","-u","nobody","--","env",f"PYTHONPATH={B}/lib/python3/dist-packages",
                sys.executable,"-B",Path(__file__).with_name("test_galera_first_plan.py"),
                case,*(n.sock for n in peers))

        for case in ("same","distinct","before","after","delayed","ack_lost","revoked"):
            # Each scenario starts from a new synthetic first assignment in this ephemeral cluster.
            a.sql("DELETE FROM nexus.owner_migration_attempt WHERE access_method='mistral_agents_api'")
            for n in nodes:
                assert n.sql("SET SESSION wsrep_sync_wait=1; SELECT COUNT(*) FROM nexus.owner_migration_attempt WHERE access_method='mistral_agents_api'").stdout.strip()=="0"
            plan_test(case,*nodes)

        def post(rid, body):
            return f"USE nexus; CALL owner_post_files((SELECT id FROM owner_thread WHERE thread_key='first'),'{rid}','{body}',JSON_ARRAY(JSON_OBJECT('name','sample.txt','data',TO_BASE64('fixture bytes'))))"

        def read(n, rid):
            return n.sql(
                f"SET SESSION wsrep_sync_wait=1; SELECT CONCAT(m.id,':',SHA2(m.body,256),':',SHA2(u.content,256)) FROM nexus.owner_message m JOIN nexus.owner_message_upload u ON u.message_id=m.id WHERE m.request_id='{rid}'"
            ).stdout.strip()

        first = str(uuid.uuid4())
        a.sql(post(first, "before failure"))
        ref = read(a, first)
        assert ref and all(read(n, first) == ref for n in [b, c])
        start = time.monotonic()
        c.stop(crash=True)
        a.wait(2)
        b.wait(2)
        plan_test("pair", a)
        print(f"3->2 surviving quorum ready after {time.monotonic() - start:.3f}s", flush=True)
        second = str(uuid.uuid4())
        before = time.monotonic()
        b.sql(post(second, "during outage"))
        mid = read(a, second)
        assert mid and read(b, second) == mid
        print(
            f"confirmed write + causal read on surviving peer {time.monotonic() - before:.3f}s",
            flush=True,
        )
        offset = (c.home / "db.log").stat().st_size
        start = time.monotonic()
        c.start()
        c.wait(3)
        assert read(c, second) == mid
        with (c.home / "db.log").open("rb") as stream:
            stream.seek(offset)
            recovery = stream.read().decode(errors="replace").splitlines()
        for line in recovery:
            if "Receiving IST:" in line or "IST received:" in line or "SST received:" in line:
                print(line.split("WSREP: ", 1)[-1], flush=True)
        print(
            f"rejoined and verified outage write after {time.monotonic() - start:.3f}s", flush=True
        )
        rid = str(uuid.uuid4())
        barrier = threading.Barrier(2)

        def simultaneous(n):
            barrier.wait(timeout=5)
            return n.sql(post(rid, "same request"), False)

        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            results = list(pool.map(simultaneous, [a, b]))
        assert any(r.returncode == 0 for r in results)
        for result in results:
            if result.returncode:
                assert any(code in result.stderr for code in ("1213", "1062")), result.stderr
        for n in nodes:
            n.sql(post(rid, "same request"))
        same = read(a, rid)
        assert len(same.splitlines()) == 1 and all(read(n, rid) == same for n in [b, c])
        assert a.sql(post(rid, "different content"), False).returncode != 0
        print(
            "concurrent request identical on all 3 after retry; first attempt outcomes="
            + str([r.returncode for r in results]),
            flush=True,
        )
        # Hold two transactions open on different nodes with the same UNIQUE request_id,
        # so certification is exercised regardless of process scheduling.
        duplicate = str(uuid.uuid4())
        clients = []
        try:
            for n in [a, b]:
                proc = subprocess.Popen(
                    [*n.client(), "--unbuffered"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                clients.append(proc)
                proc.stdin.write(
                    f"USE nexus; START TRANSACTION; INSERT INTO owner_message(thread_id,request_id,body) "
                    f"SELECT id,'{duplicate}','collision' FROM owner_thread WHERE thread_key='first'; SELECT IF(GET_LOCK('nexus.owner.provider.fixture',0)=1,'staged','locked');\n"
                )
                proc.stdin.flush()
                assert (
                    select.select([proc.stdout], [], [], 8)[0]
                    and proc.stdout.readline().strip() == "staged"
                )
            _, err1 = clients[0].communicate("COMMIT;\n", timeout=10)
            _, err2 = clients[1].communicate("COMMIT;\n", timeout=10)
            assert clients[0].returncode == 0 and clients[1].returncode != 0 and "1213" in err2, (
                err1,
                err2,
            )
        finally:
            for proc in clients:
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=5)
        for n in nodes:
            n.sql(
                f"USE nexus; SET SESSION wsrep_sync_wait=1; CALL owner_post_files((SELECT id FROM owner_thread WHERE "
                f"thread_key='first'),'{duplicate}','collision',JSON_ARRAY())"
            )
            assert (
                n.sql(
                    f"SELECT COUNT(*) FROM nexus.owner_message WHERE request_id='{duplicate}'"
                ).stdout.strip()
                == "1"
            )
        print(
            "Both nodes concurrently acquired the same provider named lock; it is local.",
            flush=True,
        )
        print(
            "Forced certification conflict: 1 commit, 1 error 1213; same request replayed on all 3, 1 row.",
            flush=True,
        )
        coordination=root/"barrier"
        coordination.mkdir(mode=0o700)
        os.chown(coordination,uid,-1)
        a.sql("DELETE FROM nexus.owner_migration_attempt WHERE access_method='mistral_agents_api'")
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            delayed=pool.submit(run,"runuser","-u","nobody","--","env",f"PYTHONPATH={B}/lib/python3/dist-packages",
                sys.executable,"-B",Path(__file__).with_name("test_galera_first_plan.py"),
                "quorum_lost",coordination,a.sock,b.sock,c.sock)
            try:
                until=time.monotonic()+20
                while not (coordination/"claimed").exists():
                    if delayed.done():delayed.result()
                    if time.monotonic()>=until:raise TimeoutError("committed claim")
                    time.sleep(.05)
                assert b.sql("SET SESSION wsrep_sync_wait=1; SELECT COUNT(*) FROM nexus.owner_migration_attempt WHERE access_method='mistral_agents_api' AND plan_claimed").stdout.strip()=="1"
                c.stop()
                a.wait(2)
                b.wait(2)
                start = time.monotonic()
                b.stop(crash=True)
                a.wait(1, False)
            finally:
                (coordination/"resume").touch()
            delayed.result(timeout=15)
        plan_test("minority", a)
        rejected = a.sql(post(str(uuid.uuid4()), "minority write"), False)
        assert rejected.returncode and "1047" in rejected.stderr, rejected.stderr
        print(
            f"2->1 without witness: non-primary; write rejected (1047) after {time.monotonic() - start:.3f}s",
            flush=True,
        )
    except Exception:
        for node in nodes:
            log = node.home / "db.log"
            if log.exists():
                for line in log.read_text(errors="replace").splitlines():
                    if "WSREP_SST" in line or "[ERROR]" in line:
                        print(node.home.name, line, file=sys.stderr)
        raise
    finally:
        for n in reversed(nodes):
            n.stop()


if __name__ == "__main__":
    if os.getuid() != 0 or not PROVIDER.is_file():
        raise SystemExit("Use root on disposable Ubuntu with galera-4 installed.")
    if sys.argv[1:] not in ([], ['--witness'], ['--inside'], ['--inside', '--witness']):
        raise SystemExit('usage: test_galera_quorum.py [--witness]')
    if '--inside' not in sys.argv:
        os.execv(
            "/usr/bin/unshare",
            [
                "unshare",
                "--mount",
                "--net",
                "--pid",
                "--fork",
                "--mount-proc",
                "--kill-child",
                sys.executable,
                "-B",
                str(Path(__file__).resolve()),
                "--inside", *sys.argv[1:],
            ],
        )
    if {n for _, n in socket.if_nameindex()} != {"lo"} or os.getpid() != 1:
        raise SystemExit("Private PID and network namespaces required")
    run("mount", "--make-rprivate", "/")
    run("ip", "link", "set", "lo", "up")
    os.environ["PATH"] = str(B / "bin") + ":/usr/bin:/bin:/usr/sbin:/sbin"
    os.environ["LD_LIBRARY_PATH"] = str(B / "lib/x86_64-linux-gnu") + ":" + os.environ.get("LD_LIBRARY_PATH", "/usr/lib")
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        # Match the installer's system account solely inside this mount namespace.
        pw = root / "passwd"
        pw.write_text(
            Path("/etc/passwd").read_text()
            + "\nnexus-update:x:51832:65534:fixture:/nonexistent:/usr/sbin/nologin\n"
        )
        if not any(
            row.startswith("nexus-update:") for row in Path("/etc/passwd").read_text().splitlines()
        ):
            run("mount", "--bind", pw, "/etc/passwd")
        test(root, "--witness" in sys.argv)
