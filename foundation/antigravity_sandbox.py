# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Launch only fixed actions in the official client, isolated from other profiles and host credentials."""
import base64
import os
from pathlib import Path
import signal
import secrets
import threading
import time
from uuid import uuid4
import stat
import subprocess as sp
import tempfile

import antigravity_native as native

HERE=Path(__file__).resolve().parent
RUNTIME=Path("/run/redimo-nexus-agy-private")
HEADER=b"GnomeKeyring\n\r\0\n"
class Unavailable(Exception):pass

def secure_dir(root):
    s=root.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_uid!=os.geteuid() or stat.S_IMODE(s.st_mode)!=0o700:raise Unavailable()
    if sp.run(["/usr/bin/findmnt","--first-only","-no","FSTYPE","-T",str(root)],capture_output=True,timeout=3).stdout.strip()!=b"tmpfs":raise Unavailable()

def pack(folder):
    # GNOME encrypted binary keyring only. No plaintext fallback, token files or arbitrary paths.
    path=folder/"login.keyring"
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        s=os.fstat(f.fileno())
        if not stat.S_ISREG(s.st_mode) or not 16<s.st_size<80000 or s.st_uid!=os.getuid() or s.st_mode&0o077:raise Unavailable()
        data=f.read(80000)
    if not data.startswith(HEADER):raise Unavailable()
    return base64.b64encode(data).decode("ascii")

def unpack(folder,encoded):
    if not encoded:return
    binary=base64.b64decode(encoded,validate=True)
    if len(binary)>=80000 or not binary.startswith(HEADER):raise Unavailable()
    fd=os.open(folder/"login.keyring",os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,"wb") as f:f.write(binary)

class Sandbox:
    bwrap="/usr/bin/bwrap"
    vendor=native.BIN
    root=RUNTIME
    usr="/usr"
    def __init__(self):
        self.health_lock=threading.Lock();self.health_at=0
    def ready(self):
        secure_dir(self.root)
        if not native.installed() or not all(os.access(p,os.X_OK) for p in (self.bwrap,"/usr/bin/gnome-keyring-daemon","/usr/bin/dbus-daemon","/usr/bin/gdbus")):return False
        with self.health_lock:
            if time.monotonic()-self.health_at<120 and self.health_at:return True
            with tempfile.TemporaryDirectory(dir=self.root) as tmp:
                ok=self.invoke("empty",Path(tmp),secrets.token_urlsafe(32),str(uuid4()),None,lambda p:None)
            if ok:self.health_at=time.monotonic()
            return ok

    def invoke(self,mode,ring,password,generation,tty,register):
        if mode not in ("login","logout","probe","signed_out","empty"):raise Unavailable()
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            run=Path(tmp);(run/"unlock").write_bytes(password.encode("ascii"))
            (run/"unlock").chmod(0o600)
            (run/"machine-id").write_text(generation.replace("-","")+"\n")
            (run/"passwd").write_text(f"agy:x:{os.getuid()}:{os.getgid()}:Antigravity:/profile:/usr/sbin/nologin\n")
            # No host home, application directories, local sockets, /etc credentials or inherited environment.
            argv=[self.bwrap,"--die-with-parent","--new-session","--unshare-all"]
            if mode != "empty":
                argv.append("--share-net")
            argv+=["--cap-drop","ALL",
                  "--dir","/usr","--ro-bind",str(Path(self.usr)/"bin"),"/usr/bin","--ro-bind",str(Path(self.usr)/"lib"),"/usr/lib",
                  "--ro-bind",str(Path(self.usr)/"lib64"),"/usr/lib64","--ro-bind",str(Path(self.usr)/"share"),"/usr/share","--symlink","usr/bin","/bin","--symlink","usr/lib","/lib","--symlink","usr/lib64","/lib64",
                  "--proc","/proc","--dev","/dev","--tmpfs","/tmp","--perms","0700","--tmpfs","/profile","--dir","/etc","--dir","/nexus",
                  "--bind",str(run),"/session","--ro-bind",str(run/"machine-id"),"/etc/machine-id",
                  "--ro-bind",str(run/"passwd"),"/etc/passwd","--ro-bind","/etc/resolv.conf","/etc/resolv.conf",
                  "--ro-bind","/etc/ssl/certs","/etc/ssl/certs","--dir","/profile/.local/share",
                  "--bind",str(ring),"/profile/.local/share/keyrings","--dir","/vendor","--ro-bind",str(self.vendor),"/vendor/agy",
                  "--ro-bind",str(HERE/"antigravity_personal.py"),"/nexus/antigravity_personal.py",
                  "--ro-bind",str(HERE/"antigravity_profile_worker.py"),"/nexus/worker.py",
                  "--ro-bind",str(HERE/"antigravity-package.json"),"/nexus/antigravity-package.json",
                  "--ro-bind",str(HERE/"antigravity-private-bus.conf"),"/nexus/bus.conf","--chdir","/profile","--clearenv"]
            env={"PATH":"/usr/bin:/bin","HOME":"/profile","XDG_CONFIG_HOME":"/profile/.config","XDG_DATA_HOME":"/profile/.local/share",
                 "XDG_STATE_HOME":"/profile/.local/state","XDG_CACHE_HOME":"/profile/.cache","XDG_RUNTIME_DIR":"/session",
                 "DBUS_SESSION_BUS_ADDRESS":"unix:path=/session/bus","GNOME_KEYRING_CONTROL":"/session/control",
                 "TERM":"xterm-256color","LANG":"C.UTF-8","USER":"agy","LOGNAME":"agy"}
            for k,v in env.items():argv+=["--setenv",k,v]
            argv+=["/usr/bin/python3","-IB","/nexus/worker.py",mode]
            io=tty if mode in ("login","logout") else sp.DEVNULL
            with sp.Popen(argv,stdin=io,stdout=io,stderr=io,env={"PATH":"/usr/bin:/bin"},start_new_session=True) as p:
                try:
                    register(p)
                    return p.wait(timeout=600 if io!=sp.DEVNULL else 55)==0
                finally:
                    if p.poll() is None:
                        try:os.killpg(p.pid,signal.SIGKILL)
                        except ProcessLookupError:pass
                    p.wait()
