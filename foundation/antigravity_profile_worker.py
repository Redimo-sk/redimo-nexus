# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""One private Linux mount/PID namespace. Only the encrypted native keyring survives an invocation."""
import json
import os
import re
import subprocess as sp
import sys
import time
from pathlib import Path

sys.path.insert(0,"/nexus")
from antigravity_personal import LOGIN, USAGE

NULL=sp.DEVNULL
BIN="/vendor/agy"

def call(*args):
    return sp.check_output(args,stderr=NULL,timeout=4,text=True).strip()

def items():
    # Only an item count. No Secret Service item or attribute is read.
    base=["/usr/bin/gdbus","call","--session","--dest","org.freedesktop.secrets","--object-path"]
    alias=call(*base,"/org/freedesktop/secrets","--method","org.freedesktop.Secret.Service.ReadAlias","default")
    match=re.fullmatch(r"\(objectpath '(/org/freedesktop/secrets/collection/[A-Za-z0-9_]+)',\)",alias)
    if not match:raise ValueError("private_keyring_missing")
    get=base+[match[1],"--method","org.freedesktop.DBus.Properties.Get","org.freedesktop.Secret.Collection"]
    if call(*get,"Locked")!="(<false>,)":raise ValueError("private_keyring_locked")
    value=call(*get,"Items")
    if not value.startswith("(<") or not value.endswith(">,)"):raise ValueError("unknown_keyring_state")
    return value.count("/org/freedesktop/secrets/collection/")

def successful_usage(obj):
    # The documented headless JSON envelope for /usage. Never interpret response text as identity or quota.
    return (type(obj) is dict and obj.get("status")=="SUCCESS" and type(obj.get("response")) is str
            and bool(obj["response"].strip()) and not obj.get("error") and not obj.get("is_error")
            and obj.get("authenticated",True) is True and obj.get("success",True) is True)

def probe():
    # No output is saved, logged, copied to the UI or used as an identity. Read at most 64 KiB.
    with sp.Popen([BIN,*USAGE[1:]],stdin=NULL,stdout=sp.PIPE,stderr=NULL) as p:
        raw=p.stdout.read(65537)
        if len(raw)>65536:p.kill();return False
        if p.wait(timeout=45)!=0:return False
    try:obj=json.loads(raw)
    except (ValueError,UnicodeError):return False
    return successful_usage(obj)

def pinned_version_runs():
    pin=json.loads(Path("/nexus/antigravity-package.json").read_bytes())["version"]
    result=sp.run([BIN,"--version"],stdin=NULL,stdout=sp.PIPE,stderr=NULL,timeout=25,check=False)
    return result.returncode==0 and result.stdout.strip()==pin.encode("ascii")

def main(mode):
    os.umask(0o077)
    for path in (".config",".cache",".local",".local/share",".local/state","work"):
        folder=Path("/profile",path);folder.mkdir(mode=0o700,parents=True,exist_ok=True);folder.chmod(0o700)
    os.chdir("/profile/work")
    # Start a new bus; no inherited service, autoactivation, machine bus or other user session.
    bus=sp.Popen(["/usr/bin/dbus-daemon","--config-file=/nexus/bus.conf","--nofork","--nopidfile"],stdin=NULL,stdout=NULL,stderr=NULL)
    try:
        until=time.monotonic()+5
        while not Path("/session/bus").is_socket():
            if bus.poll() is not None or time.monotonic()>until:return 20
            time.sleep(.025)
        with open("/session/unlock","rb") as password:
            os.unlink("/session/unlock")
            sp.run(["/usr/bin/gnome-keyring-daemon","--unlock","--components=secrets",
                    "--control-directory=/session/control"],stdin=password,stdout=NULL,stderr=NULL,check=True,timeout=8)
        until=time.monotonic()+6
        while True:
            try:before=items();break
            except (ValueError,sp.SubprocessError):
                if time.monotonic()>until:return 21
                time.sleep(.05)
        if mode=="login":
            if before!=0:return 22
            return 0 if sp.run([BIN,*LOGIN[1:]]).returncode==0 and items()>0 else 23
        if mode=="logout":
            if before<1:return 24
            print("V tomto okne zadajte /logout. Po odhlaseni oficialny klient ukoncite.",flush=True)
            return 0 if sp.run([BIN,"--log-file","/dev/null","--include-default-customizations=false"]).returncode==0 and items()==0 else 25
        if mode=="probe":return 0 if before>0 and probe() else 26
        if mode=="signed_out":return 0 if before==0 and not probe() else 27
        if mode=="empty":return 0 if before==0 and pinned_version_runs() else 28
        return 2
    finally:
        bus.terminate()

if __name__=="__main__":
    try:code=main(sys.argv[1])
    except Exception:code=29
    sys.exit(code)
