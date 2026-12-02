#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run the real loopback endpoint against a new SQLite or prepared synthetic owner MariaDB."""
import argparse
import base64
import hashlib
import http.client
import io
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import zipfile


def demo(version="1.0", count=242):
    projects=[dict(id=str(n),name="Demo "+str(n),repository="example",revision="a"*40) for n in range(4)]
    items=[dict(id=str(n),name="Syntetická vzorka "+str(n),project=str(n%4),source="sample",gitBlob="b"*40) for n in range(count)]
    projects[0]["name"]="Prvý rozhovor"
    items[1]["name"]="Dizajnový katalóg"
    items[0]["name"]="<em>synthetic-owner-only-proof</em>"
    return dict(schema=1,version=version,projects=projects,items=items)


def package(doc,extra=False,oversized=False):
    data=io.BytesIO()
    with zipfile.ZipFile(data,"w",compression=zipfile.ZIP_DEFLATED) as z:
        prefix="design-catalog/"+doc["version"]+"/"
        z.writestr(prefix+"catalog.json",json.dumps(doc))
        z.writestr(prefix+"index.html",b"<script>window.untrustedCatalogRan=true</script>"+(b"a"*2200000 if oversized else b""))
        if extra:z.writestr("../foreign","invalid")
    return data.getvalue()


def payload(doc,**kwargs):
    raw=package(doc,**kwargs)
    return dict(op="import",confirmed=True,revision=0,version=doc["version"],pin=hashlib.sha256(raw).hexdigest(),
                archive=base64.b64encode(raw).decode())


def main(socket_path, scenario=None):
    with tempfile.TemporaryDirectory() as work:
        root=Path(work)
        port=0
        with socket.socket() as reserve:
            reserve.bind(("127.0.0.1",0));port=reserve.getsockname()[1]
        args=["--data",str(root/"db")]
        pair=root/"owner.sock"
        if socket_path:args=["--mariadb-socket",socket_path,"--owner-socket",str(pair)]
        def req(path,key="",obj=None,method=None):
            c=http.client.HTTPConnection("127.0.0.1",port,timeout=10)
            c.request(method or ("GET" if obj is None else "POST"),path,json.dumps(obj) if obj is not None else None,
                      {"X-Nexus-Key":key,"Content-Type":"application/json"})
            res=c.getresponse();raw=res.read();c.close()
            return res.status,json.loads(raw) if res.headers.get_content_type()=="application/json" else raw
        service=Path(__file__).resolve().parents[1]/"foundation/nexus.py"
        web=subprocess.Popen([sys.executable,"-B",str(service),"--no-browser","--port",str(port),*args],stdout=subprocess.PIPE)
        try:
            if socket_path:
                for _ in range(100):
                    if pair.is_socket():break
                    time.sleep(.05)
                with socket.socket(socket.AF_UNIX) as s:
                    s.connect(str(pair));s.sendall(b"SESSION\n");ticket=s.makefile('rb').readline().decode().strip()
                key=req('/pair',ticket,method='POST')[1]['session']
            else:key=web.stdout.readline().rsplit(b'#',1)[1].decode().strip()
            if scenario:
                return scenario(req,key,root,bool(socket_path))
            path="/design-catalog";doc=demo();first=payload(doc)
            assert req(path)[0]==req(path,obj=first)[0]==403
            assert req(path,key)[0]==req(path,key,first)[0]==403
            terms=req("/consent",key)[1]
            assert req('/consent',key,{**{k:terms[k] for k in ('version','sequence')},'decision':'accept'})[0]==200
            assert req(path,key)[1]==dict(revision=0,active=None,items=[],projects=[],versions=[])
            assert req(path,obj={'op':'example'})[0]==403
            sample=req(path,key,{'op':'example'})[1]
            assert sample==req(path,key,{'op':'example'})[1]
            assert req(path,key,dict(sample,op='preview'))[1]['proof']['references']==1
            preview={k:v for k,v in first.items() if k not in ('revision','confirmed')}
            preview['op']='preview'
            assert req(path,obj=preview)[0]==403
            code,plan=req(path,key,preview)
            digest=hashlib.sha256(json.dumps(doc,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
            assert code==200 and plan['proof']==dict(content_sha256=digest,projects=4,references=242)
            assert plan['revision']==0 and not plan['already_active']
            assert req(path,key)[1]['versions']==[]
            for bad in [dict(first,pin="a"*64),dict(first,version="other"),dict(first,confirmed=False),payload(doc,extra=True),
                        payload(doc,oversized=True),payload(dict(doc,items=[dict(doc["items"][0],project="unknown")]))]:
                assert req(path,key,bad)[0]==400
            code,ready=req(path,key,first);assert code==200 and ready["items"]==doc["items"] and ready["projects"]==doc["projects"]
            assert ready['proof']==req(path,key)[1]['proof']==plan['proof']
            assert req(path,key,preview)[1]['already_active']
            assert req(path,key,first)==(200,ready)
            second=payload(demo("2.0",2));assert req(path,key,second)[0]==409
            code,later=req(path,key,dict(second,revision=1));assert code==200 and len(later["versions"])==2
            def activate(pin,rev):return req(path,key,dict(op="select",confirmed=True,pin=pin,revision=rev))
            code,restored=activate(first["pin"],2);assert code==200 and restored["items"]==doc["items"]
            code,off=activate(None,3);assert code==200 and off["items"]==[] and off["active"] is None
            assert req(path)[0]==403
            with zipfile.ZipFile(io.BytesIO(req('/source')[1])) as src:
                assert all(b"synthetic-owner-only-proof" not in src.read(n) for n in src.namelist())
            print("PASS", "MariaDB" if socket_path else "SQLite", "403 before auth/consent, archive checks, 4/242, replay, stale revision, rollback, disable, source isolation")
        finally:
            web.terminate();web.wait(10);web.stdout.close()


def browser_fixture():
    service=Path(__file__).resolve().parents[1]/'foundation/nexus.py'
    with tempfile.TemporaryDirectory() as work:
        web=subprocess.Popen([sys.executable,'-B',str(service),'--no-browser','--port','0','--data',work+'/db'],
                             stdout=subprocess.PIPE,text=True)
        try:
            print(web.stdout.readline().strip().split()[-1],flush=True)
            sys.stdin.readline()
        finally:
            web.terminate()
            web.wait(10)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--mariadb-socket")
    p.add_argument("--browser-fixture",action="store_true")
    args=p.parse_args()
    if args.browser_fixture:browser_fixture()
    else:main(args.mariadb_socket)
