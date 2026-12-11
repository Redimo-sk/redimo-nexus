# SPDX-License-Identifier: AGPL-3.0-only
"""Credential-free verification of the instance-local K7a processes and the last install result."""
import hashlib
import json
from pathlib import Path
import stat
import subprocess

APP=Path("/opt/nexus-grokbot/6723a7d6")
SOURCE=Path(__file__).resolve().parent
BRIDGE="grokbot-local-bridge"
GATEWAY="grokbot-local-gateway"
UNITS={BRIDGE:("redimo-nexus-most.service","grokbot-most.unit",("most.py",)),
       GATEWAY:("redimo-nexus-brana-boti.service","grokbot-gateway.unit",("brana_boti.py","texty.py","ulozisko_brany.py","console-socket.py"))}
RECEIPT=Path("/etc/redimo-nexus/grokbot-preparation")
def _owned(path):
    for parent in path.parents:
        s=parent.lstat()
        if not stat.S_ISDIR(s.st_mode) or s.st_uid or s.st_mode & 0o022:
            raise ValueError("untrusted path")
    s=path.lstat()
    if not stat.S_ISREG(s.st_mode) or s.st_uid or s.st_mode & 0o022 or not 0<s.st_size<=1024*1024:
        raise ValueError("untrusted file")
    return (s.st_dev,s.st_ino,s.st_size,s.st_ctime_ns)
def installed_result():
    try:
        _owned(RECEIPT)
        value=RECEIPT.read_bytes()
        return value.decode("ascii").strip() if value in (b"customer_https_origin_required\n",b"failed\n",b"local_gateway_active\n",b"local_gateway_internal\n",b"manual_gateway_kept\n") else None
    except (OSError,ValueError):
        return False
def procs(unit):
    return Path("/sys/fs/cgroup/system.slice")/unit/"cgroup.procs"
def _members(unit):
    data=procs(unit).read_bytes()
    if len(data)>1024:
        raise ValueError("unexpected process count")
    ids=sorted(set(map(int,data.split())))
    if not 0<len(ids)<=16 or min(ids)<=1:
        raise ValueError("no process")
    return [(pid,Path("/proc",str(pid),"stat").read_bytes().rsplit(b")",1)[1].split()[19].decode("ascii")) for pid in ids]
def pairs(key):
    unit,template,files=UNITS[key]
    return [(Path("/etc/systemd/system")/unit,SOURCE/template)]+[(APP/n,SOURCE/("grokbot-console-socket.py" if n=="console-socket.py" else "grokbot-k7-"+n)) for n in files]
def generation(key=BRIDGE):
    try:
        return hashlib.sha256(json.dumps([[_owned(p) for p,_ in pairs(key)],_members(UNITS[key][0])]).encode()).hexdigest()
    except (OSError,ValueError,IndexError):
        return None
def service_state(unit):
    props=("LoadState","ActiveState","SubState","MainPID","User","FragmentPath","NeedDaemonReload","DropInPaths")
    done=subprocess.run(["/usr/bin/systemctl","--system","show",unit,*("--property="+p for p in props)],cwd="/",
       env={"PATH":"/usr/bin:/bin","LANG":"C"},stdin=subprocess.DEVNULL,capture_output=True,timeout=5,check=True)
    s=dict(l.split("=",1) for l in done.stdout.decode().splitlines() if "=" in l)
    return s
def verified(key=BRIDGE):
    try:
        before=generation(key)
        pins=_pins()
        if not before or any(hashlib.sha256(p.read_bytes()).hexdigest()!=pins.get(expected.name) or
                             p.read_bytes()!=expected.read_bytes() for p,expected in pairs(key)):
            return False
        unit=UNITS[key][0]
        s=service_state(unit)
        members=dict(_members(unit))
        main=int(s.get("MainPID","0"))
        return (s.get("LoadState")=="loaded" and s.get("ActiveState")=="active" and s.get("SubState")=="running" and
                s.get("User")=="redimo-nexus-brana" and s.get("FragmentPath")==str(pairs(key)[0][0]) and
                s.get("NeedDaemonReload")=="no" and s.get("DropInPaths")=="" and
                main in members and current(members[main],pairs(key)) and before==generation(key))
    except (OSError,ValueError,IndexError,KeyError,subprocess.SubprocessError):
        return False
def _pins():
    """Pins of the active release: SHA256SUMS next to this probe (root-owned, not writable by others)."""
    sums=SOURCE/"SHA256SUMS"
    _owned(sums)
    pins={}
    for line in sums.read_text(encoding="ascii").splitlines():
        digest,sep,name=line.partition("  ")
        if sep and len(digest)==64:
            pins[name]=digest
    return pins
def _boot():
    for line in Path("/proc/stat").read_text(encoding="ascii").splitlines():
        if line.startswith("btime "):
            return int(line.split()[1])
    raise ValueError("no boot time")
def current(start_ticks,files):
    """The effective version: the main process started after its unit and files were written (1 s tolerance)."""
    import os
    started=_boot()+int(start_ticks)/os.sysconf("SC_CLK_TCK")
    newest=max(p.lstat().st_ctime for p,_ in files)
    return started>=newest-1
