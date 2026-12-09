# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Deterministic tests of the proof, grant and public origin policy."""
from email.message import Message
import hashlib
import ipaddress
from pathlib import Path
import socket
import sys
import json
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"foundation"))
import terminal_access as term
import lan_tls
import browser_owner


class TerminalTests(unittest.TestCase):
    def setUp(self):
        self.owners={b"one",b"two"}
        self.authority=term.Terminal(self.owners.__contains__)

    def test_packaged_manager_pins(self):
        release = Path(term.__file__).resolve().parent
        for name, expected in term.MANAGER_FILES.items():
            with self.subTest(name=name):
                self.assertEqual(hashlib.sha256((release / name).read_bytes()).hexdigest(), expected)

    def test_isolation_close_and_replay(self):
        first,slot=self.authority.open(b"one")
        second,_=self.authority.open(b"two")
        self.assertIsNone(self.authority.lookup({}))
        cookie,claimed,lease=self.authority.enter(first,None,term.session_proof(b"one",first))
        jar={lease.grant_name:cookie}
        self.assertEqual(slot,claimed)
        self.assertIsNone(self.authority.enter(first,None,term.session_proof(b"one",first)))
        self.assertEqual(self.authority.lookup(jar,slot).owner,b"one")
        self.assertIsNone(self.authority.enter(cookie))
        token2,slot2,other=self.authority.enter(second,None,term.session_proof(b"two",second))
        self.assertNotEqual(lease.grant_name,other.grant_name)
        self.assertNotEqual(lease.pam_name,other.pam_name)
        self.assertIsNone(self.authority.lookup(jar,slot2))
        jar[other.grant_name]=token2
        self.assertEqual(self.authority.lookup(jar,slot).owner,b"one")
        self.assertEqual(self.authority.lookup(jar,slot2).owner,b"two")
        self.authority.discard(b"one")
        self.assertIsNone(self.authority.lookup(jar,slot))
        self.assertEqual(self.authority.lookup(jar,slot2).owner,b"two")

    def test_expiry_rotation_revoke(self):
        with patch("terminal_access.time.monotonic",return_value=0):
            old,_=self.authority.open(b"one")
            for _ in range(5):self.authority.open(b"one")
            with self.assertRaisesRegex(ValueError,"terminal_capacity"):
                self.authority.open(b"one")
        with patch("terminal_access.time.monotonic",return_value=61):
            proof,_=self.authority.open(b"one")
            self.assertIsNone(self.authority.enter(old,None,term.session_proof(b"one",old)))
        with patch("terminal_access.time.monotonic",return_value=122):
            self.assertIsNone(self.authority.enter(proof,None,term.session_proof(b"one",proof)))
        proof,_=self.authority.open(b"one")
        cookie,ident,lease=self.authority.enter(proof,None,term.session_proof(b"one",proof))
        self.owners.clear()
        self.assertIsNone(self.authority.lookup({lease.grant_name:cookie},ident))

    def test_ticket_needs_the_proof_of_its_own_session(self):
        # Pokyn 11: a ticket is entered only with the proof of the session it was issued to.
        mine,_=self.authority.open(b"one")
        self.assertIsNone(self.authority.enter(mine))                                         # no session proof
        mine,_=self.authority.open(b"one")
        self.assertIsNone(self.authority.enter(mine,None,term.session_proof(b"two",mine)))    # another session
        self.assertIsNone(self.authority.enter(mine,None,term.session_proof(b"one",mine)))    # the failed try voided it
        mine,_=self.authority.open(b"one")
        self.assertIsNone(self.authority.enter(mine,None,"A"*43))                             # forged
        mine,_=self.authority.open(b"one")
        self.assertIsNotNone(self.authority.enter(mine,None,term.session_proof(b"one",mine)))
        self.assertIsNone(self.authority.enter(mine,None,term.session_proof(b"one",mine)))    # single use

    # R7 K4 2nd round (Pokyn 12)
    def test_entry_approves_the_window_only_after_every_check(self):
        # PAM 2: the window is not approved while the session check of the entry is still running,
        # and two concurrent entries of one ticket admit exactly one.
        import threading
        proof,ident=self.authority.open(b"one",uid=1000)
        lease=self.authority.leases[b"one"];window=lease.windows[ident]
        started,release=threading.Event(),threading.Event()
        def slow(owner):
            started.set();release.wait(5);return owner in self.owners
        self.authority.authorized=slow
        results=[]
        presented=term.session_proof(b"one",proof)
        workers=[threading.Thread(target=lambda:results.append(self.authority.enter(proof,None,presented))) for _ in range(2)]
        for t in workers:t.start()
        self.assertTrue(started.wait(5))
        self.assertFalse(window.entered,"approved while the entry is still being checked")
        self.assertIsNone(self.authority.sign_in(lease,window))
        release.set()
        for t in workers:t.join(5)
        self.assertEqual(sum(r is not None for r in results),1,"one ticket, one entry")
        self.assertTrue(window.entered)

    def test_failed_session_check_does_not_approve(self):
        proof,ident=self.authority.open(b"one",uid=1000)
        window=self.authority.leases[b"one"].windows[ident]
        self.owners.discard(b"one")
        self.assertIsNone(self.authority.enter(proof,None,term.session_proof(b"one",proof)))
        self.assertFalse(window.entered)

    def test_logout_without_own_lease_ends_every_window_of_the_unix_owner(self):
        # PAM 4: the logging-out session never opened a terminal; another session of the same owner did.
        proof,ident=self.authority.open(b"two",uid=1000)
        _,_,lease=self.authority.enter(proof,None,term.session_proof(b"two",proof))
        self.authority.open(b"three",uid=1001)
        self.owners.add(b"three")
        self.authority.discard(b"one",uid=1000)
        self.assertNotIn(b"two",self.authority.leases)
        self.assertTrue(lease.logout.is_set())
        self.assertIn(b"three",self.authority.leases,"another Unix owner keeps its windows")

    def test_owner_names_up_to_32_characters(self):
        # P2: Ubuntu accepts 32-character account names.
        account=lambda name:patch.object(term.pwd,"getpwuid",return_value=type("P",(),{"pw_name":name})())
        with account("a"*32):
            self.assertEqual(term.owner_name(1500),"a"*32)
        with account("a"*33):
            self.assertIsNone(term.owner_name(1500))

    def test_terminal_uses_the_same_session_identity_as_the_console(self):
        # h.owner_uid() (browser_sessions.uid) and terminal_authorized(term.sha(key)) use one digest.
        token="T"*43
        self.assertEqual(term.sha(token),browser_owner.digest(token))

    def test_every_session_issue_path_needs_a_device_for_the_terminal(self):
        # PAM 3: each way to issue a browser session; only device-bound ones open the terminal.
        sessions=browser_owner.BrowserSessions(lambda uid:True,lambda uid,instance:instance=="inst-1")
        class Remembered:
            def valid(self,uid,binding):return binding[1]=="fp-ok"
            def forget(self,uid,fp):pass
        sessions.remembered=Remembered()
        sessions.setup_allowed=lambda uid,instance:True
        def pair(enroll=None):                       # nexus.py:312 /browser/pair, first_device.py:237
            code="A"*26
            with sessions.lock:
                sessions.pending=(browser_owner.digest(code),browser_owner.elapsed()+60,1000)
            return sessions.exchange(code,enroll)
        cases={
            "pair code without device (nexus.py:312)":(pair(),None),
            "pair code with enrolled device (first_device.py:237)":(pair(lambda uid:("inst-1","fp-ok","tls")),1000),
            "first device claim (first_device.py:155)":(sessions.device_session(1000,"inst-1"),1000),
            "remembered device (first_device.py:248)":(sessions.device_session(1000,("inst-1","fp-ok","tls")),1000),
            "forgotten device (first_device.py:248)":(sessions.device_session(1000,("inst-1","fp-gone","tls")),None),
            "other console binding (first_device.py:155)":(sessions.device_session(1000,"inst-2"),None),
            "setup session (bootstrap_access.py:71)":(sessions.setup_session(1000,"inst-1"),1000),
        }
        for name,(token,want) in cases.items():
            with self.subTest(name):
                self.assertIsNotNone(token)
                self.assertEqual(sessions.uid_for_digest(browser_owner.digest(token),require_device=True),want)
        # Without require_device the console keeps accepting the pairing session (unchanged).
        self.assertEqual(sessions.uid_for_digest(browser_owner.digest(cases["pair code without device (nexus.py:312)"][0])),1000)

    def test_stream_closed_synchronously(self):
        proof,ident=self.authority.open(b"one")
        _,_,lease=self.authority.enter(proof,None,term.session_proof(b"one",proof))
        window=lease.windows[ident]
        self.authority.discard(b"one",ident)
        self.assertTrue(window.stopped.is_set())

    def test_cookie_and_scope(self):
        msg=Message()
        key="__Host-nxgrant-1234567890abcdef"
        msg["Cookie"]="unrelated=123; "+key+"=token"
        self.assertEqual(term.cookies(msg),{key:"token"})
        msg.replace_header("Cookie",key+"=one; "+key+"=two")
        self.assertEqual(term.cookies(msg),{})

    def test_scoped_vendor_control_metadata(self):
        from wsproto.events import TextMessage,BytesMessage
        local=term.LocalControls()
        fragment=TextMessage(data='\n{"command":"open","host":',message_finished=False)
        self.assertIsNone(local.event(fragment))
        with self.assertRaises(ValueError):
            local.event(TextMessage(data='"other.invalid","payload":"stream"}'))
        for data in ('\n{"command":"open","host":"localhost","host":"elsewhere.invalid"}',
                     '\n{"command":"open","payload":"http-stream2"}',
                     '\n{"command":"open","payload":"stream","port":443}'):
            with self.assertRaises(ValueError):term.LocalControls().event(TextMessage(data=data))
        valid='\n{"command":"open","host":"localhost","payload":"stream","spawn":["/bin/sh"]}'
        self.assertEqual(term.LocalControls().event(TextMessage(data=valid)).data,valid)
        for rows in (-1,0,65536,False,"25"):
            for command in ("options","open"):
                msg={"command":command,"payload":"stream","spawn":["/bin/sh"],"window":{"rows":rows,"cols":80}}
                checked=local.event(TextMessage(data="\n"+json.dumps(msg)))
                self.assertNotIn("window",json.loads(checked.data))
        resize='\n{"command":"options","channel":"1:4","window":{"rows":24,"cols":80}}'
        self.assertEqual(local.event(TextMessage(data=resize)).data,resize)
        ordinary=BytesMessage(data=b"1:2\nlocal terminal data")
        self.assertIs(term.LocalControls().event(ordinary),ordinary)

    def test_purpose_must_be_enabled_at_control_route(self):
        import io
        from types import SimpleNamespace
        def request(data=None, uid=None):
            h=SimpleNamespace(path="/terminal/status" if data is None else "/terminal/open",
                              command="GET" if data is None else "POST",
                              server=SimpleNamespace(terminal_origin="https://terminal.fixture.test"),
                              headers=Message(),owner_uid=lambda:uid,respond=lambda code,result:(code,json.loads(result)),
                              client_address=("127.0.0.1",40000))  # a real handler always has the peer address
            h.headers["Host"]="main.fixture.test"
            h.headers["Origin"]="https://main.fixture.test"
            h.headers["X-Nexus-Key"]="fixture"
            if data is not None:
                raw=json.dumps(data).encode()
                h.headers["Content-Type"]="application/json"
                h.headers["Content-Length"]=str(len(raw))
                h.rfile=io.BytesIO(raw)
            return self.authority.control(h)
        with patch.object(term,"installed",return_value=True):
            self.assertEqual(request()[1]["purposes"],[])
            self.assertEqual(request({"purpose":"claude_manager"})[0],503)
            self.assertEqual(request({"purpose":"anything"})[0],400)
            self.assertEqual(request({"program":"anything"})[0],400)
            self.assertEqual(request({})[0],200)
            with patch.object(term,"manager_launcher",return_value="/fixture/fixed-app"):
                self.assertEqual(request()[1]["purposes"],["claude_manager","claude_subscription"])
                self.assertEqual(request({"purpose":"claude_manager"})[0],200)
                self.assertEqual(request({"purpose":"claude_subscription"})[0],200)
                with patch("claude_manager.status", return_value={"login_state":"ready", "reported_at":"2026-01-01T10:00:00Z"}) as status:
                    code, response = request(uid=1234)
                    self.assertEqual(code, 200)
                    self.assertEqual(response["claude_personal"], {"login_state":"ready",
                        "reported_at":"2026-01-01T10:00:00Z", "automatic_calls":False})
                    status.assert_called_once_with(1234)

    def test_fixed_purpose_belongs_to_single_window(self):
        from wsproto.events import TextMessage
        self.assertIsNone(term.manager_launcher())
        _,ident=self.authority.open(b"one","claude_manager")
        _,ordinary=self.authority.open(b"one")
        w=self.authority.leases[b"one"].windows[ident]
        self.assertIsNone(self.authority.leases[b"one"].windows[ordinary].purpose)
        data={"command":"open","channel":"1:4","payload":"stream","spawn":["/bin/sh","-l"],
              "pty":True,"directory":"/","environ":["LANG=C"],"window":{"rows":24,"cols":80}}
        event=TextMessage(data="\n"+json.dumps(data))
        with self.assertRaises(ValueError):
            term.LocalControls(w).event(event)
        with patch.object(term,"manager_launcher",return_value="/fixture/fixed-app"):
            result=json.loads(term.LocalControls(w).event(event).data)
            self.assertEqual(result,{"command":"open","channel":"1:4","payload":"stream","spawn":["/usr/bin/bash","/fixture/fixed-app","open"],
                                     "pty":True,"environ":["TERM=xterm-256color"],"window":{"rows":24,"cols":80}})
            with self.assertRaises(ValueError):
                term.LocalControls(w).event(event)
            self.assertEqual(term.LocalControls().event(event).data,event.data)
        self.authority.discard(b"one",ident)
        self.assertIn(ordinary,self.authority.leases[b"one"].windows)

    def test_web_login_routes_only_explicit_owner_connection(self):
        import io,json
        from email.message import Message
        from unittest.mock import Mock
        import claude_connection as seats
        from wsproto.events import TextMessage
        cid="70e7edb4-8834-4c75-99e9-fe26c7372060"
        h=Mock()
        h.command="POST";h.path="/terminal/open";h.owner_uid.return_value=1001
        h.server.terminal_origin="https://localhost:8444"
        h.client_address=("127.0.0.1",31245)
        def post(data):
            payload=json.dumps(data,separators=(",",":")).encode()
            h.headers=Message()
            for k,v in (("Host","localhost:8443"),("Origin","https://localhost:8443"),("Content-Type","application/json"),("Content-Length",str(len(payload))),("X-Nexus-Key","fixture")): h.headers[k]=v
            h.rfile=io.BytesIO(payload);h.respond.reset_mock()
            self.authority._control(h)
            return h.respond.call_args.args
        with patch.object(self.authority,"offered",return_value=True),patch.object(term,"manager_launcher",return_value="/verified/manager"),patch.object(seats,"lease") as check:
            data={"purpose":term.CLAUDE_WEB_LOGIN,"connection_id":cid}
            self.assertEqual(post({"purpose":term.CLAUDE_WEB_LOGIN})[0],400)
            self.assertEqual(post(dict(data,connection_id="invalid"))[0],409)
            check.side_effect=seats.Unavailable("unknown_connection")
            self.assertEqual(post(data)[0],409);check.assert_called_with(cid,1001,stored=False)
            self.assertFalse(self.authority.leases)
            check.side_effect=None
            status,reply=post(data);self.assertEqual(status,200)
            w=self.authority.leases[term.sha("fixture")].windows[json.loads(reply)["window"]]
            self.assertEqual((w.connection_id,w.workspace_id),(cid,None))
            op={"command":"open","channel":"1","payload":"stream","spawn":["ignored"],"pty":True}
            event=TextMessage(data="\n"+json.dumps(op))
            result=json.loads(term.LocalControls(w).event(event).data)
            self.assertEqual(result["spawn"],["/usr/bin/bash","/verified/manager","--connection",cid,"web-login"])
            with self.assertRaises(ValueError):term.LocalControls(w).event(event)
            for purpose,action in (("claude_browser_disconnect","disconnect"),("claude_browser_restore","reconnect")):
                with patch.object(seats,"roster",return_value={cid:{}}) as roster:
                    status,reply=post(dict(data,purpose=purpose));self.assertEqual(status,200)
                    if action=="disconnect":roster.assert_called_once_with(1001)
                    else:check.assert_called_with(cid,1001,stored=True)
                    specific=self.authority.leases[term.sha("fixture")].windows[json.loads(reply)["window"]]
                    argv=json.loads(term.LocalControls(specific).event(event).data)["spawn"]
                    self.assertEqual(argv[-3:],["--connection",cid,action])
            h.owner_uid.return_value=None
            self.assertEqual(post(data)[0],403)

    def test_expired_actual_browser_session(self):
        sessions=browser_owner.BrowserSessions(lambda uid:True)
        with patch.object(browser_owner,"elapsed",return_value=100):
            token=sessions._session(1000,100)
            terminal=term.Terminal(lambda key:sessions.uid_for_digest(key)==1000)
            proof,ident=terminal.open(term.sha(token))
            cookie,_,lease=terminal.enter(proof,None,term.session_proof(term.sha(token),proof))
        with patch.object(browser_owner,"elapsed",return_value=100+browser_owner.SESSION_TTL):
            self.assertIsNone(terminal.lookup({lease.grant_name:cookie},ident))
            self.assertTrue(lease.logout.is_set())

    def test_manager_pins_match_shipped_files(self):
        import hashlib
        root=Path(term.__file__).resolve().parent
        sums=dict(reversed(line.split("  ",1)) for line in (root/"SHA256SUMS").read_text(encoding="ascii").splitlines())
        for name,expected in term.MANAGER_FILES.items():
            self.assertEqual(hashlib.sha256((root/name).read_bytes()).hexdigest(),expected,name)
            self.assertEqual(sums[name],expected,name)

    def test_logout_revokes_every_lease_of_the_unix_owner(self):
        first,a=self.authority.open(b"one",uid=1000)
        second,b=self.authority.open(b"two",uid=1000)
        _,_,lease=self.authority.enter(first,None,term.session_proof(b"one",first))
        self.authority.discard(b"one")
        self.assertEqual(self.authority.leases,{})
        self.assertTrue(lease.logout.is_set())
        self.assertIsNone(self.authority.enter(second,None,term.session_proof(b"two",second)))
        self.authority.open(b"one",uid=1000)
        self.authority.open(b"two",uid=1001)
        self.authority.discard(b"one")
        self.assertEqual(list(self.authority.leases),[b"two"])

    @patch.object(lan_tls,"PRIVATE",(ipaddress.IPv4Network("192.0.2.0/24"),))
    def test_terminal_san_and_dns(self):
        ip="192.0.2.87"
        cfg={"address":"192.0.2.3","clients":"192.0.2.0/24","hostname":"console.test","mode":"vault","terminal_host":"terminal.test"}
        get=lambda *_a,**_k:[(0,0,0,"",(cfg["address"],8443))]
        with patch("socket.getaddrinfo",side_effect=get),patch("ssl._ssl._test_decode_cert",return_value={"subjectAltName":[("DNS","terminal.test")]}):
            self.assertEqual(lan_tls.terminal_identity(cfg,"cert"),"terminal.test")
            self.assertIsNone(lan_tls.terminal_identity(dict(cfg,terminal_host="console.test"),"cert"))
            self.assertIsNone(lan_tls.terminal_identity(dict(cfg,mode="temporary"),"cert"))
        with patch("socket.getaddrinfo",return_value=[(0,0,0,"",(ip,8443))]):
            self.assertIsNone(lan_tls.terminal_identity(cfg,"cert"))
        with patch("socket.getaddrinfo",side_effect=get),patch("ssl._ssl._test_decode_cert",return_value={"subjectAltName":[("DNS","*.test")]}):
            self.assertIsNone(lan_tls.terminal_identity(cfg,"cert"))

class ManagerLauncherPinTests(unittest.TestCase):
    """The pinned launcher digests must name the exact bytes the installer copies into a release.

    setup-ubuntu.sh installs every public foundation file unchanged (install -m 0644), so the
    SHA-256 of the source file is the SHA-256 of the installed file. A change to the launcher
    without a reviewed update of MANAGER_FILES fails here instead of silently disabling the
    claude_manager purpose on the installed system."""

    def test_pins_match_release_files(self):
        import hashlib
        foundation=Path(term.__file__).resolve().parent
        public=set((foundation.parent/"tools"/"public-foundation-files.txt").read_text(encoding="utf-8").split())
        self.assertEqual(set(term.MANAGER_FILES),{"claude-manager.sh","claude_manager.py","nexus_mcp.py",
                                                 "manager_mcp_config.py","claude_manager_scope.py","claude_connection.py"})
        for name,expected in term.MANAGER_FILES.items():
            self.assertIn(name,public,name+" is not shipped in the release")
            actual=hashlib.sha256((foundation/name).read_bytes()).hexdigest()
            self.assertEqual(actual,expected,"%s changed: review it and update MANAGER_FILES in terminal_access.py"%name)

    def test_launcher_runs_through_bash(self):
        # Release files are 0644; the terminal never executes the launcher directly.
        import claude_manager
        self.assertTrue(claude_manager.COMMAND.startswith("bash /opt/redimo-nexus/current/claude-manager.sh"))


if __name__=="__main__":
    unittest.main()
