#!/usr/bin/python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Run only in the isolated acceptance namespace described in antigravity-host-qa.md.
Imports the independent review assertions by path. No OAuth value, profile contents or terminal recording.
"""
import contextlib
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import socket
import socketserver
import subprocess as sp
import sys
import threading
import time
from types import SimpleNamespace
from uuid import uuid4

HERE=Path(__file__).resolve().parent
RELEASE=Path("/opt/redimo-nexus/current");sys.path.insert(0,str(RELEASE))
import antigravity_control as ctl
import antigravity_enrollment as en
import antigravity_sandbox as sb
import antigravity_vault_admin as admin
import local_vault as vault
import terminal_workspace as term
import pymysql
OWNER=14219;CONSOLE=542;BROKER=543
Q=Path("/run/agy-accept");sock="/run/agy-accept/maria.sock"
def check(ok,why):
    if not ok:raise AssertionError(why)
def uid():return str(uuid4())
def mod(name,path):
    spec=importlib.util.spec_from_file_location(name,path);obj=importlib.util.module_from_spec(spec);spec.loader.exec_module(obj);return obj
def until(fn,why):
    end=time.monotonic()+22
    while time.monotonic()<end:
        result=fn()
        if result:return result
        time.sleep(.07)
    raise AssertionError(why)
def directory(p,owner,mode=0o700):
    p.mkdir(parents=True,exist_ok=True);p.chmod(mode);os.chown(p,owner,owner);return p
def user(who):os.setgroups([]);os.setgid(who);os.setuid(who)
def listen(path,form,owner,mode):
    s=socket.socket(socket.AF_UNIX,form);s.bind(str(path));os.chown(path,owner,owner);os.chmod(path,mode);s.listen(16);return s
def fork(who,fn):
    pid=os.fork()
    if not pid:
        try:
            if who:user(who)
            fn()
        finally:os._exit(0)
    return pid

def main(reviewer,official):
    check(os.geteuid()==0 and os.getpid()==1 and Q.joinpath("isolated").is_file() and
          Path("/proc/self/ns/net").readlink()!=Path("/proc/self/ns/mnt").readlink(),"private QA namespace required")
    # qa-mounts verified by the launcher before any service is opened.
    for path in ("/run","/opt"):
        check(sp.check_output(["findmnt","--first-only","-no","FSTYPE","-T",path],text=True).strip()=="tmpfs","QA mount required")
    assertns=mod("host_assertions",reviewer)
    terminal=mod("personal_helper",RELEASE/"attach-personal-terminal.py")
    report={"scope":"disposable host with simulated provider; separate pinned official login smoke","owner_oauth":False,"network":"isolated namespace"}
    directory(Q/"home",OWNER);directory(Q/"layout",CONSOLE);directory(Q/"vault",BROKER)
    directory(Path("/run/redimo-nexus-agy"),0,0o755)
    directory(Path("/run/redimo-nexus-agy-private"),BROKER)
    directory(Path("/run/redimo-nexus-pty"),0,0o755)
    td=directory(Path("/run/redimo-nexus-pty")/str(OWNER),OWNER)
    directory(Path("/run/redimo-nexus-pty-control"),0,0o755)
    directory(Path("/run/redimo-nexus-vault"),BROKER,0o711)
    # Private disposable OpenBao. Keys exist only in this test process and the scoped service credential in tmpfs.
    conf=Q/"bao.hcl"
    conf.write_text('disable_mlock=true\naudit "file" "nexus" { options { file_path = "/run/agy-accept/vault/audit" log_raw = "false" } }\napi_addr="http://127.0.0.1:8200"\ncluster_addr="https://127.0.0.1:8201"\ndisable_clustering=true\nstorage "inmem" {}\nlistener "unix" { address="/run/redimo-nexus-vault/bao.sock" tls_disable=true socket_mode="0600" }\n')
    conf.chmod(0o644)
    bao=sp.Popen([str(Q/"bao"),"server","-config",str(conf)],stdout=sp.DEVNULL,stderr=sp.DEVNULL,preexec_fn=lambda:user(BROKER))
    until(lambda:vault.SOCKET.is_socket(),"private vault startup")
    raw=vault.call("PUT","sys/init",{"secret_shares":1,"secret_threshold":1})
    cluster=vault.call("PUT","sys/unseal",{"key":raw["keys"][0]})["cluster_id"];root=raw.pop("root_token");del raw
    vault.AUDIT=str(Q/"vault/audit")
    vault.provision(root)
    vault.call("PUT","sys/policies/acl/"+admin.NAME,{"policy":admin.POLICY},root)
    issued=vault.call("POST","auth/token/create-orphan",{"policies":[admin.NAME],"no_default_policy":True,"ttl":"1h"},root)
    credential=Q/"vault/agy-vault"
    credential.write_text(json.dumps({"cluster":cluster,"token":issued["auth"]["client_token"]}))
    credential.chmod(0o600);os.chown(credential,BROKER,BROKER);del root,issued
    os.environ["CREDENTIALS_DIRECTORY"]=str(Q/"vault")
    # console connects as the restricted role through the disposable MariaDB socket.
    with pymysql.connect(unix_socket=sock,user="root",autocommit=True) as db:
        with db.cursor() as c:
            c.execute("CREATE USER IF NOT EXISTS 'qa_agy_console'@'localhost'")
            c.execute("GRANT nexus_owner_console TO 'qa_agy_console'@'localhost'")
            c.execute("SET DEFAULT ROLE nexus_owner_console FOR 'qa_agy_console'@'localhost'")
            c.execute("CREATE USER 'qa_agy_observer'@'localhost'")
            c.execute("GRANT SELECT ON nexus.antigravity_personal_history TO 'qa_agy_observer'@'localhost'")
    def history(g):
        with pymysql.connect(unix_socket=sock,user="qa_agy_observer",database="nexus",autocommit=True) as db:
            with db.cursor() as c:
                c.execute("SELECT event_kind FROM antigravity_personal_history WHERE generation=%s ORDER BY event_id",(g,))
                return [r[0] for r in c.fetchall()]
    class Store:
        @contextlib.contextmanager
        def cursor(self):
            with pymysql.connect(unix_socket=sock,user="qa_agy_console",database="nexus",autocommit=True,
                                 cursorclass=pymysql.cursors.DictCursor) as db:
                with db.cursor() as cur:yield cur
    class TestSandbox(sb.Sandbox):
        # The sole substitution on the native path is the simulated vendor executable.
        # The second run selects the unmodified pinned ELF directly, never a real account.
        vendor=Q/"agy"
        def ready(self):
            sb.secure_dir(self.root)
            return self.vendor.is_file() and not self.vendor.stat().st_mode&0o222
    class TraceBroker(ctl.Broker):
        def dispatch(self,peer,m,fd=None):
            try:
                result=super().dispatch(peer,m,fd)
                if m.get("op") in ("arm","window"):print("QA phase",m.get("op"),{k:v for k,v in result.items() if k in ("armed","completed")},file=sys.stderr,flush=True)
                return result
            except Exception as exc:
                import traceback
                last=traceback.extract_tb(exc.__traceback__)[-1]
                print("QA phase failed",m.get("op"),type(exc).__name__,Path(last.filename).name,last.lineno,file=sys.stderr,flush=True)
                raise
    listener=listen(ctl.SOCK,socket.SOCK_SEQPACKET,0,0o666)
    broker_pid=fork(BROKER,lambda:ctl.serve(listener,TraceBroker(ctl.Vault(),sb.Sandbox() if official else TestSandbox(),CONSOLE)))
    listener.close()
    ctrl=listen("/run/redimo-nexus-pty-control/%s.sock"%OWNER,socket.SOCK_STREAM,CONSOLE,0o660)
    def controller():
        while True:
            peer,_=ctrl.accept();terminal.handle(peer)
    controller_pid=fork(OWNER,controller);ctrl.close()
    tmux=sp.Popen(["/usr/bin/tmux","-D","-f","/dev/null","-S",str(td/"server")],env={"PATH":"/usr/bin:/bin","HOME":str(Q/"home")},
                  cwd=Q/"home",stdout=sp.DEVNULL,stderr=sp.DEVNULL,preexec_fn=lambda:user(OWNER))
    until(lambda:(td/"server").is_socket(),"private tmux startup")
    # Only the synthetic owner's actor may drive its test windows. No arbitrary keys or terminal output leave it.
    import multiprocessing
    operator,child=multiprocessing.Pipe()
    def owner_actor():
        def t(*a):return sp.check_output(["tmux","-S",str(td/"server"),*a],stderr=sp.DEVNULL,text=True)
        while True:
            op,w=child.recv()
            try:
                check(re.fullmatch(r"[a-f0-9]{32}",w) is not None,"known window id")
                pane="=window-"+w+":"
                if op in ("qa_select","qa_logout"):
                    t("send-keys","-t",pane,"-l","QA-SELECT" if op=="qa_select" else "/logout");t("send-keys","-t",pane,"Enter");r=True
                elif op=="meta":
                    pid,tty=t("display-message","-p","-t",pane,"#{pane_pid} #{pane_tty}").split()
                    r=(int(pid),int(Path("/proc",pid,"stat").read_text().rsplit(")",1)[1].split()[19]),tty)
                else:
                    markers={"login_prompt":"SYNTHETIC OWNER CONFIRM","logout_prompt":"SYNTHETIC LOGOUT PROMPT",
                             "official_prompt":"accounts.google.com","completed":"Enter zatvor"}
                    # Boolean only. No raw PTY output, authorization URL, state, email, code or input is recorded.
                    r=markers[op] in t("capture-pane","-p","-J","-t",pane)
                child.send(r)
            except Exception:child.send(False)
    actor_pid=fork(OWNER,owner_actor)
    def actor(op,w):
        operator.send((op,w));check(operator.poll(5),"owner actor timeout");return operator.recv()
    if official:
        checks,root_checks=multiprocessing.Pipe()
        def sandbox_metadata():
            binary=sb.native.BIN.stat()
            while True:
                tty=root_checks.recv()
                if not re.fullmatch(r"/dev/pts/[0-9]+",tty):
                    root_checks.send(None);continue
                try:
                    want=os.stat(tty).st_rdev
                    values=[]
                    for proc in Path("/proc").glob("[0-9]*"):
                        try:
                            image=(proc/"exe").stat()
                            if (image.st_dev,image.st_ino)!=(binary.st_dev,binary.st_ino) or (proc/"fd/0").stat().st_rdev!=want:continue
                            keys=["ns/mnt","ns/pid","root/profile","root/profile/.config","root/profile/.cache",
                                  "root/profile/.local/share/keyrings","root/session/bus"]
                            values.append({"bounds":[(item.st_dev,item.st_ino) for item in ((proc/k).stat() for k in keys)],
                                           "pid":int(proc.name),"ticks":int((proc/"stat").read_text().rsplit(")",1)[1].split()[19])})
                        except (OSError,ValueError):continue
                    root_checks.send(values[0] if len(values)==1 else None)
                except OSError:root_checks.send(None)
        fork(0,sandbox_metadata)
    os.environ.pop("CREDENTIALS_DIRECTORY",None)
    user(CONSOLE)
    store=Store();host=en.Host(store);ws=term.WorkspaceStore(Q/"layout");ws.agy_allowed=host.permitted_launch
    access=object();onboard=SimpleNamespace(store=store);session=secrets.token_urlsafe(24)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*a):pass
        def owner_uid(self):return OWNER
        def respond(self,code,blob):
            self.send_response(code);self.send_header("Content-Length",str(len(blob)));self.end_headers();self.wfile.write(blob)
        def do_POST(self):
            if self.path!="/antigravity-profile" or not secrets.compare_digest(self.headers.get("X-Test-Owner",""),session):return self.respond(403,b"{}")
            data=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            return en.owner_http(self,onboard,access,ws,data)
    http=ThreadingHTTPServer(("127.0.0.1",0),Handler)
    threading.Thread(target=http.serve_forever,daemon=True).start()
    def request(data,auth=True):
        from http.client import HTTPConnection
        c=HTTPConnection(*http.server_address,timeout=8)
        try:
            c.request("POST","/antigravity-profile",json.dumps(data),{"X-Test-Owner":session if auth else ""})
            r=c.getresponse();return r.status,json.loads(r.read())
        finally:c.close()
    check(request({"action":"list"},False)[0]==403,"HTTP owner required")
    check(request({"action":"readiness"},False)[0]==403,"readiness owner required")
    check(request({"action":"readiness","generation":uid()})[0]==422,"readiness rejects client binding")
    check(request({"action":"enroll","request_id":uid(),"confirm":True,"receipt":"browser-value"})[0]==422,"private proof rejected on HTTP")
    check(ctl.request("ready").get("ready") is True,"native sandbox and scoped vault ready")
    check(request({"action":"readiness"})==(200,{"ready":True}),"private readiness response")
    def enroll():
        req=uid();rc,row=request({"action":"enroll","request_id":req,"confirm":True});check(rc==200,"enroll");return req,row
    def launch(row,cmd):
        rc,data=request({"action":"launch_"+cmd,"generation":row["generation"],"request_id":uid(),"confirm":True})
        check(rc==200,"launch "+cmd+" "+str(data.get("error")))
        if cmd=="logout":check(data["connected"] is True,"open logout must retain verified connection state")
        w=data["workspace_id"]
        ws.attach(OWNER,w,"agy_account")
        return w
    def status(g):
        rc,row=request({"action":"status","generation":g});check(rc==200,"status");return row
    if official:
        req,a=enroll();wa=launch(a,"login");rb,b=enroll();wb=launch(b,"login")
        until(lambda:actor("official_prompt",wa) and actor("official_prompt",wb),"two official Google authorization prompts")
        before=actor("meta",wb);ma=actor("meta",wa)
        def meta(tty):
            checks.send(tty);check(checks.poll(4),"kernel evidence unavailable");return checks.recv()
        av=meta(ma[2]);bv=meta(before[2])
        check(av and bv and av["pid"]!=bv["pid"] and len(av["bounds"])==7 and all(x!=y for x,y in zip(av["bounds"],bv["bounds"])),"native process or isolation evidence incomplete")
        check(not status(a["generation"])["connected"] and not status(b["generation"])["connected"],"official prompt is not a connected profile")
        check(request({"action":"withdraw","generation":a["generation"],"confirm":True})[0]==200,"withdraw waiting native window")
        check(actor("meta",wb)==before and meta(before[2])==bv and actor("official_prompt",wb),"official B changed")
        report.update(official_client_version="1.5.26",signed_in=False,official_google_prompts=2,model_calls=0,
                      distinct_native_boundaries=["mount namespace","PID namespace","HOME","XDG config","XDG cache","keyring directory","private bus"],
                      original_B_window_and_native_process_unchanged=True)
    else:
        def login(commit=True):
            req,a=enroll();w=launch(a,"login");until(lambda:actor("login_prompt",w),"synthetic native login")
            check(actor("qa_select",w),"synthetic owner selection")
            until(lambda:actor("completed",w),"private login and authenticated client probe")
            if commit:check(status(a["generation"])["connected"] is True,"profile-only login accepted")
            return req,a,w
        def observe(a,w):
            r=status(a["generation"]);db=host.current(OWNER,a["generation"]);pid,ticks,tty=actor("meta",w)
            return {**r,"profile_ref":r["profile_id"],"owner_scope":str(OWNER),"pid":pid,"start_ticks":ticks,"pty":tty,
                    "profile_state":"profile_signed_in" if r["connected"] else r["native_status"],"grant_ref":db["receipt_id"]}
        rb,b,wb=login();ra,a,wa=login()
        # This test re-reads both original real tmux windows, the active grant and the authenticated DB route.
        slot=[]
        def start_logout():slot.append(launch(a,"logout"));return 200
        def finish_logout():
            w=slot[0];until(lambda:actor("logout_prompt",w),"logout native prompt")
            check(status(a["generation"])["connected"],"opening a window cannot sign out")
            check(actor("qa_logout",w),"owner logout");until(lambda:actor("completed",w),"effective keyring logout")
            return status(a["generation"])["native_status"]=="signed_out"
        assertns.signout(start_logout,finish_logout,lambda:observe(a,wa),lambda:observe(b,wb))
        check(status(a["generation"])["enrollment"]=="enrolled","signout must retain original enrollment")
        check(request({"action":"withdraw","generation":a["generation"],"confirm":True})[0]==200,"retire completed A")
        check(history(a["generation"])==["activated","signed_out","withdrawn"],"A historical binding retained")
        ra,old=enroll();wo=launch(old,"login");until(lambda:actor("login_prompt",wo),"pending A")
        g=old["generation"];oldrow=host.current(OWNER,g)
        # Interleave two normal HTTP requests on two independent MariaDB connections.
        # The only hook pauses the production method after its real private read and before its real committing CALL.
        reached=threading.Event();resume=threading.Event();out={}
        real_activate=en.Host.activate_once
        def delayed(self,actor_uid,row,proof):
            if row["generation"]==g:
                out["proof"]=proof;reached.set();check(resume.wait(12),"interleave release")
            result=real_activate(self,actor_uid,row,proof)
            if row["generation"]==g:out["activated"]=bool(result)
            return result
        def read_receipt():
            check(actor("qa_select",wo),"owner selected pending A");until(lambda:actor("completed",wo),"delayed proof")
            out["reader"]=threading.Thread(target=lambda:out.update(http_status=status(g)),daemon=True)
            out["reader"].start();check(reached.wait(7),"HTTP status reached activation")
            return out["proof"]
        def activate_delayed(receipt):
            check(receipt is out["proof"],"use actual immutable private proof")
            resume.set();out["reader"].join(8)
            check(not out["reader"].is_alive() and out["http_status"]["enrollment"]=="withdrawn","late HTTP status returned active")
            return out["activated"]
        info={"instance":cluster,"owner_scope":str(OWNER),"connection":old["connection_id"],"generation":g,
              "profile_ref":old["profile_id"],"attempt":oldrow["attempt"]}
        def count(g):
            r=host.current(OWNER,g);return int(bool(r["activated_at"] and not r["withdrawn_at"]))
        from unittest.mock import patch
        with patch.object(en.Host,"activate_once",delayed):
            try:
                assertns.withdrawal(info,ra,status,request,read_receipt,activate_delayed,lambda:observe(b,wb),count,
                    lambda gen,p,c:host.permitted_launch(OWNER,gen,p,c,oldrow["attempt"]))
            finally:resume.set()
        check(history(g)==["withdrawn"] and history(b["generation"])==["activated"],"no stale grant, B history unchanged")
        check(not host.current(OWNER+1,b["generation"]),"other local owner cannot see B")
        check(status(g)["enrollment"]=="withdrawn","fresh HTTP read of tombstone")
        report.update(real_mariadb=True,real_local_openbao=True,real_tmux=True,synthetic_google=True,
                      independent_signout="pass",withdrawal_after_private_receipt="pass",concurrent_http_requests=2,history_isolated=True,
                      unchanged_B=["generation","profile","local account","owner","PID","start ticks","PTY","enrollment","profile state","grant"],
                      public_receipt_rejected=True,unauthorized_http_rejected=True)
    http.shutdown()
    print(json.dumps(report,ensure_ascii=True,sort_keys=True),flush=True)

if __name__=="__main__":
    main(sys.argv[1],sys.argv[2]=="official")
