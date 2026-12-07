# SPDX-License-Identifier: AGPL-3.0-only
"""Run as root on isolated-test Ubuntu. Private mounts, no live socket, account or service."""
import errno
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import time

src=Path(__file__).resolve().parents[1]/"foundation"
path="/run/redimo-nexus-cockpit.sock"

def run(*args):
    subprocess.run(args,check=True)

if len(sys.argv)==1:
    os.execvp("unshare",["unshare","--mount","--net","--pid","--fork","--mount-proc","--",
                         sys.executable,"-IB",__file__,"inside"])
if sys.argv[1]=="client":
    sys.path.insert(0,"/opt/fixture")
    import owner_password
    action=sys.argv[2]
    if os.getuid()==0:
        caps=dict(line.split(":\t",1) for line in Path("/proc/self/status").read_text().splitlines() if ":\t" in line)
        assert int(caps["CapEff"],16)==(1<<2 | 1<<29)
    try:
        if action.startswith("broker"):
            conn=owner_password.local_cockpit(time.monotonic()+2)
        else:
            conn=socket.socket(socket.AF_UNIX)
            conn.connect(path)
        conn.close()
    except PermissionError as exc:
        assert action=="deny" and exc.errno==errno.EACCES
    except OSError:
        assert action=="broker-refuse"
    else:
        assert action in ("allow","broker")
    sys.exit(0)

assert sys.argv[1:]==["inside"] and os.getpid()==1 and os.getuid()==0
run("mount","--make-rprivate","/")
for directory in ("/run","/opt","/tmp"):
    run("mount","-t","tmpfs","-o","mode=755","tmpfs",directory)
Path("/tmp/passwd").write_text("root:x:0:0::/:/bin/sh\nnexus-console:x:999:31991::/:/bin/false\n")
run("mount","--bind","/tmp/passwd","/etc/passwd")
Path("/opt/fixture").mkdir(mode=0o755)
for name in ("owner_password.py","cockpit_owner_sso.py"):
    shutil.copyfile(src/name,Path("/opt/fixture")/name)
sys.path.insert(0,"/opt/fixture")
import cockpit_owner_sso as policy

def check(uid,gid,expected):
    caps="-all,+audit_write,+dac_read_search" if uid==0 else "-all"
    run("setpriv","--reuid",str(uid),"--regid",str(gid),"--clear-groups","--bounding-set="+caps,"--nnp",
        sys.executable,"-IB",__file__,"client",expected)

for revision in range(2):
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(path)
        os.chown(path,999,0)
        os.chmod(path,0o600)
        listener.listen(16)
        check(0,0,"deny")
        check(999,31991,"allow")
        assert policy.socket_access(Path(path),999,legacy_ok=True)
        assert not policy.socket_access(Path(path),999)
        policy.configure_socket()
        check(0,0,"broker")
        check(999,31991,"allow")
        check(22003,31991,"deny")  # shares the console's primary group
        check(22003,0,"deny")      # even membership of group root does not match the UID entry
        # Exercise removal on this same inode: close the ACL mask before removing the xattr.
        # The supported operational rollback instead recreates the socket from the original unit.
        inode=os.stat(path).st_ino
        os.chmod(path,0o600)
        os.removexattr(path,policy.ACL_XATTR)
        assert os.stat(path).st_ino==inode and policy.socket_access(Path(path),999,legacy_ok=True)
        check(0,0,"deny")
        check(999,31991,"allow")
        check(22003,0,"deny")
        policy.configure_socket()
        check(0,0,"broker")
        # Same stat mode with an expanded group-object entry must fail closed.
        expanded=bytearray(policy.ACL_ROOT_CONNECT)
        struct.pack_into("<H",expanded,4+2*8+2,2)
        os.setxattr(path,policy.ACL_XATTR,expanded)
        assert not policy.socket_access(Path(path),999,legacy_ok=True)
        check(0,0,"broker-refuse")
        try: policy.configure_socket()
        except OSError: pass
        else: raise AssertionError("Unexpected ACL accepted")
    os.unlink(path)
print("PASS two socket inodes; broker PID1 peer/limited effective capabilities; console allowed; same-group and GID 0 outsiders denied; expanded ACL with identical 0620 rejected; recreated original 0600 denies limited root.")
