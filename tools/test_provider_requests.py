#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run with the console's unprivileged user and a freshly initialized disposable DB socket."""
import concurrent.futures
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler, Request

root=Path(__file__).resolve().parents[1]/"foundation"
opener=build_opener(ProxyHandler({}))


def main():
    with tempfile.TemporaryDirectory() as work:
        ticket_path=Path(work)/"ticket.sock"
        def start():
            nonlocal token,proc,origin
            with socket.socket() as sock:
                sock.bind(("127.0.0.1",0));port=sock.getsockname()[1]
            origin=f"http://127.0.0.1:{port}"
            args=[sys.executable,"-B",str(root/"nexus.py"),"--mariadb-socket",sys.argv[1],
                  "--owner-socket",str(ticket_path),"--port",str(port)]
            proc=subprocess.Popen(args,stdout=subprocess.DEVNULL)
            for _ in range(100):
                if ticket_path.exists():break
                assert proc.poll() is None
                time.sleep(.05)
            with socket.socket(socket.AF_UNIX) as channel:
                channel.connect(str(ticket_path));token=channel.recv(120).decode().strip()
            _,data=http("/pair",{});token=data["session"]
        def http(path,body=None,valid=True):
            req=Request(origin+path,data=None if body is None else json.dumps(body).encode(),
                        headers={"Content-Type":"application/json","X-Nexus-Key":token if valid else "wrong"})
            try: response=opener.open(req,timeout=10)
            except HTTPError as e: response=e
            with response:return response.status,json.load(response)
        proc,token,origin=None,"",""
        try:
            start()
            path="/provider-requests"
            good={"name":"Nový poskytovateľ","documentation_url":"https://unverified.invalid/docs"}
            assert http(path,valid=False)[0]==403 and http(path,good,valid=False)[0]==403
            assert http(path)==(200,{"proposals":[]})
            for bad,code in [
                ({"name":"Google AI"},"excluded"),({"name":"G.e.m.i.n.i"},"excluded"),
                ({"name":"Vertex AI"},"excluded"),({"name":"Else","documentation_url":"https://cloud.google.com/vertex-ai"},"excluded"),
                ({"name":"Meta Model API"},"supported"),({"name":"Else","credential":"fixture"},"invalid"),
                ({"name":"Else","documentation_url":"https://u:p@docs.example.org/"},"invalid"),
                ({"name":"Else","documentation_url":"https://docs.invalid/?key=fixture"},"invalid")]:
                assert http(path,bad)==(422,{"error":code})
            with concurrent.futures.ThreadPoolExecutor(4) as pool:
                results=list(pool.map(lambda _:http(path,good),range(8)))
            expected=(200,{"proposals":[good]})
            assert all(x==expected for x in results)
            assert http(path,dict(good,name="NOVÝ POSKYTOVATEĽ"))==expected
            assert all(x["provider_key"]!="novyposkytovatel" for x in http("/state")[1]["l0_providers"])
            assert http("/provider",{"action":"status","provider":"novyposkytovatel","mode":"api"})[0]==400
            proc.terminate();proc.wait(timeout=5);ticket_path.unlink(missing_ok=True)
            start();assert http(path)==expected
            if "--test-admin-stdin" in sys.argv[2:]:
                # A harness controlling the disposable DB revokes/reactivates the owner.
                # This application process keeps only the ordinary owner-console DB role.
                print("DEACTIVATE_OWNER",flush=True)
                assert input()=="deactivated"
                assert http(path)[0]==403
                assert http(path,{"name":"Must never persist"})[0]==403
                assert http(path,{"name":"Gemini"})[0]==403
                print("VERIFY_ZERO_AND_REACTIVATE",flush=True)
                assert input()=="reactivated"
                assert http(path)==expected
                print("PASS active pairing revoked in DB: both routes forbidden and no extra row")
            proc.terminate();proc.wait(timeout=5)
            proc=subprocess.Popen([sys.executable,"-B",str(root/"nexus.py"),"--mariadb-socket",sys.argv[1],
                                   "--no-browser"],stdout=subprocess.PIPE,text=True)
            plain=urlsplit(proc.stdout.readline().strip().split()[-1])
            assert plain.hostname=="127.0.0.1" and plain.fragment
            token=plain.fragment;origin=f"http://127.0.0.1:{plain.port}"
            assert http("/state")[0]==200
            assert http(path)[0]==403 and http(path,good)[0]==403
            print("PASS unpaired MariaDB console: valid local token cannot read or create proposals")
            print("PASS real owner pairing and HTTP, Google family denial, input rules, 8 concurrent submissions, restart and zero new provider slots")
        finally:
            if proc and proc.poll() is None:proc.terminate();proc.wait(timeout=5)


if __name__=="__main__":
    main()
