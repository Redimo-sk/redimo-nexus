# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 shared definitions: catalogue methods, safe codes and JSON-line RPC over local sockets (SO_PEERCRED).

No message defined here carries a provider key. The only key path is the worker lease (k9_runtime.py)."""
from functools import lru_cache
import json
import os
from pathlib import Path
import pwd
import re
import socket
import socketserver
import stat
import struct
import threading

import local_vault

HERE = Path(__file__).resolve().parent
RUN = Path('/run/redimo-nexus-k9')
LEASES = Path('/run/redimo-nexus-vault-leases')
ADAPTERS = Path('/etc/redimo-nexus/k9-adapters')
CATALOGUE = HERE / 'provider-access.json'
DESCRIPTORS = HERE / 'k9-methods.json'
# The single name of the broker credential (decision 6). systemd delivers it into $CREDENTIALS_DIRECTORY.
CREDENTIAL = 'k9-broker-token'
BROKER = 'nexus-k9'
CONSOLE = 'nexus-console'
FLOW = 'vault_worker_api'
MAX_MESSAGE = 900000
TIMEOUT = 330
ERRORS = frozenset(('invalid_request', 'unsupported_method', 'consent_required', 'consent_stale', 'label_invalid',
                    'not_found', 'conflict', 'busy', 'vault_locked', 'vault_unavailable', 'unavailable'))
ADAPTER_ERRORS = frozenset(('provider_rejected_key', 'provider_unreachable', 'model_unavailable',
                            'provider_timeout', 'provider_invalid_output', 'provider_failed'))
UUID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
ENV = re.compile(r'[A-Z][A-Z0-9_]{0,63}')
MODEL = re.compile(r'[A-Za-z0-9._:/@-]{1,120}')


class Refused(Exception):
    """A safe outcome code. It never carries user input, a vault reference or a key."""

    def __init__(self, code='unavailable'):
        self.code = code if code in ERRORS else 'unavailable'
        super().__init__(self.code)


def require(condition, code='invalid_request'):
    if not condition:
        raise Refused(code)


def identifier(value, code='invalid_request'):
    require(isinstance(value, str) and UUID.fullmatch(value) is not None, code)
    return value


def principal(provider):
    return 'nxv-' + provider


def load_methods(catalogue=CATALOGUE, descriptors=DESCRIPTORS):
    """{method: {'provider', 'env'}} for every catalogue method with flow vault_worker_api.

    Nothing is hard-coded: a new vault_worker_api method of the catalogue owner works without a K9 change."""
    providers = json.loads(Path(catalogue).read_text(encoding='utf-8'))['providers']
    doc = json.loads(Path(descriptors).read_text(encoding='utf-8'))
    fallback = doc['fallback_env']
    if not ENV.fullmatch(fallback):
        raise ValueError('invalid fallback variable')
    found = {}
    for provider, spec in providers.items():
        for method in spec.get('methods', []) if isinstance(spec, dict) else []:
            name = method.get('id') if isinstance(method, dict) else None
            if method.get('flow') != FLOW or not isinstance(name, str):
                continue
            if not all(local_vault.LABEL.fullmatch(x) for x in (name, provider, principal(provider))):
                continue
            descriptor = doc['methods'].get(name)
            env = fallback
            if descriptor is not None:
                if descriptor.get('provider') != provider:
                    continue
                env = descriptor.get('env')
                if env is not None and not ENV.fullmatch(env):
                    continue
            found[name] = {'provider': provider, 'env': env}
    return found


@lru_cache(maxsize=1)
def methods():
    return load_methods()


def method_for(provider, method, table=None):
    spec = (methods() if table is None else table).get(method) if isinstance(method, str) else None
    require(spec is not None and spec['provider'] == provider, 'unsupported_method')
    return spec


def uid_of(name):
    """UID of a dedicated nologin service account, else Refused."""
    try:
        entry = pwd.getpwnam(name)
    except KeyError:
        raise Refused('unavailable') from None
    require(entry.pw_uid > 0 and entry.pw_shell in ('/usr/sbin/nologin', '/sbin/nologin', '/bin/false'),
            'unavailable')
    return entry.pw_uid


def peer(sock):
    _, uid, _ = struct.unpack('3i', sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('3i')))
    return uid


def send(sock, message):
    data = json.dumps(message, ensure_ascii=True, separators=(',', ':')).encode('ascii') + b'\n'
    if len(data) > MAX_MESSAGE:
        raise Refused('invalid_request')
    sock.sendall(data)


def receive(stream):
    line = stream.readline(MAX_MESSAGE + 1)
    if len(line) > MAX_MESSAGE or not line.endswith(b'\n'):
        raise Refused('unavailable')
    value = json.loads(line)
    if not isinstance(value, dict):
        raise Refused('unavailable')
    return value


def rpc(path, message, *, timeout=TIMEOUT, expect_uid=None):
    """One request, one answer over a socket in a root-owned directory that only root can change.

    expect_uid: the service UID. With systemd socket activation the kernel reports the credentials of the process
    that called listen(), which is systemd (UID 0), so root is accepted as well. Authorization never rests on this
    client-side check: every service checks its peer UID itself, a lease is granted only to the account's worker
    UID and a lease file is readable only by that UID."""
    try:
        parent = os.lstat(os.path.dirname(str(path)))
        if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != 0 or parent.st_mode & 0o022:
            raise Refused('unavailable')
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(str(path))
            if expect_uid is not None and peer(sock) not in (expect_uid, 0):
                raise Refused('unavailable')
            send(sock, message)
            with sock.makefile('rb') as stream:
                return receive(stream)
    except Refused:
        raise
    except (OSError, ValueError):
        raise Refused('unavailable') from None


class Handler(socketserver.StreamRequestHandler):
    timeout = TIMEOUT

    def handle(self):
        try:
            answer = self.server.action(peer(self.request), receive(self.rfile))
        except Refused as exc:
            answer = {'error': exc.code}
        except Exception:
            # Deliberately no traceback: it could quote request fields.
            answer = {'error': 'unavailable'}
        try:
            send(self.request, answer)
        except Exception:
            pass


class Server(socketserver.ThreadingMixIn, socketserver.BaseServer):
    """Serves an already listening socket. Every peer is authorized by UID before any byte is read."""
    daemon_threads = True

    def __init__(self, listener, action, authorized, limit=32):
        super().__init__(listener.getsockname(), Handler)
        self.socket = listener
        self.action = action
        self.authorized = authorized
        self.slots = threading.BoundedSemaphore(limit)

    def fileno(self):
        return self.socket.fileno()

    def get_request(self):
        return self.socket.accept()

    def verify_request(self, request, client_address):
        try:
            allowed = self.authorized(peer(request))
        except Exception:
            return False
        return bool(allowed) and self.slots.acquire(blocking=False)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def shutdown_request(self, request):
        try:
            request.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        request.close()

    def handle_error(self, request, client_address):
        pass


def activated(names):
    """Listening sockets passed by systemd socket activation, keyed by FileDescriptorName."""
    if os.environ.get('LISTEN_PID') != str(os.getpid()):
        raise SystemExit(78)
    count = int(os.environ.get('LISTEN_FDS', '0'))
    labels = os.environ.get('LISTEN_FDNAMES', '').split(':')
    found = {}
    for index in range(count):
        os.set_inheritable(3 + index, False)
        found[labels[index] if index < len(labels) else str(index)] = socket.socket(fileno=3 + index)
    for key in ('LISTEN_PID', 'LISTEN_FDS', 'LISTEN_FDNAMES'):
        os.environ.pop(key, None)
    if set(names) - set(found):
        raise SystemExit(78)
    return found


def stamp(value):
    """UTC ISO 8601 with Z for a naive UTC datetime from MariaDB; None stays None."""
    if value is None:
        return None
    return value.strftime('%Y-%m-%dT%H:%M:%S.') + '%03dZ' % (value.microsecond // 1000)
