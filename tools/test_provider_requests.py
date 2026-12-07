#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Validate proposals offline, or pass a disposable DB socket as the console user to test HTTP."""
import concurrent.futures
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.parse import urlsplit
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler, Request

root=Path(__file__).resolve().parents[1]/"foundation"
sys.path.insert(0, str(root))
from provider_requests import InvalidProposal, validate

opener=build_opener(ProxyHandler({}))

GOOGLE_PROPOSALS = (
    {"name": "Gemini compatible service", "documentation_url": "https://ai.dev/gemini"},
    {"name": "Google Model Hosting", "documentation_url": "https://cloud.google.com/vertex-ai"},
)


class ValidateProposal(unittest.TestCase):
    def test_google_names_and_documentation_are_valid(self):
        examples = (*GOOGLE_PROPOSALS,
                    {"name":"G.e.m.i.n.i", "documentation_url":"https://g.co/ai"},
                    {"name":"Vertex AI", "documentation_url":"https://goo.gl/docs"},
                    {"name":"DeepMind Gemma", "documentation_url":"https://example.goog/docs"},
                    *({"name": name, "documentation_url": ""}
                      for name in ("GCP", "AI Studio", "Alphabet", "Alphabet Inc", "Bard")))
        for proposal in examples:
            with self.subTest(proposal=proposal):
                name, url, _ = validate(proposal)
                self.assertEqual((name, url), (proposal["name"], proposal["documentation_url"]))

    def test_invalid_input_is_still_refused(self):
        for proposal in (
            {"name":"Gemini", "credential":"fixture"},
            {"name":"Gemini", "documentation_url":"https://u:p@docs.example.org/"},
            {"name":"Google AI", "documentation_url":"https://ai.dev/?key=fixture"},
        ):
            with self.subTest(proposal=proposal), self.assertRaisesRegex(InvalidProposal, "^invalid$"):
                validate(proposal)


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
                ({"name":"Gemini"},"supported"),({"name":"Google"},"supported"),
                ({"name":"Meta Model API"},"supported"),({"name":"Else","credential":"fixture"},"invalid"),
                ({"name":"Else","documentation_url":"https://u:p@docs.example.org/"},"invalid"),
                ({"name":"Else","documentation_url":"https://docs.invalid/?key=fixture"},"invalid")]:
                assert http(path,bad)==(422,{"error":code})
            with concurrent.futures.ThreadPoolExecutor(4) as pool:
                results=list(pool.map(lambda _:http(path,good),range(8)))
            expected=(200,{"proposals":[good]})
            assert all(x==expected for x in results)
            assert http(path,dict(good,name="NOVÝ POSKYTOVATEĽ"))==expected
            for proposal in GOOGLE_PROPOSALS:
                status, body = http(path, proposal)
                assert status == 200 and proposal in body["proposals"], (status, body)
            expected = (200, {"proposals": [*GOOGLE_PROPOSALS, good]})
            providers = [x["provider_key"] for x in http("/state")[1]["l0_providers"]]
            assert providers[-2:] == ["cerebras", "gemini"]
            assert "novyposkytovatel" not in providers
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
            print("PASS real owner pairing and HTTP, Google and Gemini proposals, input rules, 8 concurrent submissions and restart")
        finally:
            if proc and proc.poll() is None:proc.terminate();proc.wait(timeout=5)


if __name__=="__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        main()
    else:
        unittest.main()
