# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Versioned cache of public console assets (foundation/nexus.py).

A local foundation server (sqlite, loopback, random port) is started from the
working tree. Checked:
- console HTML links shipped assets as name?v=<first 12 hex of SHA256SUMS> and
  stays no-store with its CSP, Referrer-Policy and nosniff;
- an asset with the matching v is public, max-age=31536000, immutable;
- without v or with another v it is no-cache with ETag and 304 on If-None-Match;
- /state, /consent and other API answers stay no-store without ETag;
- locked Studio assets are served byte for byte as released;
- bytes that differ from SHA256SUMS are never cached."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parents[1]
FOUNDATION=ROOT/"foundation"
sys.path.insert(0,str(FOUNDATION))
import nexus  # noqa: E402

IMMUTABLE="public, max-age=31536000, immutable"
LOCKED_EXTRA=("style.css","site-studio.css","header-search.css","header-search.js","agenda-controls.css","redimo-studio.lock.json")


def sums():
    out={}
    for line in (FOUNDATION/"SHA256SUMS").read_text(encoding="ascii").splitlines():
        digest,name=line.split("  ",1)
        out[name]=digest
    return out


class Client:
    def __init__(self,base,key):
        self.base,self.key=base,key
    def get(self,path,headers=None,key=True):
        h=dict(headers or {})
        if key:
            h["X-Nexus-Key"]=self.key
        req=urllib.request.Request(self.base+path,headers=h)
        try:
            with urllib.request.urlopen(req,timeout=10) as res:
                return res.status,res.headers,res.read()
        except urllib.error.HTTPError as error:
            return error.code,error.headers,error.read()


class PureHelpers(unittest.TestCase):
    def test_versioned_html(self):
        d={"/app.js":"a"*64,"/style.css":"b"*64}
        html=(b'<script src="/app.js"></script><link href=\'style.css\' rel=stylesheet>'
              b'<a href="/start">x</a><img src="/other.webp"><script src="/app.js?x=1"></script>')
        out=nexus.versioned_html(html,d)
        self.assertIn(b'src="/app.js?v=aaaaaaaaaaaa"',out)
        self.assertIn(b"href='style.css?v=bbbbbbbbbbbb'",out)
        self.assertIn(b'href="/start"',out)
        self.assertIn(b'src="/other.webp"',out)
        self.assertIn(b'src="/app.js?x=1"',out)  # an existing query is left alone

    def test_etag_and_headers(self):
        self.assertTrue(nexus.etag_matches('"abc"','"abc"'))
        self.assertTrue(nexus.etag_matches('W/"abc", "x"','"abc"'))
        self.assertTrue(nexus.etag_matches('*','"abc"'))
        self.assertFalse(nexus.etag_matches('"abd"','"abc"'))
        self.assertFalse(nexus.etag_matches(None,'"abc"'))
        d="0123456789ab"+"c"*52
        self.assertEqual(nexus.asset_headers("v=0123456789ab",d),(IMMUTABLE,'"0123456789ab"'))
        self.assertEqual(nexus.asset_headers("",d),("no-cache",'"0123456789ab"'))
        self.assertEqual(nexus.asset_headers("v=0123456789ac",d)[0],"no-cache")
        self.assertEqual(nexus.asset_headers("v=0123456789ab&v=0123456789ab",d)[0],"no-cache")


class LiveServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data=tempfile.mkdtemp(prefix="nexus-asset-cache-")
        env=dict(os.environ,HOME=cls.data)
        cls.child=subprocess.Popen([sys.executable,str(FOUNDATION/"nexus.py"),"--data",cls.data,"--no-browser"],
                                   stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=env)
        line=cls.child.stdout.readline().strip()
        if not line:
            cls.child.kill()
            raise RuntimeError("nexus.py did not start: "+cls.child.stderr.read()[-400:])
        addr=urlsplit(line.split()[-1])
        cls.c=Client("http://"+addr.netloc,addr.fragment)
        cls.sums=sums()

    @classmethod
    def tearDownClass(cls):
        cls.child.terminate()
        cls.child.wait(timeout=5)
        cls.child.stdout.close()
        cls.child.stderr.close()
        shutil.rmtree(cls.data,ignore_errors=True)

    def assert_console_headers(self,headers):
        self.assertEqual(headers["X-Content-Type-Options"],"nosniff")
        self.assertEqual(headers["Referrer-Policy"],"strict-origin")
        self.assertEqual(headers["Content-Security-Policy"],nexus.console_csp())

    def test_html_links_are_versioned_and_document_is_no_store(self):
        for path in ("/","/start","/START.html","/KLUCE.html"):
            with self.subTest(path=path):
                status,h,body=self.c.get(path)
                self.assertEqual(status,200)
                self.assertEqual(h["Cache-Control"],"no-store")
                self.assertIsNone(h["ETag"])
                self.assert_console_headers(h)
                text=body.decode()
                links=re.findall(r'''(?:src|href)=["'](/?[A-Za-z0-9._-]+)(\?v=[0-9a-f]+)?["']''',text)
                for name,version in links:
                    digest=self.sums.get(name.lstrip("/"))
                    if digest and "/"+name.lstrip("/") in self.served():
                        self.assertEqual(version,"?v="+digest[:12],name)
        status,_,body=self.c.get("/")
        for name in ("app.js","first-chat.js","style.css","site-studio.css","redimo-znak.webp","site-light.js"):
            self.assertIn(('/'+name+'?v='+self.sums[name][:12]+'"').encode(),body)
        # The file on disk is unchanged; only the answer carries the versions.
        self.assertNotIn(b"?v=",(FOUNDATION/"index.html").read_bytes())

    def served(self):
        return {"/"+n for n in self.sums if re.fullmatch(r".+\.(js|css|webp|svg|woff2|png|wav|mp3)",n)}

    def test_versioned_asset_is_immutable(self):
        for name in ("app.js","style.css","first-chat.js","redimo-znak.webp"):
            with self.subTest(name=name):
                v=self.sums[name][:12]
                status,h,body=self.c.get("/"+name+"?v="+v,key=False)
                self.assertEqual(status,200)
                self.assertEqual(h["Cache-Control"],IMMUTABLE)
                self.assertEqual(h["ETag"],'"'+v+'"')
                self.assertEqual(hashlib.sha256(body).hexdigest(),self.sums[name])
                self.assert_console_headers(h)

    def test_unversioned_asset_revalidates_with_etag_and_304(self):
        for query in ("","?v=000000000000"):
            with self.subTest(query=query):
                v=self.sums["app.js"][:12]
                status,h,body=self.c.get("/app.js"+query,key=False)
                self.assertEqual((status,h["Cache-Control"],h["ETag"]),(200,"no-cache",'"'+v+'"'))
                status,h,body=self.c.get("/app.js"+query,{"If-None-Match":'"'+v+'"'},key=False)
                self.assertEqual(status,304)
                self.assertEqual(body,b"")
                self.assertIsNone(h["Content-Length"])
                self.assertEqual(h["ETag"],'"'+v+'"')
                self.assert_console_headers(h)
                status,_,_=self.c.get("/app.js"+query,{"If-None-Match":'"ffffffffffff"'},key=False)
                self.assertEqual(status,200)

    def test_state_and_api_stay_no_store(self):
        for path in ("/state","/consent","/notifications","/setup","/goal","/onboarding","/nonexistent"):
            for key in (True,False):
                with self.subTest(path=path,key=key):
                    status,h,_=self.c.get(path,key=key)
                    self.assertEqual(h["Cache-Control"],"no-store",(path,status))
                    self.assertIsNone(h["ETag"])
                    self.assert_console_headers(h)

    def test_locked_assets_are_served_unchanged(self):
        lock=json.loads((FOUNDATION/"redimo-studio.lock.json").read_text(encoding="utf-8"))
        names=set(lock["files"])|set(LOCKED_EXTRA)
        checked=0
        for name in sorted(names):
            if name not in self.sums:
                continue
            disk=(FOUNDATION/name).read_bytes()
            for query in ("","?v="+self.sums[name][:12]):
                status,_,body=self.c.get("/"+name+query,key=False)
                if status==404 or name.endswith(".json") and status!=200:
                    continue
                with self.subTest(name=name,query=query):
                    self.assertEqual(status,200)
                    self.assertEqual(body,disk)
                    if name in lock["files"]:
                        self.assertEqual(hashlib.sha256(body).hexdigest(),lock["files"][name])
                    checked+=1
        self.assertGreaterEqual(checked,20)


class ChangedBytesAreNotCached(unittest.TestCase):
    """A copy of the foundation whose app.js differs from SHA256SUMS: served, never cached."""
    def test_changed_asset_is_no_store(self):
        work=Path(tempfile.mkdtemp(prefix="nexus-asset-changed-"))
        try:
            copy=work/"foundation"
            shutil.copytree(FOUNDATION,copy,symlinks=True,ignore=shutil.ignore_patterns("__pycache__"))
            with open(copy/"app.js","ab") as f:
                f.write(b"\n// changed after release\n")
            child=subprocess.Popen([sys.executable,str(copy/"nexus.py"),"--data",str(work/"data"),"--no-browser"],
                                   stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=dict(os.environ,HOME=str(work)))
            try:
                addr=urlsplit(child.stdout.readline().strip().split()[-1])
                c=Client("http://"+addr.netloc,addr.fragment)
                digest=sums()["app.js"]
                status,h,_=c.get("/app.js?v="+digest[:12],key=False)
                self.assertEqual((status,h["Cache-Control"],h["ETag"]),(200,"no-store",None))
                status,h,_=c.get("/app.js",{"If-None-Match":'"'+digest[:12]+'"'},key=False)
                self.assertEqual((status,h["Cache-Control"]),(200,"no-store"))
            finally:
                child.terminate()
                child.wait(timeout=5)
                child.stdout.close()
                child.stderr.close()
        finally:
            shutil.rmtree(work,ignore_errors=True)


if __name__=="__main__":
    unittest.main()
