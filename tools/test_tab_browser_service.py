# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Private stdio transport for headless Chrome to a restarted real Nexus in a network namespace."""
import base64
import contextlib
import hashlib
import http.client
import json
import multiprocessing
import os
from pathlib import Path
import pwd
import runpy
import secrets
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer
from unittest.mock import patch

import browser_owner
import lan_tls
import nexus


def run(db, folder):
    user=pwd.getpwnam("nobody")
    os.chown(folder,user.pw_uid,user.pw_gid)
    code=base64.b32encode(secrets.token_bytes(16)).decode().rstrip("=")
    proc=None
    for _ in range(2):
        with socket.socket() as a,socket.socket() as b:
            a.bind(("127.0.0.1",0));b.bind(("127.0.0.1",0))
            plain_port,tls=a.getsockname()[1],b.getsockname()[1]
        if plain_port!=tls: break

    def certificate():
        subprocess.run(["openssl","req","-x509","-newkey","ec","-pkeyopt","ec_paramgen_curve:prime256v1",
                        "-nodes","-keyout",folder/"key","-out",folder/"cert","-days","1","-subj","/CN=owner.example",
                        "-addext","subjectAltName=IP:127.0.0.1,DNS:owner.example"],check=True,
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        os.chown(folder/"key",user.pw_uid,user.pw_gid)
        pin=hashlib.sha256(ssl.PEM_cert_to_DER_cert((folder/"cert").read_text())).hexdigest()
        (folder/"public.json").write_text(json.dumps({"url":"https://owner.example:8443/","sha256":pin}))
        (folder/"lan.json").write_text(json.dumps({"mode":"vault","hostname":"owner.example"}))
        return ssl.create_default_context(cafile=str(folder/"cert"))

    def launch(initial):
        os.setgroups([]);os.setgid(user.pw_gid);os.setuid(user.pw_uid)
        @contextlib.contextmanager
        def listener(handler,enabled):
            assert enabled
            with ThreadingHTTPServer(("127.0.0.1",tls),handler) as server:
                server.nexus_https=True
                ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                ctx.load_cert_chain(folder/"cert",folder/"key")
                server.socket=ctx.wrap_socket(server.socket,server_side=True)
                threading.Thread(target=server.serve_forever,daemon=True).start()
                try: yield
                finally: server.shutdown()
        original=browser_owner.BrowserSessions.__init__
        def synthetic(self,*args,**kwargs):
            original(self,*args,**kwargs)
            if initial:self.pending=(browser_owner.digest(code),browser_owner.elapsed()+120,user.pw_uid)
        sys.argv=["nexus","--mariadb-socket",db,"--owner-socket",str(folder/"owner.sock"),"--port",str(plain_port)]
        with patch.object(lan_tls,"listener",listener),patch.object(lan_tls,"CONFIG",folder/"lan.json"),                 patch.object(lan_tls,"RUN",folder),patch.object(browser_owner.BrowserSessions,"__init__",synthetic):
            nexus.main()

    def request(method,path,headers,data):
        conn=http.client.HTTPSConnection("127.0.0.1",tls,context=trust,timeout=6)
        try:
            headers.update({"Host":"owner.example:8443","Origin":"https://owner.example:8443"})
            conn.request(method,path,data,headers)
            res=conn.getresponse()
            return {"status":res.status,"data":res.read().decode("utf-8")}
        finally: conn.close()

    def stop():
        if proc:
            proc.terminate();proc.join(6)
            assert not proc.is_alive()

    def restart(initial):
        nonlocal proc
        stop()
        proc=multiprocessing.Process(target=launch,args=(initial,))
        proc.start()
        for _ in range(100):
            try:
                if request("GET","/browser/status",{},None)["status"]==200:return
            except OSError: pass
            time.sleep(.04)
        raise RuntimeError("private test service did not start")

    trust=certificate()
    try:
        restart(True)
        print(json.dumps({"ready":True,"code":code}),flush=True)
        for line in sys.stdin:
            msg=json.loads(line)
            if msg.get("command")=="stop":break
            if msg.get("command") in ("restart","rotate"):
                if msg["command"]=="rotate":
                    stop();proc=None;trust=certificate()
                restart(False);result={"pid":proc.pid}
            elif msg.get("command")=="approve":
                approve=runpy.run_path(str(Path(nexus.__file__).with_name("approve-first-device.py")))["approve"]
                try:
                    approve(msg["rid"],msg["fp"],folder/"owner.sock",db,user.pw_uid)
                    result={"approved":True}
                except (ValueError,OSError):
                    result={"approved":False}
            else:
                result=request(msg["method"],msg["path"],msg["headers"],msg.get("body"))
            print(json.dumps(result),flush=True)
    finally: stop()


if __name__=="__main__":
    with tempfile.TemporaryDirectory(dir="/dev/shm") as tmp:
        run(sys.argv[1],Path(tmp))
