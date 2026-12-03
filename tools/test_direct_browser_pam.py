# SPDX-License-Identifier: AGPL-3.0-only
"""Separate disposable Firefox trust/profile and real Ubuntu PAM + MariaDB scenario."""
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess as sp
import time
import uuid


def prepare_tls(tmp, conf, ip, driver):
    def openssl(*args):
        sp.run(["openssl",*args],cwd=tmp,check=True,stdout=sp.DEVNULL,stderr=sp.DEVNULL)
    openssl("req","-new","-x509","-newkey","ec","-pkeyopt","ec_paramgen_curve:P-256","-nodes",
            "-days","1","-subj","/CN=Synthetic Nexus QA CA","-addext","basicConstraints=critical,CA:TRUE",
            "-addext","keyUsage=critical,keyCertSign","-keyout","ca.key","-out","ca.pem")
    openssl("req","-new","-newkey","ec","-pkeyopt","ec_paramgen_curve:P-256","-nodes","-subj","/CN="+ip,
            "-keyout","tls.key","-out","tls.csr")
    (tmp/"leaf.ext").write_text(f"subjectAltName=IP:{ip}\nextendedKeyUsage=serverAuth\nbasicConstraints=critical,CA:FALSE\n")
    openssl("x509","-req","-in","tls.csr","-CA","ca.pem","-CAkey","ca.key","-CAcreateserial",
            "-days","1","-extfile","leaf.ext","-out","leaf.pem")
    (tmp/"ca.key").unlink()
    os.chown(tmp/"tls.key",21001,21005)
    chain=(tmp/"leaf.pem").read_bytes()
    name="lan-"+hashlib.sha256(chain).hexdigest()+".pem"
    (conf/name).write_bytes(chain)
    reference=f"bao:{uuid.uuid4()}:nexus-console:tls:server:{uuid.uuid4()}"
    (conf/"lan.json").write_text(json.dumps(dict(mode="vault",address=ip,clients=ip+"/32",chain=name,key_ref=reference)))
    # Only the certificate provisioning adapter is replaced. TLS negotiation,
    # hostname, owner password worker, PAM policy, SQL, consent and UI remain real.
    driver.write_text(driver.read_text().replace("import browser_owner",
        "import local_vault\ndef fixture_lease(value):\n"
        f"    assert value == {reference!r}\n    return Path('/run/fixture/tls.key').read_text()\n"
        "local_vault.read_lease=fixture_lease\nimport browser_owner"))

    # Stall only delivery timing. The production handler still serves the bytes
    # and enforces auth, TLS and consent. Count methods/paths without bodies.
    watch=tmp/"http-observe"
    watch.mkdir();os.chown(watch,21001,21005)
    driver.write_text(driver.read_text().replace("import browser_owner", """
import lan_tls,time
real_make_server=lan_tls.make_server
def observed_server(handler,*args):
    class Observed(handler):
        def do_GET(self):
            if self.path in ("/app.js","/browser/status"):
                stage="script" if self.path=="/app.js" else "status"
                folder=Path("/run/fixture/http-observe")
                (folder/(stage+"-started")).touch()
                for _ in range(600):
                    if (folder/(stage+"-release")).exists():break
                    time.sleep(.05)
            return super().do_GET()
        def do_POST(self):
            if self.path in ("/browser/login","/browser/pair","/browser/device/request","/browser/device/claim","/consent"):
                with Path("/run/fixture/http-observe/posts").open("a") as out:
                    print(self.path,file=out)
            return super().do_POST()
    return real_make_server(Observed,*args)
lan_tls.make_server=observed_server
import browser_owner"""))


class Marionette:
    def __init__(self,sock):
        self.sock=sock
        self.reader=sock.makefile("rb")
        self.sequence=0
        assert self.read()["marionetteProtocol"]==3

    def read(self):
        digits=bytearray()
        while True:
            char=self.reader.read(1)
            if char==b":":break
            if not char.isdigit() or len(digits)>9:raise ValueError("Invalid browser response")
            digits.extend(char)
        return json.loads(self.reader.read(int(digits)))

    def call(self,op,params):
        self.sequence+=1
        data=json.dumps([0,self.sequence,op,params]).encode()
        self.sock.sendall(str(len(data)).encode()+b":"+data)
        packet=self.read()
        assert packet[:2]==[1,self.sequence]
        if packet[2]:raise RuntimeError("Firefox "+op+": "+packet[2]["error"])
        return packet[3]

    def js(self,script,*values):
        return self.call("WebDriver:ExecuteScript",{"script":script,"args":list(values),"newSandbox":True})["value"]

    def wait(self,condition):
        deadline=time.monotonic()+25
        while time.monotonic()<deadline:
            if self.js("return Boolean("+condition+")"):return
            time.sleep(.10)
        raise TimeoutError("Expected browser state: "+condition)


def exercise(prefix,tmp,ip,password,count):
    browser=prefix/"lib/firefox/firefox"
    certutil=prefix/"bin/certutil"
    home=tmp/"browser-home";home.mkdir(mode=0o700);os.chown(home,21003,21003)
    common=dict(user=21003,group=21003,extra_groups=())
    base=dict(HOME=str(home),PATH=os.defpath,LANG="C.UTF-8",TMPDIR=str(home))
    for trusted in (False,True):
        profile=home/("trusted" if trusted else "untrusted")
        profile.mkdir(mode=0o700);os.chown(profile,21003,21003)
        env=dict(base,LD_LIBRARY_PATH=str(prefix/"lib/x86_64-linux-gnu"))
        if trusted:
            for argv in (["-N","--empty-password"],["-A","-n","ephemeral fixture CA","-t","C,,","-i",str(tmp/"ca.pem")]):
                sp.run([certutil,"-d","sql:"+str(profile),*argv],env=env,check=True,**common)
        prefs={"marionette.port":2828,"signon.rememberSignons":False,"browser.shell.checkDefaultBrowser":False,
               "browser.startup.homepage_override.mstone":"ignore","datareporting.healthreport.uploadEnabled":False}
        (profile/"user.js").write_text("".join(f"user_pref({json.dumps(k)}, {json.dumps(v)});\n" for k,v in prefs.items()))
        env.update(LD_LIBRARY_PATH=str(browser.parent)+":"+env["LD_LIBRARY_PATH"],MOZ_HEADLESS="1")
        proc=sp.Popen([browser,"--headless","--no-remote","--profile",profile,"--marionette","about:blank"],
                      env=env,stdout=sp.DEVNULL,stderr=sp.DEVNULL,**common)
        try:
            for _ in range(180):
                if proc.poll() is not None:raise RuntimeError("Firefox startup exit "+str(proc.returncode))
                try:
                    sock=socket.create_connection(("127.0.0.1",2828),timeout=.5);break
                except OSError:time.sleep(.1)
            else:raise TimeoutError("Firefox control socket")
            with sock:
                sock.settimeout(35)
                m=Marionette(sock)
                m.call("WebDriver:NewSession",{"capabilities":{"alwaysMatch":{"acceptInsecureCerts":False,"pageLoadStrategy":"none" if trusted else "normal"}}})
                try:m.call("WebDriver:Navigate",{"url":"https://"+ip+":8443/"})
                except RuntimeError as err:
                    if trusted or "insecure certificate" not in str(err):raise
                    continue
                assert trusted, "Untrusted CA unexpectedly accepted"
                doc="document.querySelector"
                watch=tmp/"http-observe"
                public=f"{doc}('#public-risk')"
                visible="e=>!!(e && e.getClientRects().length)"
                m.wait(f"({visible})({public}) && {public}.innerText.length>60")
                assert not m.js("return !!document.querySelector('#ubuntu-login-form input[type=password]')?.getClientRects().length")
                monitor="""const visible=()=>!!document.querySelector('#ubuntu-login-form input[type=password]')?.getClientRects().length;
                document.documentElement.dataset.qaFlash=String(visible());
                function check(){if(visible() && document.documentElement.dataset.qaFlash!=='true')document.documentElement.dataset.qaFlash='true';}
                new MutationObserver(check).observe(document.documentElement,{attributes:true,subtree:true,childList:true});
                (function frame(){check();requestAnimationFrame(frame)})()"""
                m.js(monitor)
                (watch/"script-release").touch()
                m.wait(f"{doc}('#public-risk-exit')?.disabled===false")
                assert m.js("return document.documentElement.dataset.qaFlash")=="false"
                m.js("document.querySelector('#public-risk-exit').click()")
                m.wait("document.body.innerText.includes('Odišiel si bez súhlasu')")
                assert not (watch/"posts").exists() and not (watch/"status-started").exists()
                assert count("SELECT COUNT(*) FROM risk_owner_decision")==b"0"
                m.call("WebDriver:Refresh",{})
                m.wait(f"{doc}('#public-risk-next')?.disabled===false")
                m.js(monitor)
                m.js("document.querySelector('#public-risk-next').click()")
                for _ in range(60):
                    if (watch/"status-started").exists():break
                    time.sleep(.05)
                assert (watch/"status-started").exists()
                time.sleep(1)
                assert m.js("return document.documentElement.dataset.qaFlash")=="false"
                assert not (watch/"posts").exists()
                (watch/"status-release").touch()
                m.wait(f"{doc}('#ubuntu-login-form')?.hidden===false")
                submit="const f=document.querySelector('#ubuntu-login-form');f.elements.username.value='synthetic-owner';f.elements.password.value=arguments[0];f.requestSubmit()"
                m.js(submit,password+"x")
                m.wait(f"{doc}('#pair-status')?.textContent.includes('Prihlásenie sa nepodarilo')")
                assert count("SELECT COUNT(*) FROM risk_owner_decision")==b"0"
                m.js(submit,password)
                m.wait(f"{doc}('#risk-actions')?.hidden===false && {doc}('#risk-text')?.innerText.length>0")
                assert count("SELECT COUNT(*) FROM risk_owner_decision")==b"0"
                m.js("document.querySelector('#risk-accept').click()")
                m.wait(f"{doc}('select[name=manager_count]')?.getClientRects().length > 0")
                assert count("SELECT COUNT(*) FROM risk_owner_decision")==b"1"
                assert count("SELECT COUNT(*) FROM browser_first_approval")==b"0"
                assert (watch/"posts").read_text().splitlines()==["/browser/login","/browser/login","/consent"]
                m.js("document.documentElement.dataset.qaOldDocument='yes'")
                m.call("WebDriver:Refresh",{})
                m.wait("document.documentElement.dataset.qaOldDocument!=='yes'")
                m.wait(f"{doc}('select[name=manager_count]')?.getClientRects().length > 0")
                assert (watch/"posts").read_text().splitlines()==["/browser/login","/browser/login","/consent"]
                assert count("SELECT COUNT(*) FROM risk_owner_decision")==b"1"
                assert m.js("return window.isSecureContext && location.protocol==='https:'")
        finally:
            proc.terminate()
            try:proc.wait(8)
            except sp.TimeoutExpired:proc.kill();proc.wait()
    print("PASS untrusted CA refused; public warning before login, exit with zero credential/consent POSTs, delayed status without a visible password field, real wrong/correct Ubuntu PAM password, personal consent 0 -> 1, visible manager setup and same-tab reload with no additional login or consent.")
