# SPDX-License-Identifier: AGPL-3.0-only
"""Windows OpenSSH password + actual Ubuntu sudo against a disposable chroot."""
import argparse
import base64
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import queue
import re
import secrets
import socket
import subprocess as sp
import sys
import tempfile
import threading
import time
import zipfile


def run(*args):
    sp.run(args, check=True)


def bind(src, target, readonly=False):
    target = Path(target)
    if Path(src).is_dir():
        target.mkdir(parents=True, exist_ok=True)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.touch(exist_ok=True)
    run("mount", "--bind", src, target)
    if readonly:
        run("mount", "-o", "remount,bind,ro", target)


def cancelled_transfers(jail):
    # Exercise exactly the receiver sent via non-PTY OpenSSH, under the same uid.
    powershell=(Path(__file__).resolve().parents[1]/"foundation/NexusPersonalSsh.ps1").read_text(encoding="utf-8-sig")
    source=powershell.split("$transferSource=@'\n",1)[1].split("\n'@",1)[0]
    body=b"synthetic release bytes"
    digest=hashlib.sha256(body).hexdigest()
    for case in ("partial","hash","eof","forged"):
        with sp.Popen(["chroot","--userspec=61522:61522",jail,"/usr/bin/python3","-I","-c",source,
                       digest,str(len(body))],stdin=sp.PIPE,stdout=sp.PIPE) as proc:
            mark,remote=proc.stdout.readline().decode().strip().split(" ")
            assert mark=="READY" and re.fullmatch(r"/tmp/redimo-nexus-ssh\.[A-Za-z0-9]{10}",remote)
            folder=jail/remote.lstrip("/")
            assert folder.stat().st_uid==61522 and folder.stat().st_mode & 0o777==0o700
            data=body[:4] if case=="partial" else bytes(len(body)) if case=="hash" else body
            proc.stdin.write(data);proc.stdin.flush()
            if case in ("eof","forged"):
                assert proc.stdout.readline()==b"STORED\n" and (folder/"bundle.zip").read_bytes()==body
            if case=="forged":
                profile=folder/"public-profile"
                profile.write_bytes(b"https://127.0.0.1:8443/\n")
                os.chown(profile,61522,61522);profile.chmod(0o444)
                proc.stdin.write(b"RECEIPT\n")
            proc.stdin.close()
            assert proc.stdout.read()==b"" and proc.wait(5)==(0 if case=="eof" else 1)
            assert not folder.exists()


def linux(shared, sshd, db_prefix, prepare=None, test_public_key=None):
    import crypt
    assert os.geteuid() == 0 and os.getpid() == 1
    run("mount", "--make-rprivate", "/")
    run("mount", "-t", "tmpfs", "-o", "mode=755", "tmpfs", "/run")
    run("mount", "-t", "devpts", "-o", "newinstance,mode=620,ptmxmode=666,gid=5", "devpts", "/dev/pts")
    base = Path("/run/personal")
    base.mkdir()
    Path("/run/sshd").mkdir()
    jail = base/"jail"
    jail.mkdir()
    for name in ("bin", "lib", "lib64", "libexec", "sbin"):
        bind("/usr/"+name, jail/("usr/"+name), True)
        if name != "libexec":
            (jail/name).symlink_to("usr/"+name)
    for name in ("tmp", "var/tmp", "opt", "run", "etc/pam.d", "etc/security", "home/nxperson"):
        (jail/name).mkdir(parents=True, exist_ok=True)
    for name in ("tmp", "var/tmp"):
        (jail/name).chmod(0o1777)
    os.chown(jail/"home/nxperson", 61522, 61522)
    for name in ("null", "tty", "urandom", "pts"):
        bind("/dev/"+name, jail/("dev/"+name))
    (jail/"dev/ptmx").symlink_to("pts/ptmx")
    bind("/proc", jail/"proc", True)
    account_rows = "root:x:0:0::/root:/bin/sh\nsshd:x:61521:65534::/run/sshd:/usr/sbin/nologin\nnxperson:x:61522:61522::/home/nxperson:/bin/sh\n"
    if db_prefix:
        account_rows +="nexus-console:x:61523:61523::/nonexistent:/usr/sbin/nologin\n"
    group = "root:x:0:\nnxperson:x:61522:\ntty:x:5:\n"
    password_hash = crypt.crypt(sys.stdin.readline().rstrip("\n"), crypt.mksalt(crypt.METHOD_SHA512))
    for name, value in (("passwd", account_rows), ("group", group), ("shadow", "root:!:19000:0:99999:7:::\nnxperson:"+password_hash+":19000:0:99999:7:::\n")):
        (jail/"etc"/name).write_text(value)
        if name == "shadow":
            (jail/"etc"/name).chmod(0o600)
        bind(jail/"etc"/name, "/etc/"+name, True)
    (jail/"etc/nsswitch.conf").write_text("passwd: files\ngroup: files\nshadow: files\nhosts: files\n")
    (jail/"etc/hosts").write_text("127.0.0.1 localhost "+socket.gethostname()+"\n")
    (jail/"etc/sudoers").write_text("Defaults timestamp_timeout=0\nnxperson ALL=(root) PASSWD: ALL\n")
    (jail/"etc/sudoers").chmod(0o440)
    (jail/"etc/pam.d/sudo").write_text("auth required pam_unix.so\naccount required pam_permit.so\nsession required pam_permit.so\n")
    cancelled_transfers(jail)
    run("ssh-keygen","-q","-t","ed25519","-N","","-f",base/"host")
    route=json.loads(sp.check_output(["ip","-4","-j","route","show","default"]))[0]
    addr=json.loads(sp.check_output(["ip","-4","-j","addr","show","dev",route["dev"]]))[0]["addr_info"][0]["local"]
    if prepare:prepare(jail,shared,addr)
    with socket.socket() as test:
        test.bind((addr,0))
        port=test.getsockname()[1]
    (base/"config").write_text(f"""Port {port}
ListenAddress {addr}
HostKey {base}/host
AllowUsers nxperson@{route["gateway"]}
PasswordAuthentication yes
AuthenticationMethods password
KbdInteractiveAuthentication no
UsePAM no
PermitRootLogin no
PubkeyAuthentication no
DisableForwarding yes
PermitTTY yes
ChrootDirectory {jail}
Subsystem sftp internal-sftp
""")
    if test_public_key is not None:
        # Optional synthetic public identity for unattended native SSH GUI regressions.
        key=base/"test-client.pub"
        key.write_bytes(test_public_key)
        path=base/"config"
        content=path.read_text().replace("AuthenticationMethods password","AuthenticationMethods publickey")
        path.write_text(content.replace("PubkeyAuthentication no","PubkeyAuthentication yes\nAuthorizedKeysFile "+str(key)))
    from personal_card_fixture import grant_backend
    backend=grant_backend(jail,db_prefix) if db_prefix else contextlib.nullcontext(None)
    with backend as card, sp.Popen([sshd,"-D","-e","-f",base/"config"],stderr=sp.DEVNULL,
                  env={**os.environ,"LD_LIBRARY_PATH":str(Path(sshd).parents[1]/"lib/x86_64-linux-gnu")}) as child:
        try:
            time.sleep(.2)
            assert child.poll() is None
            pub=(base/"host.pub").read_text().split()[1]
            (shared/"ready.tmp").write_text(json.dumps([addr,port,pub,card]))
            (shared/"ready.tmp").replace(shared/"ready")
            for _ in range(1200):
                if (shared/"stop").exists():break
                time.sleep(.1)
            assert (jail/"opt/redimo-nexus/current").is_symlink()
            assert not list((jail/"tmp").glob("redimo-nexus-ssh.*"))
        finally:
            child.terminate()


def win(sshd, db_prefix, graphical=None):
    from winpty import PtyProcess
    from test_ssh_install_stage import package
    dist=Path(__file__).resolve().parents[1]/"foundation"
    def wslpath(path):
        return sp.check_output(["wsl","-d","Ubuntu-24.04","--","wslpath","-u",path.as_posix()],text=True).strip()
    with tempfile.TemporaryDirectory(prefix="nexus personal ") as tmp:
        shared=Path(tmp)
        password=secrets.token_urlsafe(27)
        guest=sp.Popen(["wsl","-d","Ubuntu-24.04","-u","root","--","unshare","--mount","--pid","--fork","--mount-proc",
                        "python3","-B",wslpath(Path(__file__).resolve()),"--linux",wslpath(shared),"--sshd",sshd]+(["--db-prefix",db_prefix] if db_prefix else []),
                       stdin=sp.PIPE)
        guest.stdin.write((password+"\n").encode())
        guest.stdin.close()
        try:
            for _ in range(600):
                if (shared/"ready").exists():break
                assert guest.poll() is None
                time.sleep(.1)
            addr,port,pub,card=json.loads((shared/"ready").read_text())
            fp="SHA256:"+base64.b64encode(hashlib.sha256(base64.b64decode(pub)).digest()).decode().rstrip("=")
            cfg=shared/"config"
            cfg.write_text(f"Host qa\n HostName {addr}\n Port {port}\n UserKnownHostsFile none\n GlobalKnownHostsFile none\n IdentityAgent none\n")
            with zipfile.ZipFile(io.BytesIO(package())) as source:
                files={n:source.read(n) for n in source.namelist() if n!="SHA256SUMS"}
            files["setup-ubuntu.sh"]=files["setup-ubuntu.sh"].replace(b"nobody",b"nxperson")
            files["lan_tls_setup.py"]=files["lan_tls_setup.py"].replace(b"192.0.2.1",addr.encode("ascii"))
            if graphical:files["personal_sudo.py"]=(dist/"personal_sudo.py").read_bytes()
            if db_prefix:files["approve-first-device.py"]=(dist/"approve-first-device.py").read_bytes()
            files["ubuntu_cpu.py"]=(dist/"ubuntu_cpu.py").read_bytes()
            files["SHA256SUMS"]="".join(hashlib.sha256(v).hexdigest()+"  "+k+"\n" for k,v in files.items()).encode()
            archive=shared/"fixture.zip"
            with zipfile.ZipFile(archive,"w") as bundle:
                for name,body in files.items():bundle.writestr(name,body)
            cmd=["powershell.exe","-NoProfile","-File",str(dist/"Install-NexusSsh.ps1"),"-Server","qa","-Admin","nxperson",
                 "-Owner","nxperson","-Archive",str(archive),"-Sha256",hashlib.sha256(archive.read_bytes()).hexdigest(),
                 "-SshConfig",str(cfg),"-HostFingerprint",fp,"-Personal","-NoBrowser"]
            def terminal(command,expected,ssh_count,sudo_count=1):
                proc=PtyProcess.spawn(command,dimensions=(35,180))
                chunks=queue.Queue()
                def reader():
                    try:
                        while True:chunks.put(proc.read(1024))
                    except EOFError:chunks.put(None)
                threading.Thread(target=reader,daemon=True).start()
                tail=""
                prompts={"ssh":0,"sudo":0}
                done=time.monotonic()+80
                public_result=False
                try:
                    while time.monotonic()<done:
                        chunk=chunks.get(timeout=max(.1,done-time.monotonic()))
                        if chunk is None:break
                        tail=re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]","",tail+chunk)[-4000:]
                        assert password not in tail,"Synthetic credential echoed"
                        if re.search(r"nxperson@[^\s]+.s password:\s*$",tail,re.I):
                            prompts["ssh"]+=1;tail=""
                            proc.write(password+"\r")
                        elif re.search(r"\[sudo\] password for nxperson:\s*$",tail,re.I):
                            prompts["sudo"]+=1;tail=""
                            proc.write(password+"\r")
                        if expected in tail:
                            public_result=True
                    assert public_result and prompts=={"ssh":ssh_count,"sudo":sudo_count},(prompts,tail.replace(password,"[redacted]")[-1200:])
                finally:proc.close()
            if graphical:
                graphical(cmd,password,addr,card)
                return
            incompatible=shared/"incompatible.zip"
            with zipfile.ZipFile(incompatible,"w") as bundle:
                for name,body in files.items():
                    bundle.writestr(name,b"raise SystemExit(42)\n" if name=="ubuntu_cpu.py" else body)
            bad_cpu=cmd.copy()
            bad_cpu[bad_cpu.index(str(archive))]=str(incompatible)
            bad_cpu[bad_cpu.index("-Sha256")+1]=hashlib.sha256(incompatible.read_bytes()).hexdigest()
            terminal(bad_cpu,"SSH_CPU_UNSUPPORTED",1,0)
            terminal(cmd,f"https://{addr}:8443/#sha256="+"0"*64,2)
            if card:
                rid,fp=card
                wrong=("0" if fp[0]!="0" else "1")+fp[1:]
                terminal(cmd+["-ApproveCard",f"NEXUS-CARD/1 {rid} {wrong}"],"SSH_PERSONAL_CARD",1)
                terminal(cmd+["-ApproveCard",f"NEXUS-CARD/1 {rid} {fp}"],"exact-card-approved",1)
        finally:
            (shared/"stop").touch()
            rc=guest.wait(15)
            if sys.exc_info()[0] is None:assert rc==0
        if db_prefix: print("PASS real personal PTY grant: mismatch rejected, 1 exact MariaDB approval, 0 consent, 1 SSH + 1 sudo per action")
        print("PASS Windows ConPTY, native SSH password x2, real Ubuntu sudo PAM x1, CPU check, root-owned profile and cleanup")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--sshd",required=True)
    p.add_argument("--linux",type=Path)
    p.add_argument("--db-prefix",help="unpacked Ubuntu MariaDB distribution for card approval regression")
    a=p.parse_args()
    if a.linux:linux(a.linux,a.sshd,Path(a.db_prefix) if a.db_prefix else None)
    else:win(a.sshd,a.db_prefix)
