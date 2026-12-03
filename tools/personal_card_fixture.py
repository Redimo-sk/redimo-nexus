# SPDX-License-Identifier: AGPL-3.0-only
"""Disposable first-card backend for the Windows personal SSH acceptance test."""
import contextlib
import hashlib
import multiprocessing
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import time
import types


def console(db, directory, send):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from first_device import FirstDevice, b64
    from maria_owner import OwnerStore
    from owner_access import OwnerAccess
    os.setgroups([]); os.setgid(61523); os.setuid(61523)
    devices=FirstDevice(OwnerStore(db),types.SimpleNamespace())
    owner=OwnerAccess(directory/"owner.sock",first_device=devices)
    try:
        private=ec.generate_private_key(ec.SECP256R1())
        key=private.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
        card=devices.request({"public_key":b64(key)})
        send.send((card["request_id"],card["fingerprint"]))
        send.recv()
    finally: owner.close()


@contextlib.contextmanager
def grant_backend(jail, prefix):
    assert os.getpid()==1 and os.geteuid()==0
    dist=Path(__file__).resolve().parents[1]/"foundation"
    libs=prefix/"lib/python3/dist-packages"
    sys.path[0:0]=[str(dist),str(libs)]
    import pymysql
    pkg=jail/"usr/local/lib/python3.12/dist-packages/pymysql"
    shutil.copytree(libs/"pymysql",pkg)
    data=jail.parent/"data"
    socket_dir=jail/"run/mysqld"
    socket_dir.mkdir()
    sock=socket_dir/"mysqld.sock"
    runtime=jail/"run/redimo-nexus"
    runtime.mkdir()
    os.chown(runtime,61523,61523)
    env=dict(os.environ,PATH=str(prefix/"bin")+":"+os.environ["PATH"],
             LD_LIBRARY_PATH=str(prefix/"lib/x86_64-linux-gnu"))
    sp.run([prefix/"bin/mariadb-install-db","--no-defaults","--basedir="+str(prefix),"--datadir="+str(data),
            "--user=root","--auth-root-authentication-method=socket"],env=env,stdout=sp.DEVNULL,check=True)
    with sp.Popen([prefix/"sbin/mariadbd","--no-defaults","--user=root","--basedir="+str(prefix),
                   "--datadir="+str(data),"--socket="+str(sock),"--pid-file="+str(data/"db.pid"),"--skip-networking",
                   "--log-error="+str(data/"errors"),"--lc-messages-dir="+str(prefix/"share/mysql")],env=env) as db:
        try:
            for _ in range(100):
                if sock.exists():break
                assert db.poll() is None
                time.sleep(.1)
            sql=jail.parent/"sql"
            sql.mkdir()
            for src in [*dist.glob("*.sql"),dist/"init-owner-db.sh",dist/"nexus_migrate.py",dist/"schema-migrations.json"]:shutil.copyfile(src,sql/src.name)
            (sql/"SHA256SUMS").write_text("".join(hashlib.sha256(src.read_bytes()).hexdigest()+"  "+src.name+"\n" for src in sql.iterdir()))
            sp.run(["sh",sql/"init-owner-db.sh",sock,"nexus-console"],env=env,stdout=sp.DEVNULL,check=True)
            with pymysql.connect(unix_socket=str(sock),user="root",database="nexus",autocommit=True) as conn:
                with conn.cursor() as cur:
                    cur.execute("INSERT INTO risk_owner_install(singleton,instance_id,owner_id,principal) "
                                "SELECT 1,UUID(),owner_id,'unix:61522:nxperson' FROM owner_thread WHERE thread_key='first'")
                parent,child=multiprocessing.Pipe()
                worker=multiprocessing.Process(target=console,args=(sock,runtime,child))
                worker.start()
                try:
                    assert parent.poll(15),"owner socket startup"
                    rid,fp=parent.recv()
                    yield rid,fp
                    with conn.cursor() as cur:
                        cur.execute("SELECT request_id,fingerprint,consumed_at FROM browser_first_approval")
                        assert cur.fetchall()==((rid,fp,None),)
                        cur.execute("SELECT COUNT(*) FROM risk_owner_decision")
                        assert cur.fetchone()==(0,)
                finally:
                    if worker.is_alive():parent.send("stop")
                    worker.join(3)
                    if worker.is_alive():worker.terminate();worker.join()
        finally:db.terminate()
