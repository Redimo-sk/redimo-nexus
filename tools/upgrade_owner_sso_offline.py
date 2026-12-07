#!/usr/bin/python3 -I
"""Private operator proposal. Only the exact 9bc14bb9 -> d0b37fc3 release pair."""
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

OLD = "cc150850f60f57e9fded5e8c4a44ea7e0d15b1a72f8373c595afcc6ab043bcf3"
NEW = "3ab9bdea9e3d0e5f7ca1311432f9c6c87fb5ad3491d5b6f645b27b17570d56c4"
ZIP = "d753eed439198372ebf5128bde96f06590f8093bb47b75edddc393c8e1ebd4d2"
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

def workflow(g,n,h,mode,approve,media=None):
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
        save(receipt,{"marker":MARK,"verified":rev})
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
                read(receipt)=={"marker":MARK,"verified":NEW},"no matching accepted release")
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
    parser.add_argument("mode",choices=("plan","apply","verify","rollback","recover"))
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
        print(workflow(gate,node,Host(gate,node),args.mode,args.approve_manifest,args.archive))

if __name__=="__main__":
    try: main()
    except Exception as exc: sys.exit("Offline SSO upgrade stopped: "+str(exc))
