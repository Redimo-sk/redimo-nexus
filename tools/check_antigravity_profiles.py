#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Controlled start of the fixed CLI via the Nexus profile lock and process runner. No account or network."""
import concurrent.futures
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import uuid

def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)

def child(root, profile, own, peer):
    os.chroot(root); os.chdir(profile); os.umask(0o077)
    require(Path(own).is_file() and not Path(peer).exists(), "unexpected profile")
    require(not Path("/run/user").exists() and not Path("/home").exists(), "unexpected shared state")
    libc=ctypes.CDLL(None,use_errno=True)
    require(libc.prctl(38,1,0,0,0)==0, "NO_NEW_PRIVS unavailable")
    class Header(ctypes.Structure):
        _fields_=[("version",ctypes.c_uint32),("pid",ctypes.c_int)]
    class Data(ctypes.Structure):
        _fields_=[("effective",ctypes.c_uint32),("permitted",ctypes.c_uint32),("inheritable",ctypes.c_uint32)]
    require(libc.capset(ctypes.byref(Header(0x20080522,0)),(Data*2)())==0,"cannot drop capabilities")
    env={"HOME":profile,"XDG_CONFIG_HOME":profile+"/config","XDG_DATA_HOME":profile+"/data",
         "XDG_CACHE_HOME":profile+"/cache","XDG_RUNTIME_DIR":"/run/qa","LANG":"C","PATH":"/app","TMPDIR":"/tmp"}
    os.execve("/app/agy",["agy","--version"],env)

def main(release, image):
    require(os.geteuid()!=0,"run as an ordinary Linux user in QA")
    sys.path.insert(0,str(release))
    from provider_application import Connection, Provider, LoginMethod, ProviderApplication, _execute
    pin=json.loads((release/"antigravity-package.json").read_text())
    require(pin["diagnostic_argv"]==["--version"] and not pin["enable_login"] and not pin["enable_chat"],"unexpected manifest")
    with tempfile.TemporaryDirectory(prefix="agy-probe-") as work:
        base=Path(work); verified=base/"verified-elf"
        with image.open("rb") as src, verified.open("xb") as dst:
            shutil.copyfileobj(src,dst)
        with verified.open("rb") as f:
            require(hashlib.file_digest(f,"sha256").hexdigest()==pin["elf_sha256"],"unexpected client")
        verified.chmod(0o555)
        # One clean root per connection. Never mount a live home, service bus, keyring or workspace.
        ids=[str(uuid.uuid4()) for _ in range(2)]
        exact=Provider(key=pin["provider_key"], binary=verified, command=(), environment=lambda p:{},
                       login_methods={"offline":LoginMethod()})
        barrier=threading.Barrier(2)
        def run(index):
            cid=ids[index]; other=ids[1-index]
            root=base/cid
            for sub in ("app","lib64","lib/x86_64-linux-gnu","tmp","state","run/qa"):
                (root/sub).mkdir(mode=0o700,parents=True,exist_ok=True)
            os.link(verified,root/"app/agy")
            for lib in ("libresolv.so.2","libpthread.so.0","libm.so.6","libdl.so.2","librt.so.1","libc.so.6"):
                src=Path("/lib/x86_64-linux-gnu")/lib; shutil.copyfile(src,root/str(src).lstrip("/"))
            loader=Path("/lib64/ld-linux-x86-64.so.2"); dest=root/str(loader).lstrip("/")
            shutil.copyfile(loader,dest); dest.chmod(0o555)
            # Same synthetic account and mode exercise per-connection separation in this probe.
            app=ProviderApplication(exact,Connection(cid,exact.key,"offline",1,""),root/"state")
            with app.locked_profile():
                require(stat.S_IMODE(app.profile.stat().st_mode)==0o700,"profile permissions")
                (app.profile/cid).touch()
                barrier.wait(timeout=30)
                relative="/"+str(app.profile.relative_to(root))
                cmd=["/usr/bin/unshare","--user","--map-root-user","--net","--mount","--ipc","--pid","--fork",
                     sys.executable,"-I",str(Path(__file__).resolve()),"--child",str(root),relative,cid,other]
                result=_execute(cmd,{"PATH":"/usr/bin:/bin","LANG":"C"},app.profile,30).decode().strip()
                require(result==pin["version"] or result.split()[-1:]==[pin["version"]], "unexpected version output")
                return str(app.profile), pin["version"]
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            a,b=pool.map(run,(0,1))
        require(a[0]!=b[0] and a[1]==b[1],"isolation or version mismatch")
        print("PASS two UUIDs / same synthetic account, two distinct 0700 homes, no credentials or external network, version",a[1])

if __name__=="__main__":
    if len(sys.argv)==6 and sys.argv[1]=="--child":
        child(*sys.argv[2:])
    elif len(sys.argv)==3:
        main(Path(sys.argv[1]).resolve(strict=True),Path(sys.argv[2]).resolve(strict=True))
    else:
        sys.exit("usage: python3 -IB check_antigravity_profiles.py TRUSTED_FOUNDATION_DIR VERIFIED_ELF")
