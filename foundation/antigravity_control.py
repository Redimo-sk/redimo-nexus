# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""One local broker. Console authorizes a generation. Its existing owner's PTY supplies an fd only."""
import array
import json
import os
from pathlib import Path
import pwd
import secrets
import signal
import socket
import stat
import struct
import sys
import tempfile
import threading
import time
from uuid import UUID,uuid4

# In isolation mode Python excludes the script directory; only import this installed release's siblings.
if __name__=="__main__":sys.path.insert(0,str(Path(__file__).resolve().parent))
import antigravity_sandbox as sb
import local_vault

SOCK="/run/redimo-nexus-agy/control.sock"
BASE={"uid","generation","connection","profile"}
class Unavailable(Exception):pass

def ident(s):
    try:return type(s) is str and str(UUID(s))==s and UUID(s).int!=0
    except (TypeError,ValueError):return False

def peer(s):return struct.unpack("3i",s.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1]

def request(op,**value):
    return client(SOCK,{"op":op,**value})

def client(sockpath,msg,fd=None):
    # The systemd listener and its enclosing directory are root-owned. Ordinary PTYs cannot impersonate it.
    with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as s:
        timeout=670 if fd is not None else 60 if msg.get("op")=="ready" else 20
        s.settimeout(timeout);s.connect(sockpath)
        if peer(s)!=0:raise Unavailable()
        anc=[] if fd is None else [(socket.SOL_SOCKET,socket.SCM_RIGHTS,array.array("i",[fd]))]
        s.sendmsg([json.dumps(msg).encode("ascii")],anc)
        data=json.loads(s.recv(4096))
        if not isinstance(data,dict) or data.get("error"):raise Unavailable()
        return data

class Vault:
    def __init__(self):
        cfg=json.loads((Path(os.environ["CREDENTIALS_DIRECTORY"])/"agy-vault").read_text())
        self.instance=cfg["cluster"];self.token=cfg["token"]
        if not ident(self.instance) or not self.token:raise Unavailable()
    def ready(self):
        state=local_vault.call("GET","sys/seal-status")
        return (state.get("sealed") is False and state.get("cluster_id")==self.instance and
                local_vault.call("GET","auth/token/lookup-self",token=self.token)["data"].get("policies")==["nexus-agy-personal"])
    def renew(self):
        while True:
            try:local_vault.call("POST","auth/token/renew-self",{},self.token)
            except Exception:time.sleep(60);continue
            time.sleep(3600)
    def load(self,key):
        route=local_vault.location(local_vault.reference(self.instance,"nexus-agy","antigravity","oauth-personal",key))
        try:res=local_vault.call("GET",route,token=self.token)["data"]
        except local_vault.VaultError as error:
            if error.status==404:return 0,{}
            raise
        return res["metadata"]["version"],json.loads(res["data"]["value"])
    def save(self,key,version,data):
        r=local_vault.reference(self.instance,"nexus-agy","antigravity","oauth-personal",key)
        return local_vault.store(r,json.dumps(data,separators=(",",":")),self.token,version)
    def erase(self,key):
        # Remove every native credential version for exactly this generation, including older KV versions.
        r=local_vault.reference(self.instance,"nexus-agy","antigravity","oauth-personal",key)
        path=local_vault.location(r).replace("nexus/data/","nexus/metadata/",1)
        local_vault.call("DELETE",path,token=self.token)

class Entry:
    def __init__(self):
        self.lock=threading.RLock();self.armed=None;self.active=None;self.child=None;self.closed=False;self.idle=threading.Event();self.idle.set()

class Broker:
    def __init__(self,vault,sandbox,console_uid):
        self.v=vault;self.sb=sandbox;self.console=console_uid;self.lock=threading.Lock();self.entries={}
    def entry(self,g):
        with self.lock:return self.entries.setdefault(g,Entry())
    def dispatch(self,peer_uid,m,fd=None):
        if type(m) is not dict:raise Unavailable()
        m=dict(m);op=m.pop("op",None)
        if op=="window":return self.window(peer_uid,m,fd)
        if peer_uid!=self.console or fd is not None:raise Unavailable()
        if op=="ready" and not m:return {"ready":self.sb.ready() and self.v.ready(),"instance":self.v.instance}
        extra={"attempt","command"} if op=="arm" else set()
        if op not in ("proof","arm","withdraw") or set(m)!=BASE|extra or type(m["uid"]) is not int or not 1000<=m["uid"]<2**32-1 or not all(ident(m[k]) for k in BASE-{"uid"}):raise Unavailable()
        key={k:m[k] for k in BASE};g=key["generation"];e=self.entry(g)
        if op=="withdraw":
            with e.lock:
                e.closed=True;e.armed=None;e.active=None
                if e.child is not None and e.child.poll() is None:
                    try:os.killpg(e.child.pid,signal.SIGKILL)
                    except ProcessLookupError:pass
                self.v.erase(g)
                self.v.save(g,0,{"key":key,"withdrawn":True})
            return {"withdrawn":e.idle.wait(8)}
        with e.lock:
            if e.closed:raise Unavailable()
            _,record=self.v.load(g)
            if record and (record["key"]!=key or record.get("withdrawn")):raise Unavailable()
            proof=record.get("proof",{})
            if op=="proof":return proof
            if not ident(m["attempt"]) or m["command"] not in ("login","logout"):raise Unavailable()
            arm={**key,"command":m["command"],"attempt":m["attempt"]}
            if e.active is not None:return {"armed":e.active==arm}
            if proof.get("attempt")==m["attempt"]:return {"armed":False}
            if (m["command"]=="logout")!=(proof.get("state")=="signed_in_profile_unverified"):return {"armed":False}
            if e.armed is not None and e.armed!=arm:return {"armed":False}
            e.armed=arm
            return {"armed":True}
    def window(self,uid,m,fd):
        if (set(m)!={"generation","profile","attempt","command"} or m["command"] not in ("login","logout")
                or not all(ident(m[k]) for k in ("generation","profile","attempt")) or fd is None or not os.isatty(fd)):raise Unavailable()
        tag=os.fstat(fd)
        if not stat.S_ISCHR(tag.st_mode) or tag.st_uid!=uid or not os.ttyname(fd).startswith("/dev/pts/"):raise Unavailable()
        g=m["generation"];e=self.entry(g)
        with e.lock:
            arm=e.armed
            if e.closed or not arm or e.active or arm["uid"]!=uid or any(arm[k]!=v for k,v in m.items()):raise Unavailable()
            key={k:arm[k] for k in BASE}
            ver,old=self.v.load(g)
            if old and old["key"]!=key:raise Unavailable()
            e.active=arm;e.armed=None;e.idle.clear()
        def register(p):
            with e.lock:
                if e.closed or e.active!=arm:raise Unavailable()
                e.child=p
        try:
            if not self.sb.ready():raise Unavailable()
            signed=m["command"]=="login"
            password=secrets.token_urlsafe(32) if signed else old["unlock"]
            with tempfile.TemporaryDirectory(dir=self.sb.root) as scratch:
                ring=Path(scratch)
                if not signed:sb.unpack(ring,old["ring"])
                if not self.sb.invoke(m["command"],ring,password,g,fd,register):return {"completed":False}
                # Recreate HOME, XDG, bus and keyring daemon. Only the encrypted native keyring is re-used.
                if not self.sb.invoke("probe" if signed else "signed_out",ring,password,g,None,register):return {"completed":False}
                proof={**key,"instance":self.v.instance,"attempt":arm["attempt"],"receipt":str(uuid4()),
                       "account_ref":str(uuid4()),"state":"signed_in_profile_unverified" if signed else "signed_out",
                       "method":"oauth-personal","terminal_exit":0,"user_selected":True,"provider_verified":signed}
                with e.lock:
                    if e.closed or e.active!=arm:return {"completed":False}
                    data={"key":key,"proof":proof}
                    if signed:data.update(ring=sb.pack(ring),unlock=password)
                    else:
                        self.v.erase(g)
                        ver=0
                    self.v.save(g,ver,data)
                    return {"completed":True}
        finally:
            with e.lock:e.active=None;e.child=None;e.idle.set()

def serve(listener,broker):
    slots=threading.BoundedSemaphore(32)
    def handle(s):
        received=[]
        try:
            with s:
                try:
                    s.settimeout(5);data,anc,flags,_=s.recvmsg(4096,socket.CMSG_SPACE(16),socket.MSG_CMSG_CLOEXEC)
                    for level,kind,buf in anc:
                        if level==socket.SOL_SOCKET and kind==socket.SCM_RIGHTS:
                            a=array.array("i");a.frombytes(buf);received.extend(a)
                    if flags&(socket.MSG_CTRUNC|socket.MSG_TRUNC) or len(received)>1:raise Unavailable()
                    result=broker.dispatch(peer(s),json.loads(data),received[0] if received else None)
                except Exception:result={"error":"personal_runtime_unavailable"}
                try:s.send(json.dumps(result,ensure_ascii=True).encode("ascii"))
                except OSError:pass
        finally:
            for fd in received:os.close(fd)
            slots.release()
    while True:
        s,_=listener.accept()
        if slots.acquire(False):threading.Thread(target=handle,args=(s,),daemon=True).start()
        else:s.close()

if __name__=="__main__":
    os.umask(0o077)
    try:
        if sys.argv[1:]==["grant-vault-socket"]:
            from antigravity_vault_admin import grant_socket
            grant_socket();sys.exit(0)
        if sys.argv[1:]==["serve"] and int(os.environ.get("LISTEN_PID","0"))==os.getpid() and os.environ.get("LISTEN_FDS")=="1":
            v=Vault();threading.Thread(target=v.renew,daemon=True).start()
            serve(socket.socket(fileno=3),Broker(v,sb.Sandbox(),pwd.getpwnam("nexus-console").pw_uid))
        elif len(sys.argv)==6 and sys.argv[1]=="window":
            command,g,p,a=sys.argv[2:]
            res=client(SOCK,{"op":"window","command":command,"generation":g,"profile":p,"attempt":a},0)
            ok=res.get("completed") is True
            if ok:
                print("Prihl\u00e1sen\u00e9 v tomto profile, \u00fa\u010det neoveren\u00fd" if command=="login" else "Odhl\u00e1senie v tomto profile bolo potvrden\u00e9.",flush=True)
                try:input("Stla\u010den\u00edm Enter zatvor\u00edte toto okno. ")
                except EOFError:pass
            sys.exit(0 if ok else 1)
        else:sys.exit(2)
    except Exception:sys.exit("personal_runtime_unavailable")
