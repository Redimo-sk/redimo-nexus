#!/usr/bin/python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Internal acceptance test for the disposable Ubuntu fixture. Never run on an installed server."""
import base64
import http.client
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
import pwd
import secrets
import socket
import subprocess
import sys
import time

import websocket

SOCKET = "/run/redimo-nexus-cockpit.sock"
USER = "qa-cockpit"
APP = "/cockpit+nexus"
FRAME = APP + "/@localhost/system/terminal.html"


def unix():
    sock = socket.socket(socket.AF_UNIX)
    sock.settimeout(8)
    sock.connect(SOCKET)
    return sock


def get(path, headers=None):
    con = http.client.HTTPConnection("localhost", timeout=8)
    con.sock = unix()
    con.request("GET", path, headers=headers or {})
    response = con.getresponse()
    result = (response.status, dict(response.getheaders()), response.read())
    con.close()
    return result


def ws(cookie, origin):
    return websocket.create_connection("ws://localhost"+APP+"/socket", socket=unix(),
                                       subprotocols=["cockpit1"], cookie=cookie, origin=origin, timeout=12)


def control(ws, **message):
    ws.send("\n"+json.dumps(message))


def main():
    import signal
    def expired(signum, frame):
        raise TimeoutError("disposable Cockpit acceptance deadline")
    signal.signal(signal.SIGALRM, expired)
    signal.alarm(45)
    assert Path("/etc/nexus-disposable-cockpit-test").read_text().strip() == "synthetic-only"
    assert os.getuid() == 0 and socket.gethostname() == "nexus-fixture"
    assert Path("/run/systemd/container").read_text().strip()=="systemd-nspawn"
    assert {name for _, name in socket.if_nameindex()} <= {"lo"}
    key = secrets.token_urlsafe(27)
    for name in (USER, "qa-other", "root"):
        subprocess.run(["chpasswd"], input=(name+":"+key+"\n").encode(), check=True)
    def login(name, credential=key):
        auth = base64.b64encode((name+":"+credential).encode()).decode()
        return get(APP+"/login",{"Authorization":"Basic "+auth})
    for name in ("qa-other","root"):
        status, _, _ = login(name)
        assert status in (401,403), ("wrong-identity", status)
    assert login(USER, secrets.token_urlsafe(27))[0] in (401,403)
    subprocess.run(["chage","-E","2000-01-01",USER],check=True)
    try:
        assert login(USER)[0] in (401,403)
    finally:
        subprocess.run(["chage","-E","-1",USER],check=True)
    status, headers, body = login(USER)
    assert status == 200 and isinstance(json.loads(body),dict), ("login",status)
    service_pid=subprocess.check_output(["systemctl","show","--property=MainPID","--value",
                                         "redimo-nexus-cockpit.service"],text=True).strip()
    fd_targets={os.readlink(fd) for fd in (Path("/proc")/service_pid/"fd").iterdir()}
    listening_tcp = {f"socket:[{line.split()[9]}]" for table in ("/proc/net/tcp","/proc/net/tcp6")
                     for line in Path(table).read_text().splitlines()[1:] if line.split()[3]=="0A"}
    assert fd_targets.isdisjoint(listening_tcp)
    assert os.stat(SOCKET).st_mode & 0o777 == 0o600
    cookie = SimpleCookie(headers["Set-Cookie"])
    assert "cockpit+nexus" in cookie
    cookie = cookie["cockpit+nexus"].OutputString(attrs=[])
    status, hdr, frame = get(FRAME, {"Cookie":cookie, "Accept-Encoding":"identity"})
    assert status==200 and b"terminal.js" in frame, ("frame",status)
    try:
        wrong = ws(cookie, "https://different.invalid")
    except (OSError,websocket.WebSocketException):
        pass
    else:
        try:
            assert wrong.recv() in ("", b""), "wrong origin admitted"
        finally:
            wrong.close()
    # Separate browser tabs create independent WebSockets under one native PAM login.
    import re
    def read_marker(conn, channel, pattern):
        text = ""
        for _ in range(60):
            data = conn.recv()
            if isinstance(data, str) and data.startswith(channel+"\n"):
                text += data[len(channel)+1:]
                match = re.search(pattern, text)
                if match:
                    return match
            if len(text)>65536 or not data:
                break
        raise AssertionError("Missing synthetic terminal result")

    # Exercise the issued-purpose channel under the same real PAM identity.
    # This process-local fixture pin is never installed or registered in Nexus.
    if len(sys.argv)==1:
        import hashlib
        from unittest.mock import patch
        from wsproto.events import TextMessage
        sys.path.insert(0,"/opt/qa-core")
        import terminal_access as term
        import tempfile
        private=tempfile.TemporaryDirectory(dir="/opt")
        program=Path(private.name)/"test-purpose"
        program.write_text('#!/bin/sh\n[ "$#" = 1 ] && [ "$1" = open ] && exec /usr/bin/id\n')
        program.chmod(0o755)
        program.parent.chmod(0o755)
        with patch.object(term,"CLAUDE_MANAGER_LAUNCHER",(program,hashlib.sha256(program.read_bytes()).hexdigest())):
            conn=ws(cookie,"http://localhost")
            try:
                assert json.loads(conn.recv()[1:])["command"]=="init"
                control(conn,command="init",version=1,host="localhost")
                window=term.Window("fixture",0,"claude_manager")
                op={"command":"open","payload":"stream","channel":"qapurpose","pty":True,"spawn":["/bin/sh"]}
                event=term.LocalControls(window).event(TextMessage(data="\n"+json.dumps(op)))
                conn.send(event.data)
                read_marker(conn,"qapurpose",r"uid=\d+\(qa-cockpit\)")
                print("PASS dedicated fixed application PTY under signed-in Ubuntu account",flush=True)
            finally:
                conn.close();private.cleanup()

    def terminal(channel, cwd, var):
        conn=ws(cookie,"http://localhost")
        hello=conn.recv()
        assert hello.startswith("\n") and json.loads(hello[1:])["command"]=="init"
        control(conn, command="init",version=1,host="localhost")
        control(conn, command="open",channel=channel,payload="stream",spawn=["/bin/sh"],pty=True)
        conn.send(channel+"\n"+f"cd {cwd} && NX_KEEP={var} && "+
                  "printf 'MARK_%s_%s_%s_%s_END\\n' ACTIVE \"$(id -un)\" \"$(hostname)\" \"$$\"\n")
        probe=read_marker(conn,channel,r"MARK_ACTIVE_qa-cockpit_([A-Za-z0-9.-]+)_(\d+)_END")
        assert probe.group(1)==socket.gethostname()
        proc=Path("/proc")/probe.group(2)
        assert proc.stat().st_uid == pwd.getpwnam(USER).pw_uid
        return conn, proc

    def foreground(conn,channel):
        conn.send(channel+"\nsh -c 'printf \"JOB_%s_END\\n\" \"$$\"; exec sleep 250'\n")
        proc=Path("/proc")/read_marker(conn,channel,r"JOB_(\d+)_END").group(1)
        assert proc.stat().st_uid == pwd.getpwnam(USER).pw_uid
        return proc

    def terminated(*processes):
        for _ in range(80):
            if all(not item.exists() for item in processes):
                return
            time.sleep(.25)
        raise AssertionError("Terminal process remained alive")

    first,shell1=terminal("qa1","/tmp","first")
    second,shell2=terminal("qa2","/","second")
    assert shell1!=shell2
    # Leave both connected and switch which stream is being read.
    second.send("qa2\nsleep 2 && printf 'KEPT_%s_%s_%s_END\\n' \"$$\" \"$PWD\" \"$NX_KEEP\"\n")
    first.send("qa1\nprintf 'KEPT_%s_%s_%s_END\\n' \"$$\" \"$PWD\" \"$NX_KEEP\"\n")
    read_marker(first,"qa1",f"KEPT_{shell1.name}_/tmp_first_END")
    job1=foreground(first,"qa1")
    read_marker(second,"qa2",f"KEPT_{shell2.name}_/_second_END")
    job2=foreground(second,"qa2")
    first.close()
    terminated(shell1,job1)
    assert shell2.exists() and job2.exists()
    unrelated=subprocess.Popen(["/bin/sleep","90"],user=USER,group=pwd.getpwnam(USER).pw_gid,extra_groups=[])
    try:
        started=time.monotonic()
        if sys.argv[1:] in (["--core-stop"], ["--core-crash"]):
            unit="redimo-nexus.service"
            def core():
                return int(subprocess.check_output(["systemctl","show",unit,"-p","MainPID","--value"]))
            core_pid=core()
            assert b"/opt/qa-core/nexus.py" in (Path("/proc")/str(core_pid)/"cmdline").read_bytes()
            if sys.argv[1]=="--core-crash":
                import signal
                os.kill(core_pid,signal.SIGKILL)
            else:
                subprocess.run(["systemctl","stop",unit],check=True)
            terminated(shell2,job2)
            elapsed=time.monotonic()-started
            second.abort()
            if sys.argv[1]=="--core-crash":
                for _ in range(40):
                    if core() not in (0,core_pid): break
                    time.sleep(.25)
                else:
                    raise AssertionError("Nexus did not restart")
            else:
                assert core()==0
        else:
            assert not sys.argv[1:]
            control(second,command="logout",disconnect=True)
            second.close()
            terminated(shell2,job2)
            elapsed=time.monotonic()-started
        assert unrelated.poll() is None
        print("PASS",sys.argv[1] if sys.argv[1:] else "logout",
              "one PAM login, two independent PTYs; last shell and job gone in %.2fs; unrelated user process preserved" % elapsed, flush=True)
    finally:
        unrelated.terminate()
        unrelated.wait(timeout=5)


if __name__=="__main__":
    main()
