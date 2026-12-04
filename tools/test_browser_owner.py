# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run via tools/test-manager-bootstrap.sh browser with isolated MariaDB and no routes."""
import contextlib
import http.client
import json
import multiprocessing
import os
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import types
from http.server import ThreadingHTTPServer
from unittest.mock import patch

import browser_owner
import nexus


def serve(db, owner_path, local_port, tls_port, folder, permit, caller):
    @contextlib.contextmanager
    def fixture_tls(handler, enabled):
        assert enabled
        # This test exercises the application boundary over real TLS. The production
        # listener's CIDR, origin and certificate policy has separate tests.
        with ThreadingHTTPServer(("127.0.0.1", tls_port), handler) as server:
            server.nexus_https = True
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(folder/"cert", folder/"key")
            server.socket = context.wrap_socket(server.socket, server_side=True)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                yield
            finally:
                server.shutdown()

    original = browser_owner.local_owner_terminal
    def terminal(pid, uid):
        return bool(permit.value and caller == pid and uid == os.getuid()) or original(pid, uid)
    sys.argv = ["nexus", "--mariadb-socket", db, "--owner-socket", str(owner_path), "--port", str(local_port)]
    with patch.object(browser_owner, "local_owner_terminal", terminal), patch.dict(
            sys.modules, {"lan_tls":types.SimpleNamespace(listener=fixture_tls)}):
        nexus.main()


def check(db, work):
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                    "-nodes", "-keyout", str(work/"key"), "-out", str(work/"cert"), "-days", "1",
                    "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1"],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # A freshly minted certificate starts at wall-clock second precision. Allow
    # a small margin for a host clock adjustment without disabling verification.
    begins=ssl.cert_time_to_seconds(ssl._ssl._test_decode_cert(str(work/"cert"))["notBefore"])
    if begins+2>time.time():
        time.sleep(min(4,max(0,begins+2-time.time())))
    context = ssl.create_default_context(cafile=str(work/"cert"))
    with socket.socket() as a, socket.socket() as b:
        a.bind(("127.0.0.1", 0))
        b.bind(("127.0.0.1", 0))
        local_port, tls_port = a.getsockname()[1], b.getsockname()[1]
    path = work/"owner.sock"
    permit = multiprocessing.Value("b", False)
    proc = multiprocessing.Process(target=serve, args=(db,path,local_port,tls_port,work,permit,os.getpid()))
    proc.start()

    def api(route, method="GET", body=None, token="", tls=True, expected=200):
        client = (http.client.HTTPSConnection("127.0.0.1", tls_port, context=context, timeout=4) if tls else
                  http.client.HTTPConnection("127.0.0.1", local_port, timeout=4))
        try:
            client.request(method, route, json.dumps(body) if body is not None else None,
                           {"Content-Type":"application/json","X-Nexus-Key":token})
            reply = client.getresponse()
            assert reply.status == expected, (method,route,reply.status,expected)
            return json.loads(reply.read())
        finally:
            client.close()

    def console(command):
        with socket.socket(socket.AF_UNIX) as channel:
            channel.settimeout(4)
            channel.connect(str(path))
            channel.sendall(command.encode("ascii")+b"\n")
            with channel.makefile("rb") as wire:
                return wire.readline(100).strip().decode("ascii")

    try:
        for i in range(100):
            try:
                status = api("/browser/status")
                assert status["available"] is True and status["transport"] == "https"
                assert status.get("ubuntu_login", False) is False
                break
            except ConnectionRefusedError:
                assert proc.is_alive()
                time.sleep(.05)
        else:
            raise TimeoutError("test listener unavailable")
        assert console("BROWSER_ISSUE") == ""
        assert not browser_owner.local_owner_terminal(os.getpid(),os.getuid())
        permit.value = True
        code = console("BROWSER_OFFER")
        assert console("BROWSER_OFFER") == "SKIP"
        assert browser_owner.ALPHABET.fullmatch(code)
        api("/browser/pair","POST",{"code":code},tls=False,expected=403)
        ticket = console("SESSION")
        api("/pair","POST",{},ticket,expected=403)
        ssh = api("/pair","POST",{},ticket,tls=False)["session"]
        api("/consent",token=ssh,expected=403)
        token = api("/browser/pair","POST",{"code":code})["session"]
        api("/terminal/status",expected=403)
        assert api("/terminal/status",token=token,expected=403)["error"]=="risk_consent_required"
        api("/browser/pair","POST",{"code":code},expected=403)
        api("/consent",token=token,tls=False,expected=403)
        assert api("/setup",token=token,expected=403)["error"] == "risk_consent_required"
        terms = api("/consent",token=token)
        assert not terms["accepted"]
        payload = {"version":terms["version"],"sequence":terms["sequence"],"decision":"accept"}
        assert api("/consent","POST",payload,token)["accepted"]
        # A pairing-code session has no device binding: the terminal refuses it (R7 PAM 3).
        api("/terminal/status",token=token,expected=403)
        api("/terminal/open","POST",{},token,expected=403)
        api("/terminal/status",token=ssh,tls=False,expected=403)
        assert "revision" in api("/setup",token=token)
        api("/browser/logout","POST",{},token)
        api("/terminal/status",token=token,expected=403)
        api("/setup",token=token,expected=403)
        code = console("BROWSER_ISSUE")
        token = api("/browser/pair","POST",{"code":code})["session"]
        assert console("BROWSER_REVOKE") == "OK"
        api("/setup",token=token,expected=403)
        assert api("/consent",token=ssh,tls=False)["accepted"]
        print("PASS real TLS + owner Unix socket + MariaDB: owner binding, consent, SSH isolation, replay, logout, console revoke")
    finally:
        proc.terminate()
        proc.join(5)


def terminal_checks(work):
    uid, pid, leader = 56, 121, 97
    session = {"User":str(uid),"Type":"tty","Class":"user","Remote":"no",
               "Active":"yes","TTY":"tty1","Leader":str(leader)}
    device = work/"sys/class/tty/tty1"
    device.mkdir(parents=True)
    (device/"dev").write_text("4:1")
    for number in [pid, leader]:
        proc = work/"proc"/str(number)
        proc.mkdir(parents=True)
        (proc/"loginuid").write_text(str(uid))
        (proc/"stat").write_text(f"{number} (name with )) S 1 77 88 {os.makedev(4,1)} 77 0")
    with patch.object(browser_owner,"Path", side_effect=lambda path:work/path.lstrip("/")), patch.object(
            browser_owner,"logind_session", side_effect=lambda _:session):
        assert browser_owner.local_owner_terminal(pid,uid)
        for key, value in (("Remote","yes"),("Class","greeter"),("Active","no"),("TTY","pts/0"),("User","1")):
            with patch.dict(session,{key:value}):
                assert not browser_owner.local_owner_terminal(pid,uid)
        serial = work/"sys/class/tty/ttyS0"
        serial.mkdir(parents=True)
        (serial/"dev").write_text("4:64")
        for number in [pid, leader]:
            proc_stat = work/"proc"/str(number)/"stat"
            proc_stat.write_text(proc_stat.read_text().replace(str(os.makedev(4,1)), str(os.makedev(4,64))))
        with patch.dict(session,{"TTY":"ttyS0"}):
            assert browser_owner.local_owner_terminal(pid,uid)
            assert not browser_owner.local_owner_terminal(pid,0)
        session["TTY"]="ttyS0"
        stat_file = work/"proc"/str(pid)/"stat"
        stat_file.write_text(stat_file.read_text().replace(" 77 0"," 76 0"))
        assert not browser_owner.local_owner_terminal(pid,uid)
    print("PASS console attestation fixtures: physical, SSH, greeter, inactive, pseudo-TTY, wrong UID, background")


def output_boundary():
    import io
    import socket
    import sys
    from unittest.mock import MagicMock
    # The single public shell invocation cannot place a pairing value in stdout/stderr.
    fake="A"*26
    terminal=io.StringIO()
    fake_socket=MagicMock()
    fake_socket.__enter__.return_value.makefile.return_value.__enter__.return_value.readline.return_value=fake.encode()+b"\n"
    out,err=io.StringIO(),io.StringIO()
    with contextlib.ExitStack() as stack:
        stack.enter_context(contextlib.redirect_stdout(out))
        stack.enter_context(contextlib.redirect_stderr(err))
        stack.enter_context(patch.object(sys,"argv",["browser_owner.py","offer"]))
        stack.enter_context(patch.object(browser_owner,"local_owner_terminal",return_value=True))
        stack.enter_context(patch.object(os,"isatty",return_value=True))
        stack.enter_context(patch.object(Path,"is_file",return_value=True))
        stack.enter_context(patch.object(browser_owner,"refresh_owner_group"))
        opened=stack.enter_context(patch("builtins.open",side_effect=lambda name,*a,**kw:contextlib.nullcontext(terminal) if name=="/dev/tty" else None))
        stack.enter_context(patch.object(socket,"socket",return_value=fake_socket))
        browser_owner.main()
        assert opened.call_count==1 and fake in terminal.getvalue()
        terminal.seek(0); terminal.truncate()
        fake_socket.__enter__.return_value.makefile.return_value.__enter__.return_value.readline.return_value=b"PASSWORD_LOGIN\n"
        browser_owner.main()
        hint=terminal.getvalue()
        assert 'heslo Ubuntu' in hint and 'nexus-pripojit' in hint and fake not in hint
    assert not out.getvalue() and not err.getvalue()


def unit():
    manager = browser_owner.BrowserSessions(lambda uid: uid == 12)
    now = [1]
    with patch.object(browser_owner, "local_owner_terminal", return_value=True), patch.object(
            browser_owner,"elapsed",side_effect=lambda:now[0]):
        issue = lambda: manager.console_action(b"BROWSER_ISSUE\n", 4, 12)
        assert manager.console_action(b"BROWSER_ISSUE\n", 4, 13) is None
        offer = lambda: manager.console_action(b"BROWSER_OFFER\n", 4, 12)
        with patch.object(browser_owner, "local_owner_terminal", return_value=False):
            assert offer() is None
        assert manager.console_action(b"BROWSER_OFFER\n", 4, 13) is None
        manager.password_login_available=lambda:True
        assert offer()=="PASSWORD_LOGIN" and manager.pending is None
        assert manager.console_action(b"BROWSER_OFFER\n",4,13) is None
        explicit=issue()
        assert browser_owner.ALPHABET.fullmatch(explicit) and offer()=="SKIP"
        ordinary=manager.exchange(explicit)
        assert manager.uid(ordinary)==12 and manager.uid(ordinary,revoke=True)==12
        assert offer()=="PASSWORD_LOGIN" and manager.pending is None
        manager.password_login_available=lambda:False
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            responses=list(pool.map(lambda _:offer(),range(8)))
        assert responses.count("SKIP")==7
        offered=next(r for r in responses if r!="SKIP")
        assert browser_owner.ALPHABET.fullmatch(offered)
        old=manager.pending
        now[0]+=10
        assert offer()=="SKIP" and manager.pending==old
        signed=manager.exchange(offered)
        assert manager.uid(signed)==12 and offer()=="SKIP" and manager.uid(signed)==12
        assert manager.uid(signed,revoke=True)==12
        now[0]+=1
        assert browser_owner.ALPHABET.fullmatch(offer())
        for _ in range(15): assert manager.exchange("incorrect") is None
        manager.pending=None
        assert offer()=="SKIP" and manager.failures==15
        expired = issue()
        now[0] += 300
        assert manager.exchange(expired) is None
        first, second = issue(), issue()
        assert manager.exchange(first) is None
        for _ in range(15):
            assert manager.exchange("incorrect") is None
        assert manager.exchange(second) is None
        now[0] += 61
        token = manager.exchange(second)
        assert manager.uid(token) == 12
        now[0] += 8*3600
        assert manager.uid(token) is None
    print("PASS rate cap, boot clock, expiry, replacement, independent account denial")


if __name__ == "__main__":
    assert os.getuid() != 0
    unit()
    output_boundary()
    with tempfile.TemporaryDirectory() as work:
        terminal_checks(Path(work))
        check(sys.argv[1], Path(work))
