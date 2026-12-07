#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Isolated Ubuntu PAM: no host passwd/shadow, OS account, service, network or browser session."""
import argparse
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time

parser=argparse.ArgumentParser()
parser.add_argument("--pamtester",default="/usr/bin/pamtester",type=Path)
parser.add_argument("--inside",action="store_true")
args=parser.parse_args()
if not args.inside:
    os.execvp("unshare",["unshare","--mount","--net","--pid","--fork","--mount-proc","--",sys.executable,
                         __file__,"--inside","--pamtester",str(args.pamtester.resolve())])
assert os.geteuid()==0
root=Path(__file__).resolve().parents[1]/"foundation"
def run(*argv,**kwargs):
    return subprocess.run(argv,check=True,**kwargs)
run("mount","--make-rprivate","/")
with tempfile.TemporaryDirectory(prefix="private-owner-pam-") as work:
    # Private upper directories disappear with the mount namespace.
    storage=Path(work)
    pamfiles={name:(Path("/etc/pam.d")/name).read_bytes() for name in ("common-auth","common-account")}
    executable=args.pamtester.read_bytes()
    try:
        for directory in ("/etc","/opt","/run"):
            run("mount","-t","tmpfs","-o","mode=755","tmpfs",directory)
        upper,overlaywork=storage/"upper",storage/"work"
        upper.mkdir(); overlaywork.mkdir()
        run("mount","-t","overlay","overlay","-o",f"lowerdir=/usr/bin,upperdir={upper},workdir={overlaywork}","/usr/bin")
        pkg=Path("/usr/bin/pamtester")
        pkg.write_bytes(executable);pkg.chmod(0o755)
        app=Path("/opt/redimo-nexus/current")
        release=app.parent/"releases"/("a"*64)
        release.mkdir(parents=True)
        app.symlink_to(release)
        for name in ("owner_password.py","redimo-nexus-owner.pam"):
            shutil.copyfile(root/name,app/name)
        pd=Path("/etc/pam.d"); pd.mkdir()
        for name,data in pamfiles.items(): (pd/name).write_bytes(data)
        shutil.copyfile(app/"redimo-nexus-owner.pam",pd/"redimo-nexus-owner")
        Path("/etc/nsswitch.conf").write_text("passwd: files\ngroup: files\nshadow: files\n")
        accounts={"root":0,"nexus-console":21001,"synthetic-owner":21002,"other-person":21003}
        Path("/etc/passwd").write_text("".join(f"{n}:x:{u}:{u}::/nonexistent:/bin/sh\n" for n,u in accounts.items()))
        Path("/etc/group").write_text("".join(f"{n}:x:{u}:\n" for n,u in accounts.items()))
        password=secrets.token_urlsafe(27)
        hashed=run("openssl","passwd","-6","-stdin",input=(password+"\n").encode(),capture_output=True).stdout.strip().decode()
        day=int(time.time()/86400)
        def shadow(lock=False,expired=False,password_expired=False):
            rows=[]
            for n in accounts:
                h=hashed if n in ("synthetic-owner","other-person") else "!"
                if lock and n=="synthetic-owner": h="!"+h
                expiry=str(day-1) if expired and n=="synthetic-owner" else ""
                last=0 if password_expired and n=="synthetic-owner" else day
                rows.append(f"{n}:{h}:{last}:0:99999:7::{expiry}:\n")
            path=Path("/etc/shadow");path.write_text("".join(rows));path.chmod(0o600)
        shadow()
        Path("/run/redimo-nexus-owner-password").mkdir(mode=0o700)
        # The installed owner pins are synthetic and never exposed to the client.
        config=storage/"setup";config.mkdir(mode=0o700)
        (config/"owner").write_text("synthetic-owner\n")
        (config/"vault-bootstrap-owner").write_text("synthetic-owner 21002\n")
        # Replace /var/lib in this namespace only; do not touch the live setup even if absent.
        run("mount","-t","tmpfs","-o","mode=755","tmpfs","/var/lib")
        shutil.copytree(config,"/var/lib/redimo-nexus-setup")
        sys.path.insert(0,str(app))
        import owner_password as broker
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(broker.SOCKET);os.chmod(broker.SOCKET,0o666);server.listen(2)
            def check(name,pw,expected,uid=21001,qa=False):
                reader,writer=os.pipe()
                child=os.fork()
                if child==0:
                    try:
                        os.close(reader);os.setgroups([]);os.setgid(uid);os.setuid(uid)
                        actual=(broker.verify_qa if qa else broker.verify_owner)(name,pw)
                        os.write(writer,repr(actual).encode())
                    finally:
                        os._exit(0)
                os.close(writer)
                conn,_=server.accept()
                with conn:
                    proc=subprocess.Popen(["/usr/bin/python3","-IB",app/"owner_password.py"],stdin=conn,
                        stdout=subprocess.PIPE,stderr=subprocess.PIPE,close_fds=True)
                    out,err=proc.communicate(timeout=14)
                    assert proc.returncode==0 and not out and not err
                result=os.read(reader,200).decode()
                os.close(reader);os.waitpid(child,0)
                assert result==repr(expected),(result,expected)
            import json
            check("other-person",password,("denied",None),qa=True)
            broker.QA_CONFIG.parent.mkdir(mode=0o755)
            broker.QA_CONFIG.write_text(json.dumps({"username":"other-person","uid":21003,
                                            "enrollment":"a044eee8-7f6b-47dc-9531-6f9c2d12d60d"}))
            check("other-person",password,("authenticated",21003),qa=True)
            check("other-person",password+"bad",("denied",None),qa=True)
            check("synthetic-owner",password,("denied",None),qa=True)
            check("other-person",password+"bad",("denied",None),qa=True)
            check("other-person",password,("rate_limited",None),qa=True)
            check("synthetic-owner",password,("authenticated",21002))
            check("synthetic-owner",password+"x",("denied",None))
            check("other-person",password,("denied",None))
            shadow(lock=True);check("synthetic-owner",password,("denied",None))
            shadow(expired=True);check("synthetic-owner",password,("denied",None))
            shadow();check("synthetic-owner",password,("rate_limited",None))
            Path(broker.RATE).unlink()
            shadow(password_expired=True);check("synthetic-owner",password,("denied",None))
            shadow();check("synthetic-owner",password,("authenticated",21002))
            with socket.socket(socket.AF_UNIX) as rejected:
                # The test runner is root; being root is deliberately not the socket peer policy.
                rejected.connect(broker.SOCKET)
                conn,_=server.accept()
                with conn:
                    proc=subprocess.run(["/usr/bin/python3","-IB",app/"owner_password.py"],stdin=conn,
                                        stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True)
                    assert not proc.stdout and not proc.stderr and rejected.recv(24)==b"D\n"
            # Additional Ubuntu authentication/account policy still applies.
            (pd/"common-auth").write_text("auth sufficient pam_permit.so\n")
            # A sufficient pam_permit can terminate the entire stack before later checks.
            # The fixed mandatory local-password check in the outer service must still apply.
            check("synthetic-owner",password+"bad",("denied",None))
            (pd/"common-auth").write_bytes(pamfiles["common-auth"])

            (pd/"common-account").write_text("account requisite pam_deny.so\n")
            check("synthetic-owner",password,("denied",None))
            (pd/"common-account").write_bytes(pamfiles["common-account"])
            (Path("/var/lib/redimo-nexus-setup")/"vault-bootstrap-owner").write_text("synthetic-owner 31002\n")
            check("synthetic-owner",password,("unavailable",None))
        print("PASS Ubuntu PAM socket: bound owner and isolated QA login, wrong password/role, locked and expired account, policy denial, separate throttles and binding mismatch.")
    finally:
        # Temporary overlay backing files stay valid until explicitly detached.
        for directory in ("/usr/bin","/var/lib","/run","/opt","/etc"):
            subprocess.run(["umount",directory],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
