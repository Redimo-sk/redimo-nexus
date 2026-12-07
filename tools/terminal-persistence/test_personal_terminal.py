#!/usr/bin/python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded rehearsal with one newly created disposable Ubuntu login. No external traffic."""
import argparse
import contextlib
from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
import os
from pathlib import Path
import pty
import re
import select
import secrets
import pwd
import shutil
import shlex
import struct
import subprocess
import tempfile
import termios
import time
import uuid

FOUNDATION = Path(__file__).resolve().parents[2]/"foundation"


def cmd(*args, check=True):
    return subprocess.run(args, text=True, capture_output=True, timeout=15, check=check)


def wait(probe, reason):
    until = time.monotonic() + 15
    while time.monotonic() < until:
        result = probe()
        if result:
            return result
        time.sleep(0.1)
    raise RuntimeError(reason)


def fresh_uid():
    # A simultaneous disposable namespace can run a numeric UID lacking an
    # NSS entry in this WSL host. Exclude both active IDs and registered users.
    used = {u.pw_uid for u in pwd.getpwall()}
    for process in Path("/proc").glob("[0-9]*"):
        try:
            used.add(process.stat().st_uid)
        except FileNotFoundError:
            pass
    return next(uid for uid in secrets.SystemRandom().sample(range(45000,59000),200) if uid not in used)


def run(binary=None):
    assert os.geteuid() == 0 and cmd("tmux", "-V").stdout.strip() == "tmux 3.4"
    ident = "nxqa" + uuid.uuid4().hex[:28]
    with tempfile.TemporaryDirectory(prefix=ident+"-",dir="/var/tmp") as tmp, contextlib.ExitStack() as cleanup:
        stage = Path(tmp)
        stage.chmod(0o755)
        home = stage/"home"
        home.mkdir()
        cmd("useradd", "--uid", str(fresh_uid()), "--no-create-home", "--home-dir", str(home), "--shell", "/bin/bash", ident)
        cleanup.callback(cmd, "userdel", ident)
        info = pwd.getpwnam(ident)
        uid = info.pw_uid
        assert len(ident)==32
        owner_name=cmd("python3","-I","-c","import sys;sys.path.insert(0,sys.argv[1]);"
                       "from terminal_access import owner_name;print(owner_name(int(sys.argv[2])))",
                       str(FOUNDATION),str(uid)).stdout.strip()
        assert owner_name==ident
        cleanup.callback(cmd, "systemctl", "stop", f"user@{uid}.service", check=False)
        cleanup.callback(cmd, "loginctl", "terminate-user", ident, check=False)
        os.chown(home, uid, info.pw_gid)
        home.chmod(0o700)
        broker = ident[:24]+"svc"
        cmd("useradd","--uid",str(fresh_uid()),"--no-create-home","--shell","/usr/sbin/nologin",broker)
        cleanup.callback(cmd,"userdel",broker)
        broker_uid=pwd.getpwnam(broker).pw_uid
        mapping=stage/"passwd"
        mapping.write_text(ident+":x:"+str(uid)+":"+str(info.pw_gid)+":demo:"+str(home)+":/bin/bash\n"+
                           "nexus-console:x:"+str(broker_uid)+":"+str(info.pw_gid)+":service:/nonexistent:/usr/sbin/nologin\n")
        helper = stage/"attach-personal-terminal.py"
        shutil.copy(FOUNDATION/"attach-personal-terminal.py", helper)
        helper.chmod(0o755)
        unit = ident+"@"+str(uid)+".service"
        spec = Path("/run/systemd/system")/unit
        controller=ident+"ctl@"+str(uid)
        ctl_unit=Path("/run/systemd/system")/(controller+".service")
        ctl_socket=Path("/run/systemd/system")/(controller+".socket")
        names={"redimo-nexus-pty@%i.service":unit,"SocketUser=nexus-console":"SocketUser="+broker,
               "SocketGroup=nexus-owners":"SocketGroup="+ident}
        def scope(filename):
            source=(FOUNDATION/filename).read_text()
            for old,new in names.items():
                source=source.replace(old,new)
            return source
        synthetic_opt=stage/"opt"
        synthetic_opt.mkdir()
        if binary:
            version="b"*64
            release=synthetic_opt/"redimo-nexus/releases"/version
            release.mkdir(parents=True)
            for item in FOUNDATION.iterdir():
                if item.suffix in (".py",".sh"):
                    shutil.copyfile(item,release/item.name)
                    (release/item.name).chmod(0o644)
            (release.parents[1]/"current").symlink_to("releases/"+version)
            package=synthetic_opt/"redimo-nexus-claude"
            package.mkdir()
            shutil.copy(binary,package/"claude")
        fixture_scope="\n[Service]\nPrivateNetwork=yes\nPrivateTmp=no\nBindReadOnlyPaths="+str(synthetic_opt)+":/opt\n"
        with ctl_socket.open("x") as f:
            f.write(scope("redimo-nexus-pty-control.socket"))
        cleanup.callback(ctl_socket.unlink)
        with ctl_unit.open("x") as f:
            f.write(scope("redimo-nexus-pty-control.service").replace("/usr/lib/redimo-nexus/attach-personal-terminal.py",str(helper))+
                    fixture_scope+"BindReadOnlyPaths="+str(mapping)+":/etc/passwd\n")
        cleanup.callback(ctl_unit.unlink)
        with spec.open("x") as output:
            output.write((FOUNDATION/"redimo-nexus-pty.service").read_text()+fixture_scope)
        cleanup.callback(cmd, "systemctl", "daemon-reload")
        cleanup.callback(spec.unlink)
        cmd("systemctl", "daemon-reload")
        cmd("systemctl", "start", unit)
        cleanup.callback(cmd, "systemctl", "stop", unit)
        cmd("systemctl","start",controller+".socket")
        cleanup.callback(cmd,"systemctl","stop",controller+".socket",controller+".service",check=False)
        control="/run/redimo-nexus-pty-control/"+str(uid)+".sock"
        assert Path(control).lstat().st_uid==broker_uid and Path(control).parent.lstat().st_uid==0
        socket = "/run/redimo-nexus-pty/"+str(uid)+"/server"
        wait(lambda: Path(socket).is_socket(), "supervised socket unavailable")

        def tmux(*args):
            return cmd("runuser", "-u", ident, "--", "/usr/bin/tmux", "-N", "-S", socket, *args, check=False)

        ids = [uuid.uuid4().hex for _ in range(2)]
        target = ["window-" + window_id for window_id in ids]
        # Communicate through the actual activated socket. Assign only the testing
        # service's UID in its mount namespace; keep host accounts and groups intact.
        probe="""import socket,struct,sys
s=socket.socket(socket.AF_UNIX);s.settimeout(8);s.connect(sys.argv[1])
assert struct.unpack('3i',s.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1]==0
s.sendall(sys.argv[2].encode()+b'\\n')
print(s.makefile('r').readline().strip())"""
        def request(data,caller=broker_uid):
            result=cmd("setpriv","--reuid",str(caller),"--regid",str(info.pw_gid),"--clear-groups",
                       "python3","-I","-c",probe,control,json.dumps(data,separators=(",",":")))
            return json.loads(result.stdout)
        def operation(action, window_id, purpose="shell"):
            data={"op":action,"id":window_id}
            if action=="create":data["purpose"]=purpose
            return request(data)
        assert request({"op":"enumerate"})=={"ok":True,"windows":[]}
        assert request({"op":"enumerate"},uid)=={"ok":True,"windows":[]}
        assert request({"op":"enumerate"},pwd.getpwnam("nobody").pw_uid)=={"ok":False,"error":"forbidden"}
        assert request({"op":"enumerate"},0)=={"ok":False,"error":"forbidden"}
        assert operation("create",ids[0])["state"]=="created"
        assert operation("create",ids[0],"claude_manager")["error"]=="purpose_mismatch"
        assert operation("close",uuid.uuid4().hex)["error"]=="unknown_window"
        with ThreadPoolExecutor(max_workers=2) as requests:
            simultaneous=list(requests.map(lambda _:operation("create",ids[1]), range(2)))
        assert sorted(result["state"] for result in simultaneous)==["created","existing"]
        assert operation("create","wrong:scope")["error"]=="invalid_id"
        assert request({"op":"create","purpose":"shell","id":uuid.uuid4().hex,"argv":["true"]})["error"]=="invalid_request"
        assert sorted(i["id"] for i in request({"op":"enumerate"})["windows"])==sorted(ids)
        def field(name, slot=0):
            result = tmux("display-message", "-p", "-t", target[slot]+":0.0", "#{"+name+"}")
            return result.stdout.strip() if result.returncode == 0 else ""

        def sessions():
            result=cmd("loginctl","show-user",ident,"-p","Sessions","--value",check=False)
            return set(result.stdout.split())

        def login(number, slot=0):
            before=sessions()
            master, slave = pty.openpty()
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
            client_unit = ident+"-client-"+str(number)
            args = ["systemd-run", "--quiet", "--collect", "--wait", "--pty", "--unit", client_unit,
                    "-p", "PAMName=login", "-p", "User="+ident, "--setenv=TERM=xterm-256color",
                    "/usr/bin/python3", "-I", str(helper), "attach-existing", ids[slot],str(uid)]
            client = subprocess.Popen(args, stdin=slave, stdout=slave, stderr=slave)
            os.close(slave)
            cleanup.callback(os.close, master)
            cleanup.callback(cmd, "systemctl", "stop", client_unit, check=False)
            cleanup.callback(lambda: client.poll() is None and client.kill())
            def attached():
                if client.poll() is not None:
                    msg=os.read(master,4096).decode(errors="replace")
                    raise RuntimeError("synthetic client exited before attach: "+msg)
                return field("session_attached",slot) == "1"
            wait(attached, "login did not attach")
            new_sessions=sessions()-before
            assert len(new_sessions)==1
            session=new_sessions.pop()
            assert cmd("loginctl", "show-session", session, "-p", "User", "--value").stdout.strip()==str(uid)
            return master, session

        def received_title(fd, title):
            # Match an OSC control on the actual client PTY, never ordinary
            # terminal output or the tmux server's own metadata.
            data=b""
            deadline=time.monotonic()+6
            while time.monotonic()<deadline:
                if select.select([fd],[],[],0.1)[0]:
                    data=(data+os.read(fd,8192))[-32768:]
                    if re.search(rb"\x1b\][02];"+re.escape(title)+rb"(?:\x07|\x1b\\)",data):
                        return True
            return False

        def check_title(fd, slot, kind, value):
            # The shell built-in emits a synthetic label. printf waits on a
            # foreground read so an interactive prompt cannot overwrite it.
            os.write(fd,b"printf '\\033]"+kind+b";%s\\007' "+value+b"; read -r unused\r")
            assert received_title(fd,value), "attached PTY did not receive exact OSC title"
            assert field("pane_title",slot)==value.decode()
            assert tmux("show-options","-v","-t",target[slot],"status").stdout.strip()=="off"
            assert field("pane_height",slot)=="24", "status bar reserved a row"

        master, first = login(1)
        other, first_b = login(2, 1)
        check_title(master,0,b"0",b"qa-shell-alpha")
        check_title(other,1,b"2",b"qa-cli-beta")
        os.write(master,b"\r")
        os.write(other,b"\r")
        os.write(other, b"mkdir -p second && cd second; export WINDOW_TWO=still_working\r")
        wait(lambda: field("pane_current_path",1)==str(home/"second"), "wrong directory in second window")
        pid_b = int(field("pane_pid",1))
        birth_b = Path(f"/proc/{pid_b}/stat").read_text().rsplit(")",1)[1].split()[19]
        os.write(master, b"mkdir -p work && cd work; export NEXUS_QA_STATE=retained; seq 1 50; echo BEFORE_DISCONNECT; while [ ! -f ../allow-finish ]; do sleep .1; done; printf 'JOB_%s\\n' COMPLETE; touch ../finished\r")
        wait(lambda: field("pane_current_path")==str(home/"work"), "shell did not change directory")
        pid = int(field("pane_pid"))
        birth = Path(f"/proc/{pid}/stat").read_text().rsplit(")",1)[1].split()[19]
        assert unit in Path(f"/proc/{pid}/cgroup").read_text()
        assert pid != pid_b
        cmd("loginctl", "terminate-session", first_b)
        cmd("loginctl", "terminate-session", first)
        wait(lambda: not sessions(), "a PAM login remained")
        assert field("session_attached",1)=="0"
        wait(lambda: field("session_attached")=="0", "client survived termination")
        wait(lambda: cmd("loginctl", "show-session", first, check=False).returncode!=0, "login session still active")
        assert not (home/"finished").exists()
        (home/"allow-finish").touch()
        wait(lambda: (home/"finished").exists(), "foreground task stopped during logout")
        assert field("session_attached")=="0"
        master2, second = login(3)
        other2, second_b = login(4, 1)
        assert received_title(master2,b"qa-shell-alpha") and received_title(other2,b"qa-cli-beta")
        check_title(other2,1,b"2",b"qa-cli-beta-updated")
        os.write(other2,b"\r")
        assert int(field("pane_pid",1)) == pid_b
        assert Path(f"/proc/{pid_b}/stat").read_text().rsplit(")",1)[1].split()[19] == birth_b
        assert field("pane_current_path",1)==str(home/"second")
        assert first != second and int(field("pane_pid"))==pid
        assert Path(f"/proc/{pid}/stat").read_text().rsplit(")",1)[1].split()[19]==birth
        assert field("pane_current_path")==str(home/"work")
        os.write(master2,b'printf "SESSION_%s\\n" "$NEXUS_QA_STATE"\r')
        def transcript():
            return tmux("capture-pane","-p","-S","-","-t",target[0]+":0.0").stdout.splitlines()
        wait(lambda: "SESSION_retained" in transcript(),"original shell variable missing")
        lines=transcript()
        assert "1" in lines and "50" in lines and "BEFORE_DISCONNECT" in lines and "JOB_COMPLETE" in lines
        assert cmd("runuser","-u","nobody","--","tmux","-N","-S",socket,"has-session",check=False).returncode!=0
        # Name changes must not turn a close into a close of the wrong shell.
        tmux("rename-session","-t","="+target[0],"synthetic-first").check_returncode()
        tmux("rename-session","-t","="+target[1],target[0]).check_returncode()
        target[1]=target[0]
        assert operation("close",ids[0])["state"]=="closed"
        wait(lambda:not Path(f"/proc/{pid}").exists(),"close did not end the chosen process")
        assert operation("create",ids[0])["error"] == "window_ended"
        assert operation("close",ids[0])["state"]=="closed"
        # This is an actual PTY, so a failed stale attachment tests the target,
        # not just the helper's interactive input requirement.
        stale_command=shlex.join(["/usr/bin/python3","-I",str(helper),"attach-existing",ids[0],str(uid)])
        stale=cmd("runuser","-u",ident,"--","script","-qec",stale_command,"/dev/null",check=False)
        assert stale.returncode != 0 and "window_ended" in stale.stdout
        assert int(field("pane_pid",1))==pid_b and field("session_attached",1)=="1"
        cmd("loginctl", "terminate-session", second_b)
        wait(lambda:field("session_attached",1)=="0","second window did not detach")
        last,final_login=login(5,1)
        os.write(last,b'printf "SECOND_%s\\n" "$WINDOW_TWO"\r')
        wait(lambda: "SECOND_still_working" in tmux("capture-pane","-p","-t",target[1]).stdout.splitlines(),
             "remaining window lost its shell state")
        assert int(field("pane_pid",1))==pid_b
        cmd("loginctl", "terminate-session", final_login)
        assert operation("close",ids[1])["state"]=="closed"
        wait(lambda:not Path(f"/proc/{pid_b}").exists(),"last personal shell survived explicit close")
        assert operation("close",ids[1])["state"]=="closed"
        assert cmd("systemctl","is-active",unit).stdout.strip()=="active"
        wrong=shlex.join(["/usr/bin/python3","-I",str(helper),"attach-existing",ids[0],str(uid+1)])
        mismatch=cmd("runuser","-u",ident,"--","script","-qec",wrong,"/dev/null",check=False)
        assert mismatch.returncode and "authorized_terminal_required" in mismatch.stdout
        app_id=uuid.uuid4().hex
        outcome=operation("create",app_id,"claude_manager")
        if binary:
            assert outcome.get("state")=="created",outcome
            def official():
                for proc in Path("/proc").glob("[0-9]*"):
                    try:
                        if proc.stat().st_uid==uid and unit in (proc/"cgroup").read_text() and os.readlink(proc/"exe").endswith("/redimo-nexus-claude/claude"):
                            return True
                    except OSError:
                        pass
                return False
            wait(official,"official Claude was not running under synthetic personal UID")
            assert {"id":app_id,"purpose":"claude_manager"} in request({"op":"enumerate"})["windows"]
            assert operation("close",app_id)["state"]=="closed"
        else:
            assert outcome.get("ok")==False
        assert request({"op":"enumerate"})=={"ok":True,"windows":[]}
        cmd("systemctl","stop",unit)
        evidence=dict(owner_name_length=len(ident),osc_0_2=True,reattached_titles=2,status_rows=0,socket_peer_uid=0,controller_verified=True,claude_process_observed=bool(binary),tmux="3.4", PAM_sessions=5, windows=2, second_pid=pid_b, stale_attach_rejected=True, replay_create_rejected=True, first_login_terminated=True, jobs_completed_detached=1,
                              same_pane_pid=pid,same_starttime=True,same_directory=True,same_variable=True,
                              scrollback_verified=True,other_uid_denied=True,last_close_idempotent=True)
    assert cmd("getent","passwd",ident,check=False).returncode!=0 and not spec.exists()
    print(json.dumps({**evidence,"temporary_account_and_unit_removed":True}))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--disposable-ubuntu",action="store_true",required=True)
    parser.add_argument("--verified-claude-binary", type=Path)
    run(parser.parse_args().verified_claude_binary)
