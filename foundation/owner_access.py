# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Single-use owner tickets. Resumable sessions stay bound to the signed SSH process."""
from first_device import DeviceError
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import socket
import socketserver
import stat
import struct
import tempfile
import threading
import time

TICKET_TTL = 60
SESSION_TTL = 8 * 3600
MAX_KEYS = 128


def process_identity(pid):
    try:
        proc = Path("/proc") / str(pid)
        # comm in field 2 may itself contain spaces or closing parentheses.
        fields = (proc / "stat").read_text().rsplit(")", 1)[1].split()
        if fields[0] == "Z":
            return None
        return [proc.stat().st_uid, pid, int(fields[19])]
    except (OSError, ValueError, IndexError):
        return None


def tmpfs(path):
    """Use only the closest mount covering path, including a bind mount."""
    try:
        mounts = []
        for line in Path("/proc/self/mountinfo").read_text().splitlines():
            left, right = line.split(" - ", 1)
            location = Path(re.sub(r"\\([0-7]{3})",lambda m:chr(int(m[1],8)),left.split()[4]))
            if path == location or location in path.parents:
                mounts.append((len(location.parts),right.split()[0]))
        return bool(mounts) and max(mounts)[1]=="tmpfs"
    except (OSError, IndexError, ValueError):
        return False


class OwnerAccess:
    def __init__(self, path, browser=None, first_device=None):
        self.path = Path(path)
        self.tickets = {}
        self.sessions = {}
        self.lock = threading.Lock()
        folder = self.path.parent.resolve()
        metadata = folder.stat()
        if metadata.st_uid != os.getuid() or metadata.st_mode & 0o022:
            raise PermissionError("Insecure owner socket directory")
        self.group = metadata.st_gid
        self.cache = folder / "owner-sessions.json" if tmpfs(folder) else None
        private = os.open(folder / "owner-socket.lock",os.O_NOFOLLOW|os.O_CREAT|os.O_RDWR,0o600)
        self.guard = os.fdopen(private,"rb")
        fcntl.flock(self.guard,fcntl.LOCK_EX|fcntl.LOCK_NB)
        self.load()
        access=self

        class Issuer(socketserver.StreamRequestHandler):
            def handle(self):
                self.connection.settimeout(.35)
                raw = self.connection.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12)
                pid,uid,_ = struct.unpack("3i",raw)
                try:
                    mode = self.rfile.readline(24)
                except (TimeoutError,OSError):
                    mode = b""
                if mode == b"FIRST_DEVICE_LOOKUP\n":
                    if uid != 0 or first_device is None:
                        return
                    try:
                        rid,fp = self.rfile.readline(104).decode("ascii").strip().split(" ")
                        result = first_device.lookup(rid,fp)
                        self.wfile.write(json.dumps(result).encode("ascii")+b"\n")
                    except (OSError,ValueError,TimeoutError,DeviceError):
                        return
                    return
                if mode in (b"BROWSER_ISSUE\n", b"BROWSER_REVOKE\n", b"BROWSER_OFFER\n"):
                    actor = process_identity(pid)
                    if browser and actor and actor[0] == uid and access.allowed(actor):
                        result = browser.console_action(mode, pid, uid)
                        if result and process_identity(pid) == actor:
                            self.wfile.write((result + "\n").encode("ascii"))
                    return
                if mode not in (b"",b"SESSION\n"):
                    return
                actor=process_identity(pid) if mode else [uid,0,0]
                if not actor or actor[0]!=uid or not access.allowed(actor):
                    return
                with access.lock:
                    access.prune()
                    if len(access.tickets)>=MAX_KEYS:
                        return
                    key=secrets.token_urlsafe(32)
                    access.tickets[key]=(time.monotonic()+TICKET_TTL,actor)
                try:
                    self.wfile.write((key+"\n").encode("ascii"))
                except (BrokenPipeError,ConnectionResetError):
                    pass

        try:
            self.server=socketserver.UnixStreamServer(str(self.path),Issuer)
        except OSError as err:
            if err.errno!=errno.EADDRINUSE:
                raise
            entry=self.path.lstat()
            with socket.socket(socket.AF_UNIX) as probe:
                stale=probe.connect_ex(str(self.path))==errno.ECONNREFUSED
            if not (stale and stat.S_ISSOCK(entry.st_mode) and entry.st_uid==os.getuid()):
                raise
            self.path.unlink()
            self.server=socketserver.UnixStreamServer(str(self.path),Issuer)
        os.chmod(self.path,0o660)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()

    def allowed(self, actor):
        uid,pid,_=actor
        try:
            user=pwd.getpwuid(uid)
            if uid!=os.getuid() and self.group not in os.getgrouplist(user.pw_name,user.pw_gid):
                return False
            return pid==0 or process_identity(pid)==actor
        except (KeyError,OSError):
            return False

    def load(self):
        if self.cache is None:
            return
        try:
            flags=os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK
            with os.fdopen(os.open(self.cache,flags),'rb') as stream:
                info=os.fstat(stream.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or
                    stat.S_IMODE(info.st_mode)!=0o600 or info.st_size>65536):
                    raise PermissionError("Insecure owner session cache")
                records=json.load(stream)
            now=time.monotonic()
            if isinstance(records,dict) and len(records)<=MAX_KEYS:
                for digest,entry in records.items():
                    if not re.fullmatch('[a-f0-9]{64}',digest) or not isinstance(entry,list) or len(entry)!=2:
                        continue
                    expiry,actor=entry
                    if (isinstance(expiry,(int,float)) and now<expiry<=now+SESSION_TTL and
                        isinstance(actor,list) and len(actor)==3 and all(type(v) is int for v in actor)
                        and actor[1]>0 and self.allowed(actor)):
                        self.sessions[digest]=(expiry,actor)
        except (FileNotFoundError,ValueError,TypeError):
            return

    def persist(self):
        if self.cache is None:
            return
        rows={k:v for k,v in self.sessions.items() if v[1][1]}
        with tempfile.NamedTemporaryFile(mode='w',dir=self.cache.parent,
                                         prefix='.owner-session-',delete=False) as scratch:
            name=Path(scratch.name)
            try:
                json.dump(rows,scratch,separators=(',',':'),allow_nan=False)
                scratch.flush()
                os.fsync(scratch.fileno())
            except BaseException:
                name.unlink(missing_ok=True)
                raise
        try:
            os.replace(name,self.cache)
        finally:
            name.unlink(missing_ok=True)

    def prune(self):
        now=time.monotonic()
        for table in (self.tickets,self.sessions):
            for key,(expires,actor) in list(table.items()):
                if expires<=now or not self.allowed(actor):
                    del table[key]

    def exchange(self,ticket):
        with self.lock:
            self.prune()
            entry=self.tickets.pop(ticket,None)
            if entry is None or len(self.sessions)>=MAX_KEYS:
                return None
            token=secrets.token_urlsafe(32)
            digest=hashlib.sha256(token.encode('ascii')).hexdigest()
            self.sessions[digest]=(time.monotonic()+SESSION_TTL,entry[1])
            try:
                self.persist()
            except OSError:
                del self.sessions[digest]
                return None
            return token

    def valid(self,key):
        return self.uid(key) is not None

    def uid(self,key):
        if not isinstance(key,str) or not re.fullmatch('[A-Za-z0-9_-]{43}',key):
            return None
        digest=hashlib.sha256(key.encode('ascii')).hexdigest()
        with self.lock:
            entry=self.sessions.get(digest)
            if not entry:
                return None
            if entry[0]>time.monotonic() and self.allowed(entry[1]):
                return entry[1][0]
            del self.sessions[digest]
            try:
                self.persist()
            except OSError:
                pass
            return None

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.path.unlink(missing_ok=True)
        self.guard.close()