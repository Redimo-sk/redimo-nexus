# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 shared definitions: catalogue methods, safe codes and JSON-line RPC over local sockets (SO_PEERCRED).

No message defined here carries a provider key. The only key path is the worker lease (k9_runtime.py)."""
import datetime
from functools import lru_cache
import hashlib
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
                    'not_found', 'conflict', 'busy', 'vault_locked', 'vault_unavailable', 'unavailable',
                    # model change of an account (contract K3 v4 point 5)
                    'model_unsupported', 'no_change', 'stale_target', 'stale_revision', 'request_mismatch',
                    'stale_model', 'model_unconfirmed',
                    # dedicated K9 place of an API key (interface 2001367 V2, 2001358)
                    'instance_changed', 'not_connected', 'api_not_allowed', 'identity_confirm_required',
                    'identity_confirm_stale'))
ADAPTER_ERRORS = frozenset(('provider_rejected_key', 'provider_unreachable', 'model_unavailable',
                            'provider_timeout', 'provider_invalid_output', 'provider_failed'))
# K9 alive (decision A of 2001367, interface V2 point 4): the methods whose adapter answers the action alive with one
# GET of the provider's documented model list (no tokens) or, for Qwen (Q1), one capped completion of its cheapest
# model. The broker checks only places of these methods; the runtime's list is the same. xai_vault_api is one of them
# with the alive action of its adapter (2001386 5b); its place is current only with the owner's approval (unit 0095).
ALIVE_METHODS = frozenset(('deepseek_vault_api', 'cerebras_vault_api', 'groq_vault_api', 'mistral_vault_api',
                           'kimi_vault_api', 'meta_vault_api', 'gemini_vault_api', 'qwen_vault_api', 'xai_vault_api'))
UUID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
ENV = re.compile(r'[A-Z][A-Z0-9_]{0,63}')
MODEL = re.compile(r'[A-Za-z0-9._:/@-]{1,120}')
# One entry of the model list of a method (contract K3 v4 point 6).
MODEL_KEYS = frozenset(('id', 'label', 'default', 'source', 'read_at'))
SOURCE = re.compile(r'https://[!-~]{1,292}')
CONTROL = re.compile(r'[\x00-\x1f\x7f-\x9f]')
DAY = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')


# The public fields a few codes carry with them (contract K3 point 5); the broker builds them from its own rows.
EXTRA_FIELDS = {'stale_revision': frozenset(('record', 'revision', 'models', 'selectable')),
                'stale_model': frozenset(('record',)), 'model_unconfirmed': frozenset(('record',))}


class Refused(Exception):
    """A safe outcome code. It never carries user input, a vault reference or a key. extra: only the fields
    EXTRA_FIELDS names for its code, built by the broker from its own rows, never taken from a request."""

    def __init__(self, code='unavailable', extra=None):
        self.code = code if code in ERRORS else 'unavailable'
        allowed = EXTRA_FIELDS.get(self.code, frozenset())
        self.extra = {name: value for name, value in (extra or {}).items() if name in allowed}
        super().__init__(self.code)


def require(condition, code='invalid_request'):
    if not condition:
        raise Refused(code)


def identifier(value, code='invalid_request'):
    require(isinstance(value, str) and UUID.fullmatch(value) is not None, code)
    return value


REVISION_MAX = 4294967295   # INT UNSIGNED of the owner's chat consent revision


def chat_call(selection_id, consent_revision, code='invalid_request'):
    """The K9 chat selection of a work call (contract 2001341 point 5a): a canonical lowercase UUID and the owner's
    chat consent revision claimed with it, an int >= 1 (a bool is not one)."""
    require(isinstance(selection_id, str) and UUID.fullmatch(selection_id) is not None
            and type(consent_revision) is int and 1 <= consent_revision <= REVISION_MAX, code)
    return selection_id, consent_revision


def principal(provider):
    return 'nxv-' + provider


def canonical(value):
    """Canonical JSON: sorted keys, separators ',' and ':' (revisions and fingerprints)."""
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def model_list(descriptor):
    """(state, models, revision) of the model list of one method (contract K3 v4 point 6).

    'missing': the method has no field models and keeps the behaviour of release 5. 'valid': an explicit list that
    keeps every rule; revision is the first 12 hex digits of the SHA-256 of its canonical JSON. 'invalid': anything
    else, an empty list too; the broker then closes the method for store, rotate, verify, work and model_apply."""
    if not isinstance(descriptor, dict) or 'models' not in descriptor:
        return 'missing', None, None
    value = descriptor['models']
    try:
        require(isinstance(value, list) and value)
        seen, defaults = set(), 0
        for item in value:
            require(isinstance(item, dict) and {'id', 'label', 'source', 'read_at'} <= set(item) <= MODEL_KEYS)
            model, label, source, day = item['id'], item['label'], item['source'], item['read_at']
            require(isinstance(model, str) and MODEL.fullmatch(model) and model not in seen)
            require(isinstance(label, str) and 1 <= len(label) <= 60 and label == label.strip()
                    and not CONTROL.search(label))
            require(isinstance(source, str) and len(source) <= 300 and SOURCE.fullmatch(source))
            require(isinstance(day, str) and DAY.fullmatch(day))
            datetime.date.fromisoformat(day)
            if 'default' in item:
                require(item['default'] is True)
                defaults += 1
            seen.add(model)
        require(defaults <= 1)
    except (Refused, ValueError):
        return 'invalid', None, None
    return 'valid', value, hashlib.sha256(canonical(value).encode('utf-8')).hexdigest()[:12]


def load_methods(catalogue=CATALOGUE, descriptors=DESCRIPTORS):
    """{method: {'provider', 'env', 'models', 'catalog', 'source'}} for every catalogue method with flow
    vault_worker_api. catalog is {'state', 'revision'} of the model list (model_list); source is the sha256 of the
    k9-methods.json bytes that were read, the confirmed_source of a model the broker computes from them.

    Nothing is hard-coded: a new vault_worker_api method of the catalogue owner works without a K9 change."""
    providers = json.loads(Path(catalogue).read_text(encoding='utf-8'))['providers']
    raw = Path(descriptors).read_bytes()
    source = hashlib.sha256(raw).hexdigest()
    doc = json.loads(raw.decode('utf-8'))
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
            state, models, revision = model_list(descriptor)
            found[name] = {'provider': provider, 'env': env, 'models': models,
                           'catalog': {'state': state, 'revision': revision}, 'source': source}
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
            answer = dict(exc.extra, error=exc.code)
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
