# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Exercise the actual HTTP service in a private SQLite DB or a supplied synthetic MariaDB fixture."""
import argparse
import hashlib
import http.client
import json
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time


def check(source, socket_path=None, warning=None):
    with tempfile.TemporaryDirectory() as tmp:
        tmp=Path(tmp)
        f=tmp/"app"
        shutil.copytree(source, f, ignore=shutil.ignore_patterns("__pycache__"))
        def update_guide_checksum():
            manifest = f / "SHA256SUMS"
            rows = manifest.read_text(encoding="ascii").splitlines()
            digest = hashlib.sha256((f / "START.md").read_bytes()).hexdigest()
            manifest.write_bytes(("".join((digest + "  START.md" if row.endswith("  START.md") else row)
                                          + "\n" for row in rows)).encode("ascii"))
        if warning:
            shutil.copyfile(warning,f/"START.md")
            update_guide_checksum()
        guide=f/"START.md"
        original=guide.read_text(encoding="utf-8-sig")
        assert "> **Prvý štart" in original
        with socket.socket() as reserve:
            reserve.bind(("127.0.0.1",0))
            port=reserve.getsockname()[1]
        def call(method,path,token="",payload=None):
            c=http.client.HTTPConnection("127.0.0.1",port,timeout=10)
            c.request(method,path,body=json.dumps(payload) if payload is not None else None,
                      headers={"X-Nexus-Key":token,"Content-Type":"application/json"})
            r=c.getresponse()
            body=r.read()
            c.close()
            return r.status,json.loads(body) if r.headers.get_content_type()=="application/json" else body
        for boot in range(2):
            pairing=tmp/("pair"+str(boot))
            args=["--mariadb-socket",str(socket_path),"--owner-socket",str(pairing)] if socket_path else ["--data",str(tmp/"db")]
            web=subprocess.Popen([sys.executable,"-B",str(f/"nexus.py"),"--no-browser","--port",str(port),*args],stdout=subprocess.PIPE)
            try:
                if socket_path:
                    for _ in range(100):
                        if pairing.is_socket():break
                        if web.poll() is not None:raise AssertionError("web startup")
                        time.sleep(.05)
                    with socket.socket(socket.AF_UNIX) as s:
                        s.connect(str(pairing)); s.sendall(b"SESSION\n")
                        ticket=s.makefile("rb").readline().decode().strip()
                    rc,paired=call("POST","/pair",ticket)
                    assert rc==200
                    key=paired["session"]
                else:
                    line=web.stdout.readline()
                    assert b"/#" in line
                    key=line.rsplit(b"#",1)[1].decode().strip()
                def get(path):return call("GET",path,key)
                def choose(state,choice):
                    return call("POST","/consent",key,{"version":state["version"],"sequence":state["sequence"],"decision":choice})
                assert call("GET","/consent")[0]==403
                for route in ("/provider","/provider-requests"):
                    assert call("POST",route,payload={})==(403,{"error":"personal_owner_required"})
                assert call("GET","/source")[1][:2]==b"PK"
                assert call("GET","/start")[0]==200
                rc,state=get("/consent")
                assert rc==200 and state["version"]==hashlib.sha256(state["text"].encode()).hexdigest()
                if boot:
                    assert state["accepted"] and get("/state")[0]==200
                    break
                assert state["sequence"]==0 and not state["accepted"]
                for method, paths in (("GET",["/state","/handbook","/notifications","/onboarding","/setup","/goal","/attachment?id=1","/transcribe/status"]),("POST",["/change","/provider","/setup","/goal","/provider-requests","/transcribe","/notifications/read"])):
                    for path in paths:
                        assert call(method,path,key)[0:2]==(403,{"error":"risk_consent_required"}),path
                rc,declined=choose(state,"decline")
                assert rc==200 and not declined["accepted"] and get("/state")[0]==403
                assert choose(state,"accept")[0]==409
                rc,accepted=choose(declined,"accept")
                assert rc==200 and accepted["accepted"] and get("/state")[0]==200
                if socket_path is None:
                    # An authorized owner can still hit a disabled provider route on the SQLite edition.
                    for route in ("/provider","/provider-requests"):
                        assert call("POST",route,key,{})==(403,{})
                assert choose(declined,"accept")== (200,accepted)
                guide.write_text(original.replace("> **Prvý štart","> **Prvý štart (test revízie)",1),encoding="utf-8")
                assert call("GET","/source") == (503, {"error":"release_source_unavailable"})
                update_guide_checksum()
                assert get("/state")[0]==403 and choose(accepted,"accept")[0]==409
                rc,revised=get("/consent")
                assert rc==200 and not revised["accepted"] and revised["version"]!=accepted["version"]
                assert choose(revised,"accept")[1]["accepted"]
            finally:
                web.terminate()
                web.wait(10)
                web.stdout.close()
        print("PASS", "MariaDB" if socket_path else "SQLite", "direct routes, decline, stale tab, idempotency, text revision, restart, public source")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--mariadb-socket",type=Path)
    p.add_argument("--test-start",type=Path)
    opts=p.parse_args()
    check(Path(__file__).resolve().parents[1]/"foundation",opts.mariadb_socket,opts.test_start)
