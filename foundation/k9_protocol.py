# SPDX-License-Identifier: AGPL-3.0-only
"""Local K9 protocol and immutable method descriptors."""
import functools
import json
import os
from pathlib import Path
import re
import socket
import socketserver
import struct
import threading
import uuid

import local_vault

RUN = Path('/run/redimo-nexus-k9')
ADAPTERS = Path('/etc/redimo-nexus/k9-adapters')
LEASES = Path('/run/redimo-nexus-vault-leases')
BROKER = 'nexus-k9'
CONSOLE = 'nexus-console'
MAX_MESSAGE = 850000
TIMEOUT = 100
STATES = frozenset({
    'ready', 'stored', 'rotating', 'revoked', 'rejected', 'vault_locked', 'unavailable',
    'adapter_unavailable', 'denied', 'conflict', 'busy', 'probe_unknown',
})


class Refused(Exception):
    def __init__(self, state):
        super().__init__(state if state in STATES else 'unavailable')


def require(condition, state='denied'):
    if not condition:
        raise Refused(state)


def identifier(value):
    require(isinstance(value, str))
    try:
        normalized = str(uuid.UUID(value))
    except ValueError:
        raise Refused('denied') from None
    require(value == normalized)
    return normalized


@functools.lru_cache(maxsize=1)
def methods():
    root = Path(__file__).parent
    supplied = json.loads((root / 'k9-methods.json').read_text())
    catalog = json.loads((root / 'provider-access.json').read_text())['providers']
    expected = {method['id']: provider for provider, entry in catalog.items()
                for method in entry['methods'] if method['flow'] == 'api_key'}
    require(supplied.keys() == expected.keys(), 'unavailable')
    for method, provider in expected.items():
        spec = supplied[method]
        require(spec['provider'] == provider and local_vault.LABEL.fullmatch(method)
                and re.fullmatch(r'[a-z][a-z0-9-]{0,24}', provider)
                and (spec['env'] is None or re.fullmatch(r'[A-Z][A-Z0-9_]*', spec['env'])), 'unavailable')
    return supplied


def principal(provider):
    require(any(m['provider'] == provider for m in methods().values()))
    return 'nxv-' + provider


def method_for(provider, method):
    spec = methods().get(method)
    require(spec and spec['provider'] == provider)
    return spec


def send(sock, data):
    sock.sendall(json.dumps(data, ensure_ascii=True).encode('ascii') + b'\n')


def receive(stream):
    raw = stream.readline(MAX_MESSAGE + 1)
    require(raw.endswith(b'\n') and len(raw) <= MAX_MESSAGE)
    value = json.loads(raw)
    require(isinstance(value, dict))
    return value


def rpc(endpoint, message):
    try:
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(TIMEOUT)
            sock.connect(str(RUN / (endpoint + '.sock')))
            send(sock, message)
            with sock.makefile('rb') as stream:
                return receive(stream)
    except (OSError, ValueError):
        raise Refused('unavailable') from None


def peer(sock):
    return struct.unpack('3i', sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]


class Server(socketserver.ThreadingMixIn, socketserver.BaseServer):
    daemon_threads = True

    def __init__(self, listener, action, authorized):
        super().__init__(listener.getsockname(), Handler)
        self.socket = listener
        self.action = action
        self.authorized = authorized
        self.capacity = threading.BoundedSemaphore(32)

    def verify_request(self, sock, address):
        return self.authorized(peer(sock)) and self.capacity.acquire(blocking=False)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.capacity.release()

    def get_request(self):
        return self.socket.accept()

    def fileno(self):
        return self.socket.fileno()

    def shutdown_request(self, request):
        request.close()

    def handle_error(self, request, client_address):
        # Tracebacks and raw protocol exceptions could contain request data.
        pass


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(TIMEOUT)
        try:
            result = self.server.action(peer(self.request), receive(self.rfile))
        except Refused as exc:
            result = {'error': str(exc)}
        except Exception:
            result = {'error': 'unavailable'}
        send(self.request, result)


def activated():
    require(int(os.environ.get('LISTEN_PID', 0)) == os.getpid(), 'unavailable')
    names = os.environ.get('LISTEN_FDNAMES', '').split(':')
    require(len(names) == int(os.environ.get('LISTEN_FDS', 0)) and len(set(names)) == len(names), 'unavailable')
    return {name: socket.socket(fileno=fd) for fd, name in enumerate(names, 3)}
