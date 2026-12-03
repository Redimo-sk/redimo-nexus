# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Windows-only Schannel relay integration. Uses temporary synthetic certs; no provider, VM, real account or browser profile."""
import base64
import datetime
import hashlib
import secrets
import uuid
import json
import mimetypes
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlencode, quote

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
from cryptography.x509.oid import NameOID

root = Path(__file__).resolve().parents[1] / "foundation"


def certificate(tmp, ip):
    private = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Nexus local fixture")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(private.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now-datetime.timedelta(minutes=1))
            .not_valid_after(now+datetime.timedelta(hours=1)).add_extension(x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.ip_address(ip))]), False).sign(private,hashes.SHA256()))
    # Test-only ephemeral key: pass cert/key to a disposable server context, then remove both files.
    keyfile, certfile = tmp/"test.key", tmp/"test.crt"
    try:
        keyfile.write_bytes(private.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
        certfile.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(certfile,keyfile)
        return ctx,cert.fingerprint(hashes.SHA256()).hex()
    finally:
        keyfile.unlink(missing_ok=True)
        certfile.unlink(missing_ok=True)


def test(ip, tmp):
    local = set(socket.gethostbyname_ex(socket.gethostname())[2])
    if ip not in local or not ipaddress.ip_address(ip).is_private:
        raise ValueError("use this PC's own private test-interface IPv4")
    ctx, pin = certificate(tmp, ip)
    state = {"ctx":ctx, "session":"X"*43}
    received = []
    fake_session = "X"*43

    class Target(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def do_GET(self):
            if self.client_address[0] != ip:
                self.send_error(403)
                return
            received.append((self.path,dict(self.headers)))
            data = b'{"ready":true}' if self.path == "/browser/status" else bytes(range(256))
            if self.path == "/": data = b"<h1>Fixture Nexus</h1>"
            if self.path == "/browser/pair": data = ('{"session":"'+state["session"]+'"}').encode()
            if state.get("product"):
                from urllib.parse import urlsplit
                stem=urlsplit(self.path).path
                static_name={"/":"index.html","/start":"START.html"}.get(stem,stem.lstrip("/"))
                is_asset=(Path(static_name).name==static_name and Path(static_name).suffix in
                          (".js",".css",".html",".json",".svg",".png",".webp",".woff2",".mp3",".wav") and (assets/static_name).is_file())
                known={"/state","/setup","/onboarding","/goal","/vault/status","/notifications","/transcribe/status"}
                if is_asset:
                    data=(assets/static_name).read_bytes()
                elif stem in known:
                    if not state.get("accepted") or self.headers.get("X-Nexus-Key")!=state["session"]:
                        self.send_error(403)
                        return
                    record={"id":7,"kind":"chat","name":"Prvý rozhovor","detail":"Synthetic test","parent":None}
                    sample={"/state":{"first":7,"onboarding":True,"mode":"owner-mariadb","kind":[{"code":"chat","label":"Rozhovory"}],
                                      "l0_providers":[{"provider_key":"codex","display_name":"Codex","modes":["subscription"]}],
                                      "item":[record],"message":[],"link":[],"thread_members":[]},
                            "/setup":{"revision":state.get("setuprev",1),"manager_draft":state.get("draft"),"managers_target":None,
                                      "nodes_target":None,"path":None,"ready_providers":[],"provider_states":{},"verified_nodes":1},
                            "/vault/status":{"state":"unknown"},"/goal":{"phase":"direction","revision":1,"text":"Synthetic direction"},
                            "/onboarding":{"ready":False,"providers":{},"attempts":[]},
                            "/notifications":{"items":[],"unread":0},"/transcribe/status":{"available":False,"state":"absent"}}
                    data=json.dumps(sample[stem]).encode()
                elif self.path=="/browser/status":
                    data=json.dumps({"available":True,"transport":"https","ubuntu_login":state.get("login",False)}).encode()
                elif self.path=="/consent":
                    if self.headers.get("X-Nexus-Key")!=state["session"]:
                        self.send_error(403)
                        return
                    data=json.dumps({"accepted":state.get("accepted",False),"version":"test-version","sequence":1,"text":"Synthetic owner consent."}).encode()
                elif self.path=="/browser/logout":
                    data=b'{}'
                elif self.path!="/browser/pair":
                    self.send_error(404)
                    return
            mime="text/javascript" if self.path.endswith(".js") else "application/json" if self.path in ("/browser/status","/consent","/browser/pair","/browser/logout") else "text/html" if self.path=="/" else "application/octet-stream"
            if state.get("product") and is_asset:
                mime={".js":"text/javascript",".woff2":"font/woff2"}.get(Path(static_name).suffix,mimetypes.guess_type(static_name)[0] or "application/octet-stream")
            self.send_response(200)
            self.send_header("Content-Type",mime)
            if self.path == "/binary": self.send_header("Content-Disposition","attachment; filename=fixture.bin")
            self.send_header("Content-Security-Policy","default-src 'none'; connect-src 'self'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self'; media-src 'self'")
            self.send_header("Content-Length",str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
            except (ssl.SSLEOFError, ConnectionResetError, BrokenPipeError):
                # Closing the disposable browser may cancel pending asset requests.
                if not state.get("product") or not is_asset:
                    raise
        def do_POST(self):
            if self.client_address[0] != ip:
                self.send_error(403)
                return
            body=self.rfile.read(int(self.headers["Content-Length"]))
            if self.path == "/browser/login":
                state["login_posts"] = state.get("login_posts", 0) + 1
                supplied = json.loads(body)
                if (not state.get("login") or supplied != {"username":"fixture-owner", "password":state["proof"]}
                        or self.headers.get("Origin") != "https://"+ip+":8443"):
                    self.send_error(401)
                    return
                state["session"] = secrets.token_urlsafe(32)
                data = json.dumps({"session":state["session"]}).encode()
                self.send_response(200)
                self.send_header("Content-Type","application/json")
                self.send_header("Content-Length",str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if state.get("product") and self.path in ("/consent","/setup") and self.headers.get("X-Nexus-Key")==state["session"]:
                saved=json.loads(body)
                if self.path=="/consent":
                    state["accepted"]=saved.get("decision")=="accept"
                elif state.get("accepted") and saved.get("step")=="manager_count":
                    state["draft"]={"target":saved["value"],"providers":[]}
                    state["setuprev"]=2
            if state.get("product") and self.path.startswith("/browser/device/"):
                payload=json.loads(body)
                if self.path.endswith("/request"):
                    spki=base64.urlsafe_b64decode(payload["public_key"]+"==")
                    public=serialization.load_der_public_key(spki)
                    assert isinstance(public.curve,ec.SECP256R1)
                    ident=str(uuid.uuid4())
                    challenge=secrets.token_bytes(32)
                    digest=hashlib.sha256(spki).hexdigest()
                    state["device"]={"id":ident,"fingerprint":digest,"public":public,"challenge":challenge,"approved":False,"polls":0,"signed":0}
                    result={"request_id":ident,"fingerprint":digest,"challenge":base64.urlsafe_b64encode(challenge).rstrip(b"=").decode(),"expires_in":300}
                    code=200
                else:
                    record=state["device"]
                    assert payload["request_id"]==record["id"]
                    if "signature" not in payload:
                        record["polls"]+=1
                        result={"state":"approved" if record["approved"] else "pending"}
                        code=200 if record["approved"] else 202
                    else:
                        assert record["approved"] and not record["signed"]
                        signature=base64.urlsafe_b64decode(payload["signature"]+"==")
                        assert len(signature)==64
                        der=utils.encode_dss_signature(int.from_bytes(signature[:32],"big"),int.from_bytes(signature[32:],"big"))
                        record["public"].verify(der,record["challenge"],ec.ECDSA(hashes.SHA256()))
                        record["signed"]+=1
                        result={"session":state["session"]}
                        code=200
                data=json.dumps(result).encode()
                self.send_response(code)
                self.send_header("Content-Type","application/json")
                self.send_header("Content-Length",str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if state.get("product") and self.path in ("/browser/pair","/consent"):
                received.append((self.path,json.loads(body)))
            self.do_GET()

    class Endpoint(ThreadingHTTPServer):
        def get_request(self):
            raw,addr = super().get_request()
            try: return state["ctx"].wrap_socket(raw,server_side=True),addr
            except BaseException:
                raw.close()
                raise
    endpoint=Endpoint((ip,8443),Target)
    worker=threading.Thread(target=endpoint.serve_forever,daemon=True)
    worker.start()
    try:
        shutil.copyfile(root/"LanBrowserRelay.cs",tmp/"LanBrowserRelay.cs")
        assets = Path(sys.argv[sys.argv.index("--assets-dir")+1]) if "--assets-dir" in sys.argv else root
        for file in assets.iterdir():
            if file.suffix in (".html",".css",".js",".woff2",".svg",".webp",".mp3",".wav") or "banka-v1.json" in file.name:
                shutil.copyfile(file,tmp/file.name)
        if not (tmp/"LAN.html").exists():
            (tmp/"LAN.html").write_text('<html><head></head><body><article id="obsah"><form method="post" action="/connect"><input name="profile"></form></article></body></html>',encoding="utf-8")
        (tmp/"run.ps1").write_text("Add-Type -Path (Join-Path $PSScriptRoot 'LanBrowserRelay.cs')\n"
             "$relay=[NexusLanRelay]::new($PSScriptRoot,0)\n[Console]::WriteLine($relay.Origin)\n"
             "try {$relay.Run()} finally {$relay.Dispose()}\n",encoding="utf-8-sig")
        proc=subprocess.Popen(["powershell.exe","-NoProfile","-File",str(tmp/"run.ps1")],stdout=subprocess.PIPE,text=True)
        try:
            origin = proc.stdout.readline().strip()
            port = int(origin.rsplit(":",1)[1])
            def request(path,method="GET",body=None,headers=None):
                connection=http.client.HTTPConnection("127.0.0.1",port,timeout=8)
                try:
                    connection.request(method,path,body=body,headers=headers or {})
                    reply=connection.getresponse()
                    return reply.status,dict(reply.getheaders()),reply.read()
                finally: connection.close()
            def connect(value, cookie=None):
                headers={"Content-Type":"application/x-www-form-urlencoded","Origin":origin}
                if cookie:headers["Cookie"]=cookie
                return request("/connect","POST",urlencode({"profile":"https://"+ip+":8443/#sha256="+value}),headers)
            assert request("/")[0]==200
            assert connect("f"*64)[0]==502 and not received
            status,headers,_=connect(pin)
            assert status==303,(status,headers)
            assert headers["Location"]=="/" and "HttpOnly" in headers["Set-Cookie"]
            cookie=headers["Set-Cookie"].split(";")[0]
            def supplied(pin_value):
                http_headers={"Cookie":cookie,"Origin":origin,"Content-Type":"application/x-www-form-urlencoded"}
                return request("/_nexus/use-installed","POST",urlencode({"profile":"https://"+ip+":8443/#sha256="+pin_value}),http_headers)
            baseline=len(received)
            assert supplied(pin)[0]==403 and supplied("e"*64)[0]==403
            assert request("/_nexus/use-installed","POST",b"",{"Origin":origin,"Content-Type":"application/x-www-form-urlencoded"})[0]==403
            assert len(received)==baseline
            assert connect(pin,cookie)[0]==409
            assert request("/binary")[0]==404
            hdr={"Cookie":cookie,"Origin":origin}
            assert request("/binary",headers={**hdr,"X-Nexus-Key":"old-session"})[0]==403
            assert request("/browser/pair","POST",b'{"code":"synthetic"}',hdr)[0]==200
            hdr={"Cookie":cookie,"X-Nexus-Key":fake_session,"X-Forwarded-User":"ignored","Origin":origin}
            status,headers,body=request("/binary","POST",b"fixture",hdr)
            assert status==200 and body==bytes(range(256))
            assert "Content-Disposition" in headers and "Content-Security-Policy" in headers
            target=received[-1][1]
            assert target["Origin"]=="https://"+ip+":8443" and target["X-Nexus-Key"]==fake_session
            assert "X-Forwarded-User" not in target and "Cookie" not in target
            assert request("/browser/pair","POST",b"{}",{"Cookie":cookie,"Origin":"http://example.invalid"})[0]==403
            assert request("//wrong.invalid",headers={"Cookie":cookie})[0] in (400,403)
            if "--owner-login" in sys.argv:
                state.update(product=True, login=True, proof=secrets.token_urlsafe(24))
                run_chrome(tmp,origin,ip,pin,None,product=True,login_proof=state["proof"])
                assert state["login_posts"] == 1 and state["accepted"]
                session_header={"X-Nexus-Key":state["session"],"Origin":origin}
                before=len(received)
                assert request("/consent",headers={**session_header,"Cookie":cookie})[0]==403
                assert request("/consent",headers=session_header)[0]==404
                assert len(received)==before
                body=json.dumps({"username":"fixture-owner","password":state["proof"]})
                headers={"Cookie":cookie,"Origin":origin,"Content-Type":"application/json"}
                state["ctx"],_=certificate(tmp,ip)
                assert request("/browser/login","POST",body,headers)[0]==502
                assert state["login_posts"]==1
                state["ctx"],wrong_server_pin=certificate(tmp,"127.0.0.1")
                assert connect(wrong_server_pin)[0]==502
                assert request("/browser/login","POST",body,headers)[0]==502
                assert state["login_posts"]==1 and len(received)==before
                print("PASS Windows Schannel: current seat login and consent; other seat denied before upstream; changed cert and wrong IP SAN received zero login bodies")
                return
            def rotate():
                state["ctx"],new_pin=certificate(tmp,ip)
                state["session"]="Y"*43
                return new_pin
            if "--chrome" in sys.argv:
                run_chrome(tmp,origin,ip,pin,rotate)
                # The Chrome recovery has no effect on a different browser cookie.
                assert request("/binary",headers={"Cookie":cookie})[0]==502
            if "--product" in sys.argv:
                state["product"]=True
                livepin=rotate()
                run_chrome(tmp,origin,ip,livepin,rotate,product=True)
                observed=[(path,h) for path,h in received if path in ("/browser/pair","/consent")]
                assert any(path=="/browser/pair" and h.get("code")=="FFFFFFFFFFFFFFFFFFFFFFFFFF" for path,h in observed)
                assert any(path=="/browser/pair" and h.get("Origin")=="https://"+ip+":8443" for path,h in observed)
                assert any(path=="/consent" and h.get("X-Nexus-Key")==state["session"] for path,h in observed)
                assert any(path=="/consent" and h.get("decision")=="decline" for path,h in observed)
                def approve(ident, fingerprint):
                    record=state["device"]
                    assert not record["signed"] and record["polls"] and not record["approved"]
                    assert (ident,fingerprint)==(record["id"],record["fingerprint"])
                    record["approved"]=True
                # Exercise the real launcher with its ordinary -Profile parameter.
                # Only its browser-opening helper is replaced: report the public URL
                # for the isolated Chrome profile instead of opening the user's Chrome.
                shutil.copyfile(root/"Open-NexusLan.ps1",tmp/"Open-NexusLan.ps1")
                (tmp/"Open-NexusBrowser.ps1").write_text("function Open-NexusPage([string]$Url,[switch]$UseChrome){[Console]::WriteLine($Url)}")
                with socket.socket() as reserve:
                    reserve.bind(("127.0.0.1",0))
                    nativeport=reserve.getsockname()[1]
                native=subprocess.Popen(["powershell.exe","-NoProfile","-File",str(tmp/"Open-NexusLan.ps1"),
                                         "-LocalPort",str(nativeport),"-Profile","https://"+ip+":8443/#sha256="+livepin],
                                         stdout=subprocess.PIPE,text=True)
                try:
                    nativeorigin="http://127.0.0.1:"+str(nativeport)
                    assert native.stdout.readline().strip()==nativeorigin+"/_nexus/installed"
                    initial=len(received)
                    def no_contact():
                        assert len(received)==initial
                    run_chrome(tmp,nativeorigin,ip,livepin,rotate,product=True,approve=approve,no_contact=no_contact)
                finally:
                    native.terminate();native.wait(8);native.stdout.close()
                assert state["device"]["signed"]==1
                state["product"]=False
            assert request("/_nexus/disconnect","POST",b"",{"Cookie":cookie,"Origin":"http://example.invalid"})[0]==403
            assert request("/_nexus/reconnect",headers={"Cookie":cookie})[0]==200
            assert request("/_nexus/local/guide-scene-offline.js",headers={"Cookie":cookie})[0]==200
            assert connect(pin,cookie)[0]==409
            count=len(received)
            state["ctx"],_=certificate(tmp,ip)
            assert request("/binary",headers={"Cookie":cookie})[0]==502 and len(received)==count
            print("PASS Schannel pin + exact IP SAN; changed pin delivered zero HTTP; browser cookies isolated; binary, origin, restricted headers.")
        finally:
            proc.terminate();proc.wait(8);proc.stdout.close()
    finally:
        endpoint.shutdown();worker.join(3);endpoint.server_close()


def run_chrome(tmp, origin, ip, pin, rotate,product=False,approve=None,no_contact=None,login_proof=None):
    import json
    import os
    from urllib.request import urlopen
    import websocket
    chrome=Path(os.environ["ProgramFiles"])/"Google/Chrome/Application/chrome.exe"
    profile=tmp/("device-browser" if approve else "product-browser" if product else "isolated-browser")
    entry=origin+"/"
    if approve:
        entry=origin+"/_nexus/installed#"+quote("https://192.168.241.99:8443/#sha256="+"0"*64,safe="")  # check-public: allow private-ip (untrusted URL fixture)
    proc=subprocess.Popen([str(chrome),"--headless=new","--disable-gpu","--disable-sync","--no-first-run",
                           "--disable-background-networking","--remote-debugging-port=0",
                           "--user-data-dir="+str(profile),entry],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    ws=None
    try:
        devtools=profile/"DevToolsActivePort"
        deadline=time.monotonic()+15
        while not devtools.is_file() and time.monotonic()<deadline: time.sleep(.1)
        port=devtools.read_text().splitlines()[0]
        with urlopen("http://127.0.0.1:"+port+"/json/list",timeout=3) as handle:
            page=next(x for x in json.load(handle) if x["type"]=="page" and x["url"].startswith(origin))
        ws=websocket.create_connection(page["webSocketDebuggerUrl"],suppress_origin=True,timeout=5)
        def evaluate(expression):
            ws.send(json.dumps({"id":1,"method":"Runtime.evaluate","params":{"expression":expression,"returnByValue":True}}))
            while True:
                result=json.loads(ws.recv())
                if result.get("id")==1:return result["result"]["result"].get("value")
        deadline=time.monotonic()+10
        while not evaluate("!!document.querySelector('input[name=profile]')"):
            if time.monotonic()>=deadline:raise AssertionError("Chrome did not display the local connection form")
            time.sleep(.1)
        url="https://"+ip+":8443/#sha256="+pin
        if approve:
            assert evaluate("document.querySelector('input[name=profile]').value")==""
            no_contact()
            ws.send(json.dumps({"id":8,"method":"Page.navigate","params":{"url":origin+"/_nexus/installed?retry"}}))
            while json.loads(ws.recv()).get("id")!=8: pass
            ws.send(json.dumps({"id":9,"method":"Page.navigate","params":{"url":origin+"/_nexus/installed"}}))
            while json.loads(ws.recv()).get("id")!=9: pass
        else:
            evaluate("document.querySelector('input[name=profile]').value="+json.dumps(url)+";document.querySelector('form').requestSubmit()")
        if product:
            def until(expression, value):
                stop=time.monotonic()+12
                while time.monotonic()<stop:
                    if evaluate(expression)==value:return
                    time.sleep(.1)
                raise AssertionError((expression,evaluate("document.querySelector('#pair-status')?.textContent"),evaluate("document.querySelector('#risk-progress')?.textContent"),evaluate("document.querySelector('#content')?.innerText.slice(0,350)")))
            if login_proof:
                until("document.querySelector('#ubuntu-login-form')?.hidden",False)
                evaluate("const f=document.querySelector('#ubuntu-login-form');f.elements.username.value='fixture-owner';"
                         "f.elements.password.value="+json.dumps(login_proof)+";f.requestSubmit()")
                until("document.querySelector('#risk-text')?.innerText","Synthetic owner consent.")
                assert evaluate("document.querySelector('#ubuntu-login-form').elements.password.value")== ""
                evaluate("document.querySelector('#risk-accept').click()")
                until("document.body.hasAttribute('data-risk-pending')",False)
                until("!!document.querySelector('select[name=manager_count]')",True)
                return
            until("document.querySelector('#browser-pair-form')?.hidden",False)
            if approve:
                until("document.querySelector('#device-pair dl')?.hidden",False)
                time.sleep(2.4)
                evaluate("crypto.subtle.generateKey({name:'ECDSA',namedCurve:'P-256'},false,['sign','verify']).then(k=>document.body.dataset.testPrivateExport=String(k.privateKey.extractable))")
                until("document.body.dataset.testPrivateExport","false")
                assert evaluate("sessionStorage.getItem('access')") is None
                assert not evaluate("document.querySelector('#risk-text')?.textContent")
                rid=evaluate("document.querySelector('[data-request]').textContent")
                fp=evaluate("document.querySelector('[data-fingerprint]').textContent")
                # The isolated browser captures only this explicit copy; leave the Windows clipboard untouched.
                evaluate("Object.defineProperty(navigator,'clipboard',{value:{writeText:async text=>{window.testCard=text;}}});"
                         "[...document.querySelectorAll('#device-pair button')].find(e=>e.textContent.includes('verejn')).click()")
                until("window.testCard","NEXUS-CARD/1 "+rid+" "+fp)
                approve(rid,fp)
            else:
                evaluate("document.querySelector('#browser-pair-form input').value='ffffffffffffffffffffffffff';document.querySelector('#browser-pair-form').requestSubmit()")
            until("document.querySelector('#risk-text')?.innerText","Synthetic owner consent.")
            assert evaluate("document.querySelector('#risk-actions').hidden")==False
            if approve:
                if "--wizard" in sys.argv:
                    evaluate("document.querySelector('#risk-accept').click()")
                    until("!!document.querySelector('select[name=manager_count]')",True)
                    until("document.body.hasAttribute('data-risk-pending')",False)
                    assert evaluate("location.pathname")=="/"
                    evaluate("document.querySelector('select[name=manager_count]').value='1';[...document.querySelectorAll('button')].find(b=>b.textContent==='Nastaviť manažérov').click()")
                    until("!!document.querySelector('select[name=manager_provider]')",True)
                    print("PASS accepted risk -> live first wizard count -> saved manager selection")
                    failed_resources = evaluate("performance.getEntriesByType('resource').filter(r=>r.responseStatus>=400).map(r=>[new URL(r.name).pathname,r.responseStatus])")
                    assert not failed_resources, failed_resources
                    evaluate("document.querySelector('a[href=\"/start\"]').click()")
                    until("location.pathname","/start")
                    until("!!document.querySelector('[data-guide-workspace]')",True)
                    evaluate("document.querySelector('[data-guide-workspace]').click()")
                    until("!!document.querySelector('select[name=manager_provider]')",True)
                    assert evaluate("location.pathname")=="/"
                    print("PASS guide -> same tab, same confirmed manager slot and owner session")
                print("PASS approved device pairing via P-256 signature and personal consent screen.")
                return
            evaluate("document.querySelector('#risk-decline').click()")
            until("sessionStorage.getItem('access')",None)
            print("PASS real app.js browser form POST, authenticated risk-screen.js consent read and explicit synthetic decline")
            return
        deadline=time.monotonic()+10
        while time.monotonic()<deadline:
            if evaluate("document.querySelector('h1')?.textContent")=="Fixture Nexus":break
            time.sleep(.1)
        else: raise AssertionError(("Chrome did not reach verified origin",evaluate("location.pathname"),evaluate("document.body.innerText.slice(0,200)")))
        assert evaluate("location.href")==origin+"/" and evaluate("document.cookie")==""
        def wait_element(selector):
            until=time.monotonic()+12
            while not evaluate("!!document.querySelector("+json.dumps(selector)+")"):
                if time.monotonic()>until:raise AssertionError(("missing element",selector,evaluate("document.body.innerText.slice(0,100)")))
                time.sleep(.15)
        def pair():
            expression="fetch('/browser/pair',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'}).then(r=>document.body.dataset.paired=r.status)"
            evaluate(expression)
            wait_element("body[data-paired='200']")
        pair()
        new_pin=rotate()
        evaluate("location.reload()")
        wait_element("form[action='/_nexus/disconnect']")
        assert evaluate("document.querySelector('redimo-optics')!==null") if "--assets-dir" in sys.argv else True
        evaluate("document.querySelector('form').requestSubmit()")
        wait_element("input[name=profile]")
        if "--assets-dir" in sys.argv:
            wait_element("redimo-optics[data-guide-scene=ready]")
            assert evaluate("performance.getEntriesByType('resource').filter(r=>r.responseStatus>=400).map(r=>r.name.split('/').pop()).join()")==""
        if "--manual-retry" in sys.argv:
            evaluate("document.querySelector('#lan-entry > summary').click()")
            evaluate("document.querySelector('input[name=profile]').value="+json.dumps("https://"+ip+":8443/#sha256="+pin)+";document.querySelector('form button').click()")
            wait_element("#lan-entry[open]")
            assert evaluate("document.querySelector('[role=alert]').textContent.includes('odtlačok')")
            assert evaluate("document.querySelector('#lan-profile').value")=="" and evaluate("document.cookie")==""
        evaluate("document.querySelector('input[name=profile]').value="+json.dumps("https://"+ip+":8443/#sha256="+new_pin)+";document.querySelector('form').requestSubmit()")
        wait_element("h1")
        until=time.monotonic()+8
        while evaluate("document.querySelector('h1')?.textContent")!="Fixture Nexus":
            if time.monotonic()>until:raise AssertionError("Reconnection did not reach new pinned server")
            time.sleep(.1)
        evaluate("fetch('/binary',{headers:{'X-Nexus-Key':'"+"X"*43+"'}}).then(r=>document.body.dataset.old=r.status)")
        wait_element("body[data-old='403']")
        pair()
        print("PASS certificate rotation in original Chrome tab; explicit forget, new pin, new pairing.")
        print("PASS isolated Chrome form -> pinned Schannel /browser/status -> 303 -> remote fixture; cookie hidden.")
    finally:
        if ws is not None:
            try: ws.send('{"id":2,"method":"Browser.close"}');ws.close()
            except OSError: pass
        try:proc.wait(5)
        except subprocess.TimeoutExpired:proc.terminate();proc.wait(5)


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as directory:
        test(sys.argv[1],Path(directory))
