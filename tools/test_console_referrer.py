# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Referrer-Policy of console documents and of the terminal port.

A browser sends Origin: null with a non-GET request whose policy is
no-referrer, so the console page must not use it: the terminal entry POST is
accepted only with the exact console origin. Requests made by script keep
their own no-referrer, and the terminal port keeps its headers."""
import ast
from pathlib import Path
import re
import sys
import unittest
from urllib.parse import quote

ROOT=Path(__file__).resolve().parents[1]
FOUNDATION=ROOT/"foundation"
sys.path.insert(0,str(FOUNDATION))

# Script requests that explicitly send no referrer. They are not documents and
# stay as they are.
FETCH_NO_REFERRER={"app.js":6,"browser-device.js":1,"first-chat.js":1,"risk-screen.js":1,"workspace-guide.js":1}


def respond_function():
    """The console Handler.respond method from nexus.py, without starting a server."""
    source=(FOUNDATION/"nexus.py").read_text(encoding="utf-8")
    tree=ast.parse(source)
    found=[node for node in ast.walk(tree) if isinstance(node,ast.ClassDef) and node.name=="Handler"]
    assert len(found)==1
    methods=[node for node in found[0].body if isinstance(node,ast.FunctionDef) and node.name=="respond"]
    assert len(methods)==1
    module=ast.Module(body=methods,type_ignores=[])
    import nexus
    namespace={"console_csp":nexus.console_csp,"quote":quote,"getattr":getattr}
    exec(compile(module,"nexus.py","exec"),namespace)
    return namespace["respond"]


class Recorder:
    def __init__(self,server,path="/"):
        self.server=server
        self.path=path
        self.headers=[]
        self.body=b""
        recorder=self
        class Out:
            def write(self,data):
                recorder.body+=data
        self.wfile=Out()
    def send_response(self,status):
        self.status=status
    def send_header(self,name,value):
        self.headers.append((name,value))
    def end_headers(self):
        pass
    def local_host(self):
        return True
    def policy(self):
        values=[v for n,v in self.headers if n.lower()=="referrer-policy"]
        assert len(values)==1,values
        return values[0]


class Server:
    def __init__(self,**attrs):
        self.__dict__.update(attrs)


class ConsoleReferrerTests(unittest.TestCase):
    def setUp(self):
        self.respond=respond_function()

    def run_respond(self,server,path,status,mime,**kw):
        rec=Recorder(server,path)
        self.respond(rec,status,b"<!doctype html>",mime,**kw)
        return rec

    def test_console_documents_send_strict_origin(self):
        servers={"loopback":Server(),"lan":Server(nexus_https=True,nexus_terminal_port=False,
                                                  terminal_origin="https://192.0.2.10:8444")}
        for label,server in servers.items():
            for path,status,mime in (("/",200,"text/html"),("/start",200,"text/html"),("/VAULT.html",200,"text/html"),
                                     ("/missing",404,"text/html"),("/api/x",403,"application/json"),
                                     ("/start.md",200,"text/plain")):
                with self.subTest(server=label,path=path,status=status):
                    rec=self.run_respond(server,path,status,mime)
                    self.assertEqual(rec.policy(),"strict-origin")
                    self.assertNotIn("no-referrer",[v for _,v in rec.headers])
        rec=self.run_respond(servers["lan"],"/download",200,"application/zip",download_name="nexus.zip")
        self.assertEqual(rec.policy(),"strict-origin")

    def test_console_page_still_frames_only_the_terminal(self):
        rec=self.run_respond(Server(nexus_https=True,terminal_origin="https://192.0.2.10:8444"),"/",200,"text/html")
        csp=dict(rec.headers)["Content-Security-Policy"]
        self.assertIn("form-action https://192.0.2.10:8444",csp)
        self.assertIn("frame-src https://192.0.2.10:8444",csp)

    def test_terminal_port_keeps_no_referrer(self):
        server=Server(nexus_https=True,nexus_terminal_port=True)
        for status in (200,403,404,503):
            with self.subTest(status=status):
                self.assertEqual(self.run_respond(server,"/terminal/enter",status,"application/json").policy(),"no-referrer")
        source=(FOUNDATION/"terminal_access.py").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r'"Referrer-Policy","([^"]+)"',source),["no-referrer","no-referrer"])

    def test_every_console_response_goes_through_respond(self):
        source=(FOUNDATION/"nexus.py").read_text(encoding="utf-8")
        self.assertEqual(source.count("send_response("),1)
        self.assertEqual(re.findall(r'"Referrer-Policy",(.+)\)',source),
                         ['"no-referrer" if terminal_port else "strict-origin"'])

    def test_no_document_meta_referrer(self):
        for path in sorted(FOUNDATION.iterdir()):
            if path.suffix in (".html",".js",".md"):
                text=path.read_text(encoding="utf-8")
                with self.subTest(path=path.name):
                    self.assertIsNone(re.search(r'<meta[^>]+name=["\']?referrer',text,re.I))
                    self.assertNotIn("no-referrer\">",text)

    def test_script_requests_keep_no_referrer(self):
        counts={}
        for path in sorted(FOUNDATION.glob("*.js")):
            text=path.read_text(encoding="utf-8")
            values=re.findall(r"referrerPolicy\s*[:=]\s*'([^']*)'",text)
            self.assertEqual(set(values)-{"no-referrer"},set(),path.name)
            if values:
                counts[path.name]=len(values)
        self.assertEqual(counts,FETCH_NO_REFERRER)


if __name__=="__main__":
    unittest.main()
