# SPDX-License-Identifier: AGPL-3.0-only
"""Password-based return to an existing installation. No VM, real account or owner code."""
import argparse
import hashlib
import base64
import ipaddress
import json
import os
from pathlib import Path
import queue
import re
import secrets
import shutil
import socket
import ssl
import subprocess as sp
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

DIST=Path(__file__).resolve().parents[1]/"foundation"


def tls(shared,jail,addr):
    sys.path.insert(0,str(DIST))
    import lan_tls
    assert os.geteuid()==0
    assert os.stat("/proc/self/ns/net").st_ino!=os.stat("/proc/1/ns/net").st_ino
    sp.run(["ip","link","set","lo","up"],check=True)
    sp.run(["ip","addr","add",addr+"/32","dev","lo"],check=True)
    # This namespace is reachable only from the disposable jail's status fixture.
    target=jail/"run/fixture-netns"
    target.touch()
    sp.run(["mount","--bind","/proc/self/ns/net",target],check=True)
    runtime=jail/"run/redimo-nexus-lan";runtime.mkdir()
    lan_tls.RUN=runtime
    config=dict(address=addr,clients=str(ipaddress.ip_network(addr+"/24",strict=False)),mode="temporary")
    config_dir=jail/"etc/redimo-nexus"
    config_dir.mkdir()
    (config_dir/"lan.json").write_text(json.dumps(config))
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            assert self.path=="/browser/status"
            body=b'{"available":true,"transport":"https"}'
            self.send_response(200);self.send_header("Content-Length",str(len(body)));self.end_headers();self.wfile.write(body)
        def log_message(self,*args):pass
    old=None
    for _ in range(2):
        with HTTPServer((addr,8443),Handler) as server:
            ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            with lan_tls.credentials(config) as (cert,key,digest):ctx.load_cert_chain(cert,key)
            server.socket=ctx.wrap_socket(server.socket,server_side=True)
            server.timeout=.1
            receipt={"url":f"https://{addr}:8443/","address":addr,"sha256":digest}
            (runtime/"public.json").write_text(json.dumps(receipt))
            marker="first" if old is None else "second"
            (shared/(marker+".new")).write_text(digest)
            (shared/(marker+".new")).replace(shared/marker)
            while not (shared/"stop").exists():
                if old is None and (shared/"rotate").exists():break
                if old is not None and (shared/"mismatch").exists():
                    (runtime/"public.json").write_text(json.dumps(dict(receipt,sha256=old)))
                    (shared/"bad").touch()
                if (shared/"replace-owner").exists() and not (shared/"owner-changed").exists():
                    (jail/"var/lib/redimo-nexus-setup/owner").write_text("another-owner\n")
                    (shared/"owner-changed").touch()
                server.handle_request()
            if (shared/"stop").exists():return
            old=digest


def prepare(jail,shared,addr):
    release=jail/"opt/redimo-nexus/releases"/("a"*64)
    release.mkdir(parents=True)
    (jail/"opt/redimo-nexus/current").symlink_to("/opt/redimo-nexus/releases/"+release.name)
    owner=jail/"var/lib/redimo-nexus-setup";owner.mkdir(parents=True,mode=0o700)
    (owner/"owner").write_text("nxperson\n")
    for name in ("lan_tls.py","lan_vpn_peer.py","browser_owner.py"):
        shutil.copyfile(DIST/name,release/name)
    shutil.copyfile(DIST/"lan_tls_setup.py",release/"actual_status.py")
    # Only the test status launcher joins the isolated loopback network. The production
    # status implementation itself, its certificate check and HTTP probe are unchanged.
    (release/"lan_tls_setup.py").write_text('import os,runpy\nf=os.open("/run/fixture-netns",os.O_RDONLY);os.setns(f,0);os.close(f)\nrunpy.run_path("/opt/redimo-nexus/current/actual_status.py",run_name="__main__")\n')
    entry=jail/"usr/local/bin/nexus-pripojit";entry.parent.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(DIST/"nexus-pripojit",entry);entry.chmod(0o755)
    sp.Popen(["unshare","--net","python3","-B",__file__,"--tls",str(shared),str(jail),addr])


def win(sshd):
    from winpty import PtyProcess
    def wslpath(path):
        return sp.check_output(["wsl","-d","Ubuntu-24.04","--","wslpath","-u",path.as_posix()],text=True).strip()
    with tempfile.TemporaryDirectory(prefix="nexus return ") as tmp:
        folder=Path(tmp);password=secrets.token_urlsafe(27)
        guest=sp.Popen(["wsl","-d","Ubuntu-24.04","-u","root","--","unshare","--mount","--pid","--fork","--mount-proc",
                        "python3","-B",wslpath(Path(__file__).resolve()),"--linux",wslpath(folder),"--sshd",sshd],stdin=sp.PIPE)
        guest.stdin.write((password+"\n").encode())
        guest.stdin.close()
        def wait(name):
            end=time.monotonic()+20
            while not (folder/name).exists():
                assert guest.poll() is None and time.monotonic()<end,name
                time.sleep(.1)
            return (folder/name).read_text()
        try:
            addr,port,pub,_=json.loads(wait("ready"))
            pin="SHA256:"+base64.b64encode(hashlib.sha256(base64.b64decode(pub)).digest()).decode().rstrip("=")
            cfg=folder/"config"
            cfg.write_text(f"Host qa\n HostName {addr}\n Port {port}\n UserKnownHostsFile none\n GlobalKnownHostsFile none\n IdentityAgent none\n")
            cmd=["powershell.exe","-NoProfile","-File",str(DIST/"Install-NexusSsh.ps1"),"-Server","qa","-Admin","nxperson",
                 "-Owner","nxperson","-Personal","-Reopen","-NoBrowser","-SshConfig",str(cfg),"-HostFingerprint",pin]
            def terminal(command,want,counts):
                proc=PtyProcess.spawn(command,dimensions=(35,180));chunks=queue.Queue()
                def receive():
                    try:
                        while True:chunks.put(proc.read(1024))
                    except EOFError:chunks.put(None)
                threading.Thread(target=receive,daemon=True).start()
                count=[0,0];tail="";observed=False;end=time.monotonic()+40
                try:
                    while True:
                        chunk=chunks.get(timeout=max(.1,end-time.monotonic()))
                        if chunk is None:break
                        tail=re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]","",tail+chunk)[-4096:]
                        assert password not in tail,"Synthetic password echoed"
                        for i,pattern in enumerate((r"nxperson@[^\s]+.s password:\s*$",r"\[sudo\] password for nxperson:\s*$")):
                            if re.search(pattern,tail,re.I):
                                count[i]+=1;tail="";proc.write(password+"\r");break
                        observed|=want in tail
                    assert observed and count==counts,(want,count,tail.replace(password,"[redacted]")[-640:])
                finally:proc.close()
            first=wait("first");terminal(cmd,f"https://{addr}:8443/#sha256={first}",[2,1])
            (folder/"rotate").touch();second=wait("second");assert first!=second
            terminal(cmd,f"https://{addr}:8443/#sha256={second}",[2,1])
            (folder/"mismatch").touch();wait("bad")
            terminal(cmd,"SSH_REOPEN_STATUS",[1,1])
            # This jail lacks an interactive PAM/logind owner session. Exercise the
            # installed, unchanged code issuer's real refusal, without issuing a code.
            terminal(cmd+["-IssueCode"],"SSH_REOPEN_CODE",[1,0])
            (folder/"replace-owner").touch();wait("owner-changed")
            terminal(cmd,"SSH_REOPEN_OWNER",[1,1])
            wrong=cmd.copy();wrong[-1]="SHA256:"+"A"*43
            terminal(wrong,"SSH_PIN_MISMATCH",[0,0])
        finally:
            (folder/"stop").touch();rc=guest.wait(15)
        assert rc==0
        print("PASS existing installation: two different live TLS pins, stale receipt refused, wrong host refused before password, no-PAM code refused")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--sshd");p.add_argument("--linux",type=Path);p.add_argument("--tls",nargs=3)
    a=p.parse_args()
    if a.tls:tls(Path(a.tls[0]),Path(a.tls[1]),a.tls[2])
    elif a.linux:
        from test_personal_ssh_install import linux
        linux(a.linux,a.sshd,None,prepare)
    else:win(a.sshd)
