# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Offline synthetic wire, isolation and collection snapshot replay."""
import contextlib
import json
import multiprocessing
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
from vector_client import send
from vector_index import COLLECTION, Index, serve

binary, model_dir, db_socket = map(Path, sys.argv[1:])


@contextlib.contextmanager
def database(directory, snapshot=None):
    directory.mkdir()
    cmd = [binary, "--disable-telemetry"]
    if snapshot:
        cmd.extend(["--snapshot", f"{snapshot}:{COLLECTION}"])
    env = {"PATH": "/usr/bin:/bin", "QDRANT__SERVICE__HOST": "127.0.0.1",
           "QDRANT__STORAGE__PERFORMANCE__MAX_SEARCH_THREADS": "2",
           "QDRANT__STORAGE__OPTIMIZERS__MAX_OPTIMIZATION_THREADS": "1"}
    with open(directory / "process.log", "wb") as out:
        proc = subprocess.Popen(cmd, cwd=directory, env=env, stdout=out, stderr=out)
        try:
            index = Index(models=model_dir)
            for _ in range(150):
                if proc.poll() is not None:
                    raise RuntimeError("qdrant exited: " + (directory / "process.log").read_text()[-600:])
                try:
                    index.call("GET", "/collections")
                    break
                except OSError:
                    time.sleep(.1)
            index.initialize()
            index.initialize()
            yield index
        finally:
            proc.terminate()
            try:
                proc.wait(12)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


@contextlib.contextmanager
def gateway(index, d):
    path = "/run/redimo-nexus-vector.sock"
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(path)
        os.chmod(path, 0o666)
        listener.listen(4)
        proc = multiprocessing.Process(target=serve, args=(index, listener))
        proc.start()
        try:
            yield path
        finally:
            proc.terminate()
            proc.join(3)
            if proc.is_alive():
                proc.kill()
                proc.join()
            os.unlink(path)


def as_uid(uid, path, msg, route=False):
    read, write = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(read)
        try:
            os.setgroups([])
            os.setgid(uid)
            os.setuid(uid)
            with os.fdopen(write, "w") as pipe:
                if route:
                    from maria_owner import InactiveOwner, OwnerStore
                    from vector_documents import route as invoke
                    try:
                        result = invoke(OwnerStore(db_socket),msg)
                    except InactiveOwner:
                        result = {"error":"denied"}
                else:
                    result = send(path,msg)
                json.dump(result, pipe)
            os._exit(0)
        except Exception:
            import traceback
            traceback.print_exc()
            print(repr(sys.exception().__context__),file=sys.stderr)
            os._exit(2)
    os.close(write)
    with os.fdopen(read) as pipe:
        response = pipe.read()
    assert os.waitpid(pid, 0)[1] == 0
    return json.loads(response)


def sql(statement):
    return subprocess.check_output(["mariadb","--no-defaults","--socket="+str(db_socket),
                    "--batch","--skip-column-names","nexus"],input=statement.encode()).decode().strip()


def upload(thread, name, text):
    import uuid
    data = text.encode().hex()
    return int(sql(f"INSERT INTO owner_message(thread_id,request_id,body) VALUES({thread},'{uuid.uuid4()}','test'); "
                   f"INSERT INTO owner_message_upload(message_id,position,name,content) "
                   f"VALUES(LAST_INSERT_ID(),0,'{name}',UNHEX('{data}')); SELECT LAST_INSERT_ID();"))


@contextlib.contextmanager
def http_owner(d):
    import http.client
    runtime=d/"owner"
    runtime.mkdir(mode=0o700)
    os.chown(runtime,53101,53101)
    sock=runtime/"owner.sock"
    env=dict(os.environ, HOME=str(runtime), PYTHONDONTWRITEBYTECODE="1")
    appfile=Path(__file__).resolve().parents[1]/"foundation"/"nexus.py"
    cmd=["setpriv","--reuid=53101","--regid=53101","--clear-groups",sys.executable,
         "-B",str(appfile),"--owner-socket",str(sock),"--mariadb-socket",str(db_socket),"--port","24887"]
    proc=subprocess.Popen(cmd,env=env,stdout=subprocess.DEVNULL)
    try:
        for i in range(100):
            if sock.exists(): break
            if proc.poll() is not None: raise RuntimeError("QA server failed")
            time.sleep(.05)
        # Bind ticket to a live fixture process, just as the SSH launcher does.
        with socket.socket(socket.AF_UNIX) as channel:
            os.setegid(53101)
            os.seteuid(53101)
            try:
                channel.connect(str(sock)); channel.sendall(b"SESSION\n")
                ticket=channel.makefile("rb").readline().strip().decode()
            finally:
                os.seteuid(0); os.setegid(0)
        def post(path,key,body):
            conn=http.client.HTTPConnection("127.0.0.1",24887,timeout=10)
            try:
                conn.request("POST",path,body=json.dumps(body).encode(),headers={"Content-Type":"application/json","X-Nexus-Key":key})
                response=conn.getresponse()
                return response.status,json.loads(response.read())
            finally: conn.close()
        # Hold a real peer with the same UID through session use below.
        os.setegid(53101); os.seteuid(53101)
        try:
            assert post("/vector-documents","invalid",{"op":"summary"})[0]==403
            status,paired=post("/pair",ticket,{})
            assert status==200, status
            yield lambda msg:post("/vector-documents",paired["session"],msg)
        finally:
            os.seteuid(0); os.setegid(0)
    finally:
        proc.terminate(); proc.wait(10)


if __name__ == "__main__":
    sys.path.append("/usr/lib/python3/dist-packages")
    import uuid
    started=time.monotonic()
    with tempfile.TemporaryDirectory() as work:
        d=Path(work)
        d.chmod(0o711)
        def app(**msg):
            return as_uid(53101,"",msg,True)
        assert app(op="summary")=={"approved":0}
        for name in ("alpha","beta"):
            sql(f"CALL owner_create_project('{uuid.uuid4()}','{name}')")
        ta,tb=map(int,sql("SELECT id FROM owner_thread WHERE project_id IS NOT NULL ORDER BY id").splitlines())
        a=upload(ta,"a.txt","Záložnú kópiu databázy obnovíte zo snímky na prázdnom serveri.")
        b=upload(ta,"b.md","Jahodový koláč sa pečie s múkou, cukrom a vajcami.")
        c=upload(tb,"c.txt","The database backup is an independent copy of the stored data.")
        private=upload(1,"private.txt","A private conversation.")
        hidden=upload(ta,"hidden.txt","An unapproved personal note.")
        def search(t):
            return app(op="search",thread=t,text="How do I restore the database backup?")["hits"]
        assert app(op="index",thread=ta,doc=a)=={"error":"denied"}
        assert app(op="grant",thread=ta,doc=c)=={"error":"denied"}
        assert app(op="grant",thread=1,doc=private)=={"error":"denied"}
        with http_owner(d) as post:
            assert post({"op":"summary"})==(200,{"approved":0})
            assert post({"op":"index","thread":ta,"doc":a})[0]==403
            assert post({"op":"grant","thread":ta,"doc":c})[0]==403
        with database(d/"first") as idx, gateway(idx,d) as sock:
            assert send(sock,{"op":"health"})["result"]["stored_sections"]==0
            assert not as_uid(53103,sock,{"op":"put","project":1,"source":"1","section":"full","text":"x"})["ok"]
            assert search(ta)==[]
            for t,doc in [(ta,a),(ta,b),(tb,c)]:
                assert app(op="grant",thread=t,doc=doc)["state"]=="approved"
                assert app(op="index",thread=t,doc=doc)["state"]=="indexed"
            assert app(op="index",thread=ta,doc=a)["state"]=="indexed"
            assert send(sock,{"op":"health"})["result"]["stored_sections"]==3
            hits=search(ta)
            assert [r["doc"] for r in hits]==[a,b] and [r["doc"] for r in search(tb)]==[c]
            assert hidden not in [r["doc"] for r in hits]
            snap=idx.call("POST","/collections/"+COLLECTION+"/snapshots")["name"]
            snapshot=d/"first"/"snapshots"/COLLECTION/snap
        # MariaDB denies visibility immediately despite the unavailable Qdrant.
        assert app(op="revoke",thread=tb,doc=c)["state"]=="revoked_cleanup_pending"
        assert search(tb)==[]
        with database(d/"restored",snapshot) as idx,gateway(idx,d) as sock:
            assert hits==search(ta) and search(tb)==[]
            assert app(op="grant",thread=tb,doc=c)["state"]=="approved"
            assert search(tb)==[]
            assert app(op="revoke",thread=tb,doc=c)["state"]=="unapproved"
            assert send(sock,{"op":"health"})["result"]["stored_sections"]==2
            sql(f"UPDATE owner_message_upload SET content='changed' WHERE id={a}")
            assert [r["doc"] for r in search(ta)]==[b]
            assert app(op="index",thread=ta,doc=a)=={"error":"denied"}
            sql("UPDATE person SET is_active=0 WHERE person_key='foundation-owner'")
            assert app(op="summary")=={"error":"denied"}
            assert app(op="search",thread=ta,text="test")=={"error":"denied"}
        print(json.dumps({"approved_at_boot":0,"points_after_four_writes":3,
              "scores":[hit["score"] for hit in hits],"snapshot_bytes":snapshot.stat().st_size,
              "restored_exactly":True,"offline_revoke_and_cleanup":True,"cross_project_blocked":True,
              "private_thread_blocked":True,"changed_source_blocked":True,"inactive_owner_blocked":True,
              "elapsed_s":round(time.monotonic()-started,2)}))
