# SPDX-License-Identifier: AGPL-3.0-only
"""Personal fixed install, real upload/receipt, pinned SSH exec and Ubuntu sudo."""
import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import secrets
import shlex
import subprocess
import sys
import tempfile
import time
import zipfile

from test_gui_personal_sudo import DIST
from test_ssh_install_stage import package


def prepare(jail,shared,addr):
    if os.fork():
        return
    try:
        while not (shared/"stop").exists():
            for flag,policy in (("free","NOPASSWD"),("personal","PASSWD")):
                if (shared/flag).exists():
                    p=jail/"etc/fixture-policy"
                    p.write_text("Defaults !lecture,timestamp_timeout=0,passwd_tries=1\nnxperson ALL=(root) "+policy+": ALL\n")
                    p.chmod(0o440); p.replace(jail/"etc/sudoers"); (shared/flag).unlink()
            run=jail/"run"
            if (shared/"hold").exists():
                (run/"hold").touch(); (shared/"hold").unlink()
            if (shared/"resume").exists():
                (run/"hold").unlink(missing_ok=True); (shared/"resume").unlink()
            if (shared/"measure").exists():
                count=(run/"install-count").stat().st_size if (run/"install-count").exists() else 0
                (shared/"count").write_text(str(count)); (shared/"measure").unlink()
            time.sleep(.025)
    finally:
        os._exit(0)


def fixture_zip(addr,broken=False):
    with zipfile.ZipFile(io.BytesIO(package())) as source:
        files={name:source.read(name) for name in source.namelist() if name!="SHA256SUMS"}
    body=files["setup-ubuntu.sh"].replace(b"nobody",b"nxperson")
    body=body.replace(b"set -eu",b"set -eu\ntest -c /dev/stdin || test ! -s /dev/stdin\n"
                      b"test -z \"$(cat)\"\nprintf x >> /run/install-count\n"
                      b"while test -e /run/hold; do sleep .1; done")
    files["setup-ubuntu.sh"]=body.replace(b'ln -s "$target"',b'test -L /opt/redimo-nexus/current || ln -s "$target"')
    files["lan_tls_setup.py"]=files["lan_tls_setup.py"].replace(b"192.0.2.1",addr.encode())
    files["SHA256SUMS"]="".join(hashlib.sha256(v).hexdigest()+"  "+k+"\n" for k,v in files.items()).encode()
    if broken:
        files["setup-ubuntu.sh"]+=b"\n"
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,"w") as archive:
        for name,data in files.items():
            archive.writestr(name,data)
    return buf.getvalue()


def windows(sshd):
    import paramiko
    def wslpath(p):
        return subprocess.check_output(["wsl","-d","Ubuntu-24.04","--","wslpath","-u",p.as_posix()],text=True).strip()
    with tempfile.TemporaryDirectory() as work:
        shared=Path(work); password=secrets.token_urlsafe(27)
        guest=subprocess.Popen(["wsl","-d","Ubuntu-24.04","-u","root","--","unshare","--mount","--pid","--fork","--mount-proc",
            "python3","-B",wslpath(Path(__file__).resolve()),"--linux",wslpath(shared),"--sshd",sshd],stdin=subprocess.PIPE)
        guest.stdin.write((password+"\n").encode()); guest.stdin.close()
        def until(predicate):
            limit=time.monotonic()+25
            while not predicate():
                assert time.monotonic()<limit and guest.poll() is None
                time.sleep(.05)
        def control(flag):
            path=shared/flag; path.touch(); until(lambda:not path.exists())
        def measure():
            control("measure")
            return int((shared/"count").read_text())
        try:
            until((shared/"ready").exists)
            addr,port,pub,_=json.loads((shared/"ready").read_text())
            host=paramiko.Ed25519Key(data=base64.b64decode(pub))
            def connect():
                c=paramiko.SSHClient()
                c.get_host_keys().add(f"[{addr}]:{port}",host.get_name(),host)
                c.connect(addr,port,username="nxperson",password=password,look_for_keys=False,allow_agent=False,timeout=8)
                return c
            # This is the exact normal, non-privileged transfer process used by the installer.
            transfer=(DIST/"NexusPersonalSsh.ps1").read_text(encoding="utf-8-sig").split("$transferSource=@'\n",1)[1].split("\n'@",1)[0]
            script=(DIST/"personal_sudo.py").read_text()
            def upload(client,raw):
                sha=hashlib.sha256(raw).hexdigest()
                stdin,stdout,_=client.exec_command(shlex.join(["/usr/bin/python3","-IS","-c",transfer,sha,str(len(raw))]),timeout=15)
                header=stdout.readline().strip().split()
                assert header[0]=="READY"
                stdin.write(raw); stdin.flush()
                assert stdout.readline()=="STORED\n"
                with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                    stage=base64.b64encode(archive.read("ssh_install_stage.py")).decode()
                return header[1],sha,stage,stdin,stdout
            def command(client,target,code=None):
                path,sha,stage,_,_=target
                nonce=secrets.token_hex(16)
                stdin,out,err=client.exec_command(shlex.join(["/usr/bin/python3","-IS","-c",script,
                    "install",nonce,path,sha,"nxperson",stage if code is None else code]),timeout=15)
                return nonce,stdin,out,err
            def event(out,nonce):
                line=out.readline().strip().split()
                assert len(line)==3 and line[0]=="NEXUS-SUDO/1" and line[2]==nonce,line
                return line[1]
            def run(client,target,reply,expected):
                nonce,stdin,out,err=command(client,target)
                if reply is not None:
                    assert event(out,nonce)=="PASSWORD"
                    if reply: stdin.write(password+"\n");stdin.flush()
                    stdin.channel.shutdown_write()
                assert event(out,nonce)==expected
                assert (out.channel.recv_exit_status()==0)==(expected=="DONE")
                assert not err.read()
            def finish(target,receipt=False):
                _,_,_,stdin,out=target
                if receipt: stdin.write(b"RECEIPT\n");stdin.flush()
                stdin.channel.shutdown_write()
                data=out.read()
                assert out.channel.recv_exit_status()==0
                if receipt: assert data==("https://"+addr+":8443/#sha256="+"0"*64+"\n").encode()
                else: assert not data
            raw=fixture_zip(addr)
            with connect() as uploader, connect() as actor:
                control("personal")
                good=upload(uploader,raw)
                _,_,out,_=command(actor,good,base64.b64encode(b"unapproved stage").decode())
                assert not out.read() and out.channel.recv_exit_status()==2
                run(actor,good,False,"DENIED")
                assert measure()==0
                broken=upload(uploader,fixture_zip(addr,True))
                run(actor,broken,True,"ACTION_FAILED")
                finish(broken)
                assert measure()==0
                run(actor,good,True,"DONE")
                assert measure()==1
                control("free")
                run(actor,good,None,"ACTION_FAILED")
                assert measure()==1
                finish(good,True)
                # Independent upload + explicit action; disconnect after setup itself has started.
                slow=upload(uploader,raw)
                control("hold")
                with connect() as interrupted:
                    _,_,lost,_=command(interrupted,slow)
                    until(lambda:measure()==2)
                    interrupted.close()
                run(actor,slow,None,"ACTION_FAILED")
                control("resume")
                # The disconnected caller has no confirmed result and must not auto-submit.
                finish(slow)
                assert measure()==2
        finally:
            (shared/"resume").touch()
            (shared/"stop").touch()
            assert guest.wait(timeout=20)==0
    print("PASS Ubuntu SSH/sudo: rejected stage, cancel, corrupt ZIP, verified install and receipt, "
          "duplicate refused, lost connection after start, no second execution")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--linux",type=Path)
    p.add_argument("--sshd",required=True)
    a=p.parse_args()
    if a.linux:
        from test_personal_ssh_install import linux
        linux(a.linux,a.sshd,None,prepare)
    else:
        windows(a.sshd)
