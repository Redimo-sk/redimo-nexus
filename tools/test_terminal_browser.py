# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run only with the optional, live, synthetic Ubuntu Cockpit test guest."""
import argparse
import base64
import http.client
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler
import json
import importlib.util
import ipaddress
import os
from pathlib import Path
import secrets
import shutil
import signal
import socket
import ssl
import subprocess as sp
import sys
import tempfile
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"foundation"))
import lan_tls
import nexus
import terminal_access as term
from test_direct_browser_pam import Marionette

USER="qa-cockpit"
MAIN="console.fixture.test"
IP="192.0.2.87"
BASE="https://"+MAIN+":8443"
SECOND="https://"+IP+":8443"

def run(*cmd,**kwargs):
    return sp.run(cmd,check=True,**kwargs)

def test(args, tmp):
    guest=Path("/proc")/str(args.guest_pid)/"root"
    assert (guest/"etc/nexus-disposable-cockpit-test").read_text().strip()=="synthetic-only"
    assert (guest/"etc/hostname").read_text().strip()=="nexus-fixture"
    assert not (guest/"run/redimo-nexus-cockpit.sock").is_symlink()
    assert {name for _,name in socket.if_nameindex()}=={"lo"}
    # This isolated namespace uses TEST-NET-1; production LAN filtering has its own tests.
    lan_tls.PRIVATE=(ipaddress.IPv4Network("192.0.2.0/24"),)
    root=tmp/"sandbox"
    root.mkdir(mode=0o755)
    run("mount","-t","tmpfs","-o","mode=755,size=16m","tmpfs","/opt")
    assets=Path("/opt/qa-assets")
    shutil.copytree(guest/"usr/share/cockpit", assets, symlinks=True)
    rundir=os.open(guest/"run",os.O_RDONLY|os.O_DIRECTORY)
    endpoint=Path("/proc/self/fd")/str(rundir)/"redimo-nexus-cockpit.sock"
    term.ASSETS,term.SOCKET=assets,endpoint
    run("ip","link","set","lo","up");run("ip","addr","add",IP+"/32","dev","lo")
    hosts=tmp/"hosts";hosts.write_text("127.0.0.1 localhost\n"+IP+" "+MAIN+"\n")
    run("mount","--bind",str(hosts),"/etc/hosts")
    uid=endpoint.stat().st_uid
    assert uid!=0
    key=secrets.token_urlsafe(27)
    run("nsenter","-t",str(args.guest_pid),"-m","-p","-n","-u","-r","-w","chpasswd",input=f"{USER}:{key}\n".encode())
    ca=tmp/"ca.pem"; cert=tmp/"cert.pem"; pemkey=tmp/"tls.key"
    silent=dict(stdout=sp.DEVNULL,stderr=sp.DEVNULL)
    def oss(*argv):run("openssl",*argv,**silent,cwd=tmp)
    oss("req","-new","-x509","-newkey","ec","-pkeyopt","ec_paramgen_curve:P-256","-nodes","-days","1","-subj","/CN=Synthetic QA","-addext","basicConstraints=critical,CA:TRUE","-keyout","ca.key","-out","ca.pem")
    oss("req","-new","-newkey","ec","-pkeyopt","ec_paramgen_curve:P-256","-nodes","-subj","/CN="+MAIN,"-keyout","tls.key","-out","tls.csr")
    (tmp/"leaf.ext").write_text(f"subjectAltName=IP:{IP},DNS:{MAIN}\nextendedKeyUsage=serverAuth\nbasicConstraints=critical,CA:FALSE\n")
    oss("x509","-req","-in","tls.csr","-CA","ca.pem","-CAkey","ca.key","-CAcreateserial","-days","1","-extfile","leaf.ext","-out","cert.pem")
    (tmp/"ca.key").unlink()
    os.chown(pemkey,uid,uid)
    owner=secrets.token_urlsafe(32)
    other_owner=secrets.token_urlsafe(32)
    owner_session={term.sha(owner),term.sha(other_owner)}
    tokens={owner:1000,other_owner:1001}
    def active(token):
        return token in tokens and term.sha(token) in owner_session
    # Resolve bound Linux accounts through the disposable guest's names in this
    # private mount namespace. No host authentication service is contacted.
    fixture_passwd=tmp/"fixture-passwd"
    shutil.copyfile(guest/"etc/passwd",fixture_passwd)
    run("mount","--bind",str(fixture_passwd),"/etc/passwd")
    if args.persistent:
        from terminal_workspace import WorkspaceStore, ControllerClient
        run("mount","-t","tmpfs","-o","mode=755,size=16m","tmpfs","/run")
        control=Path("/proc/self/fd")/str(rundir)/"redimo-nexus-pty-control"
        directory=Path("/run/redimo-nexus-qa-workspaces")
        directory.mkdir(mode=0o700);os.chown(directory,uid,uid)
        controller=ControllerClient(directory=control)
        grant=term.Terminal(owner_session.__contains__,workspace=WorkspaceStore(directory=directory,controller=controller))
    else:
        grant=term.Terminal(owner_session.__contains__)
    workspace=None
    if args.workspace:
        spec=importlib.util.spec_from_file_location("terminal_workspace_fixture",args.fixture_module)
        helper=importlib.util.module_from_spec(spec);spec.loader.exec_module(helper)
        workspace=helper.workspace_fixture(args.workspace)
        term.RELEASE=Path("/opt/qa-release");term.RELEASE.mkdir()
        for name in ("terminal-appearance.css","terminal-appearance.js"):
            shutil.copyfile(args.workspace/name,term.RELEASE/name)
    page=b"""<style>iframe {width:94vw;height:82vh} iframe[hidden]{display:none}</style>
    <button id="open">Open</button><button id="close">Close</button><script>
    async function action(path,data={}){return (await fetch('/terminal/'+path,{method:'POST',headers:{'Content-Type':'application/json','X-Nexus-Key':sessionStorage.access},body:JSON.stringify(data)})).json()}
    document.querySelector('#open').onclick=async()=>{
      const r=await action('open'); if(!r.window)return;
      const frame=document.createElement('iframe');frame.setAttribute('sandbox','allow-scripts allow-same-origin allow-forms');
      frame.name='term'+r.window;frame.dataset.window=r.window;document.body.append(frame);
      const f=document.createElement('form');f.method='POST';f.target=frame.name;f.action=r.entry;
      const enc=new TextEncoder(),digest=await crypto.subtle.digest('SHA-256',enc.encode(sessionStorage.access));
      const key=await crypto.subtle.importKey('raw',digest,{name:'HMAC',hash:'SHA-256'},false,['sign']);
      const mac=new Uint8Array(await crypto.subtle.sign('HMAC',key,enc.encode(r.proof)));
      const signed=btoa(String.fromCharCode(...mac)).replaceAll('+','-').replaceAll('/','_').replaceAll('=','');
      for(const [name,value] of [['proof',r.proof],['session',signed]]){
        const i=document.createElement('input');i.name=name;i.value=value;f.append(i);}
      document.body.append(f);f.submit();f.remove();
    };
    document.querySelector('#close').onclick=async()=>{const f=document.querySelector('iframe');await action('close',{window:f.dataset.window});f.remove()};
    </script>"""
    trace=tmp/"counts";trace.touch();os.chown(trace,uid,uid)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*a):pass
        def owner_uid(self):
            token=self.headers.get("X-Nexus-Key","")
            return tokens.get(token) if active(token) else None
        def respond(self,status,body,mime="application/json"):
            self.send_response(status);self.send_header("Content-Length",str(len(body)));self.send_header("Content-Type",mime)
            if workspace and self.path=="/" and self.local_host():
                self.send_header("Content-Security-Policy",nexus.console_csp(self.server.terminal_origin))
            self.end_headers();self.wfile.write(body)
        def terminal_request(self,parent,origin):
            # Paths and HTTP results only, no query, cookie, proof, password or bytes.
            if self.path==term.WS or self.path.endswith("/socket"):
                with trace.open("a") as out: print("WS requested",file=out)
            try:
                return grant.serve(self,parent,origin)
            finally:
                if self.path==term.WS or self.path.endswith("/socket"):
                    with trace.open("a") as out: print("WS ended",file=out)
        def send_response_only(self,status,message=None):
            if status==101:
                with trace.open("a") as out: print("WS accepted",file=out)
            super().send_response_only(status,message)
        def send_response(self,status,message=None):
            path=self.path.partition("?")[0]
            if path in ("/","/terminal/enter","/terminal/close","/terminal/open","/terminal/status","/consent","/state","/setup","/first-chat.js","/app.js","/browser/logout") or path.endswith(("/login","/socket","/terminal.html")):
                with trace.open("a") as out: print(path,status,file=out)
            super().send_response(status,message)
        def do_GET(self):
            if self.path=="/qa-seat":
                return self.respond(200,page,"text/html")
            if self.path=="/qa-blank":
                return self.respond(200,b"<!doctype html><title>QA</title>","text/html")
            if workspace and workspace(self,active(self.headers.get("X-Nexus-Key",""))):
                return
            if self.path=="/":return self.respond(200,page,"text/html")
            if self.path=="/terminal/status" and active(self.headers.get("X-Nexus-Key","")):return grant.control(self)
            return self.respond(403,b"{}")
        def do_POST(self):
            token=self.headers.get("X-Nexus-Key","")
            if self.path=="/qa-renew" and args.persistent:
                # The workspace fixture models the authenticated Nexus principal. Real PAM
                # is independently exercised in the Cockpit origin on initial login/reattach.
                if (self.headers.get("Origin")!=BASE or self.headers.get("Content-Length")!="0"
                        or not secrets.compare_digest(self.headers.get("X-QA-Identity",""),key)):
                    return self.respond(403,b"{}")
                renewed=secrets.token_urlsafe(32)
                tokens[renewed]=1000;owner_session.add(term.sha(renewed))
                return self.respond(200,json.dumps({"session":renewed}).encode())
            if not active(token):return self.respond(403,b"{}")
            if self.path in ("/fixture/logout","/browser/logout"):
                owner_session.discard(term.sha(token))
                grant.discard(term.sha(token))
                return self.respond(200,b"{}")
            if workspace and workspace(self,True):
                return
            return grant.control(self)
    pid=os.fork()
    if pid==0:
        try:
            os.setgroups([]);os.setgid((control/"1000.sock").stat().st_gid if args.persistent else uid);os.setuid(uid)
            cfg=dict(mode="vault",address=IP,clients=IP+"/32",hostname=MAIN,terminal_host=IP)
            with lan_tls.serve(lan_tls.make_servers(Handler,cfg,str(cert),str(pemkey))):
                import signal
                signal.pause()
        finally:os._exit(0)
    try:
        ctx=ssl.create_default_context(cafile=ca)
        def bound_get(sni,host,path):
            with socket.create_connection((IP,8443),2) as raw,ctx.wrap_socket(raw,server_hostname=sni) as s:
                s.sendall(f"GET {path} HTTP/1.1\r\nHost: {host}:8443\r\nConnection: close\r\n\r\n".encode())
                reply=http.client.HTTPResponse(s);reply.begin();return reply.status
        for attempt in range(40):
            try:assert bound_get(MAIN,MAIN,"/")==200;break
            except OSError:time.sleep(.1)
        assert bound_get(IP,MAIN,"/")==403 and bound_get(MAIN,IP,"/")==403
        assert bound_get(IP,IP,"/state")==403 and bound_get(MAIN,MAIN,"/terminal/status")==403
        exercise_browser(args,tmp,ca,owner,other_owner,key,guest)
    except BaseException:
        print("HTTP metadata:",trace.read_text()[-1600:],file=sys.stderr)
        raise
    finally:
        os.kill(pid,15);os.waitpid(pid,0)

class ChromeDriver(Marionette):
    """Use the same assertions via W3C WebDriver for Chrome's partitioned cookies."""
    def __init__(self,browser,profile):
        self.base="http://127.0.0.1:2828"
        self.browser=browser
        self.profile=profile

    def request(self,method,path,body=None):
        import urllib.request
        from urllib.error import HTTPError
        data=None if body is None else json.dumps(body).encode()
        req=urllib.request.Request(self.base+path,data=data,method=method,headers={"Content-Type":"application/json"})
        try:
            with urllib.request.urlopen(req,timeout=30) as reply:
                return json.load(reply)["value"]
        except HTTPError as err:
            value=json.load(err)["value"]
            raise RuntimeError("Chrome WebDriver "+path.partition("/element/")[0]+": "+value["error"]) from None

    def call(self,op,params):
        command=op.split(":")[1]
        if command=="NewSession":
            options={"binary":str(self.browser),"args":["--headless","--remote-debugging-pipe","--no-proxy-server","--disable-dev-shm-usage","--disable-background-networking",
                     "--window-size=1366,800","--test-third-party-cookie-phaseout","--user-data-dir="+str(self.profile)],
                     "prefs":{"profile.cookie_controls_mode":1,"credentials_enable_service":False,
                              "profile.password_manager_enabled":False}}
            value=self.request("POST","/session",{"capabilities":{"alwaysMatch":{"acceptInsecureCerts":False,"goog:chromeOptions":options}}})
            self.base+="/session/"+value["sessionId"]
            return value
        routes={"Navigate":("POST","/url"),"FindElement":("POST","/element"),"ExecuteScript":("POST","/execute/sync"),
                "SwitchToFrame":("POST","/frame"),"GetWindowHandle":("GET","/window"),"NewWindow":("POST","/window/new"),
            "SwitchToWindow":("POST","/window"),"TakeScreenshot":("GET","/screenshot")}
        if command=="Click":
            return self.request("POST","/element/"+params["id"]+"/click",{})
        if command=="ElementSendKeys":
            method,path="POST","/actions"
            keys=[{"type":kind,"value":char} for char in params["text"] for kind in ("keyDown","keyUp")]
            params={"actions":[{"type":"key","id":"fixture-keyboard","actions":keys}]}
        else:method,path=routes[command]
        result=self.request(method,path,params if method=="POST" else None)
        return result if command=="NewWindow" else {"value":result}


def exercise_browser(args,tmp,ca,owner,other_owner,password,guest):
    home=tmp/"browser";home.mkdir();os.chown(home,21003,21003)
    profile=home/"profile";profile.mkdir();os.chown(profile,21003,21003)
    prefix=args.firefox_prefix
    env=dict(HOME=str(home),TMPDIR=str(home),LANG="C.UTF-8",PATH=os.defpath,LD_LIBRARY_PATH=str(prefix/"lib/x86_64-linux-gnu"))
    user=dict(user=21003,group=21003,extra_groups=())
    db=profile
    if args.chrome:
        db=home/".local/share/pki/nssdb";db.mkdir(parents=True)
        for folder in (db,*list(db.parents)[:3]):os.chown(folder,21003,21003)
    for cmd in (["-N","--empty-password"],["-A","-n","QA","-t","C,,","-i",str(ca)]):
        run(prefix/"bin/certutil","-d","sql:"+str(db),*cmd,env=env,**user)
    prefs={"marionette.port":2828,"signon.rememberSignons":False,"network.cookie.cookieBehavior":5,
           "network.trr.mode":5,"browser.shell.checkDefaultBrowser":False,"browser.startup.homepage_override.mstone":"ignore"}
    (profile/"user.js").write_text("".join(f"user_pref({json.dumps(k)}, {json.dumps(v)});\n" for k,v in prefs.items()))
    env.update(MOZ_HEADLESS="1",LD_LIBRARY_PATH=str(prefix/"lib/firefox")+":"+env["LD_LIBRARY_PATH"])
    command=([args.chrome/"chromedriver-linux64/chromedriver","--port=2828"] if args.chrome else
             [prefix/"lib/firefox/firefox","--headless","--no-remote","--profile",profile,"--marionette","about:blank"])
    proc=sp.Popen(command,env=env,stdout=sp.DEVNULL,stderr=sp.DEVNULL,start_new_session=True,**user)
    try:
        for _ in range(180):
            if proc.poll() is not None:raise RuntimeError("Firefox failed to start "+str(proc.returncode))
            try:sock=socket.create_connection(("127.0.0.1",2828),timeout=.5);break
            except OSError:time.sleep(.1)
        else:raise TimeoutError("Firefox control")
        with sock:
            sock.settimeout(35)
            m=ChromeDriver(args.chrome/"chrome-linux64/chrome",profile) if args.chrome else Marionette(sock)
            m.call("WebDriver:NewSession",{"capabilities":{"alwaysMatch":{"acceptInsecureCerts":False}}})
            if args.workspace:
                m.call("WebDriver:Navigate",{"url":BASE+"/qa-blank"})
                m.js("localStorage.setItem('redimo-theme','dark');sessionStorage.access=arguments[0];sessionStorage.setItem('nx-browser-session','1')",owner)
                m.call("WebDriver:Navigate",{"url":BASE+"/"})
                try:
                    m.wait("document.querySelector('#nx-term-pane-1 iframe')")
                except TimeoutError:
                    print("fixture UI",m.js("return [Boolean(sessionStorage.access),Boolean(document.querySelector('.nx-terminal-tab'))]"),flush=True)
                    raise
                m.js("document.querySelector('.nx-terminal-tab').click()")
            else:
                m.call("WebDriver:Navigate",{"url":BASE+"/"})
                m.js("sessionStorage.access=arguments[0];document.getElementById('open').click()",owner)
            time.sleep(.8)
            m.call("WebDriver:SwitchToFrame",{"id":0})
            m.wait("document.querySelector('#login-user-input')?.getClientRects().length")
            assert m.js("return location.origin")==SECOND
            assert m.js("return !sessionStorage.access")
            assert m.js("try{return !parent.document}catch(e){return e.name==='SecurityError'}")
            submit="document.querySelector('#login-user-input').value=arguments[0];document.querySelector('#login-password-input').value=arguments[1];document.querySelector('#login-button').click()"
            m.js(submit,USER,password+'x')
            m.wait("document.querySelector('#login-error-message')?.innerText.length>0")
            m.js(submit,USER,password)
            m.wait("document.querySelector('textarea.xterm-helper-textarea')")
            for attempt in range(50):
                if "WS accepted" in (tmp/"counts").read_text():break
                time.sleep(.1)
            assert "WS accepted" in (tmp/"counts").read_text(),"no WS upgrade"
            def type_shell(text):
                if args.chrome:
                    screen=m.call("WebDriver:FindElement",{"using":"css selector","value":".xterm"})["value"]
                    m.call("WebDriver:Click",{"id":next(iter(screen.values()))})
                elem=m.call("WebDriver:FindElement",{"using":"css selector","value":"textarea.xterm-helper-textarea"})["value"]
                ident=next(iter(elem.values()))
                m.js("document.querySelector('textarea.xterm-helper-textarea').focus()")
                m.call("WebDriver:ElementSendKeys",{"id":ident,"text":text+"\ue007"})
            marker="nexus-qa-"+secrets.token_hex(6)
            result=guest/"home"/USER/marker
            time.sleep(2)
            if args.workspace:
                m.call("WebDriver:SwitchToFrame",{"id":None})
                shown=m.js("return !document.querySelector('#nx-terminal').hidden")
                if not shown:
                    print("fixture opening shell after workspace initialization",flush=True)
                    m.js("document.querySelector('.nx-terminal-tab').click()")
                m.wait("!document.querySelector('#nx-terminal').hidden")
                m.call("WebDriver:SwitchToFrame",{"id":0})
            type_shell(f"cd /tmp; QA_NEXUS=retained; echo $$ > ~/{marker}; whoami; hostname")
            for attempt in range(50):
                if result.exists():break
                time.sleep(.1)
            if not result.exists() and args.screenshot:
                m.call("WebDriver:SwitchToFrame",{"id":None});data=m.call("WebDriver:TakeScreenshot",{"full":False})["value"]
                args.screenshot.with_suffix(".diagnostic.png").write_bytes(base64.b64decode(data))
            assert result.exists(),"terminal command did not run"
            pid=int(result.read_text().strip())
            procpath=guest/"proc"/str(pid)
            assert procpath.exists()
            print("initial PTY metadata",pid,(procpath/"comm").read_text().strip(),procpath.stat().st_uid,flush=True)
            assert procpath.stat().st_uid==1000
            type_shell(f"(sleep 2; echo done >> ~/{marker}) &")
            print("PASS actual",("Chrome" if args.chrome else "Firefox"),"isolated TLS origins, partitioned cookie, independent Ubuntu PAM denied wrong password, accepted owner, visible Cockpit PTY.",flush=True)
            m.call("WebDriver:SwitchToFrame",{"id":None})
            assert m.js("return sessionStorage.access===arguments[0]",owner)
            m.js("document.querySelector('.nx-terminal-tab').click()" if args.workspace else "document.querySelector('iframe').hidden=true")
            if args.workspace:
                m.wait("document.querySelector('#nx-terminal').inert && getComputedStyle(document.querySelector('iframe')).visibility==='hidden'")
                assert m.js("return document.querySelector('iframe').clientWidth>0 && document.querySelector('iframe').clientHeight>0")
            else:
                m.wait("document.querySelector('iframe').getClientRects().length===0")
            if args.screenshot and args.workspace:
                time.sleep(.4)
                data=m.call("WebDriver:TakeScreenshot",{})["value"]
                args.screenshot.with_name(args.screenshot.stem+"-hidden.png").write_bytes(base64.b64decode(data,validate=True))
            time.sleep(2.5)
            assert result.read_text().splitlines()==[str(pid),"done"]
            m.js("document.querySelector('.nx-terminal-tab').click()" if args.workspace else "document.querySelector('iframe').hidden=false")
            m.call("WebDriver:SwitchToFrame",{"id":0})
            type_shell(f"echo $$:$PWD:$QA_NEXUS >> ~/{marker}; clear; whoami; hostname")
            time.sleep(.7)
            assert result.read_text().splitlines()[-1]==f"{pid}:/tmp:retained"
            result.unlink()
            if args.screenshot:
                # Only this disposable terminal with a synthetic username and host.
                type_shell("clear; whoami; hostname")
                time.sleep(.2)
                m.call("WebDriver:SwitchToFrame",{"id":None});data=m.call("WebDriver:TakeScreenshot",{"full":False})["value"]
                args.screenshot.write_bytes(base64.b64decode(data,validate=True))
            m.call("WebDriver:SwitchToFrame",{"id":None})
            m.js("document.querySelector('.nx-terminal-toolbar button[aria-label=\"Nové okno terminálu\"]').click()" if args.workspace else "document.querySelector('iframe').hidden=true;document.getElementById('open').click()")
            m.wait("document.querySelectorAll('iframe').length===2")
            time.sleep(.8)
            m.call("WebDriver:SwitchToFrame",{"id":1})
            m.wait("document.querySelector('textarea.xterm-helper-textarea')")
            time.sleep(2)
            type_shell(f"echo $$:$PWD > ~/{marker}; clear; pwd; whoami")
            for attempt in range(60):
                if result.exists():break
                time.sleep(.1)
            assert result.exists(),"second terminal did not run"
            pid2,cwd=result.read_text().strip().split(":",1)
            assert int(pid2)!=pid and cwd!="/tmp"
            proc2=guest/"proc"/pid2
            assert proc2.exists()
            print("second PTY metadata",pid2,(proc2/"comm").read_text().strip(),proc2.stat().st_uid,flush=True)
            result.unlink()
            m.call("WebDriver:SwitchToFrame",{"id":None})
            if args.workspace:
                m.wait("Array.from(document.querySelectorAll('#nx-terminal [role=tab]')).every(t=>t.title.length>0)")
                # Rename the active second tab through the normal owner control.
                m.js("""document.querySelector('.nx-terminal-toolbar button[aria-label="Premenovať okno terminálu"]').click();
                    const edit=document.querySelector('.nx-terminal-name');edit.value='Kontrola servera';
                    edit.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));""")
                assert m.js("return document.querySelector('#nx-terminal [aria-selected=true]').title")== "Kontrola servera"
            if args.persistent:
                from terminal_persistent_probe import exercise
                exercise(m,guest,marker,(pid,int(pid2)),type_shell,submit,password,other_owner,BASE,tmp/"counts")
                if args.chrome:m.request("DELETE","")
                return
            if args.screenshot:
                data=m.call("WebDriver:TakeScreenshot",{"full":False})["value"]
                tabs=args.screenshot.with_name(args.screenshot.stem+"-tabs.png")
                tabs.write_bytes(base64.b64decode(data,validate=True))
                if args.chrome and args.workspace:
                    old_bounds=m.request("GET","/window/rect")
                    m.request("POST","/window/rect",{"width":320,"height":800})
                    time.sleep(.5)
                    m.call("WebDriver:SwitchToFrame",{"id":1})
                    print("Narrow terminal content width and toolbar count",m.js("return [innerWidth,document.querySelector('.terminal-group')?.getClientRects().length]"),flush=True)
                    m.call("WebDriver:SwitchToFrame",{"id":None})
                    image=m.call("WebDriver:TakeScreenshot",{})["value"]
                    args.screenshot.with_name(args.screenshot.stem+"-mobile.png").write_bytes(base64.b64decode(image,validate=True))
                    m.request("POST","/window/rect",old_bounds)
            if args.workspace:
                m.js("document.querySelector('#nx-term-tab-1').click()")
                assert m.js("return document.querySelector('#nx-term-tab-1').getAttribute('aria-selected')==='true' && document.querySelector('#nx-term-tab-2').getAttribute('aria-selected')==='false'")
                m.js("document.querySelector('.nx-terminal-toolbar button[aria-label=\"Ukončiť vybrané okno terminálu\"]').click()")
            else:
                m.js("document.getElementById('close').click()")
            m.wait("document.querySelectorAll('iframe').length===1")
            if args.workspace: assert m.js("return !document.querySelector('#nx-term-pane-1') && !!document.querySelector('#nx-term-pane-2')")
            for attempt in range(220):
                if not procpath.exists():break
                time.sleep(.1)
            if procpath.exists():
                print("post-close PTY metadata; second PID alive",proc2.exists(),pid,(procpath/"comm").read_text().strip(),(procpath/"stat").read_text().split(") ",1)[1][:20],flush=True)
            assert not procpath.exists(),"first window shell survived close"
            assert proc2.exists()
            m.call("WebDriver:SwitchToFrame",{"id":0})
            type_shell(f"echo $$ > ~/{marker}")
            time.sleep(.5)
            assert result.read_text().strip()==pid2
            result.unlink()
            m.call("WebDriver:SwitchToFrame",{"id":None})
            previous=m.call("WebDriver:GetWindowHandle",{})["value"]
            second=m.call("WebDriver:NewWindow",{"type":"tab"})["handle"]
            m.call("WebDriver:SwitchToWindow",{"handle":second})
            m.call("WebDriver:Navigate",{"url":BASE+"/qa-seat"})
            m.js("sessionStorage.access=arguments[0];document.getElementById('open').click()",other_owner)
            m.wait("document.querySelector('iframe')")
            time.sleep(.6)
            m.call("WebDriver:SwitchToFrame",{"id":0})
            m.wait("document.querySelector('#login-user-input')?.getClientRects().length")
            # This session belongs to qa-other. The enrolled owner's valid password
            # cannot sign it in as qa-cockpit.
            m.js(submit,USER,password)
            m.wait("document.querySelector('#login-error-message')?.innerText.length>0")
            assert not m.js("return !!document.querySelector('textarea.xterm-helper-textarea')")
            m.call("WebDriver:SwitchToWindow",{"handle":previous})
            m.js("fetch('/browser/logout',{method:'POST',headers:{'X-Nexus-Key':sessionStorage.access}})")
            if args.workspace: assert m.js("return !document.querySelector('#nx-term-pane-1') && !!document.querySelector('#nx-term-pane-2')")
            for attempt in range(220):
                if not proc2.exists():break
                time.sleep(.1)
            assert not proc2.exists(),"shell survived logout"
            time.sleep(.6)
            m.call("WebDriver:SwitchToFrame",{"id":0})
            m.js("location.reload()")
            m.wait("document.body.innerText.trim()==='{}'")
            m.call("WebDriver:SwitchToWindow",{"handle":second})
            m.call("WebDriver:SwitchToFrame",{"id":None})
            m.js("fetch('/browser/logout',{method:'POST',headers:{'X-Nexus-Key':sessionStorage.access}})")
            print("PASS same PID, cwd, variable and background command survived hiding; one PAM created two PTYs, individual close ended only A, logout ended B.",flush=True)
            if args.chrome:m.request("DELETE","")
    finally:
        try:os.killpg(proc.pid,signal.SIGTERM)
        except ProcessLookupError:pass
        try:proc.wait(8)
        except sp.TimeoutExpired:proc.kill();proc.wait()

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--guest-pid",required=True,type=int)
    p.add_argument("--firefox-prefix",required=True,type=Path)
    p.add_argument("--chrome",type=Path,help="Use Chrome for Testing and matching driver; Firefox prefix provides NSS tools")
    p.add_argument("--screenshot",type=Path)
    p.add_argument("--workspace",type=Path,help="Directory containing the integrated distribution UI")
    p.add_argument("--fixture-module",type=Path,default=Path(__file__).with_name("terminal_workspace_fixture.py"))
    p.add_argument("--persistent",action="store_true",help="Require native durable Ubuntu shells and integrated workspace UI")
    p.add_argument("--inside",action="store_true")
    args=p.parse_args()
    if args.persistent and (not args.workspace or not args.chrome):p.error("--persistent requires --workspace and --chrome")
    if not args.inside:
        sys.exit(sp.call(["unshare","--net","--mount","--propagation","private",sys.executable,__file__,*sys.argv[1:],"--inside"]))
    assert os.geteuid()==0
    with tempfile.TemporaryDirectory(dir="/dev/shm") as d:
        folder=Path(d);folder.chmod(0o755)
        test(args,folder)
