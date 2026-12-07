# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Real-socket tests of the temporary-certificate terminal port (run via tools/test-terminal-port.sh).

The console listens on 8443 and the terminal on 8444 of the same private IP with the
same temporary certificate. A recording stand-in for the local Cockpit web service
shows exactly which headers leave the front door."""
import base64
import contextlib
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler
import io
import json
import logging
import os
from pathlib import Path
import socket
import socketserver
import ssl
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import lan_tls as lan
import terminal_access as term

ADDRESS = "192.168.241.8"  # check-public: allow private-ip (isolated network namespace fixture)
CLIENTS = "192.168.241.0/24"  # check-public: allow private-ip (isolated network namespace fixture)
CONSOLE = "https://" + ADDRESS + ":8443"
TICKETS = {}  # ticket -> session key it was issued to (the console computes the session proof)
OTHER_LAN = "192.168.241.9"  # check-public: allow private-ip (second LAN client fixture in the namespace)
TERMINAL = "https://" + ADDRESS + ":8444"
PAM = "synthetic-pam-session-value"
UNRELATED = "site-fixture=synthetic-unrelated"
LOG = io.StringIO()
UPSTREAM = []          # raw request heads seen by the Cockpit stand-in
UPSTREAM_TEXT = []     # decoded WebSocket text frames seen by the Cockpit stand-in
CLOCK = [0.0]          # added to the monotonic clock of the front door
NO_PASSWORD = [False]  # node step "terminal without the Ubuntu password" (pam_succeed_if for the owner)
OWNER_NAMES = {1000: "synthetic", 1001: "synthetic-two"}  # Unix uid -> Ubuntu account of the Nexus binding
UNIQUE_PAM = [False]   # like the real Cockpit: every successful login issues a new session cookie
TRACKED = {}           # test-only session -> (connected socket set, last disconnect time)
VALID_PAM = set()      # cookies issued in UNIQUE_PAM mode
CONVERSATIONS = {}     # conversation id -> user; password "synthetic-mfa" asks one more PAM question
real_monotonic = time.monotonic


class Upstream(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


class Cockpit(socketserver.BaseRequestHandler):
    """A minimal local cockpit-ws: login issues a session cookie, the socket upgrades."""
    def handle(self):
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.request.recv(4096)
            if not chunk:
                return
            head += chunk
        UPSTREAM.append(head.decode("latin-1"))
        lines = head.split(b"\r\n\r\n", 1)[0].decode("latin-1").split("\r\n")
        fields = {k.strip().lower(): v.strip() for k, v in (l.split(":", 1) for l in lines[1:] if ":" in l)}
        path = lines[0].split(" ")[1]
        if path == term.LOGIN:
            auth = fields.get("authorization", "")
            try:
                user, _, password = base64.b64decode(auth[6:], validate=True).decode().partition(":") if auth.startswith("Basic ") else ("", "", None)
            except ValueError:
                user, password = "", None
            conversation = auth.split(" ")[1] if auth.startswith("X-Conversation ") and auth.count(" ") >= 1 else None
            if password == "synthetic-mfa":
                ident = "conv" + os.urandom(6).hex()
                CONVERSATIONS[ident] = user
                self.request.sendall(b"HTTP/1.1 401 Unauthorized\r\nWWW-Authenticate: X-Conversation " + ident.encode() +
                                     b" UHJvbXB0\r\nContent-Length: 2\r\n\r\n{}")
                return
            # Like the real PAM stack: the right password, or no password for the owner with the node step,
            # or the answer to a pending conversation (Cockpit finds it by its id alone).
            if (password == "synthetic" or (password == "" and NO_PASSWORD[0] and user in OWNER_NAMES.values())
                    or (conversation and CONVERSATIONS.pop(conversation, None))):
                value = PAM
                if UNIQUE_PAM[0]:
                    value = "synthetic-pam-" + os.urandom(8).hex()
                    VALID_PAM.add(value)
                body = b'{"csrf-token":"synthetic"}'
                self.request.sendall(b"HTTP/1.1 200 OK\r\nSet-Cookie: " + term.COCKPIT_COOKIE.encode() + b"=" + value.encode() +
                                     b"; Path=/; HttpOnly\r\nContent-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)
            elif (track:=TRACKED.get(fields.get("cookie","").split("=",1)[-1])) and not track[0] and real_monotonic()-track[1]>20:
                self.request.sendall(b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 2\r\n\r\n{}")
            elif fields.get("cookie") in [term.COCKPIT_COOKIE + "=" + v for v in [PAM, *VALID_PAM]]:
                self.request.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")
            else:
                self.request.sendall(b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 2\r\n\r\n{}")
            return
        if path == term.WS:
            from wsproto.connection import Connection, ConnectionType
            from wsproto.events import TextMessage, CloseConnection
            accept = base64.b64encode(hashlib.sha1((fields["sec-websocket-key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
            self.request.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                                 b"Sec-WebSocket-Accept: " + accept + b"\r\nSec-WebSocket-Protocol: cockpit1\r\n\r\n")
            ws = Connection(ConnectionType.SERVER)
            held=fields.get("cookie","").split("=",1)[-1]
            track=TRACKED.get(held)
            if track is not None:
                track[0].add(self.request)
            if held in VALID_PAM:
                self.request.sendall(ws.send(TextMessage(data='\n{"command":"init","version":1}')))
            self.request.settimeout(65)
            try:
                while True:
                    data = self.request.recv(4096)
                    if not data:
                        return
                    ws.receive_data(data)
                    for event in ws.events():
                        if isinstance(event, TextMessage):
                            UPSTREAM_TEXT.append(event.data)
                        if isinstance(event, CloseConnection):
                            self.request.sendall(ws.send(event.response()))
                            return
            except OSError:
                return
            finally:
                if track is not None:
                    track[0].discard(self.request)
                    if not track[0]:
                        track[1]=real_monotonic()
        self.request.sendall(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n")


class Sessions:
    """Console owner sessions: bearer key -> Unix uid."""
    def __init__(self):
        self.keys = {}

    def add(self, key, uid):
        self.keys[key] = uid

    def uid(self, key):
        return self.keys.get(key)

    def authorized(self, digest):
        return any(term.sha(k) == digest for k in self.keys)


SESSIONS = Sessions()
GRANT = term.Terminal(SESSIONS.authorized)


class Console(BaseHTTPRequestHandler):
    """The console part of the shared handler, reduced to the terminal routes."""
    def log_message(self, fmt, *args):
        LOG.write("%s %s\n" % (self.address_string(), fmt % args))

    def respond(self, status, body, mime="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def owner_uid(self):
        return SESSIONS.uid(self.headers.get("X-Nexus-Key", ""))

    def terminal_request(self, parent, origin):
        return GRANT.serve(self, parent, origin)

    def do_GET(self):
        if self.path == "/owner-state":
            # Any console data needs the console credential; cookies never count.
            return self.respond(200 if self.owner_uid() is not None else 403, b"{}")
        if self.path.startswith("/terminal/") and self.owner_uid() is not None:
            return GRANT.control(self)
        return self.respond(403, b"{}")

    def do_POST(self):
        key = self.headers.get("X-Nexus-Key", "")
        if self.owner_uid() is None:
            return self.respond(403, b"{}")
        if self.path == "/browser/logout":
            SESSIONS.keys.pop(key)
            GRANT.discard(term.sha(key))
            return self.respond(200, b"{}")
        return GRANT.control(self)


def tls(port, source=None):
    raw = socket.create_connection((ADDRESS, port), timeout=5, source_address=(source, 0) if source else None)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx.wrap_socket(raw, server_hostname=ADDRESS)


def request(port, method, path, headers=(), body=b"", host=None, source=None):
    """Send exactly the given headers; host=False omits Host. source picks the client address."""
    if host is None:
        host = ADDRESS + ":" + str(port)
    lines = [f"{method} {path} HTTP/1.1"]
    if host is not False:
        lines.append("Host: " + host)
    lines += [f"{k}: {v}" for k, v in headers]
    if body:
        lines.append("Content-Length: " + str(len(body)))
    lines.append("Connection: close")
    with tls(port, source) as s:
        s.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + body)
        reply = http.client.HTTPResponse(s)
        reply.begin()
        return reply.status, reply.headers, reply.read()


def console_post(path, key, data):
    raw = json.dumps(data).encode()
    return request(8443, "POST", path, [("Origin", CONSOLE), ("X-Nexus-Key", key),
                                        ("Content-Type", "application/json")], raw)


NAV = [("Sec-Fetch-Site", "same-site"), ("Sec-Fetch-Mode", "navigate"), ("Sec-Fetch-Dest", "iframe")]
SAME = [("Sec-Fetch-Site", "same-origin"), ("Sec-Fetch-Mode", "cors"), ("Sec-Fetch-Dest", "empty")]


def entry_body(proof, key):
    """The console handoff form: the ticket and the proof of the session (sha256 of its key)."""
    return ("proof=" + proof + "&session=" + (term.session_proof(term.sha(key), proof) if key else "A" * 43)).encode()


def enter(proof, origin=CONSOLE, fetch=NAV, extra=(), source=None, key=None, body=None):
    headers = ([("Origin", origin)] if origin else []) + list(fetch) + list(extra) + [
        ("Content-Type", "application/x-www-form-urlencoded")]
    if body is None:
        body = entry_body(proof, key or TICKETS.get(proof))
    return request(8444, "POST", "/terminal/enter", headers, body, source=source)


def jar(set_cookies):
    return "; ".join(c.split(";", 1)[0] for c in set_cookies)


class TerminalPort(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(dir="/root")
        root = Path(cls.tmp.name)
        os.chmod(root, 0o755)
        assets = root / "assets"
        for name, body in (("systemd/terminal.html", b"<html><head></head><body>terminal</body></html>"),
                           ("static/login.html", b'<html><head><meta insert="dynamic_content_here" /></head><body>login</body></html>')):
            (assets / name).parent.mkdir(parents=True, exist_ok=True)
            (assets / name).write_bytes(body)
        for d in (assets, assets / "systemd", assets / "static"):
            os.chmod(d, 0o755)
        upstream_path = root / "cockpit.sock"
        cls.upstream = Upstream(str(upstream_path), Cockpit)
        os.chmod(upstream_path, 0o600)
        threading.Thread(target=cls.upstream.serve_forever, daemon=True).start()
        cls.patches = [patch.object(term, "ASSETS", assets), patch.object(term, "SOCKET", upstream_path),
                       patch.object(term.time, "monotonic", lambda: real_monotonic() + CLOCK[0]),
                       patch.object(term, "owner_name", OWNER_NAMES.get, create=True),
                       patch.object(term, "no_password_step", lambda name: NO_PASSWORD[0], create=True)]
        for p in cls.patches:
            p.start()
        lan.RUN = root / "run"
        lan.RUN.mkdir()
        lan.lan_vpn_peer.POLICY = root / "vpn-peer.json"   # absent: LAN only
        cls.config = {"mode": "temporary", "address": ADDRESS, "clients": CLIENTS}
        logging.basicConfig(stream=LOG, level=logging.DEBUG, force=True)
        cls.stack = lan.credentials(cls.config)
        cert, key, _ = cls.stack.__enter__()
        cls.cert_text = Path(cert).read_text()
        (root / "cert.pem").write_text(cls.cert_text)
        cls.cert = str(root / "cert.pem")
        cls.servers = lan.make_servers(Console, cls.config, cert, key)
        cls.serving = lan.serve(cls.servers)
        cls.serving.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.serving.__exit__(None, None, None)
        cls.stack.__exit__(None, None, None)
        for p in cls.patches:
            p.stop()
        cls.upstream.shutdown()
        cls.upstream.server_close()
        cls.tmp.cleanup()

    def setUp(self):
        CLOCK[0] = 0.0
        SESSIONS.keys.clear()
        with GRANT.lock:
            for owner in list(GRANT.leases):
                GRANT.discard(owner)
        self.key = "console-key-" + os.urandom(8).hex()
        SESSIONS.add(self.key, 1000)

    def ticket(self, key=None, purpose=None):
        status, _, body = console_post("/terminal/open", key or self.key, {"purpose": purpose} if purpose else {})
        self.assertEqual(status, 200, body)
        value = json.loads(body)
        self.assertEqual(value["entry"], TERMINAL + "/terminal/enter")
        TICKETS[value["proof"]] = key or self.key
        return value["proof"], value["window"]

    def entered(self, key=None):
        proof, window = self.ticket(key)
        status, headers, _ = enter(proof)
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], "/cockpit+nx" + window + "/@localhost/system/terminal.html")
        return window, jar(headers.get_all("Set-Cookie"))

    def frame(self, window):
        return "/cockpit+nx" + window + "/@localhost/system/terminal.html"

    # 1) Transport and identity
    def test_1_terminal_port_identity_and_listeners(self):
        self.assertEqual(lan.terminal_identity(self.config, self.cert), ADDRESS + ":8444")
        self.assertEqual(lan.terminal_identity(dict(self.config, terminal_port=9444), self.cert), ADDRESS + ":9444")
        for invalid in (8443, 80, 70000, "8444", True, 8444.0):
            self.assertIsNone(lan.terminal_identity(dict(self.config, terminal_port=invalid), self.cert))
        with patch("ssl._ssl._test_decode_cert", return_value={"subjectAltName": [("IP Address", "192.168.241.9")]}):  # check-public: allow private-ip (isolated network namespace fixture)
            self.assertIsNone(lan.terminal_identity(self.config, self.cert))
        self.assertIsNone(lan.terminal_identity(dict(self.config, hostname="console.test"), self.cert))
        self.assertEqual([(s.server_address[1], s.nexus_role, s.nexus_terminal_port, s.terminal_origin) for s in self.servers],
                         [(8443, "console", False, TERMINAL), (8444, "terminal", True, TERMINAL)])
        # Without a VPN peer neither socket shares its port (unchanged since f1de76a).
        self.assertEqual([s.socket.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT) for s in self.servers], [0, 0])
        self.assertEqual([s.vpn_peer for s in self.servers], [None, None])
        with patch.object(term, "installed", return_value=True):
            status, _, body = request(8443, "GET", "/terminal/status", [("X-Nexus-Key", self.key)])
        self.assertEqual((status, json.loads(body)["origin"]), (200, TERMINAL))

    def test_1_vault_mode_unchanged(self):
        cfg = {"mode": "vault", "address": ADDRESS, "clients": CLIENTS, "hostname": "console.test", "terminal_host": "terminal.test"}
        get = lambda *_a, **_k: [(0, 0, 0, "", (ADDRESS, 8443))]
        with patch("socket.getaddrinfo", side_effect=get), \
                patch("ssl._ssl._test_decode_cert", return_value={"subjectAltName": [("DNS", "terminal.test")]}):
            self.assertEqual(lan.terminal_identity(cfg, "cert"), "terminal.test")
            self.assertEqual(lan.terminal_identity(dict(cfg, terminal_port=9444), "cert"), "terminal.test")
        # An enrolled certificate keeps a single socket; the existing vault tests run unchanged.
        cfg = {"mode": "vault", "address": ADDRESS, "clients": CLIENTS, "terminal_host": ADDRESS}
        self.assertIsNone(lan.terminal_identity(cfg, self.cert))

    # 2) Exact Host:port per socket
    def test_2_misdirected_on_both_sockets(self):
        for port, wrong in ((8443, ADDRESS + ":8444"), (8444, ADDRESS + ":8443"), (8443, "other.invalid:8443"),
                            (8444, "other.invalid:8444"), (8443, ADDRESS), (8444, ADDRESS), (8443, ADDRESS + ":9999")):
            self.assertEqual(request(port, "GET", "/owner-state", [("X-Nexus-Key", self.key)], host=wrong)[0], 421, (port, wrong))
            self.assertEqual(request(port, "POST", "/terminal/enter", [("Origin", CONSOLE)], b"x", host=wrong)[0], 421, (port, wrong))
        self.assertEqual(request(8443, "GET", "/owner-state", [("X-Nexus-Key", self.key)])[0], 200)
        self.assertEqual(request(8444, "GET", "/owner-state")[0], 403)
        # Missing, duplicate or forwarded Host stays forbidden.
        self.assertEqual(request(8443, "GET", "/owner-state", host=False)[0], 403)
        self.assertEqual(request(8444, "GET", "/owner-state", [("Host", ADDRESS + ":8444")])[0], 403)
        self.assertEqual(request(8444, "GET", "/owner-state", [("X-Forwarded-Host", "x")])[0], 403)

    # 3) First navigation
    def test_3_enter_once_with_exact_console_origin(self):
        proof, window = self.ticket()
        for origin, fetch in ((None, NAV), (TERMINAL, NAV), ("https://other.invalid", NAV), (ADDRESS, NAV),
                              ("https://" + ADDRESS + ":9999", NAV), (CONSOLE, []),
                              (CONSOLE, [("Sec-Fetch-Site", "same-origin")] + NAV[1:]),
                              (CONSOLE, [("Sec-Fetch-Site", "cross-site")] + NAV[1:]),
                              (CONSOLE, [("Sec-Fetch-Site", "none")] + NAV[1:]),
                              (CONSOLE, NAV + [("Sec-Fetch-Site", "same-site")]),
                              (CONSOLE, NAV[:2] + [("Sec-Fetch-Dest", "document")])):
            self.assertEqual(enter(proof, origin, fetch)[0], 403, (origin, fetch))
        # Rejected attempts above never consumed the ticket; the console credential never opens it.
        self.assertEqual(enter(proof, extra=[("X-Nexus-Key", self.key)])[0], 403)
        status, headers, _ = enter(proof)
        self.assertEqual(status, 303)
        cookie = headers.get_all("Set-Cookie")
        self.assertEqual(len(cookie), 1)
        self.assertRegex(cookie[0], r"^__Host-nxgrant-[0-9a-f]{16}=[A-Za-z0-9_-]{43}; Path=/; Secure; HttpOnly; SameSite=None; Partitioned$")
        self.assertEqual(enter(proof)[0], 403, "second use")
        with GRANT.lock:
            stored = [w.proof for lease in GRANT.leases.values() for w in lease.windows.values()]
        self.assertNotIn(proof.encode(), b"".join(p or b"" for p in stored))
        self.assertTrue(all(p is None or len(p) == 32 for p in stored))

    def test_3_ticket_expires_after_60_seconds(self):
        proof, _ = self.ticket()
        CLOCK[0] = 60.0
        self.assertEqual(enter(proof)[0], 403)
        proof, _ = self.ticket()
        CLOCK[0] = 119.5
        self.assertEqual(enter(proof)[0], 303)

    def test_3_ticket_bound_to_owner_and_window(self):
        other = "console-key-other-" + os.urandom(4).hex()
        SESSIONS.add(other, 1001)
        theirs, their_window = self.ticket(other)
        mine, my_window = self.ticket()
        # The other owner logs out: their ticket is void, mine still works.
        self.assertEqual(console_post("/browser/logout", other, {})[0], 200)
        self.assertEqual(enter(theirs)[0], 403)
        self.assertEqual(enter(mine)[0], 303)
        # A closed window voids its ticket.
        closed, closed_window = self.ticket()
        self.assertEqual(console_post("/terminal/close", self.key, {"window": closed_window})[0], 200)
        self.assertEqual(enter(closed)[0], 403)
        window, cookies = self.entered()
        pending, pending_window = self.ticket()
        nav = [("Cookie", cookies)] + NAV
        self.assertEqual(request(8444, "GET", self.frame(window), nav)[0], 200)
        # The grant cookie does not open a window whose ticket was not used, nor another owner's window.
        self.assertEqual(request(8444, "GET", self.frame(pending_window), nav)[0], 403)
        SESSIONS.add(other, 1001)
        their_window2, their_cookies = self.entered(other)
        self.assertEqual(request(8444, "GET", self.frame(their_window2), [("Cookie", cookies)] + NAV)[0], 403)
        self.assertEqual(request(8444, "GET", self.frame(window), [("Cookie", their_cookies)] + NAV)[0], 403)
        self.assertNotEqual(my_window, their_window)

    def test_3_get_without_origin_needs_fresh_cookie(self):
        window, cookies = self.entered()
        self.assertEqual(request(8444, "GET", self.frame(window), NAV)[0], 403, "no cookie")
        self.assertEqual(request(8444, "GET", self.frame(window), [("Cookie", "__Host-nxgrant-0123456789abcdef=" + "A" * 43)] + NAV)[0], 403)
        status, headers, body = request(8444, "GET", self.frame(window), [("Cookie", cookies)] + NAV)
        self.assertEqual(status, 200)
        self.assertIn(b"login", body)
        self.assertIn("frame-ancestors " + CONSOLE, headers["Content-Security-Policy"])
        self.assertIn("connect-src 'self' wss://" + ADDRESS + ":8444", headers["Content-Security-Policy"])
        # A top-level or cross-site load is refused even with the cookie.
        self.assertEqual(request(8444, "GET", self.frame(window), [("Cookie", cookies), ("Sec-Fetch-Site", "same-site"),
                                                                  ("Sec-Fetch-Mode", "navigate"), ("Sec-Fetch-Dest", "document")])[0], 403)
        self.assertEqual(request(8444, "GET", self.frame(window), [("Cookie", cookies), ("Sec-Fetch-Site", "cross-site"),
                                                                  ("Sec-Fetch-Mode", "navigate"), ("Sec-Fetch-Dest", "iframe")])[0], 403)

    def login(self, window, cookies, extra=SAME):
        return request(8444, "GET", "/cockpit+nx" + window + term.LOGIN[len(term.PREFIX):],
                       [("Cookie", cookies + "; " + UNRELATED), ("Authorization", "Basic c3ludGhldGljOnN5bnRoZXRpYw==")] + list(extra))

    def websocket(self, window, cookies, origin=TERMINAL, site="same-origin"):
        s = tls(8444)
        headers = [f"GET /cockpit+nx{window}/socket HTTP/1.1", "Host: " + ADDRESS + ":8444", "Upgrade: websocket",
                   "Connection: Upgrade", "Sec-WebSocket-Version: 13", "Sec-WebSocket-Protocol: cockpit1",
                   "Sec-WebSocket-Key: " + base64.b64encode(os.urandom(16)).decode(), "Cookie: " + cookies + "; " + UNRELATED,
                   "Sec-Fetch-Mode: websocket", "Sec-Fetch-Dest: websocket", "Sec-Fetch-Site: " + site]
        if origin:
            headers.append("Origin: " + origin)
        s.sendall(("\r\n".join(headers) + "\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = s.recv(1024)
            if not chunk:
                break
            head += chunk
        return s, int(head.split(b" ")[1]) if head else 0

    def pam_session(self):
        window, cookies = self.entered()
        status, headers, _ = self.login(window, cookies)
        self.assertEqual(status, 200)
        pam = headers.get_all("Set-Cookie")
        self.assertEqual(len(pam), 1)
        self.assertRegex(pam[0], r"^__Host-nxpam-[0-9a-f]{16}=" + PAM + "; Path=/; Secure; HttpOnly; SameSite=None; Partitioned$")
        return window, cookies + "; " + jar(pam)

    # 4) Requests inside the frame
    def test_4_iframe_requests_need_exact_terminal_origin(self):
        window, cookies = self.pam_session()
        login = "/cockpit+nx" + window + "/login"
        for extra in ([("Origin", CONSOLE)] + SAME, [("Origin", "https://other.invalid")] + SAME,
                      NAV, [("Origin", TERMINAL)] + NAV, [("Sec-Fetch-Site", "cross-site")]):
            self.assertEqual(request(8444, "GET", login, [("Cookie", cookies)] + extra)[0], 403, extra)
        self.assertEqual(request(8444, "GET", login, [("Cookie", cookies), ("Origin", TERMINAL)] + SAME)[0], 200)
        # Changes other than the first navigation are not accepted at all.
        self.assertEqual(request(8444, "POST", login, [("Cookie", cookies), ("Origin", TERMINAL)] + SAME, b"x")[0], 403)
        for origin, site in ((None, "same-origin"), (CONSOLE, "same-site"), (CONSOLE, "same-origin"),
                             ("https://other.invalid", "cross-site"), (TERMINAL, "same-site"), (TERMINAL, "cross-site")):
            s, status = self.websocket(window, cookies, origin, site)
            s.close()
            self.assertEqual(status, 403, (origin, site))
        s, status = self.websocket(window, cookies)
        self.assertEqual(status, 101)
        s.close()

    # 5) Binding and revocation
    def test_5_logout_revokes_all_grants_and_pam_sessions_of_owner(self):
        second = "console-key-second-" + os.urandom(4).hex()
        SESSIONS.add(second, 1000)       # the same owner on another browser
        other = "console-key-other-" + os.urandom(4).hex()
        SESSIONS.add(other, 1001)
        window, cookies = self.pam_session()
        window2, cookies2 = self.entered(second)
        window3, cookies3 = self.entered(other)
        pending, _ = self.ticket()
        before = len(UPSTREAM_TEXT)
        s, status = self.websocket(window, cookies)
        self.assertEqual(status, 101)
        s.settimeout(5)
        self.assertEqual(console_post("/browser/logout", self.key, {})[0], 200)
        deadline = real_monotonic() + 5
        while '\n{"command":"logout"}' not in UPSTREAM_TEXT[before:] and real_monotonic() < deadline:
            time.sleep(.05)
        self.assertIn('\n{"command":"logout"}', UPSTREAM_TEXT[before:], "PAM session told to log out")
        try:
            rest = s.recv(64)
        except OSError:
            rest = b""
        self.assertTrue(rest == b"" or rest[:1] == b"\x88", rest)   # RFC 6455 close or end of stream
        s.close()
        nav = NAV
        self.assertEqual(request(8444, "GET", self.frame(window), [("Cookie", cookies)] + nav)[0], 403)
        self.assertEqual(request(8444, "GET", self.frame(window2), [("Cookie", cookies2)] + nav)[0], 403)
        self.assertEqual(self.login(window, cookies)[0], 403)
        self.assertEqual(enter(pending)[0], 403)
        # Another Unix owner is not affected.
        self.assertEqual(request(8444, "GET", self.frame(window3), [("Cookie", cookies3)] + nav)[0], 200)

    # 6) Cookies never go upstream or into logs; no cross-port login
    def test_6_cookies_never_upstream_or_logged(self):
        UPSTREAM.clear()
        mark = LOG.tell()
        proof, _ = self.ticket()
        status, headers, _ = enter(proof)
        window, cookies = headers["Location"].split("+nx", 1)[1][:16], jar(headers.get_all("Set-Cookie"))
        status, pam_headers, _ = self.login(window, cookies)
        self.assertEqual(status, 200)
        cookies += "; " + jar(pam_headers.get_all("Set-Cookie"))
        frame = request(8444, "GET", self.frame(window), [("Cookie", cookies + "; " + UNRELATED)] + NAV)
        self.assertEqual(frame[0], 200)
        self.assertIn(b"terminal", frame[2])
        s, status = self.websocket(window, cookies)
        self.assertEqual(status, 101)
        s.close()
        self.assertGreaterEqual(len(UPSTREAM), 3)
        for head in UPSTREAM:
            lines = head.split("\r\n")
            self.assertEqual([l for l in lines if l.lower().startswith("cookie")] in ([], ["Cookie: cockpit+nexus=" + PAM]), True, head)
            for secret in (self.key, proof, cookies.split(";")[0].split("=", 1)[1], "__Host-nx", "site-fixture", "X-Nexus-Key"):
                self.assertNotIn(secret, head)
            self.assertIn("Host: localhost", lines)
            self.assertIn("Origin: http://localhost", lines)
        logged = LOG.getvalue()[mark:]
        for secret in (self.key, proof, PAM, cookies.split(";")[0].split("=", 1)[1], "__Host-nx", "site-fixture"):
            self.assertNotIn(secret, logged)

    def test_6_cross_port_credentials(self):
        window, cookies = self.pam_session()
        # The console never accepts terminal cookies as a login ...
        for path in ("/owner-state", "/terminal/status", self.frame(window), "/cockpit+nx" + window + "/login"):
            self.assertEqual(request(8443, "GET", path, [("Cookie", cookies)])[0], 403, path)
        self.assertEqual(request(8443, "POST", "/terminal/open", [("Cookie", cookies), ("Origin", CONSOLE),
                                                                  ("Content-Type", "application/json")], b"{}")[0], 403)
        # ... and the terminal never accepts the console credential, with or without its cookies.
        for extra in ([("X-Nexus-Key", self.key)], [("X-Nexus-Key", self.key), ("Cookie", cookies)]):
            self.assertEqual(request(8444, "GET", self.frame(window), extra + NAV)[0], 403)
            self.assertEqual(request(8444, "GET", "/terminal/status", extra + SAME)[0], 403)
            self.assertEqual(request(8444, "POST", "/terminal/open", extra + [("Origin", TERMINAL), ("Content-Type", "application/json")] + SAME, b"{}")[0], 403)
        self.assertEqual(request(8444, "GET", "/owner-state", [("X-Nexus-Key", self.key)])[0], 403)

    # 7) Ordinary PAM login: no privilege option reaches Cockpit
    def test_7_login_is_ordinary_pam(self):
        UPSTREAM.clear()
        self.pam_session()
        login = [h for h in UPSTREAM if h.startswith("GET " + term.LOGIN + " ")]
        self.assertTrue(login)
        self.assertIn("X-Superuser: none", login[0].split("\r\n"))
        self.assertIn("Authorization: Basic ", login[0])

    # 8) K4: sign-in without the Cockpit form. Only the proxy, only with an entered window
    # ticket, and the Ubuntu name only from the Nexus account binding (never from the browser).
    def basic(self, value):
        return "Basic " + base64.b64encode(value.encode()).decode()

    def logins(self):
        return [h for h in UPSTREAM if h.startswith("GET " + term.LOGIN + " ") and "Authorization:" in h]

    def test_8a_no_form_with_node_step(self):
        NO_PASSWORD[0] = True
        self.addCleanup(NO_PASSWORD.__setitem__, 0, False)
        UPSTREAM.clear()
        window, cookies = self.entered()
        status, headers, body = request(8444, "GET", self.frame(window), [("Cookie", cookies)] + NAV)
        self.assertEqual(status, 200)
        self.assertIn(b"<body>terminal</body>", body, "the terminal opens without the Cockpit form")
        self.assertEqual([h.split("Authorization: ", 1)[1].split("\r\n", 1)[0] for h in self.logins()], [self.basic("synthetic:")])
        self.assertIn("X-Superuser: none", self.logins()[0].split("\r\n"))
        pam = headers.get_all("Set-Cookie")
        self.assertEqual(len(pam), 1)
        self.assertRegex(pam[0], r"^__Host-nxpam-[0-9a-f]{16}=" + PAM + "; Path=/; Secure; HttpOnly; SameSite=None; Partitioned$")
        s, status = self.websocket(window, cookies + "; " + jar(pam))
        s.close()
        self.assertEqual(status, 101)
        # Another Nexus owner is signed in as their own bound Ubuntu account, not as the first one.
        other = "console-key-other-" + os.urandom(4).hex()
        SESSIONS.add(other, 1001)
        UPSTREAM.clear()
        window2, cookies2 = self.entered(other)
        self.assertEqual(request(8444, "GET", self.frame(window2), [("Cookie", cookies2)] + NAV)[0], 200)
        self.assertEqual([h.split("Authorization: ", 1)[1].split("\r\n", 1)[0] for h in self.logins()], [self.basic("synthetic-two:")])

    def test_8b_without_node_step_the_form_stays(self):
        UPSTREAM.clear()
        window, cookies = self.entered()
        status, headers, body = request(8444, "GET", self.frame(window), [("Cookie", cookies)] + NAV)
        self.assertEqual(status, 200)
        self.assertIn(b"login", body)
        self.assertIsNone(headers.get("Set-Cookie"))
        self.assertEqual(self.login(window, cookies)[0], 200, "the form with the password still works")

    def test_broker_session_never_leaves_server_and_requires_exact_device(self):
        uid_by_digest = {term.sha(self.key):1000}
        with patch.object(GRANT,"session_uid",uid_by_digest.get):
            upstream_cookie = "synthetic-" + os.urandom(16).hex()
            VALID_PAM.add(upstream_cookie)
            self.addCleanup(VALID_PAM.discard,upstream_cookie)
            key = term.sha(self.key)
            self.assertFalse(GRANT.bind_personal(key,1001,upstream_cookie,60))
            self.assertFalse(GRANT.bind_personal(key,1000,upstream_cookie,0))
            self.assertTrue(GRANT.bind_personal(key,1000,upstream_cookie,60))
            self.assertFalse(GRANT.bind_personal(key,1000,upstream_cookie,60))
            self.assertEqual(len(GRANT.leases[key].windows),0)
            window, grant = self.entered()
            status, headers, body = request(8444,"GET",self.frame(window),[("Cookie",grant)]+NAV)
            self.assertEqual(status,200)
            self.assertIn(b"<body>terminal</body>",body)
            handle = jar(headers.get_all("Set-Cookie"))
            self.assertNotIn(upstream_cookie,handle)
            UPSTREAM.clear()
            ws,status = self.websocket(window,grant+"; "+handle)
            ws.close()
            self.assertEqual(status,101)
            self.assertTrue(any(term.COCKPIT_COOKIE+"="+upstream_cookie in line for line in UPSTREAM))
            del uid_by_digest[key]
            self.assertEqual(request(8444,"GET",self.frame(window),[("Cookie",grant+"; "+handle)]+NAV)[0],403)
            self.assertNotIn(key,GRANT.leases)

    def test_browser_login_acquires_terminal_only_after_existing_consent(self):
        from email.message import Message
        from bootstrap_access import BootstrapAccess
        from browser_owner import BrowserSessions
        from unittest.mock import Mock
        import secrets
        sessions=BrowserSessions(lambda uid:uid==1000,lambda uid,instance:instance=="install")
        consent=Mock()
        status={"accepted":False}
        consent.snapshot.return_value=status
        terminal=term.Terminal(lambda key:bool(status["accepted"]),
                               session_uid=lambda key:sessions.uid_for_digest(key,require_device=True))
        bootstrap=BootstrapAccess(None,sessions,consent,terminal)
        actor="unix:1000:synthetic"
        bootstrap.window=lambda:{"principal":actor,"instance_id":"install"}
        native="synthetic-"+os.urandom(16).hex()
        VALID_PAM.add(native)
        self.addCleanup(VALID_PAM.discard,native)
        calls=[]
        def broker(username,password,*,cockpit):
            calls.append(cockpit)
            return "authenticated",1000,native if cockpit else None
        def submit():
            data=json.dumps(dict(username="synthetic",password=secrets.token_urlsafe(27))).encode()
            headers=Message()
            for k,v in (("Host","localhost"),("Origin","https://localhost"),("Content-Type","application/json"),
                         ("Content-Length",str(len(data)))):
                headers[k]=v
            h=SimpleNamespace(https=lambda:True,headers=headers,rfile=io.BytesIO(data),
                              server=SimpleNamespace(terminal_origin=TERMINAL),respond=lambda code,body:(code,body))
            code,body=bootstrap.login(h)
            self.assertEqual(code,200)
            result=json.loads(body)
            self.assertEqual(set(result),{"session"})
            self.assertNotIn(native.encode(),body)
            return term.sha(result["session"])
        with patch("bootstrap_access.unix_actor",return_value=actor), patch("owner_password.verify_owner_login",broker):
            first=submit()
            self.assertNotIn(first,terminal.leases)
            status["accepted"]=True
            second=submit()
            self.assertEqual(calls,[False,True])
            self.assertNotEqual(first,second)
            self.assertNotIn(first,terminal.leases)
            self.assertEqual(terminal.leases[second].windows,{})
            self.assertEqual(terminal.leases[second].pam_value,native)
            terminal.discard(second)

    def test_explicit_first_login_binds_current_notice_only_to_authenticated_owner(self):
        import sqlite3
        from email.message import Message
        from pathlib import Path
        from bootstrap_access import BootstrapAccess
        from browser_owner import BrowserSessions
        from risk_consent import Consent, sqlite_schema

        actor = "unix:1000:testowner"
        db = sqlite3.connect(":memory:", check_same_thread=False)
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        sqlite_schema(db, actor)
        db.commit()
        consent = Consent(Path(__file__).resolve().parents[1]/"foundation"/"START.md", db=db)
        sessions = BrowserSessions(lambda uid:uid == 1000, lambda uid,instance:instance == "install")
        terminal = term.Terminal(lambda key:consent.snapshot(actor)["accepted"],
                                 session_uid=lambda key:sessions.uid_for_digest(key,require_device=True))
        bootstrap = BootstrapAccess(None, sessions, consent, terminal)
        bootstrap.window = lambda:{"principal":actor,"instance_id":"install"}
        native = "synthetic-" + os.urandom(16).hex()
        VALID_PAM.add(native)
        self.addCleanup(VALID_PAM.discard,native)
        calls = []
        password = os.urandom(16).hex()
        def broker(username, supplied, *, cockpit):
            calls.append(cockpit)
            if supplied != password:
                return "denied", None, None
            return "authenticated", 1000, native if cockpit else None

        def handler(data):
            message = json.dumps(data).encode()
            headers = Message()
            for key, value in (("Host","localhost"),("Origin","https://localhost"),("Content-Type","application/json"),
                               ("Content-Length",str(len(message)))):
                headers[key] = value
            return SimpleNamespace(https=lambda:True, headers=headers,rfile=io.BytesIO(message),
                                   server=SimpleNamespace(terminal_origin=TERMINAL),respond=lambda code,body:(code,body))
        def offer():
            offered = bootstrap.first_consent_offer(handler({}))
            self.assertEqual(offered["text"], consent.snapshot(actor)["text"])
            return dict(version=offered["version"],challenge=offered["challenge"],decision="accept")
        def submit(choice, user="testowner", secret=password):
            return bootstrap.login(handler(dict(username=user,password=secret,first_consent=choice)))

        with patch("bootstrap_access.unix_actor",side_effect=lambda uid:actor if uid==1000 else "other"), patch("owner_password.verify_owner_login",broker):
            stale = offer()
            original = bootstrap.offers[stale["challenge"]]
            bootstrap.offers[stale["challenge"]] = (0,*original[1:])
            self.assertEqual(submit(stale)[0],409)
            self.assertEqual(submit(dict(offer(),version="0"*64))[0],409)
            self.assertEqual(submit(offer(),"another")[0],403)
            self.assertEqual(calls, [])
            self.assertEqual(submit(offer(),secret="")[0],400)
            self.assertEqual(submit(offer(),secret="wrong")[0],403)
            with patch("owner_password.verify_owner_login",return_value=("authenticated",1001,None)):
                self.assertEqual(submit(offer())[0],403)
            self.assertFalse(terminal.leases)
            self.assertEqual(consent.snapshot(actor)["sequence"],0)
            choice, outstanding = offer(), offer()
            code, body = submit(choice)
            self.assertEqual(code,200)
            owner = term.sha(json.loads(body)["session"])
            self.assertEqual(terminal.leases[owner].pam_value,native)
            self.assertEqual(calls,[True,True])
            self.assertEqual(consent.snapshot(actor)["sequence"],1)
            terminal.discard(owner)
            self.assertEqual(submit(choice)[0],409)
            consent.decide(actor,dict(sequence=1,version=choice["version"],decision="decline"))
            self.assertEqual(submit(outstanding)[0],409)
            self.assertIsNone(bootstrap.first_consent_offer(handler({})))
            self.assertFalse(terminal.leases)
            self.assertEqual(calls,[True,True])

    def test_idle_broker_grant_stays_connected_for_45_seconds(self):
        uid_by_digest={term.sha(self.key):1000}
        native="synthetic-"+os.urandom(16).hex()
        VALID_PAM.add(native)
        self.addCleanup(VALID_PAM.discard,native)
        tracked=TRACKED[native]=[set(),real_monotonic()-21]
        self.addCleanup(TRACKED.pop,native,None)
        self.assertFalse(term.pam_is_active(native),"the fixture expires a disconnected Cockpit session")
        tracked[1]=real_monotonic()
        key=term.sha(self.key)
        with patch.object(GRANT,"session_uid",uid_by_digest.get):
            UPSTREAM.clear()
            self.assertTrue(GRANT.bind_personal(key,1000,native,65))
            time.sleep(45)
            self.assertEqual(len([s for s in UPSTREAM if s.startswith("GET "+term.WS+" ") and term.COCKPIT_COOKIE+"="+native in s]),1)
            self.assertEqual(len(tracked[0]),1)
            window,grant=self.entered()
            status,headers,body=request(8444,"GET",self.frame(window),[("Cookie",grant)]+NAV)
            self.assertEqual(status,200)
            self.assertIn(b"<body>terminal</body>",body)
            self.assertEqual(self.logins(),[])
            # Force only the synthetic upstream holder down. No automatic reauthentication.
            next(iter(tracked[0])).shutdown(socket.SHUT_RDWR)
            deadline=real_monotonic()+3
            while key in GRANT.leases and real_monotonic()<deadline:
                time.sleep(.02)
            self.assertNotIn(key,GRANT.leases)
            self.assertEqual(self.logins(),[])

    def test_idle_import_expires_and_ends_the_original_cockpit_login(self):
        uid_by_digest={term.sha(self.key):1000}
        upstream_cookie="synthetic-"+os.urandom(16).hex()
        VALID_PAM.add(upstream_cookie)
        self.addCleanup(VALID_PAM.discard,upstream_cookie)
        key=term.sha(self.key)
        with patch.object(GRANT,"session_uid",uid_by_digest.get):
            UPSTREAM_TEXT.clear()
            self.assertTrue(GRANT.bind_personal(key,1000,upstream_cookie,.15))
            deadline=real_monotonic()+3
            while real_monotonic()<deadline and (key in GRANT.leases or not any('"disconnect":true' in text for text in UPSTREAM_TEXT)):
                time.sleep(.02)
            self.assertNotIn(key,GRANT.leases)
            self.assertTrue(any('"disconnect":true' in text for text in UPSTREAM_TEXT))

    def test_personal_pam_reuse_requires_same_live_console_and_window(self):
        UNIQUE_PAM[0] = True
        self.addCleanup(UNIQUE_PAM.__setitem__, 0, False)
        UPSTREAM.clear()
        first, grant = self.entered()
        status, headers, _ = self.login(first, grant)
        self.assertEqual(status, 200)
        original = headers.get("Set-Cookie")
        self.assertTrue(original)
        second, grant = self.entered()
        def load(window, cookie):
            return request(8444, "GET", self.frame(window), [("Cookie", cookie)] + NAV)
        status, headers, body = load(second, grant)
        self.assertEqual(status, 200)
        self.assertIn(b"<body>terminal</body>", body)
        self.assertEqual(headers.get("Set-Cookie"), original)
        for uid in (1000, 1001):
            independent = "console-key-" + os.urandom(8).hex()
            SESSIONS.add(independent, uid)
            status, headers, body = load(*self.entered(independent))
            self.assertEqual(status, 200)
            self.assertIn(b"login", body)
            self.assertIsNone(headers.get("Set-Cookie"))
        VALID_PAM.clear()
        status, headers, body = load(second, grant)
        self.assertEqual(status, 200)
        self.assertIn(b"login", body)
        self.assertIsNone(headers.get("Set-Cookie"))
        self.assertEqual(len(self.logins()), 1)
        SESSIONS.keys.clear()
        self.assertEqual(load(second, grant)[0], 403)

    def test_8c_other_user_name_from_the_browser_is_refused(self):
        NO_PASSWORD[0] = True
        self.addCleanup(NO_PASSWORD.__setitem__, 0, False)
        window, cookies = self.entered()
        UPSTREAM.clear()
        login = "/cockpit+nx" + window + term.LOGIN[len(term.PREFIX):]
        for value in ("synthetic-two:", "synthetic-two:synthetic", "root:", "other:synthetic", "synthetic", ""):
            status = request(8444, "GET", login, [("Cookie", cookies), ("Authorization", self.basic(value))] + SAME)[0]
            self.assertEqual(status, 403, value)
        self.assertEqual(request(8444, "GET", login, [("Cookie", cookies), ("Authorization", "Basic !!")] + SAME)[0], 403)
        self.assertEqual(self.logins(), [], "a name typed in the browser never reaches Cockpit")

    def test_8d_missing_or_expired_ticket_signs_nobody_in(self):
        NO_PASSWORD[0] = True
        self.addCleanup(NO_PASSWORD.__setitem__, 0, False)
        UPSTREAM.clear()
        # Missing ticket: no grant cookie, a forged one, or a window that was never entered.
        proof, window = self.ticket()
        for cookie in ([], [("Cookie", "__Host-nxgrant-0123456789abcdef=" + "A" * 43)]):
            self.assertEqual(request(8444, "GET", self.frame(window), cookie + NAV)[0], 403)
        _, other_cookies = self.entered()
        self.assertEqual(request(8444, "GET", self.frame(window), [("Cookie", other_cookies)] + NAV)[0], 403, "window not entered")
        # Expired ticket: the window proof is older than 60 s.
        CLOCK[0] += 61
        self.assertEqual(enter(proof)[0], 403)
        self.assertEqual(request(8444, "GET", self.frame(window), [("Cookie", other_cookies)] + NAV)[0], 403)
        self.assertEqual(self.logins(), [], "no sign-in without a valid entered ticket")
        # A logged-out Nexus owner keeps no access either.
        window2, cookies2 = self.entered()
        self.assertEqual(console_post("/browser/logout", self.key, {})[0], 200)
        self.assertEqual(request(8444, "GET", self.frame(window2), [("Cookie", cookies2)] + NAV)[0], 403)
        self.assertEqual(self.logins(), [])

    def test_8e_unbound_account_gets_no_automatic_sign_in(self):
        NO_PASSWORD[0] = True
        self.addCleanup(NO_PASSWORD.__setitem__, 0, False)
        unbound = "console-key-unbound-" + os.urandom(4).hex()
        SESSIONS.add(unbound, 4242)          # no Ubuntu account behind this binding
        UPSTREAM.clear()
        window, cookies = self.entered(unbound)
        status, _, body = request(8444, "GET", self.frame(window), [("Cookie", cookies)] + NAV)
        self.assertEqual((status, b"login" in body), (200, True))
        self.assertEqual(self.logins(), [])
        self.assertEqual(self.login(window, cookies)[0], 403, "no name to bind: the form login is refused too")

    # R7 K4 P2: concurrent windows of one session share one Cockpit login (unique cookies like Cockpit).
    def test_8f_concurrent_windows_keep_a_working_cookie(self):
        NO_PASSWORD[0] = UNIQUE_PAM[0] = True
        self.addCleanup(NO_PASSWORD.__setitem__, 0, False)
        self.addCleanup(UNIQUE_PAM.__setitem__, 0, False)
        windows = [self.entered() for _ in range(3)]
        UPSTREAM.clear()
        results = [None] * 3
        def load(i):
            window, cookies = windows[i]
            results[i] = request(8444, "GET", self.frame(window), [("Cookie", cookies)] + NAV)
        threads = [threading.Thread(target=load, args=(i,)) for i in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        for i, (status, headers, body) in enumerate(results):
            self.assertEqual(status, 200)
            self.assertIn(b"<body>terminal</body>", body)
            pam = headers.get_all("Set-Cookie")
            s, ws = self.websocket(windows[i][0], windows[i][1] + "; " + jar(pam))
            s.close()
            self.assertEqual(ws, 101, "window %d got a cookie the proxy no longer accepts" % i)
        self.assertEqual(len(self.logins()), 1, "one Cockpit login for the session")

    # R7 K4 P2: a PAM conversation continues only for the window and session it was started for.
    def test_8g_conversation_bound_to_window_and_session(self):
        mine, cookies = self.entered()
        login = lambda window, jar_, auth: request(8444, "GET", "/cockpit+nx" + window + term.LOGIN[len(term.PREFIX):],
                                                   [("Cookie", jar_), ("Authorization", auth)] + SAME)
        status, headers, _ = login(mine, cookies, self.basic("synthetic:synthetic-mfa"))
        self.assertEqual(status, 401)
        challenge = headers["WWW-Authenticate"]
        self.assertTrue(challenge.startswith("X-Conversation conv"), challenge)
        ident = challenge.split(" ")[1]
        answer = "X-Conversation " + ident + " QW5zd2Vy"
        # Another session (another owner) and another window of the same session cannot continue it.
        other = "console-key-other-" + os.urandom(4).hex()
        SESSIONS.add(other, 1001)
        theirs, their_cookies = self.entered(other)
        second, _ = self.entered()
        UPSTREAM.clear()
        self.assertEqual(login(theirs, their_cookies, answer)[0], 403, "another session")
        self.assertEqual(login(second, cookies, answer)[0], 403, "another window")
        self.assertEqual(login(mine, cookies, "X-Conversation conv-unknown QW5zd2Vy")[0], 403, "unknown id")
        self.assertEqual(self.logins(), [], "nothing reaches Cockpit")
        status, headers, _ = login(mine, cookies, answer)
        self.assertEqual(status, 200, "the window that started it continues")
        self.assertTrue(headers.get_all("Set-Cookie"))
        self.assertEqual(login(mine, cookies, answer)[0], 403, "a finished conversation is not reused")

    # R7 PAM 2: the window is not approved while its entry is still being checked.
    def test_9f_window_not_approved_during_entry(self):
        first, cookies = self.entered()
        proof, window = self.ticket()
        started, release = threading.Event(), threading.Event()
        calls = [0]
        def slow(owner):
            calls[0] += 1
            if calls[0] == 1:
                started.set()
                release.wait(5)
            return SESSIONS.authorized(owner)
        result = []
        with patch.object(GRANT, "authorized", slow):
            t = threading.Thread(target=lambda: result.append(enter(proof)[0]))
            t.start()
            self.assertTrue(started.wait(5))
            self.assertEqual(request(8444, "GET", self.frame(window), [("Cookie", cookies)] + NAV)[0], 403,
                             "approved before the entry finished")
            release.set()
            t.join(10)
        self.assertEqual(result, [303])
        self.assertEqual(request(8444, "GET", self.frame(window), [("Cookie", cookies)] + NAV)[0], 200)

    # 9) Pokyn 10: the window ticket is bound to the verified Nexus owner session, its device and the
    # client that requested it; short-lived and single-use; void after logout and device revocation.
    def ws_closes(self, window, cookies, revoke):
        s, status = self.websocket(window, cookies)
        self.assertEqual(status, 101)
        s.settimeout(6)
        revoke()
        started = real_monotonic()
        try:
            while s.recv(4096):
                pass
        except OSError:
            pass
        s.close()
        return real_monotonic() - started

    def test_9a_ticket_from_another_session_or_client_is_refused(self):
        other = "console-key-other-" + os.urandom(4).hex()
        SESSIONS.add(other, 1000)       # the same owner, another browser session
        theirs, their_window = self.ticket(other)
        # A ticket requested by one client cannot be entered from another client.
        self.assertEqual(enter(theirs, source=OTHER_LAN)[0], 403, "ticket entered from another client")
        self.assertEqual(enter(theirs)[0], 403, "a refused attempt voids the ticket")
        # Another session's grant cookie never opens this session's window, and vice versa.
        window, cookies = self.entered()
        window2, cookies2 = self.entered(other)
        self.assertEqual(request(8444, "GET", self.frame(window2), [("Cookie", cookies)] + NAV)[0], 403)
        self.assertEqual(request(8444, "GET", self.frame(window), [("Cookie", cookies2)] + NAV)[0], 403)
        # The window and its grant cookie only serve the client that requested the ticket.
        self.assertEqual(request(8444, "GET", self.frame(window), [("Cookie", cookies)] + NAV, source=OTHER_LAN)[0], 403)
        self.assertEqual(request(8444, "GET", "/cockpit+nx" + window + term.LOGIN[len(term.PREFIX):],
                                 [("Cookie", cookies), ("Authorization", "Basic c3ludGhldGljOnN5bnRoZXRpYw==")] + SAME,
                                 source=OTHER_LAN)[0], 403)
        self.assertEqual(request(8444, "GET", self.frame(window), [("Cookie", cookies)] + NAV)[0], 200)

    def test_9e_ticket_of_another_session_from_the_same_address_is_refused(self):
        # Pokyn 11: the same client address, another Nexus session (the same owner on another
        # browser, and another signed-in user). The address check alone would let them in.
        same_owner = "console-key-same-owner-" + os.urandom(4).hex()
        other_user = "console-key-other-user-" + os.urandom(4).hex()
        SESSIONS.add(same_owner, 1000)
        SESSIONS.add(other_user, 1001)
        for thief in (same_owner, other_user):
            proof, window = self.ticket()
            UPSTREAM.clear()
            self.assertEqual(enter(proof, key=thief)[0], 403, "entered with another session's proof")
            self.assertEqual(enter(proof)[0], 403, "the failed try voids the ticket")
            proof, window = self.ticket()
            self.assertEqual(enter(proof, body=("proof=" + proof).encode())[0], 403, "ticket without a session proof")
            # R7 P3: a malformed handoff is refused before the ticket is read and does not consume it:
            # the issuing session's correct proof right after it still enters.
            self.assertEqual(enter(proof)[0], 303, "the malformed try did not consume the ticket")
            proof, window = self.ticket()
            self.assertEqual(enter(proof, key="console-key-not-a-session")[0], 403, "forged session proof")
            self.assertEqual(UPSTREAM, [], "nothing reaches Cockpit")
        # The issuing session itself still enters from the same address.
        proof, window = self.ticket()
        self.assertEqual(enter(proof)[0], 303)

    def test_9b_ticket_after_logout_is_refused(self):
        proof, window = self.ticket()
        entered, cookies = self.entered()
        pam_window, pam_cookies = self.pam_session()
        took = self.ws_closes(pam_window, pam_cookies, lambda: self.assertEqual(console_post("/browser/logout", self.key, {})[0], 200))
        self.assertLess(took, 4, "open terminal closed after logout")
        self.assertEqual(enter(proof)[0], 403)
        self.assertEqual(request(8444, "GET", self.frame(entered), [("Cookie", cookies)] + NAV)[0], 403)
        self.assertEqual(console_post("/terminal/open", self.key, {})[0], 403)

    def test_9c_ticket_after_device_revocation_is_refused(self):
        # Device revocation ends the session in the session authority (BROWSER_REVOKE or a forgotten
        # device: uid_for_digest() is None); the terminal is not told separately.
        proof, window = self.ticket()
        entered, cookies = self.entered()
        pam_window, pam_cookies = self.pam_session()
        took = self.ws_closes(pam_window, pam_cookies, lambda: SESSIONS.keys.pop(self.key))
        self.assertLess(took, 4, "open terminal closed after device revocation")
        self.assertEqual(enter(proof)[0], 403)
        self.assertEqual(request(8444, "GET", self.frame(entered), [("Cookie", cookies)] + NAV)[0], 403)
        self.assertEqual(console_post("/terminal/open", self.key, {})[0], 403)

    def test_9d_ticket_is_single_use_and_short_lived(self):
        proof, window = self.ticket()
        self.assertEqual(enter(proof)[0], 303)
        self.assertEqual(enter(proof)[0], 403, "second use")
        self.assertEqual(enter(proof, source=OTHER_LAN)[0], 403, "second use from another client")
        late, _ = self.ticket()
        CLOCK[0] += 61
        self.assertEqual(enter(late)[0], 403, "older than 60 s")



PEER = "100.64.0.7"     # check-public: allow private-ip (isolated network namespace fixture, RFC 6598)
PEER2 = "100.64.0.8"    # check-public: allow private-ip (isolated network namespace fixture, RFC 6598)
STRANGER = "100.64.0.9"  # check-public: allow private-ip (isolated network namespace fixture, RFC 6598)
TWO = {"interface": "nxtest", "clients": [PEER + "/32", PEER2 + "/32"]}
OLD = {"interface": "nxtest", "client": PEER + "/32"}


def refused(port, source):
    """The listener drops the connection before TLS: no HTTP answer at all."""
    try:
        request(port, "GET", "/owner-state", source=source)
    except (OSError, http.client.HTTPException):
        return True
    return False


def device_lo(calls, fail_from=None):
    """Stand-in for lan_vpn_peer.bind_device: a real SO_BINDTODEVICE, but on lo.

    In the namespace all local traffic arrives on lo, so the device-bound VPN
    socket wins over the LAN socket of the same port, exactly as the WireGuard
    socket does for its interface on the host."""
    def bind(sock, ifindex):
        calls.append(sock)
        if fail_from is not None and len(calls) >= fail_from:
            raise PermissionError("synthetic VPN binding failure")
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, b"lo\0")
    return bind


def wireguard_link(argv, **_kw):
    """Stand-in for `ip -j -d link show dev nxtest`: a native WireGuard link with index 1."""
    assert argv[:6] == ["/usr/sbin/ip", "-j", "-d", "link", "show", "dev"] and argv[6] == "nxtest", argv
    return SimpleNamespace(stdout=json.dumps([{"ifindex": 1, "linkinfo": {"info_kind": "wireguard"}}]).encode())


class NoPasswordStep(unittest.TestCase):
    """K4: the proxy tries the form-free sign-in only when the node step covers exactly this owner."""
    def test_private_stack_rule(self):
        guard = "auth requisite pam_succeed_if.so quiet user = %s\n"
        rule = "auth       sufficient   pam_succeed_if.so quiet_fail user = %s\n"
        rest = "auth       substack     common-auth\n"
        cases = [(guard % "qa" + rule % "qa" + rest, True),
                 (guard % "qa" + rule.replace("quiet_fail", "quiet") % "qa" + rest, True),   # r1 of the step
                 (guard % "qa" + rest, False), (guard % "qa" + rule % "qb" + rest, False),
                 (guard % "qb" + rule % "qa" + rest, False), (rest + guard % "qa" + rule % "qa", False),
                 (guard % "qa" + rule.replace("sufficient", "optional") % "qa", False), ("", False)]
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "pam"
            with patch.object(term, "PRIVATE_PAM", f):
                self.assertFalse(term.no_password_step("qa"), "missing private stack")
                for text, want in cases:
                    f.write_text(text)
                    self.assertEqual(term.no_password_step("qa"), want, text)

    def test_owner_name_only_from_the_binding(self):
        for uid in (None, 0, 999, "1000", True, 1000.0):
            self.assertIsNone(term.owner_name(uid), uid)
        account = lambda name: patch.object(term.pwd, "getpwuid", return_value=type("P", (), {"pw_name": name})())
        with account("qa-x"):
            self.assertEqual(term.owner_name(1500), "qa-x")
        for bad in ("Bad Name", "a:b", "", "x" * 40):
            with account(bad):
                self.assertIsNone(term.owner_name(1500), bad)
        with patch.object(term.pwd, "getpwuid", side_effect=KeyError(1500)):
            self.assertIsNone(term.owner_name(1500))


class TerminalVpn(unittest.TestCase):
    """Split mode with a VPN policy: the VPN console also offers the terminal origin.

    The policy is a real root-owned vpn-peer.json read by lan_vpn_peer; only the
    WireGuard interface lookup and the device binding are stood in."""
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(dir="/root")
        root = Path(cls.tmp.name)
        os.chmod(root, 0o755)
        assets = root / "assets"
        (assets / "systemd").mkdir(parents=True)
        (assets / "systemd/terminal.html").write_bytes(b"<html><head></head><body>terminal</body></html>")
        for d in (assets, assets / "systemd"):
            os.chmod(d, 0o755)
        upstream_path = root / "cockpit.sock"
        cls.upstream = Upstream(str(upstream_path), Cockpit)
        os.chmod(upstream_path, 0o600)
        threading.Thread(target=cls.upstream.serve_forever, daemon=True).start()
        cls.patches = [patch.object(term, "ASSETS", assets), patch.object(term, "SOCKET", upstream_path),
                       patch.object(term, "owner_name", OWNER_NAMES.get, create=True)]
        for p in cls.patches:
            p.start()
        lan.RUN = root / "run"
        lan.RUN.mkdir()
        lan.lan_vpn_peer.POLICY = root / "vpn-peer.json"
        logging.basicConfig(stream=LOG, level=logging.DEBUG, force=True)
        cls.cfg = {"mode": "temporary", "address": ADDRESS, "clients": CLIENTS}
        cls.stack = lan.credentials(cls.cfg)
        cls.cert, cls.key_path, _ = cls.stack.__enter__()
        cls.open = []

    @classmethod
    def tearDownClass(cls):
        for serving in cls.open:
            serving.__exit__(None, None, None)
        cls.stack.__exit__(None, None, None)
        for p in cls.patches:
            p.stop()
        cls.upstream.shutdown()
        cls.upstream.server_close()
        cls.tmp.cleanup()

    def setUp(self):
        SESSIONS.keys.clear()
        with GRANT.lock:
            for owner in list(GRANT.leases):
                GRANT.discard(owner)
        self.key = "console-key-" + os.urandom(8).hex()
        SESSIONS.add(self.key, 1000)

    def start(self, console_port, cfg, policy=TWO, fail_from=None, extra=(), serve=True):
        lan.lan_vpn_peer.POLICY.write_text(json.dumps(policy))
        os.chmod(lan.lan_vpn_peer.POLICY, 0o644)
        calls = []
        with patch.object(lan, "PORT", console_port), \
                patch.object(lan.lan_vpn_peer.subprocess, "run", side_effect=wireguard_link), \
                patch.object(lan.lan_vpn_peer.socket, "if_nametoindex", side_effect=lambda name: 1), \
                patch.object(lan.lan_vpn_peer, "bind_device", side_effect=device_lo(calls, fail_from)), \
                contextlib.ExitStack() as stack:
            for p in extra:
                stack.enter_context(p)
            servers = lan.make_servers(Console, cfg, self.cert, self.key_path)
        if serve:
            serving = lan.serve(servers)
            serving.__enter__()
            self.open.append(serving)
        return servers, calls

    @staticmethod
    def shape(servers):
        return [(s.server_address[1], s.nexus_role, s.nexus_terminal_port, s.terminal_origin,
                 None if s.vpn_peer is None else tuple(map(str, s.vpn_peer)),
                 s.socket.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT) != 0) for s in servers]

    def enter_from(self, source, console, terminal):
        """Nexus login on the VPN console, then the terminal entry on the VPN terminal socket."""
        origin, parent = "https://%s:%d" % (ADDRESS, terminal), "https://%s:%d" % (ADDRESS, console)
        with patch.object(term, "installed", return_value=True):
            status, _, body = request(console, "GET", "/terminal/status", [("X-Nexus-Key", self.key)], source=source)
            self.assertEqual((status, json.loads(body).get("origin")), (200, origin), (source, body))
            status, _, body = request(console, "POST", "/terminal/open", [("Origin", parent), ("X-Nexus-Key", self.key),
                                      ("Content-Type", "application/json")], b"{}", source=source)
        self.assertEqual(status, 200, body)
        ticket = json.loads(body)
        self.assertEqual(ticket["entry"], origin + "/terminal/enter")
        form = [("Content-Type", "application/x-www-form-urlencoded")]
        entry = entry_body(ticket["proof"], self.key)
        # Separate-port policy on the VPN terminal socket: wrong Origin, a top-level
        # document and the console credential are refused before the proof is used.
        for bad in ([("Origin", origin)] + NAV, [("Origin", "https://%s:8443" % ADDRESS)] + NAV,
                    [("Origin", parent), ("Sec-Fetch-Site", "same-site"), ("Sec-Fetch-Mode", "navigate"), ("Sec-Fetch-Dest", "document")],
                    [("Origin", parent), ("X-Nexus-Key", self.key)] + NAV):
            self.assertEqual(request(terminal, "POST", "/terminal/enter", bad + form, entry, source=source)[0], 403, bad)
        status, headers, _ = request(terminal, "POST", "/terminal/enter", [("Origin", parent)] + NAV + form, entry, source=source)
        self.assertEqual(status, 303)
        self.assertEqual(headers["Referrer-Policy"], "no-referrer")
        self.assertEqual(headers["Location"], "/cockpit+nx" + ticket["window"] + "/@localhost/system/terminal.html")
        return ticket["window"], jar(headers.get_all("Set-Cookie"))

    # a) + b) two authorized clients reach console and terminal; a third and the LAN do not
    def test_a_vpn_console_offers_terminal_to_each_authorized_client(self):
        console, terminal = 9443, 9444
        origin = "https://%s:%d" % (ADDRESS, terminal)
        servers, calls = self.start(console, dict(self.cfg, terminal_port=terminal))
        both = (PEER, PEER2)
        self.assertEqual(self.shape(servers), [
            (console, "console", False, origin, None, True),
            (console, "console", False, origin, both, True),
            (terminal, "terminal", True, origin, None, True),
            (terminal, "terminal", True, origin, both, True)])
        self.assertEqual([c.fileno() for c in calls], [servers[1].socket.fileno(), servers[3].socket.fileno()])
        for source in both:
            self.enter_from(source, console, terminal)
        # A third VPN address and a LAN client never reach the VPN sockets.
        for source in (STRANGER, ADDRESS):
            self.assertTrue(refused(terminal, source), source)
            self.assertTrue(refused(console, source), source)
        for vpn_socket in (servers[1], servers[3]):
            self.assertEqual([vpn_socket.verify_request(None, (a, 1)) for a in (PEER, PEER2, STRANGER, ADDRESS)],
                             [True, True, False, False])
        # b) The LAN terminal socket keeps the configured subnet: no VPN client.
        self.assertEqual([servers[2].verify_request(None, (a, 1)) for a in (PEER, PEER2, ADDRESS)], [False, False, True])

    # Pokyn 2: the older single-client policy still works and admits only that client
    def test_b_older_single_client_policy(self):
        console, terminal = 9743, 9744
        origin = "https://%s:%d" % (ADDRESS, terminal)
        servers, _ = self.start(console, dict(self.cfg, terminal_port=terminal), policy=OLD)
        self.assertEqual([row[4] for row in self.shape(servers)], [None, (PEER,), None, (PEER,)])
        self.assertEqual(servers[3].terminal_origin, origin)
        self.enter_from(PEER, console, terminal)
        for source in (PEER2, STRANGER, ADDRESS):
            self.assertTrue(refused(terminal, source), source)

    # c) a failed VPN terminal binding keeps both consoles; only the VPN console loses the terminal
    def test_c_vpn_terminal_bind_failure_keeps_console(self):
        console, terminal = 9543, 9544
        origin = "https://%s:%d" % (ADDRESS, terminal)
        mark = LOG.tell()
        servers, calls = self.start(console, dict(self.cfg, terminal_port=terminal), fail_from=2)
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.shape(servers), [
            (console, "console", False, origin, None, True),
            (console, "console", False, None, (PEER, PEER2), True),
            (terminal, "terminal", True, origin, None, True)])
        self.assertIn("Nexus VPN terminal listener unavailable", LOG.getvalue()[mark:])
        self.assertEqual(request(console, "GET", "/owner-state", [("X-Nexus-Key", self.key)], source=PEER)[0], 200)
        with patch.object(term, "installed", return_value=True):
            status, _, body = request(console, "GET", "/terminal/status", [("X-Nexus-Key", self.key)], source=PEER)
        self.assertEqual((status, json.loads(body)), (200, {"available": False, "reason": "terminal_origin_unavailable"}))
        # b) Only the LAN terminal socket remains on the port: a VPN client is refused there.
        self.assertTrue(refused(terminal, PEER))

    # d) vault mode with a VPN policy: one shared socket per network, as in f1de76a
    def test_d_vault_mode_with_peer_unchanged(self):
        console = 9643
        cfg = {"mode": "vault", "address": ADDRESS, "clients": CLIENTS, "terminal_host": "terminal.test"}
        get = lambda *_a, **_k: [(0, 0, 0, "", (ADDRESS, console))]
        decode = lan.ssl._ssl._test_decode_cert
        names = lambda path: dict(decode(path), subjectAltName=(("IP Address", ADDRESS), ("DNS", "terminal.test")))
        servers, calls = self.start(console, cfg, extra=(patch("socket.getaddrinfo", side_effect=get),
                                                         patch("ssl._ssl._test_decode_cert", side_effect=names)))
        origin = "https://terminal.test:%d" % console
        self.assertEqual(self.shape(servers), [(console, "console", False, origin, None, True),
                                               (console, "console", False, origin, (PEER, PEER2), True)])
        self.assertEqual(len(calls), 1)

    # Pokyn 2: a wrong or wider policy starts no VPN listener; the LAN console and terminal run
    def test_e_invalid_policy_fails_closed(self):
        invalid = [{"interface": "nxtest", "clients": [PEER + "/31"]},
                   {"interface": "nxtest", "clients": ["100.64.0.0/10"]},  # check-public: allow private-ip (refused RFC 6598 range fixture)
                   {"interface": "nxtest", "client": PEER + "/32", "clients": [PEER + "/32"]},
                   {"interface": "nxtest", "clients": []},
                   {"interface": "nxtest", "clients": PEER + "/32"},
                   {"interface": "nxtest", "clients": [PEER + "/32", PEER + "/32"]},
                   {"interface": "nxtest", "clients": [PEER]},
                   {"interface": "nxtest", "clients": [ADDRESS + "/32"]},
                   {"interface": "nxtest", "clients": [7]},
                   {"interface": "nxtest", "clients": ["100.64.0.%d/32" % i for i in range(1, 34)]},
                   {"interface": "nxtest"}]
        for i, policy in enumerate(invalid):
            console, terminal = 9800 + 2 * i, 9801 + 2 * i
            mark = LOG.tell()
            servers, calls = self.start(console, dict(self.cfg, terminal_port=terminal), policy=policy, serve=i == 0)
            origin = "https://%s:%d" % (ADDRESS, terminal)
            self.assertEqual(self.shape(servers), [(console, "console", False, origin, None, False),
                                                   (terminal, "terminal", True, origin, None, False)], policy)
            self.assertEqual(calls, [], policy)
            self.assertIn("Nexus HTTPS VPN listener unavailable", LOG.getvalue()[mark:], policy)
            if i == 0:
                self.assertEqual(request(console, "GET", "/owner-state", [("X-Nexus-Key", self.key)])[0], 200)
                self.assertTrue(refused(console, PEER))
                self.assertTrue(refused(terminal, PEER))
            else:
                for server in servers:
                    server.server_close()

    # Pokyn 2: the VPN terminal stays behind the Nexus login and the Ubuntu (PAM) login
    def test_f_vpn_terminal_needs_both_logins(self):
        console, terminal = 9943, 9944
        origin, parent = "https://%s:%d" % (ADDRESS, terminal), "https://%s:%d" % (ADDRESS, console)
        self.start(console, dict(self.cfg, terminal_port=terminal))
        UPSTREAM.clear()
        form = [("Content-Type", "application/x-www-form-urlencoded")]
        with patch.object(term, "installed", return_value=True):
            # No Nexus login: no ticket, no status.
            self.assertEqual(request(console, "POST", "/terminal/open", [("Origin", parent), ("Content-Type", "application/json")],
                                     b"{}", source=PEER)[0], 403)
            self.assertEqual(request(console, "POST", "/terminal/open", [("Origin", parent), ("X-Nexus-Key", "console-key-forged"),
                                     ("Content-Type", "application/json")], b"{}", source=PEER)[0], 403)
            self.assertEqual(request(console, "GET", "/terminal/status", source=PEER)[0], 403)
        # No ticket: the VPN terminal admits no entry, frame, login or WebSocket.
        forged = entry_body("A" * 43, self.key)
        self.assertEqual(request(terminal, "POST", "/terminal/enter", [("Origin", parent)] + NAV + form, forged, source=PEER)[0], 403)
        window = "0123456789abcdef"
        frame = "/cockpit+nx" + window + "/@localhost/system/terminal.html"
        self.assertEqual(request(terminal, "GET", frame, NAV, source=PEER)[0], 403)
        self.assertEqual(request(terminal, "GET", "/cockpit+nx" + window + term.LOGIN[len(term.PREFIX):],
                                 [("Authorization", "Basic c3ludGhldGljOnN5bnRoZXRpYw==")] + SAME, source=PEER)[0], 403)
        self.assertEqual(UPSTREAM, [], "nothing reaches the local Cockpit without a Nexus login")
        # With the Nexus ticket, Cockpit still asks for the Ubuntu account (PAM).
        window, cookies = self.enter_from(PEER, console, terminal)
        status = request(terminal, "GET", "/cockpit+nx" + window + term.LOGIN[len(term.PREFIX):],
                         [("Cookie", cookies)] + SAME, source=PEER)[0]
        self.assertEqual(status, 401)
        self.assertTrue(all("Authorization:" not in head for head in UPSTREAM))

    # Pokyn 3: two distinct clients are admitted; after one is removed from the list and
    # the policy is reloaded (the listener restarts), the removed one is refused
    # on the console and the terminal while the other stays admitted.
    def test_g_removed_client_refused_after_policy_reload(self):
        console, terminal = 10043, 10044
        cfg = dict(self.cfg, terminal_port=terminal)
        self.assertNotEqual(PEER, PEER2)
        servers, _ = self.start(console, cfg)
        for source in (PEER, PEER2):
            self.enter_from(source, console, terminal)
        for source in (STRANGER, ADDRESS):
            self.assertTrue(refused(console, source), source)
            self.assertTrue(refused(terminal, source), source)
        # Reload: stop the listeners, remove PEER from the policy file, start again.
        self.open.pop().__exit__(None, None, None)
        servers, calls = self.start(console, cfg, policy={"interface": "nxtest", "clients": [PEER2 + "/32"]})
        self.assertEqual([row[4] for row in self.shape(servers)], [None, (PEER2,), None, (PEER2,)])
        self.assertEqual(len(calls), 2)
        for vpn_socket in (servers[1], servers[3]):
            self.assertEqual([vpn_socket.verify_request(None, (a, 1)) for a in (PEER, PEER2, STRANGER, ADDRESS)],
                             [False, True, False, False])
        for source in (PEER, STRANGER):
            self.assertTrue(refused(console, source), source)
            self.assertTrue(refused(terminal, source), source)
        self.enter_from(PEER2, console, terminal)

if __name__ == "__main__":
    unittest.main(verbosity=2)
