#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Acceptance against the pinned CLI in a private Linux mount/network namespace."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import threading
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"foundation"))
import mistral_chat as app
import manager_bootstrap

# Exercise the exact public payload reviewed in the current first chat.
source=Path(app.__file__).with_name("manager-bootstrap.sql").read_text(encoding="utf-8")
values=source.split("INSERT INTO owner_public_handbook",1)[1].split("VALUES ",1)[1].split("\nON DUPLICATE KEY",1)[0]
with sqlite3.connect(":memory:") as fixture:
    revision,guide,task,digest=fixture.execute("VALUES "+values).fetchone()
BRIEF=guide+"\n\n"+task
assert revision==manager_bootstrap.REVISION and digest==manager_bootstrap.DIGEST and manager_bootstrap.is_public_brief(BRIEF)



class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_GET(self):
        self.server.paths.append(("GET",self.path))
        self.send_error(404)

    def do_POST(self):
        data=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.posts.append(data)
        self.server.paths.append(("POST",self.path))
        if self.server.status in (401,503):
            self.send_error(self.server.status)
            return
        if self.server.status=="lost_stream":
            self.send_response(200)
            self.send_header("Content-Type","text/event-stream")
            self.send_header("Content-Length","4000")
            self.end_headers()
            self.wfile.flush()
            self.connection.shutdown(socket.SHUT_RDWR)
            self.connection.close()
            return
        content=app.START+"\n"+self.server.answer+"\n"+app.END
        if self.server.status=="truncated":
            content=app.START+"\nPartial reply"
        common={"id":"fixture","object":"chat.completion.chunk","created":2,"model":app.MODEL,"usage":{"prompt_tokens":4,"completion_tokens":4,"total_tokens":8}}
        def event(delta,reason):
            frame={**common,"choices":[{"index":0,"delta":delta,"finish_reason":reason}]}
            return "data: "+json.dumps(frame)+"\n\n"
        raw=(event({"role":"assistant","content":content},None)+event({"content":""},"stop")+"data: [DONE]\n\n").encode()
        self.send_response(200)
        self.send_header("Content-Type","text/event-stream")
        self.send_header("Content-Length",str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def rejected(f,*args):
    try:
        f(*args)
    except (ValueError,RuntimeError):
        return
    raise AssertionError("Operation unexpectedly succeeded")


def check_model():
    model = "mistral-large-4-0"
    assert app.MODEL == model
    assert app.declaration(64).count(f"model={model!r}") == 2
    with patch.object(app, "_run", side_effect=AssertionError("Unsupported model reached Mistral CLI")) as run:
        rejected(app.connect, "disposable-fixture", "mistral-large-4")
        run.assert_not_called()


def test(root):
    check_model()
    assert set(name for _,name in socket.if_nameindex())=={"lo"}
    assert app.available() and not app.ready()
    cert,key=root/"cert",root/"key"
    subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-keyout",key,"-out",cert,
                    "-subj","/CN=Acceptance","-addext","subjectAltName=DNS:api.mistral.ai","-days","1"],
                   check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    original=app.environment
    def env(private,credential):
        return {**original(private,credential),"SSL_CERT_FILE":str(cert),"REQUESTS_CA_BUNDLE":str(cert)}
    with ThreadingHTTPServer(("127.0.0.1",443),Handler) as server:
        server.posts=[];server.paths=[];server.answer="OK";server.status=200
        ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert,key)
        server.socket=ctx.wrap_socket(server.socket,server_side=True)
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            with patch.object(app,"environment",env),patch.object(app,"RUNTIME",root):
                rejected(app.plan,BRIEF)
                rejected(app.connect,"disposable-fixture","another-model")
                assert not server.posts
                app.connect("disposable-fixture",app.MODEL)
                assert app.ready()
                rejected(app.plan,"own private message")
                server.answer="1. Over zdroj údajov.\n2. Priprav obnovu."
                assert app.plan(BRIEF)==server.answer
                app.disconnect()
                rejected(app.plan,BRIEF)
                for status in (401,503,"lost_stream","truncated"):
                    server.status=status
                    n=len(server.posts)
                    rejected(app.connect,"disposable-fixture",app.MODEL)
                    assert not app.ready() and len(server.posts)==n+1,status
                assert len(server.posts)==6 and [p["max_tokens"] for p in server.posts]==[64,2048,64,64,64,64]
                for i,p in enumerate(server.posts):
                    assert p["model"]==app.MODEL and p["tools"] is None
                    user=[m["content"] for m in p["messages"] if m["role"]=="user"]
                    assert user==[BRIEF if i==1 else app.PROBE],user
                    assert not any(x in str(p) for x in ("disposable-fixture",str(root),"own private message"))
                assert set(server.paths)=={("GET","/v1/models/"+app.MODEL),("POST","/v1/chat/completions")}
                assert not list(root.glob("mistral-*"))
                print("PASS official CLI: connect, scoped plan, disconnect, 401, 503, lost stream and truncated answer. Six actions, six model calls, zero tools, no telemetry.")
        finally:
            app.disconnect()
            server.shutdown()
            worker.join(timeout=3)


if __name__=="__main__":
    if (os.stat("/proc/self/ns/mnt").st_ino==os.stat("/proc/1/ns/mnt").st_ino
            or {n for _,n in socket.if_nameindex()}!={"lo"}):
        raise SystemExit("Use the isolated test-official-mistral-chat.sh harness.")
    with tempfile.TemporaryDirectory(dir="/dev/shm") as d:
        root=Path(d)
        hosts=root/"hosts"
        hosts.write_text("127.0.0.1 localhost api.mistral.ai\n")
        subprocess.run(["mount","--bind",hosts,"/etc/hosts"],check=True)
        try:
            test(root)
        finally:
            subprocess.run(["umount","/etc/hosts"],check=True)
