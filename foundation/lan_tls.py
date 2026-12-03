# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""An optional native HTTPS listener sharing the installed console's handler and owner sessions."""
from contextlib import contextmanager
import ipaddress
import hashlib
import json
import os
import re
import subprocess
import tempfile
from http.server import ThreadingHTTPServer
import logging
from pathlib import Path
import ssl
import socket
import time
import threading
import lan_vpn_peer

CONFIG = Path("/etc/redimo-nexus/lan.json")
RUN = Path("/run/redimo-nexus-lan")
PORT = 8443
PRIVATE = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))  # check-public: allow private-ip (RFC 1918 address ranges)


def address_scope(address, subnet):
    ip = ipaddress.IPv4Address(address)
    net = ipaddress.IPv4Network(subnet)
    if ip not in net or not any(net.subnet_of(block) for block in PRIVATE):
        raise ValueError("Select an RFC 1918 IPv4 interface and its private client subnet")
    return ip, net


def hostname(value):
    if not isinstance(value, str) or len(value) > 253 or not all(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            for label in value.split(".")) or not any(c.isalpha() for c in value):
        raise ValueError("Invalid lowercase DNS hostname")
    return value


def public_identity(config):
    ip, _ = address_scope(config["address"], config["clients"])
    return hostname(config["hostname"]) if "hostname" in config else str(ip)


def fingerprint(pem):
    match = re.search(rb"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", pem, re.S)
    if not match:
        raise ValueError("Missing server certificate")
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(match[0].decode("ascii"))).hexdigest()


@contextmanager
def credentials(config):
    """OpenSSL sees the private PEM only via an anonymous memory file."""
    identity = public_identity(config)
    keyfd = os.memfd_create("nexus-https", os.MFD_CLOEXEC)
    os.fchmod(keyfd, 0o600)
    with os.fdopen(keyfd, "w+b", buffering=0) as secret:
        key = "/proc/self/fd/" + str(keyfd)
        if config["mode"] == "temporary":
            san = "IP:" + config["address"]
            if "hostname" in config:
                san += ",DNS:" + identity
            generated = subprocess.run(
                ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
                 "-nodes", "-days", "30", "-subj", "/CN=Redimo Nexus", "-addext", "subjectAltName="+san,
                 "-addext", "extendedKeyUsage=serverAuth", "-addext", "basicConstraints=critical,CA:FALSE",
                 "-keyout", key], pass_fds=(keyfd,), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL, check=True, timeout=15)
            pem = generated.stdout
        elif config["mode"] == "vault":
            import local_vault
            ref = config["key_ref"]
            if ref.split(":")[2:5] != ["nexus-console", "tls", "server"]:
                raise ValueError("Unexpected TLS key reference")
            try:
                raw = local_vault.read_lease(ref).encode("ascii")
            except local_vault.VaultError:
                raise RuntimeError("TLS vault key is unavailable") from None
            from cryptography.exceptions import UnsupportedAlgorithm
            from cryptography.hazmat.primitives.serialization import load_pem_private_key
            try:
                load_pem_private_key(raw, password=None)
            except (TypeError, ValueError, UnsupportedAlgorithm):
                raise ValueError("Invalid unencrypted TLS key") from None
            secret.write(raw)
            del raw
            chain_name = config["chain"]
            if not re.fullmatch(r"lan-[0-9a-f]{64}\.pem", chain_name):
                raise ValueError("Invalid public chain")
            pem = CONFIG.with_name(chain_name).read_bytes()
            if "lan-" + hashlib.sha256(pem).hexdigest() + ".pem" != chain_name:
                raise ValueError("Public chain changed")
        else:
            raise ValueError("Unknown TLS mode")
        with tempfile.TemporaryFile(dir=RUN) as chain:
            chain.write(pem)
            chain.flush()
            cert = "/proc/self/fd/" + str(chain.fileno())
            # Parse public material only. Require an exact SAN, never a CN/wildcard.
            parsed = ssl._ssl._test_decode_cert(cert)
            kind = "DNS" if "hostname" in config else "IP Address"
            if (kind, identity) not in parsed.get("subjectAltName", ()):
                raise ValueError("Missing exact TLS subjectAltName")
            if not ssl.cert_time_to_seconds(parsed["notBefore"]) <= time.time() < ssl.cert_time_to_seconds(parsed["notAfter"]):
                raise ValueError("Certificate is outside its validity period")
            yield cert, key, fingerprint(pem)


def make_server(handler, config, cert, key):
    ip, clients = address_scope(config["address"], config["clients"])
    authority = f"{public_identity(config)}:{PORT}"
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.set_alpn_protocols(["http/1.1"])
    ctx.load_cert_chain(cert, key, password=lambda: b"")
    class Handler(handler):
        def local_host(self):
            return (self.headers.get_all("Host") == [authority]
                    and self.headers.get_all("Origin") in (None, ["https://" + authority])
                    and not any(k.lower() == "forwarded" or k.lower().startswith("x-forwarded-")
                                for k in self.headers.keys()))

        def do_GET(self):
            if self.local_host():
                return super().do_GET()
            self.send_error(403)

        def do_POST(self):
            if self.local_host():
                return super().do_POST()
            self.send_error(403)

    class Server(ThreadingHTTPServer):
        nexus_https = True
        daemon_threads = True

        def verify_request(self, request, client_address):
            peer = ipaddress.IPv4Address(client_address[0])
            return peer in clients or peer == self.vpn_peer

        def process_request(self, request, client_address):
            if not self.capacity.acquire(blocking=False):
                self.shutdown_request(request)
                return
            try:
                super().process_request(request, client_address)
            except BaseException:
                self.capacity.release()
                raise

        def process_request_thread(self, request, client_address):
            try:
                request.settimeout(8)
                with ctx.wrap_socket(request, server_side=True) as tls:
                    tls.settimeout(30)
                    self.finish_request(tls, client_address)
                    # A rejected request may leave a TLS record unread. An abrupt
                    # TCP close can reset the socket before its HTTP response arrives.
                    # Shut down the write side first so the client sees the response;
                    # discard only a bounded amount of outstanding transport data.
                    tls.shutdown(socket.SHUT_WR)
                    deadline = time.monotonic() + 0.25
                    remaining = 16384
                    while remaining and time.monotonic() < deadline:
                        tls.settimeout(max(0.001, deadline - time.monotonic()))
                        chunk = tls.recv(min(4096, remaining))
                        if not chunk:
                            break
                        remaining -= len(chunk)
            except OSError:
                pass
            finally:
                self.shutdown_request(request)
                self.capacity.release()

    server = Server((str(ip), PORT), Handler, bind_and_activate=False)
    server.capacity = threading.BoundedSemaphore(32)
    try:
        # Never bind wildcard or accept cleartext on a fallback port.
        server.vpn_peer = lan_vpn_peer.install(server.socket)
        server.server_bind()
        server.server_activate()
    except BaseException:
        server.server_close()
        raise
    return server


@contextmanager
def listener(handler, *, enabled):
    if not enabled or not CONFIG.is_file():
        yield
        return
    try:
        settings = json.loads(CONFIG.read_bytes())
        with credentials(settings) as (cert, key, digest):
            server = make_server(handler, settings, cert, key)
        receipt = {"url":"https://" + public_identity(settings) + ":" + str(PORT) + "/",
                   "address":str(settings["address"]), "sha256":digest}
        try:
            staged = RUN / "public.new"
            staged.write_text(json.dumps(receipt), encoding="ascii")
            staged.replace(RUN / "public.json")
        except OSError:
            server.server_close()
            raise
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError):
        logging.error("Nexus LAN HTTPS unavailable. Check the configured interface and TLS material.")
        yield
        return
    thread = threading.Thread(target=server.serve_forever, name="nexus-https", daemon=True)
    thread.start()
    try:
        yield
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
