#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
"""Actual OpenSSH/SFTP plus a harmless synthetic setup in a private Ubuntu namespace."""
import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from test_ssh_install_stage import CODE, package


def run_test(sshd, library):
    assert os.geteuid()==0
    for ns in ("net","mnt"):
        assert os.stat("/proc/self/ns/"+ns).st_ino != os.stat("/proc/1/ns/"+ns).st_ino
    def run(*cmd,**kwargs):
        return subprocess.run(cmd,check=True,**kwargs)
    run("mount","--make-rprivate","/")
    run("ip","link","set","lo","up")
    address = "10.77.88.99"  # check-public: allow private-ip (loopback fixture inside isolated Linux network namespace)
    run("ip","addr","add",address+"/32","dev","lo")
    for path in ("/opt","/run"):run("mount","-t","tmpfs","-o","mode=0755","none",path)
    Path("/run/sshd").mkdir()
    with tempfile.TemporaryDirectory(dir="/run") as tmp:
        folder=Path(tmp)
        for key in ("host","client"):
            run("ssh-keygen","-q","-t","ed25519","-N","","-f",str(folder/key))
        passwd=Path("/etc/passwd").read_text()
        assert not any(row.startswith("nexusqa:") or ":61102:" in row for row in passwd.splitlines())
        if not any(row.startswith("sshd:") for row in passwd.splitlines()):
            passwd+="sshd:x:61099:65534::/run/sshd:/usr/sbin/nologin\n"
        (folder/"passwd").write_text(passwd+"nexusqa:x:61102:65534::/tmp:/bin/sh\n")
        run("mount","--bind",str(folder/"passwd"),"/etc/passwd")
        (folder/"shadow").write_text("nexusqa:*:19000:0:99999:7:::\n")
        (folder/"shadow").chmod(0o600)
        run("mount","--bind",str(folder/"shadow"),"/etc/shadow")
        (folder/"sudoers").write_text("nexusqa ALL=(root) NOPASSWD: /usr/bin/python3\n")
        (folder/"sudoers").chmod(0o440)
        run("mount","--bind",str(folder/"sudoers"),"/etc/sudoers")
        Path("/run/nexus-test-client.pub").write_bytes((folder/"client.pub").read_bytes())
        (folder/"server").write_text(f"""Port 22347
ListenAddress {address}
HostKey {folder}/host
AuthorizedKeysFile /run/nexus-test-client.pub
PermitRootLogin prohibit-password
AllowUsers nexusqa
PasswordAuthentication no
KbdInteractiveAuthentication no
PubkeyAuthentication yes
UsePAM no
PidFile {folder}/pid
Subsystem sftp internal-sftp
AllowTcpForwarding no
PermitTunnel no
X11Forwarding no
""")
        (folder/"known").write_text(f"[{address}]:22347 "+(folder/"host.pub").read_text())
        env=dict(os.environ)
        if library:env["LD_LIBRARY_PATH"]=library
        with (folder/"log").open("wb") as log:
            server=subprocess.Popen([sshd,"-D","-e","-f",str(folder/"server")],env=env,stderr=log,stdin=subprocess.DEVNULL)
            try:
                for _ in range(50):
                    if (folder/"pid").is_file():break
                    time.sleep(.05)
                options=["-o","BatchMode=yes","-o","Port=22347","-o","StrictHostKeyChecking=yes","-o","UserKnownHostsFile="+str(folder/"known"),"-o","IdentitiesOnly=yes","-i",str(folder/"client")]
                dest="nexusqa@"+address
                def ssh(command,data=None):
                    res=run("ssh",*options,dest,command,input=data,stdout=subprocess.PIPE)
                    return res.stdout.decode().strip()
                assert ssh("/usr/bin/id -u")=="61102"
                assert ssh("/usr/bin/sudo -n /usr/bin/python3 -I -",b"import os;print(os.geteuid())")=="0"
                stage=ssh("umask 077 && /usr/bin/mktemp -d /tmp/redimo-nexus-ssh.XXXXXXXXXX")
                try:
                    raw=package()
                    (folder/"bundle.zip").write_bytes(raw)
                    run("scp",*options,"-B",str(folder/"bundle.zip"),dest+":"+stage+"/bundle.zip")
                    sha=hashlib.sha256(raw).hexdigest()
                    profile=ssh("/usr/bin/sudo -n /usr/bin/python3 -I - "+stage+" "+sha+" nobody",(CODE/"ssh_install_stage.py").read_bytes())
                    assert profile=="https://192.0.2.1:8443/#sha256="+"0"*64
                    print("PASS Ubuntu native SSH and SFTP, pinned host, separate administrator and owner, sudo -n, known synthetic setup, selected release and public profile")
                finally:
                    ssh("/usr/bin/rm -f -- "+stage+"/bundle.zip && /usr/bin/rmdir -- "+stage)
            finally:
                server.terminate()
                server.wait(timeout=5)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--sshd",default="/usr/sbin/sshd")
    p.add_argument("--lib")
    p.add_argument("--inside",action="store_true")
    args=p.parse_args()
    if args.inside:run_test(args.sshd,args.lib)
    else:subprocess.run(["unshare","--net","--mount","--fork",sys.executable,"-B",__file__,"--inside",*sys.argv[1:]],check=True)
