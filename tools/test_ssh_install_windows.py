#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
"""Exercise negative paths with Windows PowerShell, native OpenSSH and an in-memory local server."""
import argparse
import hashlib
from pathlib import Path
import socket
import subprocess
import tempfile
import threading

from test_ssh_install_stage import package


def run(address):
    import paramiko
    host = paramiko.RSAKey.generate(2048)
    with tempfile.TemporaryDirectory() as work, socket.socket() as sock:
        p = Path(work)
        raw = package()
        (p/"bundle.zip").write_bytes(raw)
        sock.bind((address,0));sock.listen(2);sock.settimeout(12)
        port=sock.getsockname()[1]
        (p/"known").write_text(f"[{address}]:{port} {host.get_name()} {host.get_base64()}\n")
        (p/"config").write_text(f'Host qafresh\n HostName {address}\n Port {port}\n UserKnownHostsFile "{(p/"known").as_posix()}"\n IdentitiesOnly yes\n IdentityFile none\n IdentityAgent none\n')
        finished=threading.Event()
        def deny():
            client,_=sock.accept()
            with paramiko.Transport(client) as transport:
                transport.add_server_key(host)
                transport.start_server(server=paramiko.ServerInterface())
                transport.join(4)
                finished.set()
        task=threading.Thread(target=deny,daemon=True);task.start()
        sha=hashlib.sha256(raw).hexdigest()
        script=Path(__file__).resolve().parents[1]/"foundation/Install-NexusSsh.ps1"
        cmd=["powershell.exe","-NoProfile","-File",str(script),"-Server","qafresh","-Admin","admin","-Owner","owner","-Archive",str(p/"bundle.zip"),"-Sha256",sha,"-SshConfig",str(p/"config"),"-CheckOnly"]
        for old,new,err in [("qafresh","qafresh","SSH authentication or host verification failed"),("qafresh","127.0.0.1","RFC 1918"),(sha,"0"*64,"checksum"),("owner",";test","Validat")]:
            c=cmd.copy();c[c.index(old)]=new
            response=subprocess.run(c,capture_output=True,timeout=18)
            text=response.stderr.decode(errors="replace").lower()
            assert response.returncode and err.lower() in text,(err,text[:600])
        assert finished.wait(2)
        print("PASS Windows PowerShell/native OpenSSH: checked private target and host, unattended auth denial, wrong ZIP SHA, forbidden host and owner")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--local-private-ip",required=True)
    run(parser.parse_args().local_private_ip)
