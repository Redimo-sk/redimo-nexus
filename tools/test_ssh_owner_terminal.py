# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run only inside a disposable Ubuntu systemd container with its own sshd, PAM and loopback."""
import json
import os
from pathlib import Path
import pwd
import secrets
import socket
import struct
import subprocess

import browser_owner

ADDR = "192.168.241.8"  # check-public: allow private-ip (isolated SSH session fixture)
WORK = Path("/run/nexus-ssh-fixture")
USER = "nexusfixture"


def main():
    if not Path("/run/systemd/container").exists() or Path("/proc/1/comm").read_text().strip() != "systemd":
        raise RuntimeError("Disposable systemd container required")
    if os.getuid() != 0 or subprocess.check_output(["ip","-o","link","show"]).count(b"\n") != 1:
        raise RuntimeError("Expected root in a loopback-only container")
    WORK.mkdir(mode=0o755)
    subprocess.run(["ip","addr","add",ADDR+"/24","dev","lo"],check=True)
    try: pwd.getpwnam(USER)
    except KeyError: subprocess.run(["useradd","-m","-s","/bin/bash",USER],check=True)
    secret = secrets.token_urlsafe(32)
    subprocess.run(["chpasswd"],input=(USER+":"+secret+"\n").encode(),check=True)
    ask = WORK/"ask"
    ask.write_text("#!/bin/sh\ncat /run/nexus-ssh-fixture/pass\n")
    ask.chmod(0o700)
    password = WORK/"pass"
    password.touch(mode=0o600)
    password.write_text(secret)
    uid = pwd.getpwnam(USER).pw_uid
    cfg = Path("/etc/redimo-nexus")
    cfg.mkdir(exist_ok=True)
    (cfg/"lan.json").write_text(json.dumps({"clients":"192.168.241.0/24"}))  # check-public: allow private-ip (isolated SSH session fixture)
    sshd = WORK/"sshd_config"
    sshd.write_text("Port 2222\nListenAddress "+ADDR+"\nUsePAM yes\nPasswordAuthentication yes\n"
                    "PermitRootLogin no\nAllowUsers "+USER+"\nPrintMotd no\n")
    Path("/run/sshd").mkdir(exist_ok=True)
    subprocess.run(["ssh-keygen","-A"],check=True,stdout=subprocess.DEVNULL)
    trusted = WORK/"known_hosts"
    trusted.write_text("["+ADDR+"]:2222 "+" ".join(Path("/etc/ssh/ssh_host_ed25519_key.pub").read_text().split()[:2])+"\n")
    service = subprocess.Popen(["/usr/sbin/sshd","-De","-f",str(sshd)],stderr=subprocess.DEVNULL)
    sock = WORK/"check.sock"
    try:
        # The attestor runs under a different, unprivileged UID, as does nexus-console.
        # Only a boolean verdict is exchanged. No release/session secrets are created.
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(str(sock))
            sock.chmod(0o666)
            server.listen()
            child = os.fork()
            if child == 0:
                try:
                    other = pwd.getpwnam("nobody")
                    os.setgroups([]); os.setgid(other.pw_gid); os.setuid(other.pw_uid)
                    for _ in range(4):
                        conn,_ = server.accept()
                        with conn:
                            peer, real_uid, _ = struct.unpack("3i",conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
                            yes = browser_owner.eligible_terminal(peer,real_uid,True) and real_uid == uid
                            offer = browser_owner.eligible_terminal(peer,real_uid,False)
                            conn.sendall(b"YES" if yes and not offer else b"NO")
                finally:
                    os._exit(0)
            script = WORK/"client.py"
            script.write_text("import socket\ns=socket.socket(socket.AF_UNIX);s.connect("+repr(str(sock))+");print('VERDICT='+s.recv(8).decode())\n")
            env = {"PATH":"/usr/bin:/bin","SSH_ASKPASS":str(ask),"SSH_ASKPASS_REQUIRE":"force","DISPLAY":"fixture"}
            ordinary = "/usr/bin/python3 "+str(script)
            permission = Path("/etc/sudoers.d/nexus-fixture")
            permission.write_text(USER+" ALL=("+USER+") NOPASSWD: "+ordinary+"\n")
            permission.chmod(0o440)
            for tty,command,expected in [
                (False,ordinary,b"VERDICT=NO"),
                (True,ordinary,b"VERDICT=YES"),
                (True,"sudo -n -u "+USER+" "+ordinary,b"VERDICT=NO"),
                (False,"script -qec '"+ordinary+"' /dev/null",b"VERDICT=NO"),
            ]:
                cmd = ["ssh","-tt" if tty else "-T","-o","StrictHostKeyChecking=yes","-o","IdentityAgent=none",
                       "-o","PubkeyAuthentication=no","-o","KbdInteractiveAuthentication=no",
                       "-o","ConnectionAttempts=5","-o","UserKnownHostsFile="+str(trusted),
                       "-p","2222",USER+"@"+ADDR]
                stdin = (command+"\nexit\n").encode()
                if command != ordinary:
                    cmd.append(command)
                    stdin = b""
                reply = subprocess.run(cmd,input=stdin,env=env,
                                       timeout=20,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
                assert reply.returncode == 0 and expected in reply.stdout,(reply.returncode,reply.stdout[-240:],reply.stderr[-240:])
            os.waitpid(child,0)
    finally:
        password.unlink(missing_ok=True)
        service.terminate()
        service.wait(timeout=5)
    print("PASS real personal password SSH/PAM/logind, distinct console UID, PTY manual only, no-PTY/sudo/nested-PTY refusal")


if __name__ == "__main__":
    main()
