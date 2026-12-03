#!/usr/bin/python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Remote half of an explicitly confirmed, host-pinned SSH exec channel without a PTY."""
import base64
import hashlib
import os
import pwd
import re
import secrets
import selectors
import subprocess
import sys
import time

# Privileged actions discard their inherited stdin
# before the fixed installer-owned executable is reached. The marker is private
# stdout of the child, never a message from its application.
ACTION_START = r"""
import os, stat, sys
from pathlib import Path
stdin = os.open("/dev/null", os.O_RDONLY)
os.dup2(stdin, 0)
os.close(stdin)
os.write(1,b"START\n")
sink=os.open("/dev/null",os.O_WRONLY)
os.dup2(sink,1)
os.dup2(sink,2)
os.close(sink)
"""
APPROVE = ACTION_START + r"""
release,rid,fp=sys.argv[1:]
slot=Path("/opt/redimo-nexus/releases")/release
script=slot/"approve-first-device.py"
if Path("/opt/redimo-nexus/current").resolve(strict=True)!=slot:
    sys.exit(1)
for p in (*slot.parents,slot,script):
    s=p.lstat()
    if s.st_uid or s.st_mode&0o022 or not (stat.S_ISREG(s.st_mode) if p==script else stat.S_ISDIR(s.st_mode)):
        sys.exit(1)
os.execve("/usr/bin/python3",["/usr/bin/python3","-IB",str(script),"--request-id",rid,"--fingerprint",fp],{"PATH":"/usr/bin:/bin","LANG":"C"})
"""
STAGE_SHA = "73e7bbaca3767e00fbe02dbc2404ac2bac2bc42db0f208b8b43c262563e71a48"
COMPONENTS = ((), ("--without-claude",), ("--with-terminal",), ("--without-claude", "--with-terminal"))
INSTALL = ACTION_START + r"""
import base64, hashlib, os, pwd, stat, sys
from pathlib import Path
upload, expected, owner, encoded, *options=sys.argv[1:]
if tuple(options) not in COMPONENT_OPTIONS:
    sys.exit(1)
uid=int(os.environ["SUDO_UID"])
if uid<=0 or pwd.getpwuid(uid).pw_name!=owner:
    sys.exit(1)
src=base64.b64decode(encoded,validate=True)
if hashlib.sha256(src).hexdigest()!="STAGE_PIN":
    sys.exit(1)
directory=os.open(upload,os.O_DIRECTORY|os.O_NOFOLLOW)
meta=os.fstat(directory)
if meta.st_uid!=uid or stat.S_IMODE(meta.st_mode)!=0o700:
    sys.exit(1)
# One attempt per validated upload pathname and personal UID. The same receipt
# channel survives both authentication attempts. No password is persisted here.
guard=Path("/run/nexus-personal-install")
guard.mkdir(mode=0o700,exist_ok=True)
g=guard.lstat()
if g.st_uid!=0 or not stat.S_ISDIR(g.st_mode) or stat.S_IMODE(g.st_mode)!=0o700:
    sys.exit(1)
key=hashlib.sha256((str(uid)+" "+upload).encode("ascii")).hexdigest()
fd=os.open(guard/key,os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_WRONLY,0o600)
os.close(fd)
ns={"__name__":"nexus_verified_stage"}
exec(compile(src,"<verified-installer>","exec"),ns)
profile=ns["install"](upload,expected,owner,*options)
fd=os.open("public-profile",os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o444,dir_fd=directory)
with os.fdopen(fd,"w",encoding="ascii") as output:
    os.fchmod(fd,0o444)
    output.write(profile+"\n")
os.close(directory)
""".replace("STAGE_PIN",STAGE_SHA).replace("COMPONENT_OPTIONS",repr(COMPONENTS))

RID = r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
DIGEST = r"[0-9a-f]{64}"
ENV = {"PATH":"/usr/bin:/bin","LANG":"C","LC_ALL":"C"}


def emit(event, nonce):
    print("NEXUS-SUDO/1",event,nonce,flush=True)


def attempt(args, nonce, owner, interactive, action_timeout):
    marker = "NX-"+secrets.token_hex(24)+"-%p-END"
    expected = marker.replace("%p",owner).encode()
    flags = ["-k","-S","-p",marker] if interactive else ["-n"]
    command = ["/usr/bin/sudo",*flags,"--",*args]
    with subprocess.Popen(command, env=ENV, stdin=None if interactive else subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
        output = bytearray()
        error = bytearray()
        prompted = False
        started = False
        deadline = time.monotonic()+90
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(child.stdout,selectors.EVENT_READ,output)
                selector.register(child.stderr,selectors.EVENT_READ,error)
                while selector.get_map():
                    events=selector.select(max(0,deadline-time.monotonic()))
                    if not events:
                        return "UNCERTAIN"
                    for key,_ in events:
                        data=os.read(key.fd,256)
                        if not data:
                            selector.unregister(key.fileobj)
                            continue
                        if key.data is output and len(output)+len(data)>1024:
                            return "UNCERTAIN"
                        # Sudoers can include the complete fixed command in a denial.
                        # Drain diagnostics without echoing or retaining long messages.
                        key.data.extend(data[:max(0,1024-len(key.data))])
                        if not started and output==b"START\n":
                            started=True
                            deadline=time.monotonic()+action_timeout
                        if interactive and not prompted and not output:
                            if error==expected:
                                emit("PASSWORD",nonce)
                                prompted=True
                            elif error.startswith(marker.split("%p")[0].encode()) and error.endswith(b"-END"):
                                return "TERMINAL_REQUIRED"
            try:
                status=child.wait(timeout=max(.01,deadline-time.monotonic()))
            except subprocess.TimeoutExpired:
                return "UNCERTAIN"
            if output == b"START\n":
                return "DONE" if status==0 else "ACTION_FAILED"
            if not interactive and not output and status==1 and error==b"sudo: a password is required\n":
                return "PASSWORD_REQUIRED"
            if status==1 and not output and b"must have a tty to run sudo" in error:
                return "TERMINAL_REQUIRED"
            return "DENIED" if status==1 and not output else "UNCERTAIN"
        finally:
            if child.poll() is None:
                child.kill()


def main(argv):
    if (len(argv)<2 or os.getuid()==0 or any(os.isatty(fd) for fd in (0,1,2))
            or not re.fullmatch(r"[a-f0-9]{32}",argv[1])):
        return 2
    op,nonce,*values=argv
    owner=pwd.getpwuid(os.getuid()).pw_name
    if op=="approve" and len(values)==3:
        revision,rid,fp=values
        if not (re.fullmatch(DIGEST,revision) and re.fullmatch(RID,rid) and re.fullmatch(DIGEST,fp)):
            return 2
        source,timeout=APPROVE,90
    elif op=="install" and len(values)>=4 and tuple(values[4:]) in COMPONENTS:
        upload,expected,account,encoded=values[:4]
        if (not re.fullmatch(r"/tmp/redimo-nexus-ssh\.[A-Za-z0-9]{10}",upload)
                or not re.fullmatch(DIGEST,expected) or account!=owner
                or not re.fullmatch(r"[a-z_][a-z0-9_-]{0,30}",account)
                or not re.fullmatch(r"[A-Za-z0-9+/]{1,12000}={0,2}",encoded)):
            return 2
        try:
            src=base64.b64decode(encoded,validate=True)
        except ValueError:
            return 2
        if hashlib.sha256(src).hexdigest()!=STAGE_SHA:
            return 2
        source,timeout=INSTALL,7200
    else:
        return 2
    args=["/usr/bin/python3","-IS","-c",source,*values]
    result=attempt(args,nonce,owner,False,timeout)
    if result=="PASSWORD_REQUIRED":
        result=attempt(args,nonce,owner,True,timeout)
    emit(result,nonce)
    return 0 if result=="DONE" else 1


if __name__=="__main__":
    sys.exit(main(sys.argv[1:]))
