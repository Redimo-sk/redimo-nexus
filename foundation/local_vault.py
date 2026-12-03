# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Native OpenBao KV v2 access. Only opaque installation-scoped references belong in DB."""
import hashlib
import http.client
import json
import re
import os
import pwd
import stat
import socket
import uuid
from pathlib import Path

AUDIT = '/var/lib/redimo-nexus-vault/requests.audit'
SOCKET = Path('/run/redimo-nexus-vault/bao.sock')
LABEL = re.compile(r'[a-z][a-z0-9_-]{0,47}')


class VaultError(Exception):
    def __init__(self, status):
        self.status = status
        super().__init__('OpenBao request rejected (' + str(status) + ')')


class LocalHTTP(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(SOCKET))


def call(method, route, payload=None, token=None, *, timeout=20):
    connection = LocalHTTP('localhost', timeout=timeout)
    headers = {'Content-Type':'application/json'}
    if token:
        headers['X-Vault-Token'] = token
    try:
        connection.request(method, '/v1/' + route, headers=headers,
                           body=json.dumps(payload).encode() if payload is not None else None)
        response = connection.getresponse()
        if response.status not in (200, 204):
            raise VaultError(response.status)
        body = response.read(1024 * 1024 + 1)
        if len(body) > 1024 * 1024:
            raise VaultError('oversized')
        return json.loads(body) if body else {}
    finally:
        connection.close()


def reference(cluster, principal, provider, method, account):
    if any(not LABEL.fullmatch(x) for x in (principal,provider,method)):
        raise ValueError('invalid identifier')
    return 'bao:' + ':'.join((str(uuid.UUID(cluster)),principal,provider,method,str(uuid.UUID(account))))


def server_tls_reference(cluster):
    instance=uuid.UUID(cluster)
    return reference(str(instance),'nexus-console','tls','server',str(uuid.uuid5(instance,'redimo-nexus/server-tls')))


def location(ref):
    fields = ref.split(':')
    if len(fields) != 6 or fields[0] != 'bao' or reference(*fields[1:]) != ref:
        raise ValueError('invalid credential reference')
    state = call('GET','sys/seal-status')
    if state.get('sealed') is not False or state.get('cluster_id') != fields[1]:
        raise VaultError('sealed or wrong installation')
    return 'nexus/data/' + '/'.join(fields[2:])


def read(ref, token):
    return call('GET', location(ref), token=token)['data']['data']['value']


def lease_name(ref):
    return hashlib.sha256(ref.encode()).hexdigest()


def read_lease(ref):
    fields = ref.split(':')
    if len(fields)!=6 or fields[2]!=pwd.getpwuid(os.getuid()).pw_name:
        raise VaultError('wrong worker identity')
    if fields[2]=='nexus-console' and ref!=server_tls_reference(fields[1]):
        raise VaultError('wrong TLS reference')
    lease_dir=Path('/run/redimo-nexus-vault-leases')
    meta=lease_dir.lstat()
    if not stat.S_ISDIR(meta.st_mode) or meta.st_uid or meta.st_mode & 0o022:
        raise VaultError('unsafe lease directory')
    fd=os.open(lease_dir/lease_name(ref),os.O_RDONLY|os.O_NOFOLLOW)
    with os.fdopen(fd,'rb') as handle:
        meta=os.fstat(handle.fileno())
        if not stat.S_ISREG(meta.st_mode) or meta.st_uid!=os.getuid() or stat.S_IMODE(meta.st_mode)!=0o600 or not 1<=meta.st_size<=4096:
            raise VaultError('unsafe lease file')
        token=handle.read(4097).decode('ascii')
    return read(ref,token)


def store(ref, value, token, expected_version=0):
    if not isinstance(value, str) or not 1 <= len(value.encode()) <= 131072:
        raise ValueError('invalid credential size')
    if type(expected_version) != int or expected_version < 0:
        raise ValueError('invalid credential version')
    return call('POST', location(ref), {'data':{'value':value},'options':{'cas':expected_version}},
                token)['data']['version']


def provision(token):
    audit = call('GET','sys/audit',token=token)['data']
    if 'nexus/' not in audit or audit['nexus/']['type']!='file' or audit['nexus/']['options'].get('file_path')!=AUDIT or audit['nexus/']['options'].get('log_raw','false')!='false':
        raise VaultError('unexpected audit device')
    mounts = call('GET','sys/mounts', token=token)['data']
    if 'nexus/' not in mounts:
        call('POST','sys/mounts/nexus', {'type':'kv','options':{'version':'2'}},token)
    elif mounts['nexus/']['type'] != 'kv' or mounts['nexus/']['options'].get('version') != '2':
        raise VaultError('unexpected mount')
    call('POST','nexus/config',{'cas_required':True,'max_versions':3},token)
    # Publish only the engine name/type after successful setup; its keys remain protected.
    call('POST','sys/mounts/nexus/tune',{'listing_visibility':'unauth'},token)


def issue_reader(ref, admin_token):
    route = location(ref)
    account = ref.rsplit(':',1)[-1]
    # Name includes the entire immutable path, so a change cannot broaden old tokens.
    policy = 'read-' + hashlib.sha256(route.encode()).hexdigest()
    call('PUT','sys/policies/acl/' + policy,
         {'policy':'path "' + route + '" { capabilities = ["read"] }'},admin_token)
    return call('POST','auth/token/create-orphan',
                {'policies':[policy], 'no_default_policy':True, 'renewable':False,
                 'ttl':'15m','explicit_max_ttl':'15m','display_name':'nexus-'+account},admin_token)['auth']
