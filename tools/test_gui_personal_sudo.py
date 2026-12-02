# SPDX-License-Identifier: AGPL-3.0-only
"""Actual SSH exec, Ubuntu PAM/sudo, owner socket and MariaDB; synthetic inputs only."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import secrets
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

DIST=Path(__file__).resolve().parents[1]/"foundation"
REV="a"*64


def prepare(jail,shared,addr):
    release=jail/"opt/redimo-nexus/releases"/REV
    release.mkdir(parents=True)
    (jail/"opt/redimo-nexus/current").symlink_to("/opt/redimo-nexus/releases/"+REV)
    shutil.copyfile(DIST/"approve-first-device.py",release/"approve-first-device.py")
    if os.fork()==0:
        choices={"free":"NOPASSWD: ALL","personal":"PASSWD: ALL","forbidden":"NOPASSWD: /usr/bin/true","tty":"PASSWD: ALL","rootpw":"PASSWD: ALL"}
        try:
            while not (shared/"stop").exists():
                for mode,policy in choices.items():
                    flag=shared/mode
                    if flag.exists():
                        candidate=jail/"etc/fixture-sudoers"
                        extra = ","+{"tty":"requiretty","rootpw":"rootpw"}[mode] if mode in ("tty","rootpw") else ""
                        candidate.write_text("Defaults !lecture,timestamp_timeout=0,passwd_tries=1"+extra+"\nnxperson ALL=(root) "+policy+"\n")
                        candidate.chmod(0o440)
                        candidate.replace(jail/"etc/sudoers")
                        flag.unlink()
                if (shared/"count-grants").exists():
                    prefix=Path(sys.argv[sys.argv.index("--prefix")+1])
                    args=[prefix/"bin/mariadb","--no-defaults","--socket="+str(jail/"run/mysqld/mysqld.sock"),
                          "--user=root","--batch","--skip-column-names","nexus","-e","SELECT COUNT(*) FROM browser_first_approval"]
                    total=subprocess.check_output(args,env=dict(os.environ,LD_LIBRARY_PATH=str(prefix/"lib/x86_64-linux-gnu")))
                    (shared/"count").write_bytes(total)
                    (shared/"count-grants").unlink()
                time.sleep(.025)
        finally:
            os._exit(0)


def windows(sshd,prefix):
    import paramiko  # Only the test driver. The production client is Windows OpenSSH.
    def wslpath(p):
        return subprocess.check_output(["wsl","-d","Ubuntu-24.04","--","wslpath","-u",p.as_posix()],text=True).strip()
    with tempfile.TemporaryDirectory() as work:
        shared=Path(work)
        password=secrets.token_urlsafe(27)
        guest=subprocess.Popen(["wsl","-d","Ubuntu-24.04","-u","root","--","unshare","--mount","--pid","--fork","--mount-proc",
            "python3","-B",wslpath(Path(__file__).resolve()),"--linux",wslpath(shared),"--sshd",sshd,"--prefix",prefix],
            stdin=subprocess.PIPE)
        guest.stdin.write((password+"\n").encode())
        guest.stdin.close()
        def until(predicate):
            limit=time.monotonic()+35
            while not predicate():
                assert time.monotonic()<limit and guest.poll() is None
                time.sleep(.05)
        try:
            until((shared/"ready").exists)
            addr,port,pub,(rid,fp)=json.loads((shared/"ready").read_text())
            host=paramiko.Ed25519Key(data=base64.b64decode(pub))
            def policy(mode):
                flag=shared/mode
                flag.touch();until(lambda:not flag.exists())
            def count(expected):
                flag=shared/"count-grants"
                flag.touch();until(lambda:not flag.exists())
                assert int((shared/"count").read_text())==expected
            def check(fingerprint, expected, reply=None):
                nonce=secrets.token_hex(16)
                args=["/usr/bin/python3","-IS","-c",(DIST/"personal_sudo.py").read_text(encoding="utf-8-sig"),
                      "approve",nonce,REV,rid,fingerprint]
                with paramiko.SSHClient() as client:
                    client.get_host_keys().add(f"[{addr}]:{port}",host.get_name(),host)
                    client.connect(addr,port,username="nxperson",password=password,look_for_keys=False,
                                   allow_agent=False,timeout=8)
                    stdin,stdout,stderr=client.exec_command(shlex.join(args),timeout=15,get_pty=False)
                    events=[]
                    while line:=stdout.readline():
                        proto,event,binding=line.strip().split()
                        assert proto=="NEXUS-SUDO/1" and binding==nonce
                        events.append(event)
                        if event=="PASSWORD":
                            assert events==["PASSWORD"] and reply is not None
                            if reply=="drop":
                                client.close()
                                assert expected==["PASSWORD"]
                                return
                            if reply=="yes":
                                stdin.write(password+"\n");stdin.flush()
                            elif reply=="wrong":
                                stdin.write(secrets.token_urlsafe(26)+"\n");stdin.flush()
                            else:
                                assert reply=="cancel"
                            stdin.channel.shutdown_write()
                    assert not stderr.read()
                    assert events==expected,(events,expected)
                    assert (stdout.channel.recv_exit_status()==0)==(events[-1]=="DONE")
            bad=hashlib.sha256(b"synthetic mismatching card").hexdigest()
            policy("personal")
            check(fp,["PASSWORD","DENIED"],"cancel")
            check(fp,["PASSWORD"],"drop")
            check(fp,["PASSWORD","DENIED"],"wrong")
            check(bad,["PASSWORD","ACTION_FAILED"],"yes")
            count(0)
            check(fp,["PASSWORD","DONE"],"yes")
            count(1)
            policy("free")
            check(bad,["ACTION_FAILED"])
            check(fp,["DONE"])
            policy("tty")
            check(fp,["TERMINAL_REQUIRED"])
            policy("rootpw")
            check(fp,["TERMINAL_REQUIRED"])
            policy("forbidden")
            check(fp,["PASSWORD","DENIED"],"yes")
            count(1)
        finally:
            (shared/"stop").touch()
            assert guest.wait(timeout=20)==0
    print("PASS ten SSH exec cases; actual PAM/sudo/owner socket/DB; one exact grant, zero owner decisions")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--linux",type=Path)
    p.add_argument("--sshd",required=True)
    p.add_argument("--prefix",required=True)
    a=p.parse_args()
    if a.linux:
        from test_personal_ssh_install import linux
        linux(a.linux,a.sshd,Path(a.prefix),prepare)
    else:
        windows(a.sshd,a.prefix)
