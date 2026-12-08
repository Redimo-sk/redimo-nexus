# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""An expiring, session-bound front door for the local Ubuntu Cockpit terminal."""
from contextlib import contextmanager
from cockpit_owner_sso import socket_access
import base64
import gzip
import hashlib
import hmac
import http.client
import importlib.util
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import select
import socket
import stat
import sqlite3
import terminal_workspace
import threading
import time

SOCKET = Path("/run/redimo-nexus-cockpit.sock")
ASSETS = Path("/usr/share/cockpit")
RELEASE = Path(__file__).resolve().parent
PREFIX = "/cockpit+nexus"
FRAME = PREFIX + "/@localhost/system/terminal.html"
LOGIN = PREFIX + "/login"
WS = PREFIX + "/socket"
COCKPIT_COOKIE = "cockpit+nexus"
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
ASSET = {
    PREFIX+"/@localhost/system/terminal.js": ("systemd/terminal.js.gz","text/javascript"),
    PREFIX+"/@localhost/system/terminal.css": ("systemd/terminal.css.gz","text/css"),
    PREFIX+"/@localhost/base1/cockpit.js": ("base1/cockpit.js.gz","text/javascript"),
    "/cockpit/static/login.js": ("static/login.js","text/javascript"),
    "/cockpit/static/login.css": ("static/login.css","text/css"),
}
def sha(value):
    return hashlib.sha256(value.encode("ascii")).digest()

# Service-private PAM stack of the Nexus Cockpit (redimo-nexus-cockpit-policy.py, 0644).
PRIVATE_PAM = Path("/run/redimo-nexus-cockpit/pam")

def owner_name(uid):
    """The Ubuntu account of the Nexus account binding (session uid). Never a name from the browser."""
    if type(uid) is not int or uid<1000:
        return None
    try:
        name=pwd.getpwuid(uid).pw_name
    except KeyError:
        return None
    # Ubuntu (useradd/adduser) accepts up to 32 characters.
    return name if re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}",name) else None

def no_password_step(name):
    """True only when the node step "terminal without the Ubuntu password" covers exactly this owner
    (KROK-BEZ-HESLA-UBUNTU r1/r2). Without it the proxy never tries an empty password, so no failed
    sign-ins reach authpriv or a lockout policy; the Cockpit form stays."""
    try:
        lines=PRIVATE_PAM.read_text(encoding="ascii").splitlines()
    except (OSError,UnicodeError):
        return False
    auth=[line for line in lines if line.startswith("auth")]
    return len(auth)>=2 and auth[0]==f"auth requisite pam_succeed_if.so quiet user = {name}" and auth[1] in (
        f"auth       sufficient   pam_succeed_if.so quiet_fail user = {name}",
        f"auth       sufficient   pam_succeed_if.so quiet user = {name}")

def session_proof(owner,proof):
    """Proof that the party entering a window ticket holds the Nexus owner session it was issued to:
    HMAC-SHA256 keyed with the session digest (sha256 of X-Nexus-Key; the lease owner), over the
    ticket. The console computes it; the session bearer itself never reaches the terminal origin.
    The session is bound to its device for its whole lifetime (BrowserSessions._session), which
    uid_for_digest re-checks on every validation."""
    return base64.urlsafe_b64encode(hmac.digest(owner,proof.encode("ascii"),"sha256")).decode("ascii").rstrip("=")

def one(headers,name):
    values=headers.get_all(name, [])
    return values[0] if len(values)==1 else ""

def secure_file(name,root=None):
    target=(ASSETS if root is None else root)/name
    for part in (target,*target.parents):
        s=part.lstat()
        if s.st_uid or s.st_mode & 0o022 or stat.S_ISLNK(s.st_mode):
            raise OSError("Untrusted package path")
    if not target.is_file() or target.stat().st_size>8*1024*1024:
        raise OSError("Invalid package asset")
    payload=target.read_bytes()
    return gzip.decompress(payload) if name.endswith(".gz") else payload

def installed():
    try:
        return (importlib.util.find_spec("wsproto") is not None and socket_access(SOCKET, os.geteuid(), legacy_ok=True) and (ASSETS/"systemd/terminal.html").is_file())
    except OSError:
        return False

def cookies(headers):
    result={}
    for chunk in one(headers,"Cookie").split(";"):
        key,sep,value=chunk.strip().partition("=")
        if sep and re.fullmatch(r"__Host-nx(?:grant|pam)-[0-9a-f]{16}",key):
            if key in result or len(value)>2048 or not re.fullmatch(r"[a-zA-Z0-9_+=/.-]+",value):
                return {}
            result[key]=value
    return result


def pam_is_active(pam):
    """Check the official session before mounting a new terminal on an old cookie."""
    with socket.socket(socket.AF_UNIX) as upstream:
        upstream.settimeout(3)
        upstream.connect(str(SOCKET))
        conn=http.client.HTTPConnection("localhost")
        conn.sock=upstream
        conn.request("GET",LOGIN,headers={"Host":"localhost","Origin":"http://localhost",
                     "Cookie":COCKPIT_COOKIE+"="+pam})
        with conn.getresponse() as response:
            if response.status not in (200,401,403):
                raise OSError("Cannot check local PAM session")
            return response.status==200

@contextmanager
def personal_channel(pam):
    """Authenticated Cockpit control transport. It never requests a bridge channel or shell."""
    from wsproto import WSConnection, ConnectionType
    from wsproto.events import AcceptConnection, Ping, Request, TextMessage
    with socket.socket(socket.AF_UNIX) as upstream:
        upstream.settimeout(2)
        upstream.connect(str(SOCKET))
        ws=WSConnection(ConnectionType.CLIENT)
        upstream.sendall(ws.send(Request(host="localhost",target=WS,subprotocols=["cockpit1"],
            extra_headers=[(b"origin",b"http://localhost"),(b"cookie",(COCKPIT_COOKIE+"="+pam).encode("ascii"))])))
        deadline=time.monotonic()+2
        size=0
        text=""
        accepted=False
        while size<65536 and time.monotonic()<deadline:
            upstream.settimeout(max(.01,deadline-time.monotonic()))
            data=upstream.recv(4096)
            if not data:
                break
            size+=len(data)
            ws.receive_data(data)
            for event in ws.events():
                if isinstance(event,Ping):
                    upstream.sendall(ws.send(event.response()))
                elif isinstance(event,AcceptConnection) and event.subprotocol=="cockpit1" and not accepted:
                    accepted=True
                elif accepted and isinstance(event,TextMessage):
                    text+=event.data
                    if not event.message_finished:
                        continue
                    message=json.loads(text[1:]) if text.startswith("\n") else {}
                    if (not isinstance(message,dict) or message.get("command")!="init"
                            or message.get("version")!=1 or "problem" in message):
                        raise OSError("inactive Cockpit session")
                    upstream.sendall(ws.send(TextMessage(data='\n{"command":"init","version":1,"host":"localhost"}')))
                    yield upstream,ws
                    return
                else:
                    raise OSError("invalid Cockpit handshake")
        raise OSError("missing Cockpit session")


def retire_personal(pam):
    from wsproto.events import CloseConnection, TextMessage
    from wsproto.utilities import LocalProtocolError, RemoteProtocolError
    try:
        with personal_channel(pam) as (upstream,ws):
            upstream.sendall(ws.send(TextMessage(data='\n{"command":"logout","disconnect":true}')))
            upstream.sendall(ws.send(CloseConnection(code=1000)))
    except (OSError,ValueError,RecursionError,LocalProtocolError,RemoteProtocolError):
        return


# Both files are read-only members of the same installed release. The service
# never executes the application; the authenticated Cockpit user starts it.
CLAUDE_PURPOSES = ("claude_manager", "claude_subscription")
MANAGER_FILES={
    "nexus_mcp.py":"c0beadabeb9015b263a417c876e801a1382a699327f1dedd6998ab22643a3840",
    "manager_mcp_config.py":"2fd9bba198a427f8c09c9136742d768d7de4adbbf09bdc2d6dd01a0c4d7ae528",
    "claude_connection.py":"b8e0bd1627a9613b6b79b3849f6fccaa714f0d89d1de78fa5282d430ae82677f",
    "claude_manager_scope.py":"26a586ada15023623296e27793962bc66ef73bbfde75206479698c6945017dd8",
    "claude-manager.sh":"eebba7e463c119e63a7748fe2d4b41736817dd74486ca22f04bfc8ee402e64e6",
    "claude_manager.py":"40554b546ca98304a657eee3e27bab528b7a556da29419d8f404f123dfb4725c",
}
def manager_launcher():
    releases=Path("/opt/redimo-nexus/releases")
    try:
        if RELEASE.parent!=releases or not re.fullmatch(r"[a-f0-9]{64}",RELEASE.name):
            return None
        if (releases.parent/"current").resolve(strict=True)!=RELEASE:
            return None
        for directory in (RELEASE,*RELEASE.parents):
            meta=directory.lstat()
            if not stat.S_ISDIR(meta.st_mode) or meta.st_uid or meta.st_mode&0o022:
                return None
        for name,expected in MANAGER_FILES.items():
            path=RELEASE/name
            with os.fdopen(os.open(path,os.O_NOFOLLOW|os.O_NONBLOCK|os.O_RDONLY),"rb") as stream:
                meta=os.fstat(stream.fileno())
                if (not stat.S_ISREG(meta.st_mode) or meta.st_uid or meta.st_mode&0o022
                        or hashlib.file_digest(stream,"sha256").hexdigest()!=expected):
                    return None
        import claude_native
        return str(RELEASE/"claude-manager.sh") if claude_native.installed() else None
    except (OSError,RuntimeError):
        return None


CLAUDE_WEB_LOGIN = "claude_browser_login"
CLAUDE_WEB_ACTIONS = {CLAUDE_WEB_LOGIN:"web-login","claude_browser_disconnect":"disconnect","claude_browser_restore":"reconnect","claude_browser_usage":"quota-view"}

class Window:
    def __init__(self,proof,now,purpose=None,source=None):
        self.purpose=purpose
        self.connection_id=None
        # The client address that requested the ticket: entry and every window request
        # must come from it (the ticket is never a bearer for another client).
        self.source=source
        self.workspace_id=None
        self.attach_personal=None
        self.program_claim=threading.Lock()
        self.id=secrets.token_hex(8)
        self.proof=sha(proof)
        # Set only after every entry check passed; consuming the ticket alone never approves the window.
        self.entered=False
        self.enter_until=now+60
        self.stream=None
        self.stopped=threading.Event()

    def stop(self):
        self.stopped.set()


class Lease:
    def __init__(self,owner,uid=None):
        self.owner=owner
        self.uid=uid
        self.salt=secrets.token_bytes(32)
        suffix=secrets.token_hex(8)
        self.grant_name="__Host-nxgrant-"+suffix
        self.pam_name="__Host-nxpam-"+suffix
        self.cookie=None
        self.pam=None
        # Form-free sign-in of concurrent windows of one session shares a single Cockpit login.
        self.sign_lock=threading.Lock()
        self.pam_value=None
        self.browser_pam=None
        self.expiry=None
        # Cockpit conversation ids issued to this lease (window id -> ids); X-Conversation only for these.
        self.conversations={}
        self.windows={}
        self.logout=threading.Event()


class Terminal:
    def __init__(self, authorized, workspace=None, *, session_uid=None):
        self.authorized=authorized
        self.workspace=terminal_workspace.WorkspaceStore() if workspace is None else workspace
        self.session_uid=session_uid
        self.lock=threading.RLock()
        self.leases={}
        self.seed=secrets.token_bytes(32)

    @staticmethod
    def offered(h):
        return bool(getattr(h.server,"terminal_origin",None) and installed())

    def bind_personal(self,owner,uid,pam,remaining):
        """Accept only the local broker's PAM result for a freshly issued console session."""
        if (not owner_name(uid) or not isinstance(pam,str)
                or not re.fullmatch(r"[a-zA-Z0-9_+=/.-]{1,2048}",pam) or remaining<=0
                or not self.session_uid or self.session_uid(owner)!=uid or not self.authorized(owner)):
            return False
        deadline=time.monotonic()+remaining
        with self.lock:
            if owner in self.leases or len(self.leases)>=16:
                return False
            lease=Lease(owner,uid)
            self.leases[owner]=lease
            lease.pam_value=pam
            lease.pam=sha(pam)
            lease.browser_pam=secrets.token_urlsafe(32)
            def expire():
                with self.lock:
                    if self.leases.get(owner) is lease:
                        self.drop(lease)
            lease.expiry=threading.Timer(max(0,deadline-time.monotonic()),expire)
            lease.expiry.daemon=True
            lease.expiry.start()
        ready=threading.Event()
        threading.Thread(target=self.hold_personal,args=(lease,pam,ready),daemon=True).start()
        if not ready.wait(4):
            with self.lock:
                if self.leases.get(owner) is lease:
                    self.drop(lease)
            return False
        return self.validate(lease)

    def hold_personal(self,lease,pam,ready):
        from wsproto.events import CloseConnection, Ping, TextMessage
        from wsproto.utilities import LocalProtocolError, RemoteProtocolError
        try:
            with personal_channel(pam) as (upstream,ws):
                ready.set()
                while not lease.logout.is_set():
                    if not self.authorized(lease.owner) or self.session_uid(lease.owner)!=lease.uid:
                        break
                    readable,_,_=select.select([upstream],[],[],2)
                    if readable:
                        data=upstream.recv(4096)
                        if not data:
                            break
                        ws.receive_data(data)
                        for event in ws.events():
                            if isinstance(event,CloseConnection):
                                return
                            if isinstance(event,Ping):
                                upstream.sendall(ws.send(event.response()))
                            elif isinstance(event,TextMessage) and event.data=='\n{"command":"ping"}':
                                upstream.sendall(ws.send(TextMessage(data='\n{"command":"pong"}')))
        except (OSError,ValueError,RecursionError,LocalProtocolError,RemoteProtocolError):
            pass
        finally:
            with self.lock:
                if self.leases.get(lease.owner) is lease:
                    self.drop(lease)
            ready.set()

    def drop(self,lease):
        # Called with the registry lock; remove the private material on every retirement path.
        self.leases.pop(lease.owner)
        lease.logout.set()
        if lease.expiry:
            lease.expiry.cancel()
        if lease.browser_pam and lease.pam_value:
            threading.Thread(target=retire_personal,args=(lease.pam_value,),daemon=True).start()
        lease.browser_pam=lease.pam=lease.pam_value=None
        for window in lease.windows.values():
            window.stop()
        lease.windows.clear()

    def discard(self, owner, ident=None, uid=None):
        with self.lock:
            lease=self.leases.get(owner)
            if not lease and ident is None and type(uid) is int:
                # The logging-out session has no lease of its own: still end every grant of its Unix owner.
                lease=next((e for e in self.leases.values() if e.uid==uid),None)
            if not lease:
                return
            if ident is not None:
                window=lease.windows.pop(ident,None)
                if window:
                    window.stop()
                return
            # A console logout or lost authorization ends every terminal grant and
            # PAM session of the same Unix owner, including other browser sessions.
            for other in [e for e in self.leases.values() if e is lease or
                          (lease.uid is not None and e.uid==lease.uid)]:
                self.drop(other)

    def validate(self,lease):
        # DB/OS owner and current consent checks can block, especially on outage.
        # Neither the registry lock nor another owner's shell waits on those checks.
        active=self.authorized(lease.owner) and (not self.session_uid or self.session_uid(lease.owner)==lease.uid)
        with self.lock:
            if self.leases.get(lease.owner) is not lease:
                return False
            if not active:
                self.discard(lease.owner)
            return active

    def open(self,owner,purpose=None,uid=None,source=None,workspace_id=None,connection_id=None):
        proof=secrets.token_urlsafe(32)
        with self.lock:
            now=time.monotonic()
            for existing in self.leases.values():
                for ident,w in list(existing.windows.items()):
                    if w.proof and w.enter_until<=now:
                        self.discard(existing.owner,ident)
            at_capacity=(len(self.leases)>=16 or sum(len(e.windows) for e in self.leases.values())>=16)
            stale=list(self.leases.values()) if at_capacity else []
        for existing in stale:
            self.validate(existing)
        with self.lock:
            if owner not in self.leases and len(self.leases)>=16:
                raise ValueError("terminal_capacity")
            lease=self.leases.setdefault(owner,Lease(owner,uid))
            if len(lease.windows)>=6 or sum(len(e.windows) for e in self.leases.values())>=16:
                raise ValueError("terminal_capacity")
            w=Window(proof,time.monotonic(),purpose,source)
            w.connection_id=connection_id
            if workspace_id is not None:
                w.workspace_id=workspace_id
                w.attach_personal=lambda:self.workspace.attach(uid,workspace_id,purpose)
            lease.windows[w.id]=w
            return proof,w.id

    def enter(self,proof,source=None,presented=""):
        if not TOKEN.fullmatch(proof):
            return None
        match=sha(proof)
        with self.lock:
            entry=next(((lease,w) for lease in self.leases.values()
                       for w in lease.windows.values() if w.proof==match),None)
            if not entry:
                return None
            lease,w=entry
            if (not isinstance(presented,str) or not hmac.compare_digest(session_proof(lease.owner,proof).encode("ascii"),presented.encode("ascii"))
                    or w.source!=source or time.monotonic()>=w.enter_until):
                # Presented by another session, without the session proof, from another client
                # address or too late: the ticket and its window are void.
                self.discard(lease.owner,w.id)
                return None
        # All checks first (the session check may block); the window stays unapproved meanwhile.
        if not self.validate(lease):
            return None
        with self.lock:
            if (self.leases.get(lease.owner) is not lease or lease.windows.get(w.id) is not w
                    or w.proof!=match):
                return None                       # consumed or closed concurrently
            if time.monotonic()>=w.enter_until:
                self.discard(lease.owner,w.id)
                return None
            # Atomic: consume the ticket and approve the window in one step.
            w.proof=None
            w.entered=True
            token=base64.urlsafe_b64encode(hmac.digest(self.seed,lease.owner+lease.salt,"sha256")).decode().rstrip("=")
            lease.cookie=sha(token)
            return token,w.id,lease

    def lookup(self,jar,ident=None):
        with self.lock:
            candidates=[e for e in self.leases.values() if ident is None or ident in e.windows]
        for lease in candidates:
            token=jar.get(lease.grant_name,"")
            if TOKEN.fullmatch(token) and sha(token)==lease.cookie and self.validate(lease):
                return lease
        return None

    def control(self,h):
        try:
            return self._control(h)
        except terminal_workspace.WorkspaceError as err:
            return h.respond(err.status,json.dumps({"error":err.code}).encode())
        except (OSError,sqlite3.Error):
            return h.respond(503,b'{"error":"terminal_service_unavailable"}')

    def _control(self,h):
        path=h.path
        origin=getattr(h.server,"terminal_origin",None)
        available=self.offered(h)
        if path=="/terminal/status" and h.command=="GET":
            value={"available":available,"claude_limits":{"version":2,"services":[]}}
            if available:
                value["origin"]=origin
                uid=h.owner_uid()
                if type(uid) is int and uid>=1000 and self.workspace.available(uid):
                    value["workspace"]=self.workspace.read(uid)
                launcher=manager_launcher()
                value["purposes"]=list(CLAUDE_PURPOSES) if launcher else []
                if launcher:
                    import claude_manager
                    if type(uid) is int and uid>0:
                        import claude_connection as seats
                        try:
                            slots=seats.roster(uid)
                        except (OSError,seats.Unavailable):
                            slots={}
                        if slots is None:
                            report=claude_manager.status(uid)
                            value["claude_personal"]={"login_state":report["login_state"],
                                "reported_at":report["reported_at"],"automatic_calls":False}
                        else:
                            # Never represent a legacy or sibling account as this connection.
                            value["claude_connections"]=[]
                            for cid,entry in sorted(slots.items()):
                                report=claude_manager.status(uid,cid)
                                try:
                                    stored=seats.lease(cid,uid,stored=True)
                                    state=report["login_state"]
                                except seats.Unavailable:
                                    stored=None
                                    state="unavailable"
                                try:
                                    seats.lease(cid,uid)
                                    can_connect=True
                                except seats.Unavailable:
                                    can_connect=False
                                current="idle" if report.get("local_hold") else state
                                stamp=int(time.time())
                                sample=claude_manager._usage_read(uid,cid) if current=="ready" else None
                                panel=claude_manager._usage_read(uid,cid,True) if current=="ready" else None
                                limits=seats.quota_service_v2(cid,entry["label"],current,stored,sample,panel,stamp)
                                value["claude_limits"]["services"].append(limits)
                                value["claude_connections"].append({"connection_id":cid,"label":entry["label"],
                                    "quota_panel_evidence":limits.get("context",{}).get("evidence_ref"),
                                    "login_state":state,"can_connect":can_connect,"local_hold":report.get("local_hold",False),"reported_at":report["reported_at"],"automatic_calls":False})
            else:
                value["reason"]="terminal_origin_unavailable" if not origin else "cockpit_unavailable"
            return h.respond(200,json.dumps(value).encode())
        if h.command!="POST" or path not in ("/terminal/open","/terminal/close","/terminal/workspace"):
            return h.respond(404,b"{}")
        if (one(h.headers,"Origin")!="https://"+one(h.headers,"Host") or
                h.headers.get_content_type()!="application/json" or "Transfer-Encoding" in h.headers):
            return h.respond(403,b"{}")
        size=one(h.headers,"Content-Length")
        limit=1536 if path=="/terminal/workspace" else 96
        if not size.isascii() or not size.isdecimal() or len(size)>4 or not 1<=int(size)<=limit:
            return h.respond(400,b"{}")
        try:
            data=json.loads(h.rfile.read(int(size)))
        except (ValueError,UnicodeError,RecursionError):
            return h.respond(400,b"{}")
        if not isinstance(data,dict):
            return h.respond(400,b"{}")
        owner=sha(one(h.headers,"X-Nexus-Key"))
        if path=="/terminal/close":
            if data and (set(data)!={"window"} or not isinstance(data["window"],str)
                         or not re.fullmatch(r"[a-f0-9]{16}",data["window"])):
                return h.respond(400,b"{}")
            self.discard(owner,data.get("window"))
            return h.respond(200,b"{}")
        if not available:
            return h.respond(503,b'{"error":"cockpit_unavailable"}')
        uid=h.owner_uid()
        if path=="/terminal/workspace":
            if not self.workspace.available(uid):
                return h.respond(503,b'{"error":"terminal_service_unavailable"}')
            if data.get("action")=="create" and data.get("purpose") in CLAUDE_PURPOSES and not manager_launcher():
                return h.respond(503,b'{"error":"purpose_unavailable"}')
            state=self.workspace.change(uid,data)
            if data["action"]=="close":
                with self.lock:
                    for current in self.leases.values():
                        if current.uid==uid:
                            for key,w in list(current.windows.items()):
                                if w.workspace_id==data["id"]:
                                    self.discard(current.owner,key)
            return h.respond(200,json.dumps({"workspace":state}).encode())
        workspace_id=None
        connection_id=None
        if set(data)=={"workspace"}:
            workspace_id=data["workspace"]
            if not self.workspace.available(uid):
                return h.respond(503,b'{"error":"terminal_service_unavailable"}')
            purpose=self.workspace.purpose(uid,workspace_id)
        elif set(data)=={"purpose","connection_id"} and isinstance(data["purpose"],str) and data["purpose"] in CLAUDE_WEB_ACTIONS:
            import claude_connection as seats
            if type(uid) is not int or uid<1000: return h.respond(403,b"{}")
            try:
                connection_id=seats.uuid_key(data["connection_id"])
                if data["purpose"]=="claude_browser_disconnect":
                    if connection_id not in (seats.roster(uid) or {}): raise seats.Unavailable("unknown_connection")
                else:
                    seats.lease(connection_id,uid,stored=data["purpose"] in ("claude_browser_restore","claude_browser_usage"))
            except seats.Unavailable:
                return h.respond(409,b'{"error":"claude_connection_unavailable"}')
            purpose=data["purpose"]
        elif set(data)=={"purpose"} and data["purpose"] in CLAUDE_PURPOSES:
            purpose=data["purpose"]
        elif not data:
            purpose=None
        else:
            return h.respond(400,b"{}")
        try:
            if purpose in (*CLAUDE_PURPOSES,*CLAUDE_WEB_ACTIONS) and not manager_launcher():
                return h.respond(503,b'{"error":"purpose_unavailable"}')
            proof,ident=self.open(owner,purpose,uid if type(uid) is int and uid>=0 else None,
                                  h.client_address[0],workspace_id,connection_id)
        except ValueError:
            return h.respond(429,b"{}")
        return h.respond(200,json.dumps({"entry":origin+"/terminal/enter","proof":proof,"window":ident}).encode())

    def separate(self,h,origin):
        """Fetch metadata policy of a dedicated terminal socket (same IP, own port).

        Cookies are not isolated by port (RFC 6265, 8.5), so a browser sends the
        terminal cookies to the console port and vice versa. The terminal accepts
        no console credential, no cross-site or top-level request. The first
        navigation and every other protected request have disjoint conditions."""
        site=h.headers.get_all("Sec-Fetch-Site") or []
        dest=h.headers.get_all("Sec-Fetch-Dest") or []
        mode=h.headers.get_all("Sec-Fetch-Mode") or []
        if ("X-Nexus-Key" in h.headers or len(site)>1 or len(dest)>1 or len(mode)>1
                or dest==["document"] or site[:1] not in ([],["same-origin"],["same-site"])):
            return False
        if h.path=="/terminal/enter":
            # Only the console page may start it: exact console Origin, same site.
            return site==["same-site"] and mode in ([],["navigate"]) and dest in ([],["iframe"])
        if site==["same-site"]:
            # Only the redirected first navigation into the frame: no Origin, a GET
            # of the frame document. It never reaches login, WebSocket or assets.
            return (h.command=="GET" and "Origin" not in h.headers and mode==["navigate"]
                    and dest==["iframe"] and re.fullmatch(r"/cockpit\+nx[0-9a-f]{16}"+re.escape(FRAME[len(PREFIX):]),h.path) is not None)
        # Everything else comes from the terminal document itself. A WebSocket
        # always carries Origin; when present it must be the exact terminal origin.
        if mode==["websocket"] and h.headers.get_all("Origin")!=[origin]:
            return False
        return h.headers.get_all("Origin") in (None,[origin])

    def serve(self,h,parent,origin):
        # Passive popup handoff page. It accepts no terminal/session data or cookies.
        # The opener supplies a MessagePort, never an address in the request.
        if h.path=="/terminal/claude-link":
            if (h.command!="GET" or h.headers.get_all("Sec-Fetch-Dest")!=["document"] or
                    h.headers.get_all("Sec-Fetch-Mode")!=["navigate"] or "X-Nexus-Key" in h.headers):
                return h.respond(403,b"{}")
            try:
                script=secure_file("terminal-appearance.js",RELEASE).replace(b"\r\n",b"\n")
            except (OSError,ValueError):
                return h.respond(503,b"{}")
            if b"</script" in script.lower():
                return h.respond(503,b"{}")
            body=(f'<!doctype html><meta charset="utf-8"><meta name="nexus-parent-origin" content="{parent}">'
                  '<title>Claude Code</title><p>Prihlásenie Claude Code. Ak sa stránka neotvorí, vráť sa do terminálu.</p>'
                  '<script>').encode()+script+b"</script>"
            pin=base64.b64encode(hashlib.sha256(script).digest()).decode("ascii")
            h.send_response(200)
            for key,val in (("Content-Type","text/html; charset=utf-8"),("Content-Length",str(len(body))),
                    ("Referrer-Policy","no-referrer"),("Cache-Control","no-store"),("X-Content-Type-Options","nosniff"),
                    ("Content-Security-Policy",f"default-src 'none'; script-src 'sha256-{pin}'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")):
                h.send_header(key,val)
            h.end_headers()
            h.wfile.write(body)
            return
        if getattr(h.server,"nexus_terminal_port",False) is True and not self.separate(h,origin):
            return h.respond(403,b"{}")
        if h.path=="/terminal/enter":
            if (h.command!="POST" or one(h.headers,"Origin")!=parent or
                    h.headers.get_content_type()!="application/x-www-form-urlencoded" or
                    "Transfer-Encoding" in h.headers or one(h.headers,"Content-Length")!="101"):
                return h.respond(403,b"{}")
            data=re.fullmatch(rb"proof=([A-Za-z0-9_-]{43})&session=([A-Za-z0-9_-]{43})",h.rfile.read(101))
            if not data:
                return h.respond(400,b"{}")
            entry=self.enter(data[1].decode("ascii"),h.client_address[0],data[2].decode("ascii"))
            if not entry:
                return h.respond(403,b"{}")
            token,ident,lease=entry
            h.send_response(303)
            h.send_header("Location",FRAME.replace(PREFIX,"/cockpit+nx"+ident,1))
            h.send_header("Set-Cookie",f"{lease.grant_name}={token}; Path=/; Secure; HttpOnly; SameSite=None; Partitioned")
            h.send_header("Cache-Control","no-store")
            h.send_header("Referrer-Policy","no-referrer")
            h.send_header("Content-Length","0")
            h.end_headers()
            return
        if h.command!="GET" or h.headers.get_all("Origin") not in (None,[origin]):
            return h.respond(403,b"{}")
        jar=cookies(h.headers)
        path=h.path
        route=re.fullmatch(r"/cockpit\+nx([0-9a-f]{16})(/[^?#]*)",path)
        if path.startswith("/cockpit+") and not route:
            return h.respond(404,b"{}")
        lease=self.lookup(jar,route[1] if route else None)
        if not lease:
            return h.respond(403,b"{}")
        pam=jar.get(lease.pam_name,"")
        with self.lock:
            if lease.browser_pam is not None:
                pam=lease.pam_value if pam and secrets.compare_digest(pam,lease.browser_pam) else ""
            approved=bool(pam and sha(pam)==lease.pam)
        w=None
        if route:
            with self.lock:
                w=lease.windows.get(route[1])
                if not w or not w.entered or w.source!=h.client_address[0]:
                    return h.respond(403,b"{}")
            path=PREFIX+route[2]
        if path==LOGIN:
            return self.login(h,lease,w,pam if approved else "")
        if path==WS and approved:
            return self.websocket(h,lease,w,pam,origin)
        try:
            if path in ("/terminal/appearance.css","/terminal/appearance.js"):
                name="terminal-appearance."+path.rsplit(".",1)[1]
                return self.asset(h,secure_file(name,RELEASE),
                                  "text/css" if name.endswith(".css") else "text/javascript",parent,origin)
            if path==FRAME:
                if approved and not pam_is_active(pam):
                    with self.lock:
                        if lease.pam==sha(pam):
                            lease.browser_pam=lease.pam=lease.pam_value=None
                    approved=False
                issued=None if approved else self.sign_in(lease,w)
                approved=approved or issued is not None
                if w and w.purpose in CLAUDE_WEB_ACTIONS and not approved:
                    return self.asset(h,"<!doctype html><meta charset=utf-8><p>Osobnú reláciu sa nepodarilo overiť. Zatvor prihlásenie a znovu sa prihlás do Nexusu.</p>".encode(),"text/html",parent,origin)
                name="systemd/terminal.html" if approved else "static/login.html"
                body=secure_file(name)
                if not approved:
                    # Only fixed environment fields used by the distribution's login.js.
                    body=body.replace(b'<meta insert="dynamic_content_here" />',
                      b'<base href="/"><script>window.environment={"page":{"title":"Cockpit","connect":false,"require_host":false},"hostname":"localhost"};</script>')
                theme=(f'<meta name="nexus-parent-origin" content="{parent}">'
                       '<link rel="stylesheet" href="/terminal/appearance.css">'
                       '<script defer src="/terminal/appearance.js"></script>')
                if approved and w and w.purpose=="claude_manager":
                    theme+='<meta name="nexus-purpose" content="claude_manager">'
                if approved and w and w.purpose in CLAUDE_WEB_ACTIONS:
                    # Only this authenticated, account-bound page presents the vendor's sign-in.
                    body=body.replace(b"<html ",b'<html data-nx-claude-login="" ',1)
                    theme+='<meta name="nexus-purpose" content="claude_browser_login"><meta name="nexus-auth-action" content="'+CLAUDE_WEB_ACTIONS[w.purpose]+'">'
                body=body.replace(b"</head>",theme.encode("ascii")+b"</head>",1)
                return self.asset(h,body,"text/html",parent,origin,
                                  f"{lease.pam_name}={issued}; Path=/; Secure; HttpOnly; SameSite=None; Partitioned" if issued else None)
            if path in ASSET:
                name,mime=ASSET[path]
                return self.asset(h,secure_file(name),mime,parent,origin)
            if path in (PREFIX+"/@localhost/base1/po.js",PREFIX+"/@localhost/system/po.js"):
                return self.asset(h,b"","text/javascript",parent,origin)
            if path=="/cockpit/static/branding.css":
                return self.asset(h,b"","text/css",parent,origin)
            match=re.fullmatch(r"/cockpit(?:\+nexus)?/static/fonts/(RedHat(?:Text|Mono|Display)-(?:Bold|Black|Medium|Regular|Italic|BoldItalic|BlackItalic|MediumItalic)\.woff2)",path)
            if match:
                return self.asset(h,secure_file("static/fonts/"+match[1]),"font/woff2",parent,origin)
        except (OSError,ValueError,http.client.HTTPException):
            return h.respond(503,b"{}")
        return h.respond(404,b"{}")

    def asset(self,h,body,mime,parent,origin,cookie=None):
        h.send_response(200)
        if cookie:
            h.send_header("Set-Cookie",cookie)
        h.send_header("Content-Type",mime)
        h.send_header("Content-Length",str(len(body)))
        h.send_header("Cache-Control","no-store")
        h.send_header("X-Content-Type-Options","nosniff")
        h.send_header("Referrer-Policy","no-referrer")
        # Host package only, never HTTP content from a user's Cockpit packages.
        ws="wss://"+origin.split("://",1)[1]
        h.send_header("Content-Security-Policy",f"default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self' {ws}; frame-ancestors {parent}; base-uri 'self'; form-action 'none'; object-src 'none'")
        h.end_headers()
        h.wfile.write(body)

    def login(self,h,lease,w,pam):
        auth=one(h.headers,"Authorization")
        if len(auth)>4096 or (auth and not auth.startswith(("Basic ","X-Conversation "))):
            return h.respond(403,b"{}")
        if auth.startswith("Basic "):
            # The form may only sign in the Ubuntu account bound to this Nexus session.
            try:
                user,colon,_=base64.b64decode(auth[6:],validate=True).decode("utf-8").partition(":")
            except (ValueError,UnicodeError):
                return h.respond(403,b"{}")
            if not colon or user!=owner_name(lease.uid):
                return h.respond(403,b"{}")
        elif auth.startswith("X-Conversation "):
            # Continue only a PAM conversation Cockpit started for this window of this lease, in
            # reply to the bound account's Basic sign-in (Cockpit looks it up by id alone).
            ident=auth.split(" ",2)[1] if auth.count(" ")>=1 else ""
            with self.lock:
                known=w is not None and ident in lease.conversations.get(w.id,())
            if not known:
                return h.respond(403,b"{}")
        headers={"Host":"localhost","Origin":"http://localhost","X-Superuser":"none"}
        if auth:
            headers["Authorization"]=auth
        if pam:
            headers["Cookie"]=COCKPIT_COOKIE+"="+pam
        try:
            with socket.socket(socket.AF_UNIX) as upstream:
                upstream.settimeout(15)
                upstream.connect(str(SOCKET))
                conn=http.client.HTTPConnection("localhost")
                conn.sock=upstream
                conn.request("GET",LOGIN,headers=headers)
                response=conn.getresponse()
                if response.status not in (200,401,403):
                    return h.respond(502,b"{}")
                body=response.read(32769)
                if len(body)>32768:
                    return h.respond(502,b"{}")
                issued=None
                for item in response.headers.get_all("Set-Cookie",[]):
                    first=item.split(";",1)[0]
                    if first.startswith(COCKPIT_COOKIE+"="):
                        issued=first.split("=",1)[1]
                if issued and not re.fullmatch(r"[a-zA-Z0-9_+=/.-]{1,2048}",issued):
                    return h.respond(502,b"{}")
                if not self.validate(lease):
                    return h.respond(403,b"{}")
                with self.lock:
                    if self.leases.get(lease.owner) is not lease or lease.windows.get(w.id) is not w:
                        return h.respond(403,b"{}")
                    if issued and response.status==200:
                        lease.pam=sha(issued)
                        lease.pam_value=issued
                        if lease.browser_pam:
                            lease.browser_pam=secrets.token_urlsafe(32)
                            issued=lease.browser_pam
                    challenge=response.headers.get("WWW-Authenticate","")
                    if response.status==200:
                        lease.conversations.pop(w.id,None)
                    elif challenge.lower().startswith("x-conversation ") and auth and challenge.count(" ")>=1:
                        issued_ids=lease.conversations.setdefault(w.id,set())
                        if len(issued_ids)<8:
                            issued_ids.add(challenge.split(" ",2)[1])
                h.send_response(response.status)
                if issued and response.status==200:
                    h.send_header("Set-Cookie",f"{lease.pam_name}={issued}; Path=/; Secure; HttpOnly; SameSite=None; Partitioned")
                if challenge.lower().startswith("x-conversation "):
                    h.send_header("WWW-Authenticate",challenge)
                h.send_header("Cache-Control","no-store")
                h.send_header("Content-Type","application/json")
                h.send_header("X-Content-Type-Options","nosniff")
                h.send_header("Content-Length",str(len(body)))
                h.end_headers()
                h.wfile.write(body)
        except (OSError,http.client.HTTPException):
            return h.respond(502,b"{}")

    def sign_in(self,lease,w):
        """Sign the bound owner in without the Cockpit form, only for an entered window ticket.

        Serialized per lease: concurrent windows of one session share one Cockpit login, so a later
        sign-in never invalidates the cookie an earlier window already received."""
        name=owner_name(lease.uid)
        if not name or w is None or not w.entered:
            return None
        with lease.sign_lock:
            if not self.validate(lease):
                return None
            with self.lock:
                if lease.windows.get(w.id) is not w:
                    return None
                current=lease.pam_value if lease.pam_value and lease.pam==sha(lease.pam_value) else None
            if current:
                try:
                    active=pam_is_active(current)
                except (OSError,http.client.HTTPException):
                    return None
                if not self.validate(lease):
                    return None
                with self.lock:
                    if (self.leases.get(lease.owner) is not lease or lease.windows.get(w.id) is not w
                            or lease.pam_value!=current or lease.pam!=sha(current)):
                        return None
                    if active:
                        return lease.browser_pam or current
                    lease.browser_pam=lease.pam=lease.pam_value=None
            # Only a new passwordless PAM login needs the explicit node policy.
            if not no_password_step(name):
                return None
            return self.sign_in_once(lease,w,name)

    def sign_in_once(self,lease,w,name):
        headers={"Host":"localhost","Origin":"http://localhost","X-Superuser":"none",
                 "Authorization":"Basic "+base64.b64encode((name+":").encode("ascii")).decode("ascii")}
        try:
            with socket.socket(socket.AF_UNIX) as upstream:
                upstream.settimeout(15)
                upstream.connect(str(SOCKET))
                conn=http.client.HTTPConnection("localhost")
                conn.sock=upstream
                conn.request("GET",LOGIN,headers=headers)
                with conn.getresponse() as response:
                    response.read(32769)
                    issued=None
                    for item in response.headers.get_all("Set-Cookie",[]):
                        first=item.split(";",1)[0]
                        if first.startswith(COCKPIT_COOKIE+"="):
                            issued=first.split("=",1)[1]
                    if response.status!=200 or not issued or not re.fullmatch(r"[a-zA-Z0-9_+=/.-]{1,2048}",issued):
                        return None
        except (OSError,http.client.HTTPException):
            return None
        if not self.validate(lease):
            return None
        with self.lock:
            if self.leases.get(lease.owner) is not lease or lease.windows.get(w.id) is not w:
                return None
            lease.pam=sha(issued)
            lease.pam_value=issued
        return issued

    def websocket(self,h,lease,w,pam,origin):
        key=one(h.headers,"Sec-WebSocket-Key")
        if (one(h.headers,"Origin")!=origin or one(h.headers,"Upgrade").lower()!="websocket"
                or "upgrade" not in [v.strip().lower() for v in one(h.headers,"Connection").split(",")]
                or one(h.headers,"Sec-WebSocket-Version")!="13" or
                one(h.headers,"Sec-WebSocket-Protocol")!="cockpit1" or not re.fullmatch(r"[A-Za-z0-9+/]{22}==",key)):
            return h.respond(403,b"{}")
        with socket.socket(socket.AF_UNIX) as remote:
            remote.settimeout(3)
            try:
                remote.connect(str(SOCKET))
                request=(f"GET {WS} HTTP/1.1\r\nHost: localhost\r\nOrigin: http://localhost\r\n"
                         f"Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
                         f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Protocol: cockpit1\r\nCookie: {COCKPIT_COOKIE}={pam}\r\n\r\n")
                remote.sendall(request.encode("ascii"))
                head=b""
                while b"\r\n\r\n" not in head and len(head)<8192:
                    chunk=remote.recv(1024)
                    if not chunk:
                        break
                    head+=chunk
                headers,sep,initial=head.partition(b"\r\n\r\n")
                expected=base64.b64encode(hashlib.sha1((key+"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
                fields=headers.split(b"\r\n")
                values={k.lower():v.strip() for k,v in (line.split(b":",1) for line in fields[1:] if b":" in line)}
                if (not sep or not fields[0].startswith(b"HTTP/1.1 101 ") or values.get(b"sec-websocket-accept")!=expected
                        or values.get(b"sec-websocket-protocol")!=b"cockpit1"):
                    return h.respond(502,b"{}")
                with self.lock:
                    if self.leases.get(lease.owner) is not lease or lease.windows.get(w.id) is not w or w.stream:
                        return h.respond(409,b"{}")
                    w.stream=remote
                # The outer console uses HTTP/1.0 and close for ordinary pages.
                # A WebSocket upgrade has an HTTP/1.1 response line.
                h.protocol_version="HTTP/1.1"
                h.send_response_only(101,"Switching Protocols")
                h.send_header("Connection","Upgrade")
                h.send_header("Upgrade","websocket")
                h.send_header("Sec-WebSocket-Accept",expected.decode("ascii"))
                h.send_header("Sec-WebSocket-Protocol","cockpit1")
                h.end_headers()
                pump(h,remote,w,lambda:self.validate(lease),lease.logout,initial)
            except OSError:
                return
            finally:
                with self.lock:
                    if w.stream is remote:
                        w.stream=None
                        if w.workspace_id is not None:
                            self.discard(lease.owner,w.id)
                h.close_connection=True


class LocalControls:
    """Check only Cockpit channel-zero metadata; terminal input/output bypasses JSON."""
    def __init__(self,window=None):
        self.window=window
        self.inside=False
        self.text=None

    def event(self,event):
        from wsproto.events import BytesMessage, TextMessage
        if not isinstance(event,(BytesMessage,TextMessage)):
            return event
        if not self.inside:
            if not event.data and not event.message_finished:
                return None
            if isinstance(event,BytesMessage) and event.data.startswith(b"\n"):
                raise ValueError("Binary control")
            self.text="" if isinstance(event,TextMessage) and event.data.startswith("\n") else None
        self.inside=not event.message_finished
        if self.text is None:
            return event
        self.text+=event.data
        if len(self.text)>32768:
            raise ValueError("Oversized control")
        if self.inside:
            return None
        def unique(pairs):
            obj=dict(pairs)
            if len(obj)!=len(pairs):
                raise ValueError("Ambiguous control")
            return obj
        op=json.loads(self.text[1:],object_pairs_hook=unique)
        if not isinstance(op,dict) or not isinstance(op.get("command"),str):
            raise ValueError("Invalid control")
        if op.get("host","localhost")!="localhost":
            raise ValueError("Nonlocal destination")
        if op["command"]=="open":
            payload=op.get("payload")
            if payload=="stream":
                if not isinstance(op.get("spawn"),list) or not op["spawn"]:
                    raise ValueError("Only a local program stream is supported")
            elif payload!="dbus-json3":
                raise ValueError("Unsupported terminal channel")
            if any(k in op for k in ("address","port","unix","user","host-key")):
                raise ValueError("Alternative transport is unavailable")
            if payload=="stream" and self.window and (self.window.attach_personal or self.window.purpose is not None):
                # Cockpit starts this exact program under its own PAM login. Ignore all
                # client spawn options, notably argv, environ, directory and privilege.
                channel=op.get("channel")
                if op.get("pty") is not True or not isinstance(channel,str) or not re.fullmatch(r"[a-zA-Z0-9:_.-]{1,120}",channel):
                    raise ValueError("Unsupported application terminal")
                if self.window.attach_personal:
                    argv=self.window.attach_personal()
                else:
                    program=manager_launcher() if self.window.purpose in (*CLAUDE_PURPOSES,*CLAUDE_WEB_ACTIONS) else None
                    if not program:
                        raise ValueError("Unsupported application terminal")
                    action = "connect" if self.window.purpose=="claude_subscription" else "open"
                    argv=["/usr/bin/bash",program,action]
                    if self.window.purpose in CLAUDE_WEB_ACTIONS:
                        import claude_connection as seats
                        argv=["/usr/bin/bash",program,"--connection",seats.uuid_key(self.window.connection_id),CLAUDE_WEB_ACTIONS[self.window.purpose]]
                if not self.window.program_claim.acquire(blocking=False):
                    raise ValueError("Application already launched in this window")
                geometry=op.get("window")
                op={"command":"open","channel":channel,"payload":"stream","spawn":argv,"pty":True,
                    "environ":["TERM=xterm-256color"]}
                if isinstance(geometry,dict):
                    op["window"]={k:geometry.get(k) for k in ("cols","rows")}
                self.text="\n"+json.dumps(op,separators=(",",":"))
        if op["command"] in ("options","open") and "window" in op:
            # An offscreen xterm can report a negative geometry while resizing.
            # Ubuntu Cockpit 314 packs it as unsigned short; an exception there
            # prevents subsequent channel controls, including close, from running.
            size=op["window"]
            if not isinstance(size,dict) or not all(type(size.get(k)) is int and
                    1<=size[k]<=65535 for k in ("rows","cols")):
                del op["window"]
                self.text="\n"+json.dumps(op,separators=(",",":"))
        result=TextMessage(data=self.text)
        self.text=None
        return result


def pump(h,remote,window,authorized,logout,initial):
    """Bridge only the negotiated cockpit1 socket and emit an RFC 6455 close on revocation."""
    from wsproto.connection import Connection, ConnectionType, ConnectionState
    from wsproto.events import CloseConnection, TextMessage
    from wsproto.utilities import LocalProtocolError, RemoteProtocolError
    client=h.connection
    client.settimeout(3)
    protocol={client:Connection(ConnectionType.SERVER),remote:Connection(ConnectionType.CLIENT)}
    local=LocalControls(window)
    def transfer(sock,buf):
        other=remote if sock is client else client
        protocol[sock].receive_data(buf)
        for event in protocol[sock].events():
            if isinstance(event,CloseConnection):
                return False
            if window.stopped.is_set():
                return False
            if sock is client:
                try:
                    event=local.event(event)
                except (ValueError,TypeError,RecursionError,OSError,sqlite3.Error,terminal_workspace.WorkspaceError):
                    return False
                if event is None:
                    continue
            other.sendall(protocol[other].send(event))
        return True
    try:
        if initial and not transfer(remote,initial):
            return
        next_check=0
        while not window.stopped.is_set():
            now=time.monotonic()
            if now>=next_check:
                if not authorized():
                    break
                next_check=now+2
            ready,_,_=select.select([client,remote],[],[],.2)
            if client.pending() and client not in ready:
                ready.append(client)
            for sock in ready:
                buf=sock.recv(16384)
                if not buf or not transfer(sock,buf):
                    return
    except (OSError,LocalProtocolError,RemoteProtocolError):
        pass
    finally:
        # Distinguish an intentional close from a dropped transport; Cockpit
        # closes the channels of this websocket, preserving its other windows.
        for sock in (remote,client):
            try:
                if sock is remote and logout.is_set() and protocol[sock].state==ConnectionState.OPEN:
                    sock.sendall(protocol[sock].send(TextMessage(data='\n{"command":"logout"}')))
                if protocol[sock].state in (ConnectionState.OPEN,ConnectionState.REMOTE_CLOSING):
                    sock.sendall(protocol[sock].send(CloseConnection(code=1000)))
            except (OSError,LocalProtocolError):
                pass
        try:
            deadline=time.monotonic()+1
            while protocol[remote].state!=ConnectionState.CLOSED and time.monotonic()<deadline:
                remote.settimeout(max(.01,deadline-time.monotonic()))
                data=remote.recv(1024)
                if not data:
                    break
                protocol[remote].receive_data(data)
                list(protocol[remote].events())
        except (OSError,LocalProtocolError,RemoteProtocolError):
            pass
