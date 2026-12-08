#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Exercise the actual optional-package worker in a disposable Ubuntu filesystem without network."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

def verify(ok, reason):
    if not ok:
        raise RuntimeError(reason)

def child(source, archive, root):
    mapping=Path("/proc/self/uid_map").read_text().split()
    verify(len(mapping)==3 and mapping[0]=="0" and int(mapping[1])>0 and mapping[2]=="1","private namespace required")
    for d in ("usr","dev","etc","tmp","var/cache/redimo-nexus/providers","opt/redimo-nexus/providers","proc"):
        (root/d).mkdir(parents=True,exist_ok=True)
    # A private copy of the distro interpreter and its dependencies. No host tree is mounted.
    import re, sysconfig
    stdlib=Path(sysconfig.get_path("stdlib"))
    def dest(src): return root/str(src).lstrip("/")
    shutil.copytree(stdlib,dest(stdlib),ignore=shutil.ignore_patterns("__pycache__","site-packages","dist-packages"))
    programs=[Path("/usr/bin/python3"),Path("/bin/bash"),Path("/usr/bin/dirname")]
    for prog in programs:
        dst=dest(prog); dst.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(prog,dst)
    objects=[*programs,*sorted((stdlib/"lib-dynload").glob("*.so"))]
    deps=subprocess.check_output(["ldd",*map(str,objects)],text=True)
    for name in set(re.findall(r"(?m)(?:=>\s+|^\s+)(/[^\s]+)\s+\(0x",deps)):
        src=Path(name); dst=dest(src);dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(src,dst)
    # stdout/stderr go to a private fixture file; no host devices are exposed.
    (root/"dev/null").touch()
    (root/"tmp").chmod(0o1777)
    manifest=hashlib.sha256((source/"SHA256SUMS").read_bytes()).hexdigest()
    release=Path("/opt/redimo-nexus/releases")/manifest
    to=lambda p:root/str(p).lstrip("/")
    to(release).mkdir(parents=True)
    for path in source.iterdir():
        if path.is_file():
            shutil.copyfile(path,to(release)/path.name)
    pin=json.loads((source/"antigravity-package.json").read_text())
    cache=Path(pin["offline_cache"]); shutil.copyfile(archive,to(cache)); to(cache).chmod(0o644)
    os.chroot(root); os.chdir("/")
    sys.path.insert(0,str(release))
    import provider_prepare as common, antigravity_native as native
    verify(common._supported("antigravity") and common._verified_release(),"candidate release validation")
    verify(common._install("antigravity") and native.installed(),"actual worker install or post-check")
    print("PASS actual provider_prepare._install from pinned cache with network unavailable", flush=True)
    out=native.BIN
    before=(out.stat().st_ino,out.stat().st_mtime_ns)
    verify(common._install("antigravity") and before==(out.stat().st_ino,out.stat().st_mtime_ns),"existing output changed")
    print("PASS repeat installation leaves existing ELF unchanged",flush=True)
    # Private disposable fixture only. Verify foreign paths and corrupt cached input are rejected.
    target=out.parent; original=target.with_name("original-fixture")
    target.rename(original); target.symlink_to(original,target_is_directory=True)
    verify(not common._install("antigravity") and target.is_symlink(),"foreign link accepted")
    target.unlink(); cache.chmod(0o600); cache.write_bytes(b"fixture")
    verify(not common._install("antigravity") and not target.exists(),"invalid archive published")
    verify(sorted(p.name for p in target.parent.iterdir())==[original.name],"incomplete staging remains")
    print("PASS existing foreign symlink preserved; corrupt archive refused without publication",flush=True)

if __name__=="__main__":
    if len(sys.argv)==5 and sys.argv[1]=="--child":
        child(*(Path(a) for a in sys.argv[2:]))
    elif len(sys.argv)==3:
        verify(os.geteuid()!=0,"run as an ordinary Linux user in QA")
        with tempfile.TemporaryDirectory(prefix="agy-worker-") as root:
            subprocess.run(["unshare","--user","--map-root-user","--mount","--net","--ipc","--pid","--fork",
                            sys.executable,"-IB",str(Path(__file__).resolve()),"--child",
                            str(Path(sys.argv[1]).resolve()),str(Path(sys.argv[2]).resolve()),root],
                           env={"PATH":"/usr/bin:/bin","LANG":"C"},check=True)
    else:
        sys.exit("usage: python3 -IB test_antigravity_prepare.py TRUSTED_FOUNDATION_DIR OFFICIAL_ARCHIVE")
