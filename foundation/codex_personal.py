# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run only fixed native sign-in operations as the personal Unix user; no credential inspection."""
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from uuid import UUID

import codex_adapter

# Provision a root-owned, non-writable parent and a 0700 UID subdirectory only after
# the administrator confirms the persistent volume and its backup exclusions.
VOLUME=Path("/var/lib/redimo-nexus-personal")
def private_dir(path, uid):
    info=path.lstat()
    return stat.S_ISDIR(info.st_mode) and info.st_uid==uid and stat.S_IMODE(info.st_mode)==0o700

def run(action, generation, profile):
    uid=os.geteuid()
    if not 1000<=uid<2**32-1 or uid!=os.getuid() or action not in ("login","status","logout"):
        raise ValueError("invalid_personal_operation")
    if any(not isinstance(key,str) or len(key)!=36 or (not UUID(key).int or str(UUID(key))!=key) for key in (generation,profile)):
        raise ValueError("invalid_profile_reference")
    if action!="status" and not all(os.isatty(fd) for fd in (0,1,2)):
        raise ValueError("personal_terminal_required")
    for parent in (*reversed(VOLUME.parents),VOLUME):
        info=parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid!=0 or info.st_mode&0o022:
            raise ValueError("storage_unverified")
    scope=VOLUME/str(uid)
    if not private_dir(scope,uid) or not codex_adapter.available():
        raise ValueError("component_unavailable")
    directory=scope/generation/profile
    for part in (directory.parent,directory):
        if action=="login":
            part.mkdir(mode=0o700,exist_ok=True)
        if not private_dir(part,uid):
            raise ValueError("invalid_profile_scope")
    def fingerprint():
        result=[]
        for path in (*reversed(VOLUME.parents),VOLUME,scope,directory.parent,directory):
            info=path.lstat()
            private=path in (scope,directory.parent,directory)
            if (not stat.S_ISDIR(info.st_mode) or info.st_uid!=(uid if private else 0)
                    or (stat.S_IMODE(info.st_mode)!=0o700 if private else bool(info.st_mode&0o022))):
                raise ValueError("storage_unverified")
            result.append((info.st_dev,info.st_ino))
        return result
    initial=fingerprint()
    with tempfile.TemporaryDirectory() as work:
        env={"HOME":str(directory),"CODEX_HOME":str(directory),"PATH":"/usr/bin:/bin","LANG":"C.UTF-8","TMPDIR":work}
        flags=[f for value in codex_adapter._route_settings("chatgpt") for f in ("-c",value)]
        cmd=[codex_adapter.BINARY,*flags]
        if action=="status":
            reply=subprocess.run(cmd+["login","status"],cwd=work,env=env,stdin=subprocess.DEVNULL,
                                 capture_output=True,timeout=5,umask=0o077)
            # Strict normalized answer. Never send provider stdout/stderr to the web process.
            return "signed_in" if initial==fingerprint() and reply.returncode==0 and [line for line in
                (reply.stdout.splitlines()+reply.stderr.splitlines()) if line.strip()]==[b"Logged in using ChatGPT"] else "unverified"
        result=subprocess.run(cmd+(["login","--device-auth"] if action=="login" else ["logout"]),
                              cwd=work,env=env,umask=0o077)
        return "completed" if result.returncode==0 and initial==fingerprint() else "unverified"

if __name__=="__main__":
    try:
        if len(sys.argv)!=4:
            raise ValueError
        state=run(*sys.argv[1:])
    except (OSError,ValueError,subprocess.SubprocessError):
        state="unverified"
    print(state)
    raise SystemExit(0 if state in ("completed","signed_in") else 1)
