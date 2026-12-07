# SPDX-License-Identifier: AGPL-3.0-only
"""K9's write-only OpenBao client and owner bootstrap."""
import json
import os
from pathlib import Path
import pwd
import re
import subprocess
import threading
import time

import k9_protocol as wire
import local_vault as vault

CREDENTIAL = Path('/etc/credstore.encrypted/redimo-nexus-k9.token')
PERIOD = '168h'


def policy_name(method):
    return 'k9-reader-' + method


def configure(admin):
    vault.provision(admin)
    accessor = vault.call('GET', 'sys/auth', token=admin)['data']['token/']['accessor']
    wire.require(re.fullmatch(r'auth_token_[a-zA-Z0-9]+', accessor), 'unavailable')
    rules = {
        'auth/token/renew-self': {'capabilities': ['update']},
        'auth/token/revoke-accessor': {'capabilities': ['update']},
    }
    for method, spec in wire.methods().items():
        provider = spec['provider']
        prefix = f'{wire.principal(provider)}/{provider}/{method}/'
        alias = '{{identity.entity.aliases.' + accessor + '.name}}'
        policy = policy_name(method)
        vault.call('PUT', 'sys/policies/acl/' + policy, {'policy': json.dumps({'path': {
            'nexus/data/' + prefix + alias: {'capabilities': ['read']},
        }})}, admin)
        vault.call('POST', 'auth/token/roles/' + policy, {
            'allowed_policies': [policy], 'allowed_entity_aliases': ['*'],
            'renewable': False, 'token_no_default_policy': True,
            'token_type': 'service', 'token_explicit_max_ttl': '15m',
        }, admin)
        rules['auth/token/create/' + policy] = {
            'capabilities': ['update'],
            'required_parameters': ['entity_alias'],
            'allowed_parameters': {
                'entity_alias': [], 'policies': [], 'ttl': ['15m'],
                'renewable': [False], 'no_default_policy': [True],
            },
        }
        for kind, capabilities in {'data': ['create', 'update', 'delete'],
                                   'metadata': ['read'], 'destroy': ['update']}.items():
            rules[f'nexus/{kind}/{prefix}*'] = {'capabilities': capabilities}
    vault.call('PUT', 'sys/policies/acl/k9-broker', {'policy': json.dumps({'path': rules})}, admin)
    return vault.call('POST', 'auth/token/create-orphan', {
        'policies': ['k9-broker'], 'no_default_policy': True, 'period': PERIOD,
        'display_name': 'nexus-k9-broker',
    }, admin)['auth']


def provision(admin):
    CREDENTIAL.parent.mkdir(mode=0o700, exist_ok=True)
    wire.require(not CREDENTIAL.exists(), 'conflict')
    auth = configure(admin)
    pending = CREDENTIAL.with_name(CREDENTIAL.name + '.new')
    try:
        # auto uses TPM2 plus the host key when available, otherwise the host key.
        subprocess.run(['/usr/bin/systemd-creds', 'encrypt', '--with-key=auto', '--name=k9.token',
                        '-', str(pending)], input=json.dumps({'token': auth['client_token'],
                                          'cluster_id': vault.call('GET', 'sys/seal-status')['cluster_id']}).encode('ascii'),
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        pending.chmod(0o600)
        os.link(pending, CREDENTIAL)
    except Exception:
        vault.call('POST', 'auth/token/revoke-accessor', {'accessor': auth['accessor']}, admin)
        raise
    finally:
        pending.unlink(missing_ok=True)
    return {'configured': True}


def grant_socket():
    for _ in range(100):
        if vault.SOCKET.is_socket():
            break
        time.sleep(.1)
    users = [wire.BROKER] + sorted({wire.principal(spec['provider']) for spec in wire.methods().values()})
    entries = []
    for user in users:
        account = pwd.getpwnam(user)
        wire.require(account.pw_uid > 0 and account.pw_shell == '/usr/sbin/nologin')
        entries.append(f'u:{account.pw_uid}:rw')
    subprocess.run(['/usr/bin/setfacl', '-m', ','.join(entries), str(vault.SOCKET)], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)


class Vault:
    def __init__(self, token, cluster_id):
        self.token = token
        self.cluster_id = wire.identifier(cluster_id)
        self.next_renewal = 0
        self.lock = threading.Lock()

    def cluster(self):
        state = vault.call('GET', 'sys/seal-status')
        if state.get('sealed') is True:
            raise wire.Refused('vault_locked')
        wire.require(state.get('sealed') is False, 'unavailable')
        cluster = wire.identifier(state.get('cluster_id'))
        wire.require(cluster == self.cluster_id, 'unavailable')
        with self.lock:
            if time.monotonic() >= self.next_renewal:
                auth = self.call('POST', 'auth/token/renew-self')['auth']
                self.next_renewal = time.monotonic() + min(3600, auth['lease_duration'] / 3)
        return cluster

    def renew(self):
        while True:
            try:
                self.cluster()
            except Exception:
                pass
            time.sleep(30)

    def call(self, operation, path, data=None):
        try:
            return vault.call(operation, path, data, self.token)
        except vault.VaultError as exc:
            if exc.status == 503 and vault.call('GET', 'sys/seal-status').get('sealed') is True:
                raise wire.Refused('vault_locked') from None
            raise

    def metadata(self, ref):
        path = vault.location(ref).replace('nexus/data/', 'nexus/metadata/', 1)
        try:
            return self.call('GET', path)['data']
        except vault.VaultError as exc:
            if exc.status == 404:
                return {'current_version': 0, 'versions': {}}
            raise

    def store(self, ref, credential, expected):
        path = vault.location(ref)
        return self.call('POST', path, {
            'data': {'value': credential}, 'options': {'cas': expected},
        })['data']['version']

    def destroy(self, ref):
        versions = [int(n) for n, value in self.metadata(ref)['versions'].items() if not value['destroyed']]
        if versions:
            self.call('PUT', vault.location(ref).replace('nexus/data/', 'nexus/destroy/', 1), {'versions': versions})

    def issue(self, ref):
        _, _, _, _, method, account = ref.split(':')
        auth = self.call('POST', 'auth/token/create/' + policy_name(method), {
            'entity_alias': account, 'policies': [policy_name(method)],
            'ttl': '15m', 'renewable': False, 'no_default_policy': True,
        })['auth']
        if not (0 < auth['lease_duration'] <= 900 and auth['renewable'] is False
                and auth['policies'] == [policy_name(method)]):
            self.revoke(auth['accessor'])
            raise wire.Refused('unavailable')
        return auth

    def revoke(self, accessor):
        self.call('POST', 'auth/token/revoke-accessor', {'accessor': accessor})
