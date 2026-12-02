# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Integration test on a disposable, freshly initialised local installation."""
import io
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
import uuid
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

def launch():
    child = subprocess.Popen([sys.executable, str(Path(__file__).with_name("nexus.py")),
                              "--mariadb-socket", sys.argv[1], "--no-browser"],
                             stdout=subprocess.PIPE, text=True)
    addr = urlsplit(child.stdout.readline().strip().split()[-1])
    return child, "http://" + addr.netloc, addr.fragment

def api(path, body=None, key=None):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"X-Nexus-Key":token if key is None else key, "Content-Type":"application/json"}
    with urllib.request.urlopen(urllib.request.Request(url+path,data=data,headers=headers),timeout=10) as res:
        return json.load(res)

def rejected(status, path, body=None, key=None):
    try:
        api(path,body,key)
    except urllib.error.HTTPError as error:
        assert error.code == status, (status,error.code)
    else:
        raise AssertionError("Expected HTTP rejection")

def stop(child):
    child.terminate()
    child.wait(timeout=5)

child,url,token=launch()
try:
    rejected(403,"/state",key="invalid")
    old=api("/state")
    assert old["mode"]=="owner-mariadb"
    key=str(uuid.uuid4())
    project={"action":"create","kind":"project","name":"Overenie "+key[:8],"request_id":key}
    dest=api("/change",project)["id"]
    assert dest != old["first"] and api("/change",project)["id"]==dest
    rejected(409,"/change",dict(project,name="Iná revízia"))
    msg={"action":"message","thread":dest,"body":"Skúška CEO – žiadosť 🧪","request_id":str(uuid.uuid4())}
    assert api("/change",msg)["id"]==dest and api("/change",msg)["id"]==dest
    rejected(409,"/change",dict(msg,body="Iný obsah"))
    rejected(400,"/change",dict(msg,thread=0))
    rejected(400,"/change",dict(msg,thread=4294967295,request_id=str(uuid.uuid4())))
    rejected(400,"/change",dict(msg,body="   "))
    rejected(400,"/change",dict(msg,action="link"))
    saved=api("/state")
    assert len(saved["message"])==len(old["message"])+1
    assert any(m["thread"]==dest and m["body"]==msg["body"] for m in saved["message"])
    with urllib.request.urlopen(url+"/source") as r, zipfile.ZipFile(io.BytesIO(r.read())) as bundle:
        assert "owner-chat.sql" in bundle.namelist() and bundle.testzip() is None
    prev=token
    stop(child)
    child,url,token=launch()
    rejected(403,"/state",key=prev)
    assert api("/state")==saved
    print("PASS authenticated HTTP, project and chat, retries, conflicts, UTF-8, restart, source archive.")
finally:
    if child.poll() is None:
        stop(child)

