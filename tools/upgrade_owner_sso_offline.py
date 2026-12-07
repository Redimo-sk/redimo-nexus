#!/usr/bin/python3 -I
"""Private operator proposal. Only the exact d74a26ff -> 4198eb2e release pair."""
import argparse
import grp
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess
import sys
import tempfile
import types

OLD = "66a2305a57104668c7bdf45fe74769f98505c81e7e503f77fb4a45797c5da63b"
NEW = "d7f5df071ea7d35bc21a93d686b3bd0e69e9eb30261e2144d376c8c75b7eefc1"
ZIP = "7bb0f26dd1511e3410ebe90066553c3230d36c18b44594028ed84d3e1cedffdd"
GATE = "1c80a50da6b172c7c2957c78cf2a792a1838f047c036c112cd91b96cc239248f"
BASE = Path("/opt/redimo-nexus")
STATE = Path("/var/lib/redimo-nexus-setup")
UNITS = Path("/etc/systemd/system")
SOCKET = "redimo-nexus-cockpit.socket"
HELPER = "redimo-nexus-cockpit-policy.py"
PRIVATE = Path("/run/redimo-nexus-cockpit.sock")
MARK = "offline-checklists-sso-v1"
RESOURCES = {SOCKET: UNITS / SOCKET, HELPER: Path("/usr/local/libexec") / HELPER}

def require(ok, message):
    if not ok:
        raise RuntimeError(message)

def trusted(g, directory):
    for d in (*reversed(directory.parents), directory):
        g.secure(d, stat.S_ISDIR)

def archive(g, path):
    with os.fdopen(os.open(path, os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as stream:
        require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode),"archive is not a file")
        data=stream.read(g.CAP+1)
    require(len(data)<=g.CAP and g.digest(data)==ZIP,"wrong distribution ZIP")
    with tempfile.TemporaryDirectory() as tmp:
        target=Path(tmp)/"source.zip"
        target.write_bytes(data)
        files, rev=g.read_archive(target)
    require(rev==NEW,"unexpected target manifest")
    return files

class Host:
    def __init__(self,g,node):
        self.g,self.node=g,node

    def topology(self):
        for name in (SOCKET,"redimo-nexus-cockpit.service","redimo-nexus-cockpit-prepare.service"):
            props=self.node.systemctl("show","-p","FragmentPath","-p","DropInPaths",name)[1].splitlines()
            require(set(props)=={"FragmentPath="+str(UNITS/name),"DropInPaths="},"unexpected unit origin")
            if name!=SOCKET:
                installed=UNITS/name
                self.g.secure(installed,stat.S_ISREG)
                require(installed.read_bytes()==(self.node.base/"releases"/OLD/name).read_bytes(),"changed private service")
        # These already installed PTY components must remain untouched by the SSO transition.
        for source,dest in (
            ("redimo-nexus-pty.service",UNITS/"redimo-nexus-pty@.service"),
            ("redimo-nexus-pty-control.service",UNITS/"redimo-nexus-pty-control@.service"),
            ("redimo-nexus-pty-control.socket",UNITS/"redimo-nexus-pty-control@.socket"),
            ("attach-personal-terminal.py",Path("/usr/lib/redimo-nexus/attach-personal-terminal.py")),
        ):
            trusted(self.g,dest.parent)
            self.g.secure(dest,stat.S_ISREG)
            require(dest.read_bytes()==(self.node.base/"releases"/OLD/source).read_bytes(),
                    "persistent terminal prerequisite changed")
        self.pty_control()

    def pty_control(self):
        owner=(self.node.state/"owner").read_text().strip()
        uid=pwd.getpwnam(owner).pw_uid
        console=pwd.getpwnam("nexus-console")
        group=grp.getgrnam("nexus-owners").gr_gid
        require(console.pw_gid==group, "unexpected console primary group")
        endpoint=Path("/run/redimo-nexus-pty-control")/(str(uid)+".sock")
        trusted(self.g,endpoint.parent)
        meta=endpoint.lstat()
        require(stat.S_ISSOCK(meta.st_mode) and meta.st_uid==console.pw_uid and
                meta.st_gid==group and stat.S_IMODE(meta.st_mode)==0o660 and
                "system.posix_acl_access" not in os.listxattr(endpoint, follow_symlinks=False),
                "unexpected owner, group, ACL or mode of persistent terminal control socket")
        for p in RESOURCES.values():
            trusted(self.g,p.parent)
        require(os.readlink(UNITS/"cockpit.socket")=="/dev/null","stock listener must stay masked")

    def cold(self):
        for name in (self.g.MAIN,SOCKET,"redimo-nexus-cockpit.service","redimo-nexus-cockpit-prepare.service"):
            require(self.node.systemctl("show","-p","ActiveState","--value",name)[1].strip()=="inactive",
                    "drain existing sessions and close admission before offline work")
        require(not os.path.lexists(PRIVATE),"private socket still exists")

    def resources(self,revs):
        for name,dest in RESOURCES.items():
            self.g.secure(dest,stat.S_ISREG)
            m=dest.stat()
            require(m.st_gid==0 and stat.S_IMODE(m.st_mode)==0o644 and m.st_nlink==1,"unexpected installed metadata")
            require(any(dest.read_bytes()==(self.node.base/"releases"/r/name).read_bytes() for r in revs),
                    "unrecognized external artifact")

    def stage(self,desired):
        slots=self.node.base/"releases"
        tool=slots/NEW/"install-cockpit-terminal.sh"
        for resource in ("policy","socket-unit"):
            self.cold()
            args=["--stage-"+resource] if desired==NEW else ["--restore-"+resource,str(slots/OLD)]
            subprocess.run(["/bin/bash",tool,*args],check=True,cwd="/",timeout=30,
                           env={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C"},stdin=subprocess.DEVNULL)
        self.node.systemctl("daemon-reload")

    def verify(self,rev):
        self.pty_control()
        require(self.node.systemctl("show","-p","NeedDaemonReload","--value",SOCKET)[1].strip()=="no","unit not loaded")
        require(self.node.systemctl("is-active","--quiet",SOCKET,check=False)[0]==0,"socket is not active")
        require(self.node.systemctl("is-active","--quiet","cockpit.socket",check=False)[0]!=0,"stock listener is active")
        if rev==NEW:
            subprocess.run(["/usr/bin/python3","-IB",self.node.base/"releases"/NEW/"cockpit_owner_sso.py","--verify-socket"],
                           check=True,timeout=5,stdin=subprocess.DEVNULL)
        else:
            m=PRIVATE.lstat()
            require(stat.S_ISSOCK(m.st_mode) and m.st_uid==pwd.getpwnam("nexus-console").pw_uid and m.st_gid==0
                    and stat.S_IMODE(m.st_mode)==0o600 and "system.posix_acl_access" not in os.listxattr(PRIVATE),
                    "old socket access not restored")
        self.node.health(rev,[self.g.MAIN])

# An opt-in anchor captured before the SSO apply. Never reconstruct it from a later log.
PARENT = "8f222b8cdba9ffdf846fe54ae428753abad1fb3ba3be5dd058bb766126a3a8b5"
FIRST_CONSENT = "1ef27e19d2f5a93999fdd4f465bdd39e75cde744eca47f486d0f5937a2f7d6c2"
ANCHOR = "checklist-0056-origin.json"

def secured_bytes(g,path):
    trusted(g,path.parent)
    g.secure(path,stat.S_ISREG)
    return path.read_bytes()

def original_transaction(g,n,receipt):
    require(receipt.get("tool")=="nexus_upgrade" and receipt.get("version")==1 and
            (receipt.get("mode"),receipt.get("result"),receipt.get("class"),receipt.get("prev"),receipt.get("new"))
            == ("apply","ok",2,PARENT,OLD) and receipt.get("health",{}).get("served")==OLD,
            "original class-2 apply receipt is required")
    bid=receipt.get("backup_id")
    require(isinstance(bid,str) and re.fullmatch(r"[0-9]{8}T[0-9]{6}Z(-[0-9]+)?",bid),"invalid backup id")
    steps=[step.get("detail") for step in receipt["steps"] if step.get("step")=="backup"]
    require(steps==[{"id":bid,"verified":True,"quiescent":True}],"original verified backup required")
    backup=Path(n.backups)/bid
    metadata=secured_bytes(g,backup/"backup.json")
    doc=json.loads(metadata)
    require(doc["id"]==bid and doc["release"]==PARENT and doc["quiescent"] is True,"backup provenance mismatch")
    return {"id":bid,"metadata":g.digest(metadata),"files":g.digest(secured_bytes(g,backup/"files.sha256"))}

def checklist_lineage(g,n,h,mode,approve,origin,restore):
    anchor=n.state/ANCHOR
    journal=n.state/"upgrade-pending.json"
    require(n.current()==OLD and (n.state/"revision").read_text().strip()==OLD and
            not os.path.lexists(journal),"expected settled checklist release")
    for rev in (PARENT,OLD):
        g.check_release(n.base/"releases"/rev,rev)
    before=g.units_of(n.base/"releases"/PARENT)
    after=g.units_of(n.base/"releases"/OLD)
    require(before is not None and after is not None and after[:-1]==before and
            after[-1]["id"]=="0056" and after[-1]["kind"]=="expand","expected single checklist expansion 0056")
    h.topology()
    h.resources((OLD,))
    h.verify(OLD)
    ledger=secured_bytes(g,n.state/"releases.jsonl")
    require(ledger.endswith(b"\n"),"incomplete standard history")
    if mode=="capture-checklist":
        require(approve==OLD and not os.path.lexists(anchor) and not restore and origin is None,
                "capture requires a fresh pre-SSO checklist anchor")
        r=json.loads(ledger.splitlines()[-1])
        backup=original_transaction(g,n,r)
        record={"bytes":len(ledger),"prefix":g.digest(ledger),"backup":backup,
                "owner":g.digest(secured_bytes(g,n.state/"owner"))}
        raw=json.dumps(record,sort_keys=True).encode()
        g.atomic(anchor,raw)
        return "0056 origin SHA256 "+g.digest(raw)
    require(approve==PARENT and isinstance(origin,str) and re.fullmatch("[a-f0-9]{64}",origin),
            "approve the original pre-checklist release and supply the captured origin SHA256")
    raw=secured_bytes(g,anchor)
    require(g.digest(raw)==origin,"different origin anchor")
    a=json.loads(raw)
    prefix=ledger[:a["bytes"]]
    require(g.digest(prefix)==a["prefix"] and prefix.endswith(b"\n") and
            g.digest(secured_bytes(g,n.state/"owner"))==a["owner"],"original ledger or owner changed")
    r=json.loads(prefix.splitlines()[-1])
    require(original_transaction(g,n,r)==a["backup"],"original backup changed")
    lifecycle=json.loads(secured_bytes(g,n.state/"upgrade-checklists-owner-sso.json"))
    require(lifecycle=={"marker":MARK,"verified":OLD,"origin":origin},"missing anchored SSO return")
    subsequent=[json.loads(line) for line in ledger[a["bytes"]:].splitlines()]
    if len(subsequent)==3:
        # The old CLI may already have rejected this exact rollback before it made a journal.
        refused=subsequent[-1]
        steps=refused.get("steps",[])
        require((refused.get("tool"),refused.get("version"),refused.get("mode"),refused.get("result"),
                 refused.get("prev"),refused.get("new"),refused.get("class"),refused.get("backup_id"),
                 refused.get("health"),refused.get("rolled_back"))==
                ("nexus_upgrade",1,"rollback","refused",OLD,None,None,None,None,False)
                and len(steps)==1 and steps[0].get("step")=="refused" and
                steps[0].get("detail")=="the running release was not installed by this tool",
                "unrecognized intervening refusal")
        subsequent.pop()
    require(len(subsequent)==2,"unexpected intervening history")
    for row,(mode_expected,source,target) in zip(subsequent,[("apply",NEW,FIRST_CONSENT),("rollback",FIRST_CONSENT,NEW)]):
        require((row.get("tool"),row.get("version"),row.get("mode"),row.get("result"),row.get("class"),
                 row.get("prev"),row.get("new"),row.get("backup_id"),row.get("health",{}).get("served"))==
                ("nexus_upgrade",1,mode_expected,"ok",1,source,target,None,target),"unproven nested transaction")
    if mode=="plan-checklist-return":
        return "verified original 0056 transaction; rollback restores backup "+r["backup_id"]
    require(mode=="rollback-checklist" and restore,"explicit --restore-backup required; later DB writes will be lost")
    bid=r["backup_id"]
    require(n.backup_tool(OLD,"verify","--id",bid).get("result")=="ok","backup no longer verifies")
    report=g.Report("rollback")
    report.doc.update(prev=OLD,new=PARENT,**{"class":2,"backup_id":bid})
    pending={"prev":PARENT,"new":OLD,"class":2,"services":n.services(),"phase":"migrating","backup_id":bid,
             "fence":bool(r["fence_accounts"]),"fenced":False,"fence_accounts":r["fence_accounts"]}
    g.write_journal(n,pending)
    require(g.return_to(n,report,pending),"restore interrupted: keep admission closed; use the standard recover")
    g.atomic(n.state/"revision",(PARENT+"\n").encode())
    report.record("ok",n)
    journal.unlink()
    g.sync_dir(n.state)
    return "returned to the verified pre-0056 release and physical backup"

def workflow(g,n,h,mode,approve,media=None,origin=None,restore=False):
    if mode in ("capture-checklist","plan-checklist-return","rollback-checklist"):
        return checklist_lineage(g,n,h,mode,approve,origin,restore)
    journal=n.state/"upgrade-pending.json"
    receipt=n.state/"upgrade-checklists-owner-sso.json"
    slots=n.base/"releases"
    current=n.current()
    require(current in (OLD,NEW),"foreign release")
    old=g.check_release(slots/OLD,OLD)
    h.topology()
    def read(path):
        g.secure(path,stat.S_ISREG)
        return json.loads(path.read_bytes())
    def save(path,obj):
        g.atomic(path,json.dumps(obj,sort_keys=True).encode())
    bound = {}
    if os.path.lexists(n.state/ANCHOR):
        anchor_raw=secured_bytes(g,n.state/ANCHOR)
        bound={"origin":g.digest(anchor_raw)}
        if mode=="apply":
            anchor_data=json.loads(anchor_raw)
            require(g.digest(secured_bytes(g,n.state/"releases.jsonl"))==anchor_data["prefix"],
                    "standard history changed after capture")
    def switch(rev):
        h.cold()
        h.resources((OLD,NEW))
        h.stage(rev)
        h.resources((rev,))
        h.cold()
        n.point(rev)
        g.atomic(n.state/"revision",(rev+"\n").encode())
    def finish(rev):
        require(n.current()==rev and (n.state/"revision").read_text().strip()==rev,"unexpected active slot")
        h.resources((rev,))
        h.verify(rev)
        save(receipt,{"marker":MARK,"verified":rev,**bound})
        journal.unlink()
        g.sync_dir(n.state)
    if mode in ("plan","apply"):
        require(current==OLD and approve==NEW and not journal.exists(),"unexpected starting state")
        require((n.state/"revision").read_text().strip()==OLD,"wrong installed revision")
        files=archive(g,media)
        new=g.parse_sums(files["SHA256SUMS"])
        require(g.system_changes(old,new)==[SOCKET] and
                all(old.get(f)==new.get(f) for f in old.keys()|new.keys() if f.endswith(".sql") or f==g.UNITS),
                "unexpected system or database delta")
        h.resources((OLD,))
        if mode=="plan":
            return "planned; apply requires stopped services and closed admission"
        h.cold()
        n.stage(files,NEW)
        save(journal,{"prev":MARK,"direction":NEW})
        try:
            switch(NEW)
        except Exception:
            switch(OLD)
            save(journal,{"prev":MARK,"direction":OLD})
            raise
        return "staged; start through systemd behind closed admission and verify"
    require(approve in (OLD,NEW),"unknown approval")
    g.check_release(slots/NEW,NEW)
    if mode=="rollback":
        require(not journal.exists() and approve==OLD and current==NEW and
                read(receipt)=={"marker":MARK,"verified":NEW,**bound},"no matching accepted release")
        h.cold()
        h.resources((NEW,))
        save(journal,{"prev":MARK,"direction":OLD})
    record=read(journal)
    require(record in ({"prev":MARK,"direction":OLD},{"prev":MARK,"direction":NEW}),"foreign journal")
    if mode=="verify":
        require(record["direction"]==approve,"wrong verification direction")
        finish(approve)
        return "verified; personal login and admission remain with the owner and operator"
    require(mode in ("recover","rollback") and approve==OLD,"only the previous release can be recovered")
    switch(OLD)
    save(journal,{"prev":MARK,"direction":OLD})
    return "previous release staged; start behind closed admission, then verify"

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode",choices=("plan","apply","verify","rollback","recover","capture-checklist","plan-checklist-return","rollback-checklist"))
    parser.add_argument("--origin-sha256")
    parser.add_argument("--restore-backup",action="store_true")
    parser.add_argument("--archive",type=Path)
    parser.add_argument("--approve-manifest",required=True)
    args=parser.parse_args()
    require(os.geteuid()==0,"root operator required")
    os.umask(0o022)
    module=BASE/"releases"/OLD/"nexus_upgrade.py"
    for entry in (*reversed(module.parents),module):
        m=entry.lstat()
        require(m.st_uid==0 and not m.st_mode&0o022 and
                (stat.S_ISREG(m.st_mode) if entry==module else stat.S_ISDIR(m.st_mode)),"untrusted gate")
    raw=module.read_bytes()
    require(hashlib.sha256(raw).hexdigest()==GATE,"unrecognized prerequisite")
    gate=types.ModuleType("nexus_upgrade")
    exec(compile(raw,str(module),"exec"),gate.__dict__)
    node=gate.Node(types.SimpleNamespace(base=BASE,state=STATE,systemctl="/usr/bin/systemctl",port=18745,
        lock="/run/lock/redimo-nexus-setup.lock",health_seconds=30,socket="/run/mysqld/mysqld.sock",
        db_unit="mariadb.service",backups="/var/backups/redimo-nexus"))
    trusted(gate,STATE)
    with gate.locked(node.lock):
        gate.secure(STATE/"owner",stat.S_ISREG)
        owner=(STATE/"owner").read_text().strip()
        require(re.fullmatch(r"[a-z_][a-z0-9_-]{0,30}",owner) and pwd.getpwnam(owner).pw_uid>=1000
                and os.environ.get("SUDO_USER") in (None,"root",owner),"invalid operator or owner")
        print(workflow(gate,node,Host(gate,node),args.mode,args.approve_manifest,args.archive,args.origin_sha256,args.restore_backup))

if __name__=="__main__":
    try: main()
    except Exception as exc: sys.exit("Offline SSO upgrade stopped: "+str(exc))
