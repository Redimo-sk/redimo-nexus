#!/usr/bin/python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Attach an authenticated personal Ubuntu PTY to its own enrolled local server."""
import fcntl
import json
import os
import pwd
import re
import socket
import stat
import struct
import subprocess
import sys
import time
from pathlib import Path

class Failure(Exception):
    """Fixed public error code; never return tmux or provider output."""


def endpoint(uid):
    parent = Path("/run/redimo-nexus-pty")
    directory = parent / str(uid)
    server = directory / "server"
    try:
        container = parent.lstat()
        scope = directory.lstat()
        if (not stat.S_ISDIR(container.st_mode) or container.st_uid != 0 or container.st_mode & 0o022
                or not stat.S_ISDIR(scope.st_mode) or scope.st_uid != uid or stat.S_IMODE(scope.st_mode) != 0o700):
            raise ValueError
        for attempt in range(21):
            try:
                endpoint = server.lstat()
                break
            except FileNotFoundError:
                if attempt == 20:
                    raise
                time.sleep(0.1)
        if not stat.S_ISSOCK(endpoint.st_mode) or endpoint.st_uid != uid:
            raise ValueError
    except (OSError, ValueError):
        raise Failure("component_unavailable")
    return directory, server


class Windows:
    def __init__(self):
        self.uid = os.getuid()
        if not self.uid or self.uid != os.geteuid():
            raise Failure("personal_uid_required")
        self.directory, self.socket = endpoint(self.uid)
        account = pwd.getpwuid(self.uid)
        self.home = account.pw_dir
        self.env = {"HOME": self.home, "USER": account.pw_name, "LOGNAME": account.pw_name,
                    "TERM": "xterm-256color", "LANG": "C.UTF-8", "PATH": "/usr/bin:/bin"}
        self.tmux = ["/usr/bin/tmux", "-N", "-S", str(self.socket)]

    def call(self, *args):
        result = subprocess.run(self.tmux + list(args), env=self.env, capture_output=True,
                                text=True, timeout=5)
        if result.returncode:
            raise Failure("tmux_unavailable")
        return result.stdout.strip()

    def operation(self, data, *, attach=False):
        if not isinstance(data, dict):
            raise Failure("invalid_request")
        op = data.get("op")
        personal_command=None
        if op=="agy-window":
            keys={"op","id","generation","profile","command","attempt"}
            if (set(data)!=keys or data["command"] not in ("login","logout") or
                any(type(data[k]) is not str or not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}",data[k]) for k in ("generation","profile","attempt"))):
                raise Failure("invalid_request")
            personal_command=["/usr/bin/python3","-IB","/opt/redimo-nexus/current/antigravity_control.py","window",data["command"],data["generation"],data["profile"],data["attempt"]]
            data={"op":"create","purpose":"agy_account","id":data["id"]}; op="create"
        elif op=="codex-window":
            keys={"op","id","generation","profile","command"}
            if (set(data)!=keys or data["command"] not in ("login","logout")
                    or any(not isinstance(data[k],str) or not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}",data[k]) for k in ("generation","profile"))):
                raise Failure("invalid_request")
            personal_command=["/usr/bin/bash","/opt/redimo-nexus/current/codex-personal.sh",data["command"],data["generation"],data["profile"]]
            data={"op":"create","purpose":"codex_account","id":data["id"]}
            op="create"
        if op == "enumerate" and set(data) == {"op"}:
            pass
        elif op == "create" and set(data) == {"op", "id", "purpose"} and (data["purpose"] in ("shell", "claude_manager", "claude_subscription") or personal_command is not None):
            pass
        elif (op == "close" or (attach and op == "attach-existing")) and set(data) == {"op", "id"}:
            pass
        else:
            raise Failure("invalid_request")
        ident = data.get("id")
        if op != "enumerate" and (not isinstance(ident,str) or not re.fullmatch(r"[a-f0-9]{32}",ident)):
            raise Failure("invalid_id")
        # A single per-UID lock also serializes distinct socket-activated workers.
        dfd = os.open(self.directory, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            try:
                fcntl.flock(dfd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Failure("window_busy") from None
            live = set(self.call("list-sessions", "-F", "#{session_id}").splitlines())
            def read(name):
                fd=os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=dfd)
                with os.fdopen(fd,"r",encoding="ascii") as entry:
                    st=os.fstat(entry.fileno())
                    if not stat.S_ISREG(st.st_mode) or st.st_uid!=self.uid or st.st_mode & 0o077:
                        raise Failure("invalid_registration")
                    record=entry.read(128).split()
                if len(record)!=2 or not re.fullmatch(r"\$[0-9]{1,20}",record[0]) or record[1] not in ("shell","claude_manager","claude_subscription","codex_account","agy_account"):
                    raise Failure("incomplete_registration")
                return record

            if op == "enumerate":
                windows=[]
                for name in sorted(os.listdir(dfd)):
                    if re.fullmatch(r"window-[a-f0-9]{32}",name):
                        try:
                            target,purpose=read(name)
                        except Failure:
                            continue
                        if target in live:
                            windows.append({"id":name[7:],"purpose":purpose})
                return {"ok":True,"windows":windows}

            name="window-"+ident
            try:
                target,purpose=read(name)
            except FileNotFoundError:
                if op!="create":
                    raise Failure("unknown_window")
                if len(live)>=6:
                    raise Failure("window_capacity")
                purpose=data["purpose"]
                command = personal_command or []
                if purpose in ("claude_manager", "claude_subscription"):
                    try:
                        command = claude_command()
                        if purpose == "claude_subscription":
                            command[-1] = "connect"
                    except (OSError, ImportError, RuntimeError) as err:
                        raise Failure("claude_unavailable") from err
                # Never reuse a consumed ID. If this process dies after the tmux
                # effect but before the receipt, inspection is required.
                fd=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=dfd)
                with os.fdopen(fd,"w",encoding="ascii") as entry:
                    target=self.call("new-session","-d","-E","-P","-F","#{session_id}","-s",name,"-c",self.home,*command)
                    if not re.fullmatch(r"\$[0-9]{1,20}",target):
                        raise Failure("creation_unconfirmed")
                    if purpose=="agy_account":self.call("set-option","-t",target,"history-limit","0")
                    entry.write(target+" "+purpose+"\n")
                if target not in self.call("list-sessions", "-F", "#{session_id}").splitlines():
                    raise Failure("window_ended")
                return {"ok":True,"state":"created","id":ident,"purpose":purpose}
            if op=="close":
                if target in live:
                    self.call("kill-session","-t",target)
                return {"ok":True,"state":"closed","id":ident}
            if target not in live:
                raise Failure("window_ended")
            if op=="create":
                if data["purpose"]!=purpose:
                    raise Failure("purpose_mismatch")
                return {"ok":True,"state":"existing","id":ident,"purpose":purpose}
        finally:
            os.close(dfd)
        # Use the actual pane title (OSC 0/2). The Nexus UI supplies its own
        # chrome. Apply before every attach, including an older detached pane.
        options = ["set-option", "-t", target, "status", "off", ";",
                   "set-option", "-t", target, "set-titles", "on", ";",
                   "set-option", "-t", target, "set-titles-string", "#{pane_title}", ";"]
        os.execve(self.tmux[0],self.tmux+options+["attach-session","-E","-t",target],self.env)


def claude_command():
    # Verify the trusted release tree BEFORE importing its separately pinned
    # official launcher resolver. No client-supplied path, program or argv.
    current=Path("/opt/redimo-nexus/current")
    if not current.is_symlink() or current.lstat().st_uid:
        raise Failure("claude_unavailable")
    release=current.resolve(strict=True)
    if release.parent!=Path("/opt/redimo-nexus/releases") or not re.fullmatch(r"[a-f0-9]{64}",release.name):
        raise Failure("claude_unavailable")
    for path in (release,*release.parents):
        st=path.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid or st.st_mode & 0o022:
            raise Failure("claude_unavailable")
    module=release/"terminal_access.py"
    st=module.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid or st.st_mode & 0o022:
        raise Failure("claude_unavailable")
    sys.path.insert(0,str(release))
    try:
        from terminal_access import manager_launcher
        launcher=manager_launcher()
    finally:
        sys.path.pop(0)
    if launcher!=str(release/"claude-manager.sh"):
        raise Failure("claude_unavailable")
    return ["/usr/bin/bash",launcher,"open"]


def unique_fields(pairs):
    values=dict(pairs)
    if len(values)!=len(pairs):
        raise Failure("invalid_request")
    return values


def handle(peer):
    # Kernel peer credentials authenticate the connecting client.
    # No PAM credentials, terminal bytes, command strings or arbitrary paths
    # pass through this socket. Clients must map their own authorized UID.
    uid=os.getuid()
    with peer:
        peer.settimeout(3)
        try:
            if peer.family!=socket.AF_UNIX or not uid or uid!=os.geteuid():
                raise Failure("forbidden")
            _,caller,_=struct.unpack("3i",peer.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
            if not caller or (caller!=uid and caller!=pwd.getpwnam("nexus-console").pw_uid):
                raise Failure("forbidden")
            with peer.makefile("rb") as stream:
                raw=stream.readline(513)
            if len(raw)>512 or not raw.endswith(b"\n"):
                raise Failure("invalid_request")
            data=json.loads(raw,object_pairs_hook=unique_fields)
            if isinstance(data,dict) and data.get("op")=="codex-profile-status":
                if set(data)!={"op","generation","profile"}:
                    raise Failure("invalid_request")
                # Only packaged code; the personal service has a read-only filesystem.
                sys.path.insert(0,"/opt/redimo-nexus/current")
                try:
                    from codex_personal import run
                    state=run("status",data["generation"],data["profile"])
                finally:
                    sys.path.pop(0)
                reply={"ok":True,"state":state}
            else:
                reply=Windows().operation(data)
        except Failure as err:
            reply={"ok":False,"error":str(err)}
        except (ValueError,TypeError):
            reply={"ok":False,"error":"invalid_request"}
        except (OSError,KeyError,ImportError,RuntimeError,subprocess.SubprocessError):
            reply={"ok":False,"error":"component_unavailable"}
        try:
            peer.sendall(json.dumps(reply,separators=(",",":")).encode("ascii")+b"\n")
        except OSError:
            pass


def serve():
    uid=os.getuid()
    if not uid or uid!=os.geteuid() or os.environ.get("LISTEN_PID")!=str(os.getpid()) or os.environ.get("LISTEN_FDS")!="1":
        raise Failure("invalid_listener")
    with socket.socket(fileno=3) as listener:
        path="/run/redimo-nexus-pty-control/"+str(uid)+".sock"
        if listener.family!=socket.AF_UNIX or listener.getsockname()!=path or not listener.getsockopt(socket.SOL_SOCKET,socket.SO_ACCEPTCONN):
            raise Failure("invalid_listener")
        while True:
            peer,_=listener.accept()
            handle(peer)


def main():
    if sys.argv[1:]==["serve"]:
        serve()
        return
    if (not os.isatty(0) or len(sys.argv)!=4 or sys.argv[1]!="attach-existing"
            or sys.argv[3]!=str(os.getuid()) or os.getuid()!=os.geteuid()):
        raise Failure("authorized_terminal_required")
    Windows().operation({"op":"attach-existing","id":sys.argv[2]},attach=True)


if __name__=="__main__":
    try:
        main()
    except (Failure,OSError,subprocess.SubprocessError) as err:
        raise SystemExit(str(err) if isinstance(err,Failure) else "component_unavailable")
