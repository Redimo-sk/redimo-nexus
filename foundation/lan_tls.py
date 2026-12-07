# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""An optional native HTTPS listener sharing the installed console's handler and owner sessions."""
from contextlib import contextmanager, ExitStack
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
import stat
import time
import threading
import lan_vpn_peer

CONFIG = Path("/etc/redimo-nexus/lan.json")
RUN = Path("/run/redimo-nexus-lan")
PORT = 8443
TERMINAL_PORT = 8444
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


def terminal_port(config):
    port=config.get("terminal_port", TERMINAL_PORT)
    if type(port) is not int or not 1024<=port<=65535 or port==PORT:
        raise ValueError("Invalid terminal port")
    return port


def terminal_on_own_port(config):
    return config.get("mode") == "temporary" or (
        config.get("mode") in ("vault","systemd") and config.get("terminal_on_own_port") is True
    )


def terminal_identity(config, cert):
    """Return the enrolled alternate name, or the console IP with its separate terminal port."""
    if terminal_on_own_port(config):
        # Same IP and certificate, separate LAN socket. A DNS console name would make
        # the IP terminal another site, so only the IP console gets this listener.
        if "hostname" in config or "terminal_host" in config:
            return None
        try:
            ip, _ = address_scope(config["address"], config["clients"])
            authority=f"{ip}:{terminal_port(config)}"
            names=ssl._ssl._test_decode_cert(str(cert)).get("subjectAltName", ())
            return authority if ("IP Address",str(ip)) in names else None
        except (OSError,ValueError,KeyError,TypeError):
            return None
    alternate=config.get("terminal_host")
    if not alternate or config.get("mode")!="vault" or alternate==public_identity(config):
        return None
    try:
        if alternate==config["address"]:
            kind="IP Address"
        else:
            hostname(alternate)
            addresses={row[4][0] for row in socket.getaddrinfo(alternate,PORT,type=socket.SOCK_STREAM)}
            if addresses!={config["address"]}:
                return None
            kind="DNS"
        names=ssl._ssl._test_decode_cert(str(cert)).get("subjectAltName", ())
        return alternate if (kind,alternate) in names else None
    except (OSError,ValueError):
        return None


def fingerprint(pem):
    match = re.search(rb"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", pem, re.S)
    if not match:
        raise ValueError("Missing server certificate")
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(match[0].decode("ascii"))).hexdigest()


@contextmanager
def systemd_tls_credentials(config):
    """Use only the two immutable systemd credentials for this invocation."""
    from cryptography import x509
    from cryptography.x509.oid import ExtendedKeyUsageOID
    import hmac
    directory=os.environ.get("CREDENTIALS_DIRECTORY","")
    if (not os.path.isabs(directory) or config.get("terminal_on_own_port") is not True or terminal_port(config)!=TERMINAL_PORT
            or any(k in config for k in ("hostname","terminal_host","key_ref","chain"))
            or not re.fullmatch(r"[a-f0-9]{64}",config.get("leaf_sha256",""))):
        raise ValueError("Invalid systemd TLS enrollment")
    ip,_=address_scope(config["address"],config["clients"])
    with ExitStack() as stack:
        dfd=os.open(directory,os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
        stack.callback(os.close,dfd)
        info=os.fstat(dfd)
        if (info.st_uid not in (0,os.geteuid()) or info.st_mode & 0o022
                or not os.fstatvfs(dfd).f_flag & os.ST_RDONLY):
            raise ValueError("Unsafe credential directory")
        def member(name,maximum):
            fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK,dir_fd=dfd)
            handle=stack.enter_context(os.fdopen(fd,"rb"))
            st=os.fstat(fd)
            # systemd may expose root-owned 0440 with a POSIX ACL for the service user.
            # The source in /run remains root:0600; this is its read-only invocation copy.
            if (not stat.S_ISREG(st.st_mode) or st.st_uid not in (0,os.geteuid()) or
                    st.st_mode & 0o037 or not 1<=st.st_size<=maximum):
                raise ValueError("Invalid TLS credential file")
            return handle
        chain=member("nexus-https-chain.pem",131072)
        key=member("nexus-https.key",32768)
        pem=chain.read(131073)
        if not re.fullmatch(rb"(?:\s*-----BEGIN CERTIFICATE-----\s+[A-Za-z0-9+/=\r\n]+-----END CERTIFICATE-----\s*)+",pem):
            raise ValueError("Invalid public certificate chain")
        digest=fingerprint(pem)
        if not hmac.compare_digest(digest,config["leaf_sha256"]):
            raise ValueError("The approved certificate fingerprint differs")
        try:
            leaf=x509.load_pem_x509_certificate(pem)
            names=leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            eku=leaf.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
            is_ca=leaf.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
        except (x509.ExtensionNotFound,x509.DuplicateExtension,x509.UnsupportedGeneralNameType,x509.InvalidVersion):
            raise ValueError("Invalid server certificate extensions") from None
        if list(names)!=[x509.IPAddress(ip)] or ExtendedKeyUsageOID.SERVER_AUTH not in eku or is_ca or leaf.subject==leaf.issuer:
            raise ValueError("Invalid IP server certificate")
        cert="/proc/self/fd/"+str(chain.fileno())
        validity=ssl._ssl._test_decode_cert(cert)
        if not ssl.cert_time_to_seconds(validity["notBefore"])<=time.time()<ssl.cert_time_to_seconds(validity["notAfter"]):
            raise ValueError("Certificate is outside its validity period")
        # make_servers loads this exact pair into one SSLContext and verifies the private key match.
        yield cert,"/proc/self/fd/"+str(key.fileno()),digest


@contextmanager
def credentials(config):
    """OpenSSL sees the private PEM only via an anonymous memory file."""
    if os.environ.get("NEXUS_SYSTEMD_HTTPS")=="required" and config.get("mode")!="systemd":
        raise ValueError("This service requires the enrolled systemd TLS identity")
    if config["mode"]=="systemd":
        with systemd_tls_credentials(config) as pair:
            yield pair
        return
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


def make_servers(handler, config, cert, key):
    ip, clients = address_scope(config["address"], config["clients"])
    authority = f"{public_identity(config)}:{PORT}"
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.set_alpn_protocols(["http/1.1"])
    ctx.load_cert_chain(cert, key, password=lambda: b"")
    # Keep the terminal on its enrolled alternate hostname, or on its own socket
    # for the same certified IP. The latter also has a VPN-bound listener when configured.
    alternate=terminal_identity(config,cert)
    split=bool(alternate) and terminal_on_own_port(config)
    if split:
        terminal_origin="https://"+alternate
        terminal_sni=str(ip)
    else:
        terminal_origin=f"https://{alternate}:{PORT}" if alternate else None
        terminal_sni=alternate
    if alternate:
        def remember_name(tls,name,context):
            tls.nexus_sni=name
        ctx.set_servername_callback(remember_name)
    class Handler(handler):
        def correct_sni(self,name):
            # Browsers omit SNI for an IP literal.
            return not alternate or getattr(self.connection,"nexus_sni",None)==(None if name==str(ip) else name)

        def socket_role(self):
            # Split listeners serve exactly one origin each: "console" or "terminal".
            return getattr(self.server,"nexus_role",None) if split else None

        def terminal_host(self):
            if split and self.socket_role()!="terminal":
                return False
            return (terminal_origin and self.headers.get_all("Host") == [terminal_origin[8:]]
                    and self.correct_sni(terminal_sni)
                    and not any(k.lower() == "forwarded" or k.lower().startswith("x-forwarded-")
                                for k in self.headers.keys()))
        def local_host(self):
            if split and self.socket_role()!="console":
                return False
            return (self.headers.get_all("Host") == [authority] and self.correct_sni(public_identity(config))
                    and self.headers.get_all("Origin") in (None, ["https://" + authority])
                    and not any(k.lower() == "forwarded" or k.lower().startswith("x-forwarded-")
                                for k in self.headers.keys()))

        def refuse(self):
            # One exact Host:port per split socket. A single other authority is a
            # misdirected request (RFC 9110, 15.5.20); malformed Host stays 403.
            hosts=self.headers.get_all("Host") or []
            own=terminal_origin[8:] if self.socket_role()=="terminal" else authority
            if self.socket_role() and len(hosts)==1 and hosts[0]!=own:
                return self.send_error(421)
            self.send_error(403)

        def end_headers(self):
            if getattr(self, "path", None) == "/browser/status" and self.client_address[0] == str(ip):
                secondary = self.server.secondary
                if secondary is not None:
                    proof = lan_vpn_peer.active_proof(secondary.socket, secondary.vpn_policy)
                    if proof:
                        self.send_header("X-Nexus-VPN", proof)
            super().end_headers()

        def do_GET(self):
            if self.terminal_host():
                return self.terminal_request("https://"+authority,terminal_origin)
            if self.local_host():
                return super().do_GET()
            self.refuse()

        def do_POST(self):
            if self.terminal_host():
                return self.terminal_request("https://"+authority,terminal_origin)
            if self.local_host():
                return super().do_POST()
            self.refuse()

    class Server(ThreadingHTTPServer):
        nexus_https = True
        daemon_threads = True

        def verify_request(self, request, client_address):
            peer = ipaddress.IPv4Address(client_address[0])
            return peer in clients if self.vpn_peer is None else peer in self.vpn_peer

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

    capacity = threading.BoundedSemaphore(32)

    def bind(vpn_peer=None, reuse=False, role="console"):
        port = int(terminal_origin.rsplit(":", 1)[1]) if role == "terminal" else PORT
        server = Server((str(ip), port), Handler, bind_and_activate=False)
        server.capacity = capacity
        server.nexus_role = role
        # Only the dedicated terminal socket applies the separate-port request policy.
        server.nexus_terminal_port = split and role == "terminal"
        # Split mode: a VPN console offers the terminal of the VPN terminal socket;
        # with_terminal withdraws it when that socket is unavailable.
        server.terminal_origin = terminal_origin
        server.vpn_peer = vpn_peer[0] if vpn_peer else None
        server.vpn_policy = vpn_peer
        server.secondary = None
        try:
            if reuse:
                server.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            if vpn_peer:
                lan_vpn_peer.bind_device(server.socket, vpn_peer[1])
            server.server_bind()
            server.server_activate()
            return server
        except BaseException:
            server.server_close()
            raise

    def with_terminal(servers, peer=None):
        if not split:
            return servers
        try:
            # The LAN terminal socket accepts the configured client subnet. With a VPN
            # peer it shares the port with the VPN terminal socket, as the consoles do.
            servers = servers + [bind(reuse=peer is not None, role="terminal")]
        except OSError:
            # The console stays available; it simply offers no terminal.
            logging.error("Nexus terminal listener unavailable; the console continues without a terminal.")
            for server in servers:
                server.terminal_origin = None
            return servers
        if peer is None:
            return servers
        try:
            # The VPN terminal socket accepts only the authorized VPN clients on its device.
            return servers + [bind(peer, reuse=True, role="terminal")]
        except (OSError, ValueError):
            # The VPN console stays available without a terminal; the LAN keeps its own.
            logging.error("Nexus VPN terminal listener unavailable; the VPN console continues without a terminal.")
            for server in servers:
                if server.vpn_peer is not None:
                    server.terminal_origin = None
            return servers

    try:
        peer = lan_vpn_peer.read_peer(lan_vpn_peer.POLICY)
        if peer is not None:
            primary = bind(reuse=True)
            try:
                dedicated = bind(peer, reuse=True)
            except BaseException:
                primary.server_close()
                raise
            primary.secondary = dedicated
            return with_terminal([primary, dedicated], peer)
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        logging.error("Nexus HTTPS VPN listener unavailable; only the configured LAN remains active.")
    return with_terminal([bind()])


@contextmanager
def serve(servers):
    with ExitStack() as cleanup:
        for server in servers:
            cleanup.callback(server.server_close)
        for server in servers:
            thread = threading.Thread(target=server.serve_forever, name="nexus-https", daemon=True)
            thread.start()
            cleanup.callback(thread.join)
            cleanup.callback(server.shutdown)
        yield


@contextmanager
def listener(handler, *, enabled):
    if not enabled or not CONFIG.is_file():
        yield
        return
    settings = None
    try:
        settings = json.loads(CONFIG.read_bytes())
        with credentials(settings) as (cert, key, digest):
            servers = make_servers(handler, settings, cert, key)
        receipt = {"url":"https://" + public_identity(settings) + ":" + str(PORT) + "/",
                   "address":str(settings["address"]), "sha256":digest}
        try:
            staged = RUN / "public.new"
            staged.write_text(json.dumps(receipt), encoding="ascii")
            staged.replace(RUN / "public.json")
        except OSError:
            for server in servers:
                server.server_close()
            raise
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError):
        if os.environ.get("NEXUS_SYSTEMD_HTTPS")=="required" or isinstance(settings,dict) and settings.get("mode")=="systemd":
            try:
                (RUN/"public.json").unlink(missing_ok=True)
            except OSError:
                logging.error("Could not remove the stale public HTTPS receipt.")
        logging.error("Nexus LAN HTTPS unavailable. Check the configured interface and TLS material.")
        yield
        return
    with serve(servers):
        yield
