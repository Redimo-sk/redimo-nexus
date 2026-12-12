# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 layout in the Nexus OpenBao: policies, per-method reader roles, the broker token and the broker client.

The broker token may write (CAS) a K9 value, read its version metadata, destroy it, renew itself and mint a
reader token through the fixed role of one method. It can never read a value, revoke any token, write a policy
or role, or mint a token outside those roles. A reader token reads one account leaf, once, for at most 15 min."""
import sys
import threading
import time

import k9_protocol as wire
import local_vault as vault

PERIOD = '168h'
RENEW_EVERY = 3600
# sys/health statuses of OpenBao that are not a failure of the vault: sealed (503) or not initialized (501), and a
# standby (429), a DR secondary (472) or a performance standby (473), none of which persists a write.
HEALTH_SEALED = (501, 503)
HEALTH_STANDBY = (429, 472, 473)
READER_MAX_TTL = 900
# Role guard on entity aliases (glob): a K9 account UUID has four hyphens. The broker also requires the exact
# UUID form, and the templated path ends in the alias, so '*', '+', '..' or a template can never widen it.
ALIAS_PATTERN = '*-*-*-*-*'
BROKER_POLICY = 'k9-broker'
BROKER_MARK = 'k9-broker'


def reader_policy(method):
    return 'k9-reader-' + method


def prefix(provider, method):
    return '%s/%s/%s' % (wire.principal(provider), provider, method)


def token_accessor(admin):
    return vault.call('GET', 'sys/auth', token=admin)['data']['token/']['accessor']


def policies(methods, accessor):
    """Exact policy documents {name: text} for the given methods and token auth mount accessor."""
    found = {}
    broker = ['path "auth/token/renew-self" { capabilities = ["update"] }']
    for method, spec in sorted(methods.items()):
        base = prefix(spec['provider'], method)
        found[reader_policy(method)] = (
            'path "nexus/data/%s/{{identity.entity.aliases.%s.name}}" { capabilities = ["read"] }\n' % (base, accessor))
        broker += [
            'path "nexus/data/%s/*" { capabilities = ["create", "update"] }' % base,
            'path "nexus/metadata/%s/*" { capabilities = ["read", "delete"] }' % base,
            'path "nexus/destroy/%s/*" { capabilities = ["update"] }' % base,
            # No policies parameter at all: the role pins the token to its one reader policy (OpenBao compares
            # a list parameter as a whole, so a flat allowed list would refuse even the right list).
            'path "auth/token/create/%s" {\n  capabilities = ["update"]\n  required_parameters = ["entity_alias"]\n'
            '  allowed_parameters = {\n    "entity_alias" = []\n  }\n}' % reader_policy(method),
        ]
    found[BROKER_POLICY] = '\n'.join(broker) + '\n'
    return found


def role(method):
    return {'allowed_policies': [reader_policy(method)], 'orphan': False, 'renewable': False,
            'token_explicit_max_ttl': READER_MAX_TTL, 'token_num_uses': 1, 'token_no_default_policy': True,
            'token_type': 'service', 'token_period': 0, 'allowed_entity_aliases': [ALIAS_PATTERN]}


def configure(admin, methods):
    """Idempotent: writes the same policies and one reader role per method."""
    for name, text in policies(methods, token_accessor(admin)).items():
        vault.call('PUT', 'sys/policies/acl/' + name, {'policy': text}, admin)
    for method in methods:
        vault.call('POST', 'auth/token/roles/' + reader_policy(method), role(method), admin)


class ProvisionStopped(Exception):
    """A provision that stopped without issuing a credential; the text names the reason, never a value."""


def accessors(admin):
    try:
        return vault.call('LIST', 'auth/token/accessors', token=admin)['data']['keys']
    except vault.VaultError as exc:
        if exc.status == 404:
            return []
        raise


def broker_accessors(admin):
    """Every token that can act as the broker: the K9 mark, or the broker policy among its token or identity
    policies (Codex R7 24e4ac10, finding 2: a broker-policy token without the mark must not survive a provision).
    Every listed token is looked up (Codex, posudok 24.6 v2): a token that ended between the listing and its lookup
    (a used reader token) is no longer listed and is gone; any other failed lookup stops the provision. Tokens of
    other roles are not touched; the reader tokens carry only their reader policy.

    The inventory is the token store's accessor list only (auth/token/accessors): a token is the broker's by the
    meta k9 = BROKER_MARK or by the policy BROKER_POLICY by name. Only a failed accessor that a second listing no
    longer holds counts as gone; any failure of a listing, or of a lookup (403, 5xx, a timeout, an answer of another
    shape) of a token still listed, stops with ProvisionStopped, so a partial inventory never passes as complete
    (Codex R7 07c0c52, F2)."""
    found, failed = [], []
    for accessor in listed(admin):
        try:
            info = vault.call('POST', 'auth/token/lookup-accessor', {'accessor': accessor}, admin)['data']
            held = set(info.get('policies') or []) | set(info.get('identity_policies') or [])
            mark = (info.get('meta') or {}).get('k9')
        except (vault.VaultError, OSError, KeyError, TypeError, AttributeError):
            failed.append(accessor)
            continue
        if mark == BROKER_MARK or BROKER_POLICY in held:
            found.append(accessor)
    if failed and set(failed) & set(listed(admin)):
        raise ProvisionStopped('an earlier token could not be checked')
    return found


def listed(admin):
    """The accessor list for broker_accessors; a listing that fails stops the provision."""
    try:
        keys = accessors(admin)
    except (vault.VaultError, OSError, KeyError, TypeError):
        raise ProvisionStopped('the token accessors could not be listed') from None
    if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
        raise ProvisionStopped('the token accessors could not be listed')
    return keys


def identity(expected=None):
    """cluster_id of the unsealed vault; with expected, exactly that one, else the provision stops."""
    status = vault.call('GET', 'sys/seal-status')
    cluster = status.get('cluster_id')
    if status.get('sealed') is not False or not isinstance(cluster, str) or not cluster:
        raise ProvisionStopped('the vault is sealed or has no identity')
    if expected is not None and cluster != expected:
        raise ProvisionStopped('the vault identity differs from the expected cluster_id')
    return cluster


def provision(admin, methods, period=PERIOD, expect_cluster=None, report=None):
    """Check the vault identity, configure, create a new periodic orphan broker token, revoke every earlier broker
    token and check that the new token is the only broker token left (Codex, posudok 24.6 v2).

    expect_cluster is the cluster_id kept outside the vault and MariaDB being restored (the credential in the .230
    vault, the owner's record): another identity stops the provision before any change. None is the first provision
    of an installation and stops while a broker token exists. report (a dict) receives the evidence {'cluster_id',
    'revoked', 'broker_tokens'}. Returns the credential document {'token', 'accessor', 'cluster_id'} (the
    k9-broker-token credential). A provision that stops after the new token was made issues no credential; the next
    provision revokes that token with the other earlier ones."""
    cluster = identity(expect_cluster)
    earlier = broker_accessors(admin)
    if expect_cluster is None and earlier:
        raise ProvisionStopped('broker tokens exist, the expected cluster_id is required')
    configure(admin, methods)
    auth = vault.call('POST', 'auth/token/create-orphan', {
        'policies': [BROKER_POLICY], 'no_default_policy': True, 'period': period, 'renewable': True,
        'display_name': 'k9-broker', 'meta': {'k9': BROKER_MARK}}, admin)['auth']
    for accessor in earlier:
        vault.call('POST', 'auth/token/revoke-accessor', {'accessor': accessor}, admin)
    left = broker_accessors(admin)
    identity(cluster)
    if left != [auth['accessor']]:
        raise ProvisionStopped('an earlier broker token is left')
    if report is not None:
        report.update({'cluster_id': cluster, 'revoked': len(earlier), 'broker_tokens': len(left)})
    return {'token': auth['client_token'], 'accessor': auth['accessor'], 'cluster_id': cluster}


def renewal_interval(lease_seconds, every=RENEW_EVERY):
    return min(every, max(1.0, lease_seconds / 3))


def health(timeout=5):
    """The local OpenBao as the broker needs it, (word, cluster_id): ('active', cluster_id) only when sys/health
    answers 200 for an initialized, unsealed node that is no standby; ('sealed', None) for 503, or 501 before the
    initialization; ('standby', None) for 429, 472 or 473; ('unavailable', None) for no answer, any other status or
    another body. Incident 4.1 (8. 12. 2026): after an unseal OpenBao 2.7 first runs as a standby that serves reads,
    while sys/seal-status already says unsealed, and refuses writes with readonly storage, so the renew-self of the
    broker failed until the node took the HA lock and became active."""
    try:
        status = vault.call('GET', 'sys/health', timeout=timeout)
    except vault.VaultError as exc:
        if exc.status in HEALTH_SEALED:
            return 'sealed', None
        if exc.status in HEALTH_STANDBY:
            return 'standby', None
        return 'unavailable', None
    except Exception:
        return 'unavailable', None
    if not isinstance(status, dict):
        return 'unavailable', None
    cluster = status.get('cluster_id')
    if (status.get('initialized') is True and status.get('sealed') is False and status.get('standby') is False
            and status.get('performance_standby', False) is False and isinstance(cluster, str) and cluster):
        return 'active', cluster
    return 'unavailable', None


class Vault:
    """Broker side. Every failure becomes vault_locked, vault_unavailable, conflict or a 404 VaultError."""

    def __init__(self, token, cluster_id, renew_every=RENEW_EVERY):
        # The identity comes only with the credential: the broker never takes the identity of the first vault that
        # answers ready (Codex, posudok 24.6 v2).
        if not (isinstance(cluster_id, str) and cluster_id):
            raise ValueError('cluster_id required')
        self.token = token
        self.cluster_id = cluster_id
        self.renew_every = renew_every
        self.next_renewal = 0.0
        # Renewals refused in a row since the last one OpenBao accepted (housekeeping retries the first of them 1 s
        # apart; due() sets 0 again whenever the vault is not ready).
        self.refused = 0
        self.lock = threading.Lock()

    def state(self):
        """ready only for the active node of this installation (health); sealed or not initialized is
        vault_locked; a standby, another cluster_id or no answer is vault_unavailable."""
        word, cluster = health()
        if word == 'sealed':
            return 'vault_locked'
        return 'ready' if word == 'active' and cluster == self.cluster_id else 'vault_unavailable'

    def ready(self):
        state = self.state()
        if state != 'ready':
            raise wire.Refused(state)
        self.renew()

    def due(self):
        """Housekeeping calls this whenever the vault is not ready (sealed, a standby, another cluster or no answer):
        the next renewal is due at once and the refusals count from 0 again, so the first renewal after the vault
        answers ready goes at once with the quick retries, not up to renew_every later (2000924). It takes the lock
        of renew, so a renewal running in a request thread ends first; it renews nothing itself (no forced renewal)."""
        with self.lock:
            self.next_renewal = 0.0
            self.refused = 0

    def renew(self, force=False):
        """Renew the broker token when it is due or forced. True when OpenBao renewed it, False when it was not due;
        a refusal raises wire.Refused. Every request goes to the journal with its attempt (refusals in a row before
        it, plus one) and its result or code, never a value (incident 4.1, architect 8. 12. 2026)."""
        with self.lock:
            if not force and time.monotonic() < self.next_renewal:
                return False
            try:
                auth = self.call('POST', 'auth/token/renew-self', {})['auth']
                every = renewal_interval(auth['lease_duration'], self.renew_every)
            except (KeyError, TypeError):
                refusal = wire.Refused('vault_unavailable')
            except wire.Refused as exc:
                refusal = exc
            else:
                refusal = None
            if refusal is not None:
                self.refused += 1
                print('k9-broker: vault renew attempt=%d refused code=%s' % (self.refused, refusal.code),
                      file=sys.stderr, flush=True)
                raise refusal
            self.next_renewal = time.monotonic() + every
            print('k9-broker: vault renew attempt=%d ok' % (self.refused + 1), file=sys.stderr, flush=True)
            self.refused = 0
            return True

    def call(self, method, route, payload=None, passthrough=()):
        try:
            return vault.call(method, route, payload, self.token)
        except vault.VaultError as exc:
            if exc.status in passthrough:
                raise
            state = self.state()
            raise wire.Refused(state if state != 'ready' else 'vault_unavailable') from None
        except OSError:
            raise wire.Refused('vault_unavailable') from None

    def path(self, ref, kind='data'):
        try:
            route = vault.location(ref)
        except (vault.VaultError, OSError):
            state = self.state()
            raise wire.Refused(state if state != 'ready' else 'vault_unavailable') from None
        return route.replace('nexus/data/', 'nexus/%s/' % kind, 1)

    def versions(self, ref):
        try:
            data = self.call('GET', self.path(ref, 'metadata'), passthrough=(404,))['data']
        except vault.VaultError:
            return 0, {}
        return int(data['current_version']), data['versions']

    def write(self, ref, credential, expected):
        try:
            return self.call('POST', self.path(ref), {'data': {'value': credential}, 'options': {'cas': expected}},
                             passthrough=(400,))['data']['version']
        except vault.VaultError:
            raise wire.Refused('conflict') from None

    def remove(self, ref):
        _, versions = self.versions(ref)
        live = sorted(int(n) for n, v in versions.items() if not v.get('destroyed'))
        if live:
            self.call('PUT', self.path(ref, 'destroy'), {'versions': live})
        try:
            self.call('DELETE', self.path(ref, 'metadata'), passthrough=(404,))
        except vault.VaultError:
            pass

    def prune(self, ref, keep):
        """Destroy every live version older than keep: the keys a rotation replaced are not kept."""
        _, versions = self.versions(ref)
        old = sorted(int(n) for n, v in versions.items() if int(n) < keep and not v.get('destroyed'))
        if old:
            self.call('PUT', self.path(ref, 'destroy'), {'versions': old})

    def issue(self, method, account):
        """One-use reader token for exactly this account leaf (role k9-reader-<method>)."""
        wire.identifier(account, 'unavailable')
        auth = self.call('POST', 'auth/token/create/' + reader_policy(method), {'entity_alias': account})['auth']
        wire.require(auth.get('renewable') is False and 0 < auth.get('lease_duration', 0) <= READER_MAX_TTL
                     and auth.get('token_policies', auth.get('policies')) == [reader_policy(method)]
                     and isinstance(auth.get('client_token'), str), 'vault_unavailable')
        return auth['client_token']
