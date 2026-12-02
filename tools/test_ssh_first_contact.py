# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
"""Actual Windows OpenSSH against an ephemeral, jailed Ubuntu sshd via a WSL NAT adapter."""
import argparse
import base64
import hashlib
import io
import zipfile
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess as sp
import sys
import tempfile
import time


def linux_server(shared, sshd):
    assert os.geteuid()==0
    assert os.stat("/proc/self/ns/mnt").st_ino != os.stat("/proc/1/ns/mnt").st_ino or os.getpid()==1
    sp.run(["mount","--make-rprivate","/"],check=True)
    sp.run(["mount","-t","tmpfs","-o","mode=755","tmpfs","/run"],check=True)
    base=Path("/run/nxpin")
    base.mkdir(); Path("/run/sshd").mkdir()
    dev=json.loads(sp.check_output(["ip","-4","-j","route","show","default"]))[0]
    address=json.loads(sp.check_output(["ip","-4","-j","addr","show","dev",dev["dev"]]))[0]["addr_info"][0]["local"]
    with socket.socket() as sock:
        sock.bind((address,0));port=sock.getsockname()[1]
    pw=Path("/etc/passwd").read_text()
    assert "nxpinfixture:" not in pw and ":61522:" not in pw
    if "sshd:" not in pw:pw+="sshd:x:61521:65534::/run/sshd:/usr/sbin/nologin\n"
    (base/"passwd").write_text(pw+"nxpinfixture:x:61522:65534::/:/bin/sh\n")
    (base/"shadow").write_text("nxpinfixture:*:19000:0:99999:7:::\n")
    (base/"shadow").chmod(0o600)
    for name in ("passwd","shadow"):sp.run(["mount","--bind",base/name,"/etc/"+name],check=True)
    jail=base/"jail";jail.mkdir()
    def binary(src,dest=None):
        target=jail/(dest or src).lstrip("/")
        target.parent.mkdir(parents=True,exist_ok=True);shutil.copy(src,target)
        for lib in re.findall(r"(/\S+) \(0x",sp.check_output(["ldd",src],text=True)):
            out=jail/lib.lstrip("/");out.parent.mkdir(parents=True,exist_ok=True);shutil.copy(lib,out)
    binary("/bin/sh");binary("/usr/bin/id");binary(str(Path(sshd).parents[1]/"lib/openssh/sftp-server"),"/usr/lib/openssh/sftp-server")
    (jail/"tmp").mkdir(mode=0o777);(jail/"tmp").chmod(0o777)
    (jail/"dev").mkdir()
    (jail/"dev/null").touch()
    sp.run(["mount","--bind","/dev/null",jail/"dev/null"],check=True)
    (jail/"etc").mkdir()
    (jail/"etc/passwd").write_text("nxpinfixture:x:61522:65534::/:/bin/sh\n")
    (jail/"forced").write_text("""#!/bin/sh
case "$SSH_ORIGINAL_COMMAND" in
  '/usr/bin/id -u') exec /usr/bin/id -u;;
  '/usr/bin/python3 -I -') IFS= read -r line; case "$line" in *fixture42*) exit 42;; *fixture0*) exit 0;; *) exit 7;; esac;;
  '/usr/bin/sudo -n /usr/bin/python3 -I -') exit 0;;
  internal-sftp*) exec /usr/lib/openssh/sftp-server;;
  *) exit 99;;
esac
""")
    (jail/"forced").chmod(0o755)
    sp.run(["ssh-keygen","-q","-t","ed25519","-N","","-f",base/"host"],check=True)
    public=(base/"host.pub").read_text().split()[1]
    (base/"client.pub").write_bytes((shared/"client.pub").read_bytes())
    config=base/"sshd_config"
    config.write_text(f"""Port {port}
ListenAddress {address}
HostKey {base}/host
AllowUsers nxpinfixture@{dev["gateway"]}
PasswordAuthentication no
KbdInteractiveAuthentication no
UsePAM no
PermitRootLogin no
DisableForwarding yes
PermitTTY no
AuthorizedKeysFile {base}/client.pub
ChrootDirectory {jail}
ForceCommand /forced
Subsystem sftp internal-sftp
""")
    with sp.Popen([sshd,"-D","-e","-f",config], stderr=sp.DEVNULL, env={**os.environ,"LD_LIBRARY_PATH":str(Path(sshd).parents[1]/"lib/x86_64-linux-gnu")}) as server:
        try:
            time.sleep(.2)
            assert server.poll() is None
            (shared/"ready.tmp").write_text(json.dumps([address,port,public]))
            (shared/"ready.tmp").replace(shared/"ready")
            for tick in range(1200):
                if (shared/"stop").exists():break
                time.sleep(.1)
        finally:
            server.terminate()



def win(sshd):
    from test_ssh_install_stage import package
    dist=Path(__file__).resolve().parents[1]/"foundation"
    bin=Path(os.environ["SystemRoot"])/"System32/OpenSSH"
    with tempfile.TemporaryDirectory(prefix="nexus ssh pin ") as tmp:
        folder=Path(tmp)
        # ssh-keygen.exe itself sets the Windows private key ACL.
        sp.run([bin/"ssh-keygen.exe","-q","-t","ed25519","-N","","-f",folder/"client"],check=True)
        def wslpath(path):
            return sp.check_output(["wsl","-d","Ubuntu-24.04","--","wslpath","-u",path.as_posix()],text=True).strip()
        guest=sp.Popen(["wsl","-d","Ubuntu-24.04","-u","root","--","unshare","--mount","--pid","--fork","--mount-proc",
                        "python3","-B",wslpath(Path(__file__).resolve()),"--linux-server",wslpath(folder),"--sshd",sshd])
        try:
            for i in range(100):
                if (folder/"ready").exists():break
                assert guest.poll() is None
                time.sleep(.1)
            address,port,public=json.loads((folder/"ready").read_text())
            fp="SHA256:"+base64.b64encode(hashlib.sha256(base64.b64decode(public)).digest()).decode().rstrip("=")
            known=folder/"known";cfg=folder/"config"
            cfg.write_text(f'Host qafresh\n HostName {address}\n Port {port}\n IdentityFile "{(folder/"client").as_posix()}"\n'
                           f' IdentitiesOnly yes\n IdentityAgent none\n HostKeyAlias qa-first-contact\n UserKnownHostsFile "{known.as_posix()}"\n GlobalKnownHostsFile none\n')
            raw=package();(folder/"bundle.zip").write_bytes(raw)
            cmd=["powershell.exe","-NoProfile","-File",dist/"Install-NexusSsh.ps1","-Server","qafresh","-Admin","nxpinfixture",
                 "-Owner","owner","-Archive",folder/"bundle.zip","-Sha256",hashlib.sha256(raw).hexdigest(),
                 "-SshConfig",cfg,"-HostFingerprint",fp,"-CheckOnly"]
            def check(expected,args):
                result=sp.run(args,capture_output=True,timeout=45)
                output=(result.stderr+result.stdout).decode(errors="replace")
                assert (result.returncode==0)==(expected=="confirmed") and expected in output,(result.returncode,output[:1200])
            check("confirmed",cmd)
            assert not known.exists()
            harness=folder/"roundtrip.ps1"
            harness.write_text("""param($helper,$bin,$address,$config,$pin,$outDir)
$ErrorActionPreference='Stop'
. $helper
$effective=@(& (Join-Path $bin 'ssh.exe') -F $config -G qafresh)
$privateDir=New-NexusSshPinDirectory
try {
    $options=@(Set-NexusSshPin $privateDir $address qafresh $effective $pin $bin)
    $scp=Join-Path $bin 'scp.exe'
    $remote='nxpinfixture@qafresh:/tmp/probe'
    & $scp @options -o StrictHostKeyChecking=yes -F $config -B (Join-Path $outDir 'bundle.zip') $remote
    if ($LASTEXITCODE) {throw 'Upload failed'}
    & $scp @options -o StrictHostKeyChecking=yes -F $config -B $remote (Join-Path $outDir 'readback')
    if ($LASTEXITCODE) {throw 'Readback failed'}
} finally {
    [IO.File]::Delete((Join-Path $privateDir 'known_hosts'))
    [IO.Directory]::Delete($privateDir)
}
""")
            sp.run(["powershell.exe","-NoProfile","-File",harness,dist/"NexusSshHostPin.ps1",bin,address,cfg,fp,folder],
                   timeout=45,check=True)
            assert (folder/"readback").read_bytes()==raw and not known.exists()
            wrong=cmd.copy();wrong[wrong.index(fp)]="SHA256:"+"A"*43
            check("SSH_PIN_MISMATCH",wrong)
            for code,expected in [(42,"SSH_CPU_UNSUPPORTED"),(7,"SSH_CPU_UNKNOWN"),(0,"confirmed")]:
                candidate=io.BytesIO(raw)
                with zipfile.ZipFile(candidate,"a") as bundle:
                    bundle.writestr("ubuntu_cpu.py",f"# fixture{code}\n")
                data=candidate.getvalue()
                (folder/"bundle.zip").write_bytes(data)
                cpucmd=cmd.copy()
                cpucmd[cpucmd.index(hashlib.sha256(raw).hexdigest())]=hashlib.sha256(data).hexdigest()
                check(expected,cpucmd)
            (folder/"bundle.zip").write_bytes(raw)
            old=(folder/"client.pub").read_text().split()[1]
            known.write_text("qa-first-contact ssh-ed25519 "+old+"\n")
            before=known.read_bytes()
            check("SSH_PIN_CONFLICT",cmd)
            assert known.read_bytes()==before
            print("PASS fresh host, effective alias/port, native SSH and SCP roundtrip, independent pin mismatch and existing-key conflict")
        finally:
            (folder/"stop").touch();guest.wait(15)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--sshd",required=True)
    p.add_argument("--linux-server",type=Path)
    a=p.parse_args()
    if a.linux_server:linux_server(a.linux_server,a.sshd)
    else:win(a.sshd)
