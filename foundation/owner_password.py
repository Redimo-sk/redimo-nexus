# SPDX-License-Identifier: AGPL-3.0-only
"""One-shot private PAM broker and unprivileged client. No session or enrollment authority."""
import fcntl
import hmac
import os
from pathlib import Path
import pwd
import re
import socket
import stat
import struct
import subprocess
import time

SOCKET = "/run/redimo-nexus-owner-password.sock"
SETUP = Path("/var/lib/redimo-nexus-setup")
PAM = Path("/etc/pam.d/redimo-nexus-owner")
PROGRAM = "/usr/bin/pamtester"
RATE = "/run/redimo-nexus-owner-password/attempts"
USER = re.compile(rb"[a-z_][a-z0-9_-]{0,30}")
DENIED = b"D\n"
LIMITED = b"L\n"
UNAVAILABLE = b"U\n"

def exact(sock, length):
    data = bytearray(length)
    view = memoryview(data)
    while view:
        count = sock.recv_into(view)
        if not count:
            raise OSError("closed")
        view = view[count:]
    return data

def trusted(path, directory=False):
    for entry in (path, *path.parents):
        mode = entry.lstat()
        valid = stat.S_ISDIR(mode.st_mode) if entry != path or directory else stat.S_ISREG(mode.st_mode)
        if not valid or mode.st_uid != 0 or mode.st_mode & 0o022:
            raise OSError("untrusted configuration")

def bound_owner():
    owner_file = SETUP / "owner"
    binding = SETUP / "vault-bootstrap-owner"
    trusted(owner_file)
    trusted(binding)
    name = owner_file.read_bytes().removesuffix(b"\n")
    if not USER.fullmatch(name):
        raise OSError("missing owner")
    account = pwd.getpwnam(name.decode("ascii"))
    identity = name + b" " + str(account.pw_uid).encode() + b"\n"
    if account.pw_uid == 0 or account.pw_name.encode() != name or binding.read_bytes() != identity:
        raise OSError("owner mismatch")
    # PAM must address the same local Unix principal even with additional NSS sources.
    with open("/etc/passwd","rb") as records:
        local = [r.split(b":",3)[:3] for r in records if r.startswith(name+b":")]
    if len(local) != 1 or local[0][2] != str(account.pw_uid).encode():
        raise OSError("local owner mismatch")
    return name,account.pw_uid

def allow_attempt():
    fd=os.open(RATE,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
    with os.fdopen(fd,"r+b",buffering=0) as rate:
        fcntl.flock(fd,fcntl.LOCK_EX)
        entry=os.fstat(fd)
        if not stat.S_ISREG(entry.st_mode) or entry.st_uid!=0 or stat.S_IMODE(entry.st_mode)!=0o600 or entry.st_size>1024:
            raise OSError("invalid counter")
        now=int(time.monotonic())
        records=[int(line) for line in rate.read().splitlines()]
        records=[seen for seen in records if now-900<seen<=now]
        if len(records)>=30 or sum(seen>now-60 for seen in records)>=5:
            return False
        records.append(now)
        rate.seek(0)
        rate.write(b"".join(str(ts).encode()+b"\n" for ts in records))
        rate.truncate()
        return True

def call_pam(user, secret):
    trusted(PAM)
    source=Path(__file__).resolve(strict=True).with_name("redimo-nexus-owner.pam")
    trusted(source)
    if PAM.read_bytes()!=source.read_bytes():
        raise OSError("PAM service mismatch")
    trusted(Path(PROGRAM))
    # No PTY; the one password line is written only to this official local program.
    secret.append(10)
    completed=subprocess.run([PROGRAM,"redimo-nexus-owner",user.decode("ascii"),
                              "authenticate(PAM_DISALLOW_NULL_AUTHTOK)","acct_mgmt"],
                             input=secret,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                             env={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C"},
                             cwd="/",timeout=8,close_fds=True,start_new_session=True)
    return completed.returncode==0

def handle(sock):
    secret=bytearray()
    try:
        _,peer,_=struct.unpack("3i",sock.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
        if peer!=pwd.getpwnam("nexus-console").pw_uid:
            return DENIED
        sock.settimeout(2)
        nuser,nsecret=struct.unpack("!HH",exact(sock,4))
        if not 1<=nuser<=31 or not 1<=nsecret<=512:
            return DENIED
        user=exact(sock,nuser)
        secret=exact(sock,nsecret)
        if sock.recv(1) or not USER.fullmatch(user) or any(c in secret for c in (0,10,13)):
            return DENIED
        if not allow_attempt():
            return LIMITED
        name,uid=bound_owner()
        if not hmac.compare_digest(user,name) or not call_pam(name,secret):
            return DENIED
        if bound_owner()!=(name,uid):
            return DENIED
        return b"A "+str(uid).encode()+b"\n"
    except (OSError,ValueError,KeyError,subprocess.TimeoutExpired):
        return UNAVAILABLE
    finally:
        secret[:]=bytes(len(secret))

def verify_owner(username,password):
    """Return (authenticated, uid) or (denied/rate_limited/unavailable, None)."""
    try:
        if not isinstance(username,str) or not isinstance(password,str) or len(username)>31 or len(password)>512:
            return "denied",None
        name=username.encode("ascii")
        secret=bytearray(password,"utf-8")
        try:
            if not USER.fullmatch(name) or not 1<=len(secret)<=512 or any(c in secret for c in (0,10,13)):
                return "denied",None
            with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as sock:
                sock.settimeout(11)
                sock.connect(SOCKET)
                if struct.unpack("3i",sock.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1]!=0:
                    return "unavailable",None
                sock.sendall(struct.pack("!HH",len(name),len(secret))+name)
                sock.sendall(secret)
                sock.shutdown(socket.SHUT_WR)
                with sock.makefile("rb") as response:
                    reply=response.readline(24)
            if re.fullmatch(rb"A [1-9][0-9]{0,9}\n",reply):
                return "authenticated",int(reply[2:])
            return {DENIED:"denied",LIMITED:"rate_limited"}.get(reply,"unavailable"),None
        finally:
            secret[:]=bytes(len(secret))
    except (OSError,ValueError):
        return "unavailable",None

if __name__=="__main__":
    with socket.socket(fileno=0) as connection:
        try:
            connection.sendall(handle(connection))
        except OSError:
            pass
