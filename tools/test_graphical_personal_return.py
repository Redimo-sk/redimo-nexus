# SPDX-License-Identifier: AGPL-3.0-only
"""Actual hidden Windows OpenSSH tests using a new synthetic key, server and TLS peers."""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess as sp
import sys
import tempfile
import time

DIST=Path(__file__).resolve().parents[1]/"foundation"


def sandbox(jail,shared,addr):
    from test_personal_reopen import prepare
    prepare(jail,shared,addr)
    p=jail/"etc/sudoers"
    p.write_text("Defaults !lecture,timestamp_timeout=0\nnxperson ALL=(root) NOPASSWD: ALL\n")
    if os.fork()==0:
        try:
            while not (shared/"stop").exists():
                for signal,tag in (("pay","PASSWD"),("free","NOPASSWD")):
                    if (shared/signal).exists():
                        p.write_text("Defaults !lecture,timestamp_timeout=0\nnxperson ALL=(root) "+tag+": ALL\n")
                        (shared/signal).unlink()
                time.sleep(.025)
        finally: os._exit(0)


def windows(sshd):
    def wslpath(p):
        return sp.check_output(["wsl","-d","Ubuntu-24.04","--","wslpath","-u",p.as_posix()],text=True).strip()
    with tempfile.TemporaryDirectory(prefix="nexus-graphical-return-") as tmp:
        shared=Path(tmp); key=shared/"test-key"
        native=Path(os.environ["SystemRoot"])/"System32/OpenSSH"
        sp.run([native/"ssh-keygen.exe","-q","-t","ed25519","-N","","-f",key],check=True)
        guest=sp.Popen(["wsl","-d","Ubuntu-24.04","-u","root","--","unshare","--mount","--pid","--fork","--mount-proc",
            "python3","-B",wslpath(Path(__file__).resolve()),"--linux",wslpath(shared),"--sshd",sshd],stdin=sp.PIPE)
        secret=secrets.token_urlsafe(27)
        guest.stdin.write((secret+"\n").encode());guest.stdin.close()
        def wait(name):
            end=time.monotonic()+22
            while not (shared/name).exists():
                assert guest.poll() is None and time.monotonic()<end
                time.sleep(.05)
            return (shared/name).read_text()
        try:
            addr,port,pub,_=json.loads(wait("ready")); trust=shared/"public-hosts"
            trust.write_text(f"[{addr}]:{port} ssh-ed25519 {pub}\n")
            config=shared/"config"
            config.write_text(f'Host qa\n HostName {addr}\n Port {port}\n IdentityFile "{key.as_posix()}"\n'
                f' UserKnownHostsFile "{trust.as_posix()}"\n GlobalKnownHostsFile none\n StrictHostKeyChecking yes\n'
                ' BatchMode yes\n IdentityAgent none\n IdentitiesOnly yes\n PasswordAuthentication no\n')
            cmd=["powershell.exe","-NoProfile","-NonInteractive","-File",str(Path(__file__).with_name("test_graphical_return_driver.ps1")),
                 "-Config",str(config)]
            first=wait("first");sp.run(cmd+["-Expected",f"https://{addr}:8443/#sha256={first}"],check=True,timeout=30)
            (shared/"rotate").touch(); second=wait("second");assert first!=second
            flag=shared/"pay";flag.touch()
            end=time.monotonic()+8
            while flag.exists():
                assert time.monotonic()<end
                time.sleep(.03)
            sp.run(cmd+["-SyntheticSudo","-Expected",f"https://{addr}:8443/#sha256={second}"],
                   check=True,timeout=30,input=(secret+"\n").encode())
            flag=shared/"free";flag.touch()
            end=time.monotonic()+8
            while flag.exists():
                assert time.monotonic()<end
                time.sleep(.03)
            sp.run(cmd+["-Issue","-Refused"],check=True,timeout=30) # real CLI without a PAM/logind login
            (shared/"mismatch").touch();wait("bad")
            sp.run(cmd+["-Refused"],check=True,timeout=30)
            trust.write_text("") # no existing host authority for this key
            sp.run(cmd+["-Refused"],check=True,timeout=30)
        finally:
            (shared/"stop").touch(); assert guest.wait(timeout=20)==0
    print("PASS hidden system OpenSSH: current TLS, rotated TLS, rejected stale profile, "
          "untrusted host refused, actual issuer refused without PAM/logind")


if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--linux",type=Path);p.add_argument("--sshd",required=True)
    a=p.parse_args()
    if a.linux:
        from test_personal_ssh_install import linux
        linux(a.linux,a.sshd,None,sandbox,test_public_key=(a.linux/"test-key.pub").read_bytes())
    else:
        windows(a.sshd)
