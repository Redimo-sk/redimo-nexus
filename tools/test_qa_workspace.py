# SPDX-License-Identifier: AGPL-3.0-only
"""Isolated test only. Starts a fresh socket-only MariaDB and uses three independent OS peers."""
import argparse
from email.message import Message
import io
import json
import os
from pathlib import Path
import pwd
import subprocess
import sys
import tempfile
import time
import uuid

import pymysql

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "foundation"))
import owner_password
import qa_receiver
import qa_workspace
import maria_owner


class Request:
    def __init__(self, path, token, body=None, origin="https://qa.local"):
        self.path = path
        self.headers = Message()
        self.headers["X-Nexus-Key"] = token
        self.headers["Host"] = "qa.local"
        self.headers["Origin"] = origin
        encoded = json.dumps(body).encode()
        self.rfile = io.BytesIO(encoded)
        self.headers["Content-Type"] = "application/json"
        self.headers["Content-Length"] = str(len(encoded))
        self.result = None

    def https(self):
        return True

    def respond(self, status, raw):
        self.result = (status, json.loads(raw))


def new_id():
    return str(uuid.uuid4())


def as_peer(name, call):
    """Run a single assertion block as the designated Linux peer, with no inherited DB socket."""
    reader, writer = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(reader)
        try:
            peer = pwd.getpwnam(name)
            os.setgroups([])
            os.setgid(peer.pw_gid)
            os.setuid(peer.pw_uid)
            with os.fdopen(writer, "w") as stream:
                json.dump(call(), stream)
        except BaseException:
            import traceback
            traceback.print_exc()
            os._exit(1)
        os._exit(0)
    os.close(writer)
    with os.fdopen(reader) as stream:
        raw = stream.read()
    assert os.waitpid(pid, 0)[1] == 0, name
    return json.loads(raw)


def exercise(sock, cli):
    scope, other, recipient = (new_id() for _ in range(3))
    current = owner_password.Binding("qa-synthetic", 62003, scope)
    def admin(statement):
        subprocess.run([cli, "--no-defaults", "--socket=" + str(sock), "--user=root"],
                       input=statement.encode(), check=True, stdout=subprocess.DEVNULL)
    admin((ROOT / "foundation/qa-workspace.sql").read_text())
    admin(f"""
        CREATE USER 'nobody'@'localhost' IDENTIFIED VIA unix_socket;
        CREATE USER 'www-data'@'localhost' IDENTIFIED VIA unix_socket;
        CREATE USER 'daemon'@'localhost' IDENTIFIED VIA unix_socket;
        GRANT nexus_qa_console TO 'nobody'@'localhost';
        GRANT nexus_qa_receiver TO 'www-data'@'localhost','daemon'@'localhost';
        USE nexus_qa;
        INSERT INTO enrollment VALUES ('{scope}',62003,'qa-synthetic',1),('{other}',62004,'qa-other',1);
        INSERT INTO qa_consent(enrollment_id) VALUES ('{scope}'),('{other}');
        INSERT INTO qa_thread(enrollment_id,title) VALUES ('{scope}','A'),('{scope}','B'),('{other}','Private');
        INSERT INTO recipient(id,enrollment_id,provider,display_name,db_login,enabled)
          VALUES ('{recipient}','{scope}','codex','Codex QA','www-data',1);
        """)
    qa_workspace.binding = lambda: current
    switch = sock.parent / "switch"
    switch.write_text("on\n")
    maria_owner.AI_MANAGER_MESSAGES = str(switch)
    workspace = qa_workspace.Workspace(sock)
    token = workspace.sessions.device_session(current.uid,scope)
    def http(path, status, body=None, origin="https://qa.local"):
        def fetch():
            req = Request(path, token, body, origin)
            assert workspace.http(req, "GET" if body is None else "POST")
            code, reply = req.result
            assert code == status, (path, code, status)
            return reply
        return as_peer("nobody", fetch)
    def receiver(peer, command, args=(), deny=False):
        def execute():
            with pymysql.connect(unix_socket=str(sock), user=peer, autocommit=True,
                                 cursorclass=pymysql.cursors.DictCursor) as con:
                with con.cursor() as cur:
                    cur.execute("SET ROLE nexus_qa_receiver")
                    cur.execute("USE nexus_qa")
                    try:
                        cur.execute(command, args)
                        result = [dict(row) for row in cur.fetchall()]
                        for row in result:
                            row.pop("received_at", None)
                    except pymysql.MySQLError:
                        if deny:
                            return True
                        raise
                    assert not deny, command
                    return result
        return as_peer(peer, execute)
    http("/state",403)
    consent = http("/consent",200)
    http("/consent",403,{"decision":"accept","version":consent["version"],"sequence":0},origin="https://other.invalid")
    http("/consent",200,{"decision":"accept","version":consent["version"],"sequence":0})
    empty = http("/state",200)
    assert empty["mode"] == "qa" and empty["principal"] == {"role":"qa","enrollment":scope}
    assert [row["name"] for row in empty["item"]] == ["A","B"] and not empty["l0_providers"]
    assert all(row["is_system_coordination"] is False for row in empty["item"])
    for path in ("/terminal","/terminal/session","/browser/device/request","/onboarding","/vector-documents","/provider-requests"):
        http(path,403,{})
    request = dict(action="message",body="NEXUS-QA-"+new_id(),thread=1,request_id=new_id(),recipients=[recipient])
    assert http("/change",409,request)["error"] == "recipient_unavailable"
    assert as_peer("www-data",lambda: qa_receiver.operations(str(sock),"ready",None))["recipient_id"] == recipient
    targets = http("/state",200)["l0_providers"]
    assert [r["recipient_id"] for r in targets] == [recipient]
    http("/change",403,dict(request,thread=3))
    http("/change",400,dict(request,body="arbitrary text"))
    http("/change",400,dict(request,enrollment_id=other))
    assert http("/change",409,dict(request,recipients=[new_id()]))["error"] == "recipient_unavailable"
    saved = http("/change",200,request)
    assert saved["recipient_id"] == recipient and saved["recipients"] == ["codex"]
    assert saved["agent_received"] is False and saved["delivery_state"]=="local_receipt"
    assert http("/change",200,request) == saved
    http("/change",409,dict(request,thread=2))
    http("/change",409,dict(request,recipients=[new_id()]))
    def history(expected):
        rows = http("/state",200)["message"]
        assert len(rows)==1 and rows[0]["body"]==request["body"] and rows[0]["request_id"]==request["request_id"]
        assert rows[0]["thread"] == 1 and rows[0]["qa_delivery"]["state"]==expected
        return rows[0]["qa_delivery"]
    assert history("saved")["receipt_id"] is None
    ack = (request["request_id"], recipient, new_id())
    receiver("www-data","CALL qa_received(%s,%s,%s)",ack,deny=True)
    assert receiver("daemon","CALL qa_pickup()") == []
    pickup = as_peer("www-data",lambda: qa_receiver.operations(str(sock),"pickup",None))
    assert all(pickup[k] == v for k,v in dict(request_id=request["request_id"],message_id=saved["message_id"],
               thread_id=1,enrollment_id=scope,body=request["body"],recipient_id=recipient).items())
    assert history("saved")["receipt_id"] is None
    receiver("daemon","CALL qa_received(%s,%s,%s)",ack,deny=True)
    receiver("www-data","SELECT body FROM qa_message",deny=True)
    assert as_peer("www-data",lambda: qa_receiver.operations(str(sock),"received",ack))["receipt_id"] == ack[2]
    receiver("www-data","CALL qa_received(%s,%s,%s)",ack)
    assert not receiver("www-data","CALL qa_pickup()")
    assert history("received") == dict(state="received",recipient_id=recipient,receipt_id=ack[2])
    switch.write_text("off\n")
    def disabled():
        try:
            qa_receiver.operations(str(sock),"pickup",None)
        except PermissionError:
            return True
        return False
    assert as_peer("www-data",disabled)
    assert not http("/state",200)["ai_manager_messages"]
    http("/change",403,dict(request,request_id=new_id()))
    def disconnect():
        req = Request("/browser/logout",token,{})
        assert workspace.http(req,"POST") and req.result[0] == 200
        assert workspace.sessions.uid(token) is None
        assert not workspace.http(Request("/state",token),"GET")
        return True
    assert as_peer("nobody",disconnect)
    admin(f"UPDATE nexus_qa.enrollment SET enabled=0 WHERE id='{scope}';")
    http("/state",403)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--basedir", type=Path, default=Path("/usr"))
    args = parser.parse_args()
    base = args.basedir.resolve()
    if os.getuid() != 0:
        parser.error("Run as root inside a disposable Linux environment.")
    with tempfile.TemporaryDirectory(prefix="nexus-qa-test-") as raw:
        directory = Path(raw)
        directory.chmod(0o711)
        data, sock = directory / "data", directory / "qa.sock"
        cli = base / "bin/mariadb"
        subprocess.run([base/"bin/mariadb-install-db","--no-defaults","--basedir="+str(base),
                        "--datadir="+str(data),"--auth-root-authentication-method=socket","--skip-test-db"],
                       check=True,stdout=subprocess.DEVNULL)
        process = subprocess.Popen([base/"sbin/mariadbd","--no-defaults","--user=root","--basedir="+str(base),
                                    "--datadir="+str(data),"--socket="+str(sock),"--skip-networking",
                                    "--plugin-dir="+str(base/"lib/mysql/plugin"),"--pid-file="+str(directory/"db.pid"),
                                    "--log-error="+str(directory/"db.log"),"--innodb-buffer-pool-size=32M",
                                    "--lc-messages-dir="+str(base/"share/mysql")])
        try:
            for _ in range(200):
                if process.poll() is not None:
                    raise RuntimeError("Private database failed to start.")
                if sock.is_socket() and subprocess.run([cli,"--no-defaults","--socket="+str(sock),"-e","SELECT 1"],
                        stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode == 0:
                    break
                time.sleep(.05)
            else:
                raise TimeoutError("Private database startup timed out.")
            exercise(sock, cli)
        finally:
            process.terminate()
            process.wait(15)
    print("PASS isolated MariaDB, independent local receipt contract, consent, two QA threads, capability denial and revocation")


if __name__ == "__main__":
    main()
