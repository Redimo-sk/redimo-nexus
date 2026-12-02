#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Test the installed official DeepSeek client against an isolated TLS fixture. Run as root on test Linux."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"foundation"))
import deepseek_native as app
from onboarding import BRIEF


class Capture(BaseHTTPRequestHandler):
    def log_message(self,*_):
        pass

    def do_GET(self):
        self.server.paths.append(self.path)
        self.send_error(404)

    def do_POST(self):
        self.server.paths.append(self.path)
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append(data)
        if self.server.deny:
            self.send_error(401)
            return
        model = data["model"]
        events = [
            ("message_start", {"message":{"id":"fixture","type":"message","role":"assistant",
                "model":model,"content":[],"stop_reason":None,"stop_sequence":None,
                "usage":{"input_tokens":10,"output_tokens":0}}}),
            ("content_block_start",{"index":0,"content_block":{"type":"text","text":""}}),
            ("content_block_delta",{"index":0,"delta":{"type":"text_delta","text":"OK"}}),
            ("content_block_stop",{"index":0}),
            ("message_delta",{"delta":{"stop_reason":"end_turn","stop_sequence":None},"usage":{"output_tokens":1}}),
            ("message_stop",{}),
        ]
        data = "".join(f"event: {event}\ndata: {json.dumps(dict(type=event,**args))}\n\n"
                       for event,args in events).encode()
        self.send_response(200)
        self.send_header("Content-Type","text/event-stream")
        self.send_header("Content-Length",str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def rejects(func,*args):
    try:
        func(*args)
    except app.ProviderError:
        return
    raise AssertionError("Unexpected approval")


def acceptance(root):
    assert app.available() and not app.ready()
    cert = root/"certificate.pem"
    key = root/"private.pem"
    subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-keyout",key,"-out",cert,
                    "-subj","/CN=Acceptance","-addext","subjectAltName=DNS:api.deepseek.com","-days","1"],
                   check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    with ThreadingHTTPServer(("127.0.0.1",443),Capture) as server:
        server.calls=[];server.paths=[];server.deny=False
        tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(cert,key)
        server.socket=tls.wrap_socket(server.socket,server_side=True)
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        original_environment=app._environment
        def env(private,credential):
            return {**original_environment(private,credential),"NODE_EXTRA_CA_CERTS":str(cert)}
        synthetic="sk-"+"fixture"*4
        try:
            with patch.object(app,"RUNTIME",root),patch.object(app,"_environment",env):
                rejects(app.plan,BRIEF)
                rejects(app.connect,synthetic,"unlisted")
                assert not server.calls
                assert app.connect(synthetic,app.MODEL)=={"model":app.MODEL} and app.ready()
                rejects(app.plan,"Send unrelated content")
                assert app.plan(BRIEF)=="OK"
                app.disconnect()
                assert not app.ready()
                rejects(app.plan,BRIEF)
                server.deny=True
                rejects(app.connect,synthetic,app.MODEL)
                assert not app.ready()
            assert [p["max_tokens"] for p in server.calls]==[64,2048,64]
            for p,prompt in zip(server.calls,[app.PROBE,BRIEF,app.PROBE],strict=True):
                assert p["model"]==app.MODEL and p["tools"]==[] and p["thinking"]=={"type":"disabled"}
                assert prompt in json.dumps(p["messages"],ensure_ascii=False)
            assert set(server.paths)=={"/models","/anthropic/v1/messages"}
            print("Verified actual native CLI: zero tools, one call per action, fixed model, "
                  "64/2048 output caps, rejected key, dispatch scope, logout and denied replay.")
        finally:
            app.disconnect()
            server.shutdown()
            worker.join(timeout=3)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staged-opt",type=Path,help="Bind an isolated installation's opt as the test namespace /opt")
    parser.add_argument("--inside",action="store_true",help=argparse.SUPPRESS)
    args=parser.parse_args()
    if not args.inside:
        os.execv("/usr/bin/unshare",["unshare","--mount","--net","--fork",sys.executable,
                                     str(Path(__file__).resolve()),*sys.argv[1:],"--inside"])
    if (os.stat("/proc/self/ns/mnt").st_ino==os.stat("/proc/1/ns/mnt").st_ino
            or {n for _,n in socket.if_nameindex()}!={"lo"}):
        raise SystemExit("Private mount and network namespaces required")
    subprocess.run(["mount","--make-rprivate","/"],check=True)
    subprocess.run(["ip","link","set","lo","up"],check=True)
    if args.staged_opt:
        subprocess.run(["mount","--bind",args.staged_opt.resolve(strict=True),"/opt"],check=True)
    with tempfile.TemporaryDirectory(dir="/dev/shm") as directory:
        root=Path(directory)
        hosts=root/"hosts"
        hosts.write_text("127.0.0.1 localhost api.deepseek.com\n")
        subprocess.run(["mount","--bind",hosts,"/etc/hosts"],check=True)
        try:
            acceptance(root)
        finally:
            subprocess.run(["umount","/etc/hosts"],check=True)
