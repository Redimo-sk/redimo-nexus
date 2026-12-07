# SPDX-License-Identifier: AGPL-3.0-only
"""One-shot private PAM broker and unprivileged client. No session or enrollment authority."""
import base64
from dataclasses import dataclass
import fcntl
import grp
import http.client
import importlib.util
import json
import uuid
import hmac
import os
from pathlib import Path
import pwd
import re
import socket
import stat
import struct
import subprocess
import sys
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

QA_CONFIG = Path("/etc/redimo-nexus/qa-account.json")

@dataclass(frozen=True)
class Binding:
    username: str
    uid: int
    enrollment: str


def qa_binding():
    try:
        trusted(QA_CONFIG)
        if QA_CONFIG.stat().st_size > 512:
            return None
        values = json.loads(QA_CONFIG.read_bytes())
        if set(values) != {"username", "uid", "enrollment"}:
            return None
        result = Binding(**values)
        if type(result.uid) is not int or result.uid < 1000 or not USER.fullmatch(result.username.encode("ascii")):
            return None
        if str(uuid.UUID(result.enrollment, version=4)) != result.enrollment:
            return None
        account = pwd.getpwnam(result.username)
        if account.pw_uid != result.uid or account.pw_name != result.username:
            return None
        with open("/etc/passwd", encoding="utf-8") as records:
            local = [r.split(":")[:4] for r in records if r.startswith(result.username+":")]
        if len(local) != 1 or local[0][2] != str(result.uid):
            return None
        groups = {grp.getgrgid(gid).gr_name for gid in os.getgrouplist(result.username, account.pw_gid)}
        if groups.intersection({"root", "sudo", "wheel", "docker", "lxd", "nexus-owners"}):
            return None
        return result
    except (OSError, KeyError, TypeError, ValueError, UnicodeError, AttributeError):
        return None


def allow_attempt(qa=False):
    counter = RATE + "-qa" if qa else RATE
    fd=os.open(counter,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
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

def trusted_pam():
    trusted(PAM)
    source=Path(__file__).resolve(strict=True).with_name("redimo-nexus-owner.pam")
    trusted(source)
    if PAM.read_bytes()!=source.read_bytes():
        raise OSError("PAM service mismatch")
    trusted(Path(PROGRAM))


def account_allowed(user):
    trusted_pam()
    return subprocess.run([PROGRAM,"redimo-nexus-owner",user.decode("ascii"),"acct_mgmt"],
                          stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                          env={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C"},
                          cwd="/",timeout=2,close_fds=True,start_new_session=True).returncode == 0


def call_pam(user, secret):
    trusted_pam()
    # No PTY; the one password line is written only to this official local program.
    secret.append(10)
    completed=subprocess.run([PROGRAM,"redimo-nexus-owner",user.decode("ascii"),
                              "authenticate(PAM_DISALLOW_NULL_AUTHTOK)","acct_mgmt"],
                             input=secret,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                             env={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C"},
                             cwd="/",timeout=8,close_fds=True,start_new_session=True)
    return completed.returncode==0

COCKPIT_SOCKET = Path("/run/redimo-nexus-cockpit.sock")
LOGIN = "/cockpit+nexus/login"
COOKIE = "cockpit+nexus"
HANDLE = re.compile(r"[A-Za-z0-9_+=/.-]{1,2048}")
WANT_COCKPIT = 0x8000
WANT_QA = 0x4000


def load_policy_module():
    # The installed one-shot uses python -I; import only its root-owned sibling.
    path = Path(__file__).resolve(strict=True).with_name("cockpit_owner_sso.py")
    trusted(path)
    spec = importlib.util.spec_from_file_location("cockpit_owner_sso", path)
    if __name__ == "__main__":
        # The verifier reuses this very broker's trusted() without adding any import search path.
        sys.modules.setdefault("owner_password", sys.modules[__name__])
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_policy_check():
    return load_policy_module().verified_policy


def local_cockpit(deadline):
    trusted(COCKPIT_SOCKET.parent, directory=True)
    before = COCKPIT_SOCKET.lstat()
    console_uid = pwd.getpwnam("nexus-console").pw_uid
    check_access = load_policy_module().socket_access
    if not check_access(COCKPIT_SOCKET, console_uid):
        raise OSError("Untrusted socket")
    sock = socket.socket(socket.AF_UNIX)
    try:
        until(sock, deadline)
        sock.connect(str(COCKPIT_SOCKET))
        pid, uid, _ = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if ((pid, uid) != (1, 0) or not os.path.samestat(before, COCKPIT_SOCKET.lstat())
                or not check_access(COCKPIT_SOCKET, console_uid)):
            raise OSError("Untrusted listener")
        return sock
    except BaseException:
        sock.close()
        raise


def until(sock, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Local verification timed out")
    sock.settimeout(remaining)


def local_get(headers, deadline):
    with local_cockpit(deadline) as sock:
        conn = http.client.HTTPConnection("localhost")
        conn.sock = sock
        try:
            conn.request("GET", LOGIN, headers={"Host": "localhost", "Origin": "http://localhost",
                         "X-Superuser": "none", **headers})
            with conn.getresponse() as response:
                body = response.read(32769)
                if len(body) > 32768:
                    raise ValueError("Invalid local reply")
                return response.status, response.headers, body
        finally:
            conn.close()


def cockpit_identity(session, name, uid, deadline):
    from wsproto import WSConnection, ConnectionType
    from wsproto.events import AcceptConnection, CloseConnection, Request, TextMessage, Ping
    wire = WSConnection(ConnectionType.CLIENT)
    channel = "identity"
    with local_cockpit(deadline) as sock:
        def send(event):
            until(sock, deadline)
            sock.sendall(wire.send(event))

        def packet(which, obj):
            send(TextMessage(data=which+"\n"+json.dumps(obj)))

        send(Request(host="localhost", target="/cockpit+nexus/socket", subprotocols=["cockpit1"],
                     extra_headers=[(b"origin", b"http://localhost"), (b"cookie", (COOKIE+"="+session).encode("ascii"))]))
        phase, text, received = "handshake", "", 0
        while received < 65536:
            until(sock, deadline)
            data = sock.recv(8192)
            if not data:
                break
            received += len(data)
            wire.receive_data(data)
            for event in wire.events():
                if isinstance(event, Ping):
                    send(event.response())
                    continue
                if isinstance(event, AcceptConnection) and phase == "handshake" and event.subprotocol == "cockpit1":
                    phase = "init"
                    continue
                if not isinstance(event, TextMessage):
                    return False
                text += event.data
                if not event.message_finished:
                    continue
                which, sep, payload = text.partition("\n")
                text = ""
                if not sep:
                    return False
                msg = json.loads(payload)
                if not isinstance(msg, dict):
                    return False
                if phase == "init" and which == "" and msg.get("command") == "init" and msg.get("version") == 1:
                    packet("", {"command":"init","version":1,"host":"localhost"})
                    packet("", {"command":"open","channel":channel,"payload":"dbus-json3","bus":"internal","host":"localhost"})
                    packet(channel, {"call":["/user","org.freedesktop.DBus.Properties","GetAll",["cockpit.User"]],
                                     "id":"1","type":"s"})
                    phase = "reply"
                elif phase == "reply" and which == channel and msg.get("id") == "1":
                    rows = msg.get("reply")
                    if (not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0],list)
                            or len(rows[0]) != 1 or not isinstance(rows[0][0],dict)):
                        return False
                    actual = rows[0][0]
                    valid = (actual.get("Name") == {"t":"s","v":name.decode("ascii")} and
                             actual.get("Id") == {"t":"i","v":uid} and type(actual["Id"]["v"]) is int)
                    packet("", {"command":"close","channel":channel})
                    send(CloseConnection(code=1000))
                    return valid
                elif phase != "reply" or which or msg.get("command") not in ("ready", "ping", "pong"):
                    return False
    return False


def cockpit_or_pam(name, uid, secret):
    # No credential reaches Cockpit until its active instance and local prerequisites are attested.
    try:
        from wsproto.utilities import LocalProtocolError, RemoteProtocolError
        verify_policy = load_policy_check()
        status, _, _ = local_get({}, time.monotonic()+1)
        proof = verify_policy(name.decode("ascii")) if status == 401 else None
    except (OSError, ImportError, AttributeError, ValueError, subprocess.TimeoutExpired, http.client.HTTPException):
        proof = None
    if not proof:
        return call_pam(name, secret), None

    deadline = time.monotonic()+7
    try:
        basic = base64.b64encode(name+b":"+secret).decode("ascii")
        status, headers, body = local_get({"Authorization": "Basic "+basic}, deadline)
        if status in (401,403):
            return False, None
        if status != 200:
            raise OSError("Unconfirmed login")
        result = json.loads(body)
        if not isinstance(result,dict) or ("user" in result and result["user"] != name.decode("ascii")):
            raise OSError("Unexpected identity")
        matches = [part[len(COOKIE)+1:] for raw in headers.get_all("Set-Cookie", [])
                   if (part:=raw.split(";",1)[0]).startswith(COOKIE+"=")]
        if len(matches) != 1 or not HANDLE.fullmatch(matches[0]):
            raise OSError("Unconfirmed session")
        session = matches[0]
        if not cockpit_identity(session,name,uid,deadline):
            raise OSError("Unconfirmed local account")
        # Confirm the session remains usable after closing only the read-only identity channel.
        if local_get({"Cookie":COOKIE+"="+session},deadline)[0] != 200 or verify_policy(name.decode("ascii")) != proof:
            raise OSError("Session no longer verified")
        return (True, session) if account_allowed(name) else (False, None)
    except (http.client.HTTPException, LocalProtocolError, RemoteProtocolError, ValueError) as err:
        raise OSError("Unconfirmed local session") from err



def handle(sock):
    secret=bytearray()
    try:
        _,peer,_=struct.unpack("3i",sock.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
        if peer!=pwd.getpwnam("nexus-console").pw_uid:
            return DENIED
        sock.settimeout(2)
        nuser,nsecret=struct.unpack("!HH",exact(sock,4))
        mode = nuser & (WANT_COCKPIT | WANT_QA)
        if mode == (WANT_COCKPIT | WANT_QA):
            return DENIED
        cockpit = mode == WANT_COCKPIT
        qa = mode == WANT_QA
        nuser &= ~(WANT_COCKPIT | WANT_QA)
        if not 1<=nuser<=31 or not 1<=nsecret<=512:
            return DENIED
        user=exact(sock,nuser)
        secret=exact(sock,nsecret)
        if sock.recv(1) or not USER.fullmatch(user) or any(c in secret for c in (0,10,13)):
            return DENIED
        if not allow_attempt(qa):
            return LIMITED
        if qa:
            current = qa_binding()
            if not current or current.uid == bound_owner()[1] or not hmac.compare_digest(user,current.username.encode("ascii")):
                return DENIED
            if not call_pam(user,secret) or qa_binding() != current or current.uid == bound_owner()[1]:
                return DENIED
            return b"Q "+str(current.uid).encode()+b"\n"
        name,uid=bound_owner()
        if not hmac.compare_digest(user,name):
            return DENIED
        ok, session = cockpit_or_pam(name,uid,secret) if cockpit else (call_pam(name,secret),None)
        if not ok:
            return DENIED
        if bound_owner()!=(name,uid):
            return DENIED
        if session is not None:
            return b"C "+str(uid).encode()+b" "+session.encode("ascii")+b"\n"
        return b"A "+str(uid).encode()+b"\n"
    except (OSError,ValueError,KeyError,subprocess.TimeoutExpired):
        return UNAVAILABLE
    finally:
        secret[:]=bytes(len(secret))

def verify_owner_login(username,password, *, cockpit):
    """Verify the installed owner and optionally acquire a separately attested private Cockpit session."""
    return _verify_password(username,password,WANT_COCKPIT if cockpit is True else 0)

def verify_qa(username,password):
    state, uid, _ = _verify_password(username,password,WANT_QA)
    return state, uid

def _verify_password(username,password,mode):
    try:
        if not isinstance(username,str) or not isinstance(password,str) or len(username)>31 or len(password)>512:
            return "denied",None,None
        name=username.encode("ascii")
        secret=bytearray(password,"utf-8")
        try:
            if not USER.fullmatch(name) or not 1<=len(secret)<=512 or any(c in secret for c in (0,10,13)):
                return "denied",None,None
            with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as sock:
                sock.settimeout(11)
                sock.connect(SOCKET)
                if struct.unpack("3i",sock.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1]!=0:
                    return "unavailable",None,None
                sock.sendall(struct.pack("!HH",len(name)|mode,len(secret))+name)
                sock.sendall(secret)
                sock.shutdown(socket.SHUT_WR)
                with sock.makefile("rb") as response:
                    reply=response.readline(2070)
                    if response.read(1):
                        return "unavailable",None,None
            if re.fullmatch((b"Q" if mode == WANT_QA else b"A")+rb" [1-9][0-9]{0,9}\n",reply):
                return "authenticated",int(reply[2:]),None
            if mode == WANT_COCKPIT:
                match=re.fullmatch(rb"C ([1-9][0-9]{0,9}) ([A-Za-z0-9_+=/.-]{1,2048})\n",reply)
                if match:
                    return "authenticated",int(match[1]),match[2].decode("ascii")
            return {DENIED:"denied",LIMITED:"rate_limited"}.get(reply,"unavailable"),None,None
        finally:
            secret[:]=bytes(len(secret))
    except (OSError,ValueError):
        return "unavailable",None,None

def verify_owner(username,password):
    """Retain the original PAM-only request and response for existing callers."""
    state, uid, _ = verify_owner_login(username,password,cockpit=False)
    return state, uid

if __name__=="__main__":
    with socket.socket(fileno=0) as connection:
        try:
            connection.sendall(handle(connection))
        except OSError:
            pass
