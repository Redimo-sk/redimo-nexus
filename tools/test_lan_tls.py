# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
import contextlib
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler
import io
import json
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1] / "foundation"))
import lan_tls as lan
import lan_tls_setup as setup
import local_vault


address = "192.168.241.8"  # check-public: allow private-ip (isolated network namespace fixture)
authority = address + ":8443"
hits = []


class Application(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def terminal_request(self, console_origin, terminal_origin):
        assert console_origin == "https://" + authority
        assert terminal_origin == "https://" + address + ":8444"
        self.send_response(204)
        self.end_headers()

    def do_POST(self):
        self.send_error(403)  # Deliberately decline before reading a POST body.

    def do_GET(self):
        hits.append((self.path,self.server.nexus_https))
        self.send_response(200 if self.path in ("/", "/browser/status") else 403)
        self.end_headers()
        if self.path == "/browser/status":
            self.wfile.write(b'{"available":true,"transport":"https","ubuntu_login":true}')


def request(extra=b""):
    with socket.create_connection((address,lan.PORT), timeout=2) as raw:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with ctx.wrap_socket(raw, server_hostname=address) as conn:
            fingerprint = hashlib.sha256(conn.getpeercert(binary_form=True)).hexdigest()
            assert fingerprint == json.loads((lan.RUN / "public.json").read_bytes())["sha256"]
            conn.sendall(b"GET / HTTP/1.1\r\nHost: "+authority.encode()+b"\r\n"+extra+b"\r\n")
            return conn.recv(512).split(b" ")[1]


def verify():
    files = set(lan.RUN.iterdir())
    assert request() == b"200"
    for extra in (b"Origin: https://other.invalid\r\n", b"Forwarded: host=example.invalid\r\n",
                  b"X-Forwarded-User: example\r\n", b"Host: localhost\r\n"):
        assert request(extra) == b"403"
    with contextlib.redirect_stdout(io.StringIO()) as out:
        setup.status()
    assert authority in out.getvalue()
    assert set(lan.RUN.iterdir()) == files == {lan.RUN / "public.json"}
    with socket.create_connection((address,lan.PORT),timeout=2) as raw:
        raw.sendall(b"GET / HTTP/1.0\r\n\r\n")
        try:
            assert b"HTTP/" not in raw.recv(512)
        except ConnectionResetError:
            pass


with tempfile.TemporaryDirectory(dir="/dev/shm") as d:
    root = Path(d)
    lan.CONFIG = root / "lan.json"
    lan.lan_vpn_peer.POLICY = root / "vpn-peer.json"
    lan.RUN = root / "run"
    lan.RUN.mkdir()
    args = SimpleNamespace(address=address,clients="192.168.241.0/24",hostname=None,cert=None,key_ref=None)  # check-public: allow private-ip (isolated network namespace fixture)
    setup.configure(args)
    with lan.listener(Application, enabled=True):
        verify()
        for _ in range(12):
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            with contextlib.closing(http.client.HTTPSConnection(address, lan.PORT, context=ctx, timeout=3)) as c:
                c.request("POST", "/change", b"{}", {"Content-Type":"application/json"})
                assert c.getresponse().status == 403
    assert hits == [("/",True), ("/browser/status",True)]
    old = json.loads((lan.RUN / "public.json").read_bytes())["sha256"]
    with lan.listener(Application, enabled=True):
        verify()
        assert old != json.loads((lan.RUN / "public.json").read_bytes())["sha256"]

    cert = root/"test.pem"
    key = root/"test.key"
    subprocess.run(["openssl","req","-x509","-newkey","ec","-pkeyopt","ec_paramgen_curve:P-256",
                    "-nodes","-days","1","-subj","/CN=test","-addext","subjectAltName=IP:"+address,
                    "-keyout",str(key),"-out",str(cert)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
    args.cert = cert
    args.key_ref = local_vault.reference("95239259-5db4-4dca-9ee1-1613e58dc5db",
                                      "nexus-console","tls","server","53957ddd-a121-416e-9fd8-ef0076d6a53c")
    setup.configure(args)
    with patch.object(local_vault,"read_lease",return_value=key.read_text()) as reader:
        for i in range(2):
            with lan.listener(Application, enabled=True):
                verify()
                assert json.loads((lan.RUN / "public.json").read_bytes())["sha256"] == lan.fingerprint(cert.read_bytes())
        assert reader.call_count == 2
    # Explicitly enroll one IP for both HTTPS ports. Existing vault configurations
    # with no terminal option still have only the console.
    assert lan.terminal_identity(json.loads(lan.CONFIG.read_bytes()), cert) is None
    args.terminal_on_own_port = True
    setup.configure(args)
    with patch.object(local_vault,"read_lease",return_value=key.read_text()):
        for _ in range(2):
            with lan.listener(Application, enabled=True):
                context = ssl.create_default_context(cafile=str(cert))
                for port, expected_status in [(lan.PORT, 200), (lan.TERMINAL_PORT, 204)]:
                    with contextlib.closing(http.client.HTTPSConnection(address,port,context=context,timeout=3)) as client:
                        client.connect()
                        assert hashlib.sha256(client.sock.getpeercert(binary_form=True)).hexdigest() == lan.fingerprint(cert.read_bytes())
                        client.request("GET", "/")
                        assert client.getresponse().status == expected_status
    args.terminal_on_own_port = False
    setup.configure(args)
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from secrets import token_bytes
    ec_key = serialization.load_pem_private_key(key.read_bytes(), password=None)
    rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    config = json.loads(lan.CONFIG.read_bytes())
    for test_key in (ec_key, rsa_key):
        for fmt in (serialization.PrivateFormat.TraditionalOpenSSL, serialization.PrivateFormat.PKCS8):
            encoded = test_key.private_bytes(serialization.Encoding.PEM, fmt, serialization.NoEncryption())
            with patch.object(local_vault, "read_lease", return_value=encoded.decode("ascii")):
                with lan.credentials(config):
                    pass
    encrypted = ec_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                     serialization.BestAvailableEncryption(token_bytes(32)))
    for invalid in (b"unrecognized", cert.read_bytes(), encrypted):
        with patch.object(local_vault, "read_lease", return_value=invalid.decode("ascii")):
            try:
                with lan.credentials(config):
                    raise AssertionError("Invalid or encrypted TLS key accepted")
            except ValueError as exc:
                assert str(exc) == "Invalid unencrypted TLS key"
    with patch.object(local_vault,"read_lease",side_effect=local_vault.VaultError("unavailable")):
        with lan.listener(Application, enabled=True):
            try:
                socket.create_connection((address,lan.PORT), timeout=1).close()
            except ConnectionRefusedError:
                pass
            else:
                raise AssertionError("Missing vault lease unexpectedly opened the LAN listener")
    args.hostname = "wrong.invalid"
    setup.configure(args)
    with patch.object(local_vault, "read_lease", return_value=key.read_text()):
        try:
            with lan.credentials(json.loads(lan.CONFIG.read_bytes())):
                raise AssertionError("Missing certificate SAN accepted")
        except ValueError:
            pass
    for invalid in ("0.0.0.0", "127.0.0.1", "8.8.8.8", "224.0.0.1", "::1"):
        try:
            lan.address_scope(invalid,invalid+"/32")
        except ValueError:
            continue
        raise AssertionError("Non-private address accepted")
    print("PASS native TLS, scoped real listener, authorized Host/Origin only, pin readback, volatile and stable restart, cleartext refusal")
