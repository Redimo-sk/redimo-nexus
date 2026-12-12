# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 broker (UID nexus-k9): API-key accounts whose value lives only in the Nexus OpenBao.

Console socket (peer nexus-console only): consent_text, methods, list, status, store, rotate, verify, remove and
result for the route /api-key-account, and work for k9_client. Readers socket (peers nxv-<provider> only): lease
and consume of one broker ticket. A key arrives only in store or rotate; it is written to OpenBao with CAS and
dropped. It is never logged, put in the database, returned or passed on. The broker token comes only from
$CREDENTIALS_DIRECTORY/k9-broker-token; its policy has no read on any value."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
import uuid

# The units run python3 -I, which keeps the script directory off sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import k9_protocol as wire
import k9_vault
import local_vault

TICKET_SECONDS = 30
LEASE_SECONDS = 10
# Renewals of the broker token tried 1 s apart after the vault answers ready, before the 30 s retry (incident 4.1).
RENEW_QUICK = 3
PROBE_TIMEOUT = 90
WORK_TIMEOUT = 330
MAX_PROMPT = 600000
KEY_TEXT = re.compile(r'[!-~]{8,16384}')
TOKEN_TEXT = re.compile(r'[A-Za-z0-9._-]{1,4096}')
# Consent record (route contract with Konzola, RSaK): the version and language of the sentence shown at the click
# and the owner principal that the console takes from the session (nexus.py guard_owner, AUDIT_ACTOR).
CONSENT_VERSION = re.compile(r'[a-z0-9][a-z0-9.-]{0,39}')
CONSENT_LANG = re.compile(r'[a-z]{2,3}(?:-[A-Z]{2})?')
CONSENT_SHA = re.compile(r'[0-9a-f]{64}')
ACTOR_TEXT = re.compile(r'(?:unix:[0-9]{1,10}:|windows:S-1-)[!-~]{1,160}')
# The consent text the wizard shows right above "Pripojiť". The console takes it from consent_text and shows exactly
# this text; store and rotate send back its version, language and SHA-256 of the UTF-8 text. Anything other than the
# current entry is consent_stale (409): the owner saw another wording, so the broker records no consent and stores
# no key. A new wording is a new version here; an old version stays listed, so its records keep naming its wording.
# k9-pripojit-3 (architect, 8. 12.) is empty: the CEO did not order the k9-pripojit-2 sentence (a recommendation of
# quality management), so nothing is shown above "Pripojiť" and the click itself is the consent.
CONSENT_TEXTS = {
    'k9-pripojit-2': ('sk', 'Kliknutím na Pripojiť súhlasíš, aby Nexus týmto kľúčom volal poskytovateľa. Volania '
                            'vrátane overenia môže poskytovateľ účtovať na tvoj účet. Kľúč sa uloží do trezoru a '
                            'spojenie sa hneď overí.'),
    'k9-pripojit-3': ('sk', ''),
}
CONSENT_CURRENT = 'k9-pripojit-3'
FIELDS = {
    'consent_text': ({'action'}, set()),
    'methods': ({'action'}, set()),
    'list': ({'action'}, {'provider'}),
    'status': ({'action', 'account_id'}, set()),
    'store': ({'action', 'provider', 'access_method', 'label', 'credential', 'request_id', 'actor'},
              {'api_consent', 'consent_version', 'consent_lang', 'consent_sha256', 'model'}),
    'rotate': ({'action', 'account_id', 'credential', 'expected_generation', 'request_id', 'actor'},
               {'api_consent', 'consent_version', 'consent_lang', 'consent_sha256', 'model'}),
    'verify': ({'action', 'account_id', 'expected_generation', 'request_id'}, {'model'}),
    'remove': ({'action', 'account_id', 'expected_generation', 'request_id'}, {'confirm'}),
    'result': ({'action', 'request_id'}, set()),
    'work': ({'action', 'connection_id', 'generation', 'model', 'prompt'}, set()),
    'balance': ({'action', 'connection_id', 'generation'}, set()),
    'wallet_grant': ({'action', 'connection_id', 'generation', 'expected_generation', 'wallet_scope', 'request_id',
                      'actor'}, {'expires_in_days'}),
    'wallet_revoke': ({'action', 'connection_id', 'actor'}, set()),
    'wallet_status': ({'action', 'connection_id', 'actor'}, set()),
    'wallet_check': ({'action', 'connection_id', 'generation', 'owner'}, set()),
    'wallet_revision': ({'action', 'owner'}, set()),
}
# Wallet grants (2001318, k9-wallet-grant.sql): the owner's explicit grant of one K9 operation for one connection.
# wallet_grant, wallet_revoke and wallet_status come from the owner through /api-key-account (the console adds the
# actor);
# wallet_check and wallet_revision are the server-side hooks of /owner-limits (k9_wallet), never browser input.
GRANT_METHOD = ('deepseek', 'deepseek_vault_api')
GRANT_DAYS = 90
GRANT_DAYS_MAX = 366
VALID_GRANTS = """SELECT grant_id, actor, account_id, account_generation, connection_id, connection_generation,
    wallet_scope, expires_at FROM k9_grant WHERE operation='deepseek_balance' AND revoked_at IS NULL
    AND expires_at > UTC_TIMESTAMP(3) AND """
ACCOUNT = """SELECT k.*, b.connection_id FROM k9_account k
    LEFT JOIN k9_connection b ON b.account_id=k.account_id AND b.state='active' """


def shape(data):
    required, optional = FIELDS.get(data.get('action'), (None, None))
    wire.require(required is not None and required <= set(data) <= required | optional)


def fingerprint(data):
    fields = {k: v for k, v in data.items() if k != 'credential'}
    return hashlib.sha256(json.dumps(fields, sort_keys=True, ensure_ascii=True,
                                     separators=(',', ':')).encode('ascii')).hexdigest()


def key_text(value):
    wire.require(isinstance(value, str))
    value = value.strip(' \t\r\n')
    wire.require(KEY_TEXT.fullmatch(value) is not None)
    return value


def label_ok(label, key):
    return (isinstance(label, str) and 1 <= len(label) <= 60 and label.isprintable() and label.strip() == label
            and key not in label and not (len(label) >= 8 and label in key))


def model_of(value, key=None):
    if value is None or value == '':
        return None
    wire.require(isinstance(value, str) and wire.MODEL.fullmatch(value) is not None
                 and (key is None or key not in value))
    return value


def consent_text():
    """The current consent sentence: {version, lang, text, sha256}; sha256 is the lowercase hex SHA-256 of the
    UTF-8 bytes of text."""
    lang, text = CONSENT_TEXTS[CONSENT_CURRENT]
    return {'version': CONSENT_CURRENT, 'lang': lang, 'text': text,
            'sha256': hashlib.sha256(text.encode('utf-8')).hexdigest()}


def consent_of(data, key):
    """The owner's consent to provider calls with this key: api_consent true plus the version, language and SHA-256
    of the sentence shown at the click. A missing part is consent_required, a malformed one invalid_request, and a
    well-formed one that is not the current sentence consent_stale. The actor is the session's owner principal added
    by the console; no part of the key may appear in a recorded value."""
    wire.require(data.get('api_consent') is True and 'consent_version' in data and 'consent_lang' in data
                 and 'consent_sha256' in data, 'consent_required')
    version, lang, digest = data['consent_version'], data['consent_lang'], data['consent_sha256']
    actor = data['actor']
    wire.require(isinstance(version, str) and CONSENT_VERSION.fullmatch(version) is not None and key not in version)
    wire.require(isinstance(lang, str) and CONSENT_LANG.fullmatch(lang) is not None)
    wire.require(isinstance(digest, str) and CONSENT_SHA.fullmatch(digest) is not None)
    wire.require(isinstance(actor, str) and ACTOR_TEXT.fullmatch(actor) is not None and key not in actor)
    current = consent_text()
    wire.require((version, lang, digest) == (current['version'], current['lang'], current['sha256']),
                 'consent_stale')
    return actor, version, lang, digest


def generation_of(value):
    wire.require(type(value) is int and 0 < value < 2 ** 31)
    return value


class Database:
    def __init__(self, socket_path, user=wire.BROKER):
        self.socket_path = socket_path
        self.user = user

    @contextmanager
    def transaction(self):
        import pymysql
        try:
            conn = pymysql.connect(unix_socket=self.socket_path, user=self.user, database='nexus', charset='utf8mb4',
                                   cursorclass=pymysql.cursors.DictCursor, connect_timeout=5, read_timeout=60,
                                   write_timeout=60, autocommit=False)
        except pymysql.MySQLError:
            raise wire.Refused('unavailable') from None
        try:
            with conn.cursor() as cur:
                cur.execute('SET ROLE nexus_k9')
                yield cur
            conn.commit()
        except pymysql.err.IntegrityError:
            conn.rollback()
            raise wire.Refused('conflict') from None
        except pymysql.MySQLError:
            conn.rollback()
            raise wire.Refused('unavailable') from None
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()


class Broker:
    # Accounts the last reconcile skipped (Codex, posudok 24.6 v2): no work until a later reconcile covers them. A new
    # frozenset replaces it at each reconcile, so a reader never sees it change under its hands.
    unreconciled = frozenset()

    def __init__(self, db, vault, table=None, run=None, adapters=None):
        self.db = db
        self.vault = vault
        self.methods = wire.methods() if table is None else table
        self.run_dir = Path(run or wire.RUN)
        # The adapters the workers run (k9_runtime.Worker.adapter): the console takes no key for a vault method whose
        # adapter file this installation does not have.
        self.adapters = Path(adapters or wire.ADAPTERS)
        self.workers = {}
        for provider in sorted({spec['provider'] for spec in self.methods.values()}):
            try:
                self.workers[wire.uid_of(wire.principal(provider))] = wire.principal(provider)
            except wire.Refused:
                pass
        self.worker_uids = {name: uid for uid, name in self.workers.items()}
        self.fences = [threading.RLock() for _ in range(64)]
        self.guard = threading.Condition()
        self.tickets = {}
        self.redeemed = set()
        self.leases = {}
        # Last journal line about lease files not removed (at most one a minute while the retries go on).
        self.reported = float('-inf')
        # Whether MariaDB and OpenBao were reconciled since the vault last answered ready (recover, housekeeping).
        self.reconciled = False

    def fence(self, account):
        return self.fences[uuid.UUID(account).int % len(self.fences)]

    def account(self, cur, account, lock=False):
        cur.execute(ACCOUNT + 'WHERE k.account_id=%s' + (' FOR UPDATE' if lock else ''), (account,))
        row = cur.fetchone()
        wire.require(row is not None and row['state'] not in ('removed', 'storing'), 'not_found')
        return row

    def view(self, row, overlay=None):
        # An account the last reconcile skipped is not shown as ready or verified to its owner while its vault leaf
        # is unchecked (Codex R7 07c0c52, F6): list and status say vault_unavailable until a reconcile covers it.
        if overlay is None and row['account_id'] in self.unreconciled:
            overlay = 'vault_unavailable'
        out = {'account_id': row['account_id'], 'provider': row['provider'], 'access_method': row['access_method'],
               'label': row['label'], 'state': overlay or row['state'],
               'state_changed_at': wire.stamp(row['state_changed_at']), 'key_saved_at': wire.stamp(row['key_saved_at']),
               'generation': int(row['generation'])}
        if row['reason'] and not overlay:
            out['reason'] = row['reason']
        for name in ('access_granted_at', 'verified_at'):
            if row[name] is not None:
                out[name] = wire.stamp(row[name])
        if row.get('connection_id'):
            out['connection_id'] = row['connection_id']
        return out

    def overlay(self):
        state = self.vault.state()
        return None if state == 'ready' else state

    @staticmethod
    def visible_binding(cur, row):
        if (row['provider'], row['access_method']) != ('grok', 'xai_vault_api'):
            return row
        if row.get('connection_id'):
            cur.execute('SELECT connection_id FROM xai_k9_account_target WHERE account_id=%s AND connection_id=%s',
                        (row['account_id'], row['connection_id']))
            if cur.fetchone():
                return row
        return dict(row, connection_id=None, access_granted_at=None,
                    state='key_saved' if row['state']=='ready' else row['state'])

    @staticmethod
    def prior(cur, rid, action, fp):
        cur.execute('SELECT * FROM k9_request WHERE request_id=%s FOR UPDATE', (rid,))
        row = cur.fetchone()
        if row is not None:
            wire.require(row['action'] == action and row['fingerprint'] == fp, 'conflict')
        return row

    @staticmethod
    def begin(cur, rid, action, fp, account, phase='pending'):
        cur.execute("""INSERT INTO k9_request(request_id,action,fingerprint,account_id,phase,created_at)
                       VALUES (%s,%s,%s,%s,%s,UTC_TIMESTAMP(3))""", (rid, action, fp, account, phase))

    @staticmethod
    def finish(cur, rid, answer):
        cur.execute("""UPDATE k9_request SET phase='done',response=%s,finished_at=UTC_TIMESTAMP(3)
                       WHERE request_id=%s""", (json.dumps(answer, ensure_ascii=False, separators=(',', ':')), rid))

    @staticmethod
    def consent(cur, rid, account, action, generation, provider, method, consent):
        """The consent record (RSaK): who agreed, to which account, key generation, provider and method, with which
        wording version, language and SHA-256 of the shown text, at what UTC time; written with the request record,
        once per request_id. Never the key or any part of it. The broker may insert and read the table, never change
        or delete it."""
        actor, version, lang, digest = consent
        cur.execute("""INSERT INTO k9_consent(request_id,account_id,action,generation,provider,access_method,actor,
                       consent_version,consent_lang,consent_sha256,consented_at)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,UTC_TIMESTAMP(3))""",
                    (rid, account, action, generation, provider, method, actor, version, lang, digest))

    @staticmethod
    def drain(cur):
        row = cur.fetchone()
        while cur.nextset():
            pass
        return row

    def is_current(self, cur, connection):
        if not connection:
            return False
        cur.execute('SELECT is_current FROM k9_work_scope WHERE connection_id=%s', (connection,))
        row = cur.fetchone()
        return bool(row and row['is_current'] == 1)

    def connect(self, cur, provider, method, account, generation):
        """A new readiness connection of the provider's personal slot, bound to this account (decision 2)."""
        if (provider, method) == ('grok', 'xai_vault_api'):
            # Only the independently allocated, owner-approved account may be
            # bound. Never revoke the device login or reuse a retired generation.
            cur.execute("""SELECT t.connection_id FROM xai_k9_account_target t
                           WHERE t.account_id=%s AND NOT EXISTS
                           (SELECT 1 FROM k9_connection b WHERE b.connection_id=t.connection_id)""", (account,))
            rows = cur.fetchall()
            if len(rows) != 1:
                return None
            connection = rows[0]['connection_id']
        else:
            connection = str(uuid.uuid4())
            cur.execute('CALL readiness_personal_transition(%s,%s,%s,%s)', (provider, 'api', method, connection))
            row = self.drain(cur)
            if not row or int(row.get('bound') or 0) != 1:
                return None
        cur.execute("""INSERT INTO k9_connection(connection_id,account_id,account_generation,state,bound_at)
                       VALUES (%s,%s,%s,'active',UTC_TIMESTAMP(3))""", (connection, account, generation))
        return connection

    def put(self, ref, key, expected, retry):
        current, versions = self.vault.versions(ref)
        if current == expected:
            return self.vault.write(ref, key, expected)
        # A vault restored from a snapshot older than the last store or rotation holds a lower version (Codex
        # condition 3): the owner's new key goes over it with CAS and a rotation prunes the older versions after.
        if current < expected:
            return self.vault.write(ref, key, current)
        # A stop between the vault write and the database update left the next version behind. The same request
        # (retry) owns it; a new request writes its own key over it and the abandoned version is pruned.
        entry = versions.get(str(current)) or {}
        wire.require(current == expected + 1 and not entry.get('destroyed') and not entry.get('deletion_time'),
                     'conflict')
        return current if retry else self.vault.write(ref, key, current)

    def vault_differs(self, row):
        """True when OpenBao does not hold the account's key as MariaDB records it: kv_version is not the current
        live version (a restore of either side, or a write stopped between the vault and the database). A sealed or
        unreachable vault raises Refused."""
        current, versions = self.vault.versions(row['secret_ref'])
        meta = versions.get(str(row['kv_version'])) or {}
        return current != row['kv_version'] or bool(meta.get('destroyed')) or bool(meta.get('deletion_time'))

    @staticmethod
    def hold(cur, account, generation):
        """The account waits as failed/vault_unavailable until its owner verifies it or enters the key again: what
        the vault holds differs from what the database records, so it is never shown as ready meanwhile."""
        cur.execute("""UPDATE k9_account SET state='failed',reason='vault_unavailable',state_changed_at=UTC_TIMESTAMP(3)
                       WHERE account_id=%s AND generation=%s AND state IN ('key_saved','ready','failed')
                       AND NOT (state='failed' AND reason<=>'vault_unavailable')""", (account, generation))
        return cur.rowcount

    def worker_socket(self, row):
        return self.run_dir / ('worker-%s.sock' % row['provider'])

    def worker_uid(self, row):
        uid = self.worker_uids.get(row['worker'])
        wire.require(uid is not None, 'unavailable')
        return uid

    def stop(self, row):
        try:
            wire.rpc(self.worker_socket(row), {'action': 'stop', 'account_id': row['account_id']}, timeout=10,
                     expect_uid=self.worker_uid(row))
        except wire.Refused:
            pass

    # ---- console actions (route /api-key-account) ----------------------------------------------------------
    def console(self, uid, data):
        handler = {'consent_text': self.consent_text, 'methods': self.method_list, 'list': self.list,
                   'status': self.status, 'store': self.store, 'rotate': self.rotate, 'verify': self.verify,
                   'remove': self.remove, 'result': self.result, 'work': self.work,
                   'balance': self.balance, 'wallet_grant': self.wallet_grant, 'wallet_revoke': self.wallet_revoke,
                   'wallet_status': self.wallet_status, 'wallet_check': self.wallet_check,
                   'wallet_revision': self.wallet_revision}.get(data.get('action'))
        wire.require(handler is not None)
        # A vault method without its adapter would take the key and end as failed/provider_unreachable ("Poskytovateľ
        # nie je dostupný."): store, rotate and verify answer unsupported_method before the key reaches the vault and
        # before a worker is asked (architect 9. 12. 05:07Z, variant A; rotate since R6, 2000951). The handler is not
        # called, so no request, account or consent row is written.
        wire.require(not self.adapter_guard(data), 'unsupported_method')
        return handler(data)

    def adapter_guard(self, data):
        """True when a console store, rotate or verify names a vault method whose adapter file is missing. Any other
        error of the check itself leaves the request to its handler as before and goes to the journal (variant A); the
        line names the action and the error class, never a field of the request."""
        try:
            method = self.console_method(data)
            return method is not None and self.adapter_missing(method)
        except Exception as error:
            print('k9-broker: adapter check failed action=%s error=%s, the request goes on unchanged'
                  % (data.get('action'), type(error).__name__), file=sys.stderr, flush=True)
            return False

    def console_method(self, data):
        """The vault method a console store, rotate or verify would use, or None where the handler judges the request
        on its own: any other action, a malformed field, a method outside the table or of another provider, an account
        that is unknown, removed or still storing, and a database fault, which the journal records."""
        action = data.get('action')
        if action == 'store':
            provider, method = data.get('provider'), data.get('access_method')
        elif action in ('verify', 'rotate'):
            try:
                account = wire.identifier(data.get('account_id'))
                with self.db.transaction() as cur:
                    row = self.account(cur, account)
            except wire.Refused as exc:
                if exc.code == 'unavailable':  # the database did not answer the check; the handler reads it again
                    print('k9-broker: adapter check skipped action=%s code=unavailable' % action, file=sys.stderr,
                          flush=True)
                return None
            provider, method = row['provider'], row['access_method']
        else:
            return None
        spec = self.methods.get(method) if isinstance(method, str) else None
        return method if spec is not None and spec['provider'] == provider else None

    def adapter_missing(self, method):
        """True only when the adapter file the worker would run (k9_runtime.Worker.adapter: <adapters>/<method>) does
        not exist. Any other outcome of the check (an adapter the worker would refuse, a path the broker may not read)
        changes nothing: the worker judges it as before, and an error of the check itself goes to the journal."""
        return self.adapter_present(method) is False

    def adapter_present(self, method):
        """The broker's one adapter check, read by the store, rotate and verify guard (adapter_missing) and by the
        action methods: False when the adapter file the worker would run (<adapters>/<method>) does not exist, True
        when it does (the worker still judges its type, mode and owner), None when the check itself fails; the journal
        then names the method and the errno."""
        try:
            (self.adapters / method).lstat()
        except FileNotFoundError:
            return False
        except OSError as error:
            print('k9-broker: adapter check method=%s errno=%s, the worker judges the request as before'
                  % (method, error.errno), file=sys.stderr, flush=True)
            return None
        return True

    @staticmethod
    def consent_text(data):
        """The sentence the wizard shows above "Pripojiť"; no database or vault is read, so it answers even while
        the vault is sealed."""
        shape(data)
        return consent_text()

    def method_list(self, data):
        """Action methods (route contract version 2, Konzola 2000938): every vault_worker_api method of the table
        (the methods store accepts), sorted, each with adapter_present, the check of the store, rotate and verify
        guard: true, false, or null when the check fails. No database or vault is read, so it answers even while the
        vault is sealed; the answer names no account, reference, path or key."""
        shape(data)
        listed = []
        for method in sorted(self.methods):
            try:
                adapter = self.adapter_present(method)
            except Exception as error:
                print('k9-broker: adapter check failed method=%s error=%s, methods answers null'
                      % (method, type(error).__name__), file=sys.stderr, flush=True)
                adapter = None
            listed.append({'id': method, 'adapter': adapter})
        return {'methods': listed}

    def list(self, data):
        shape(data)
        provider = data.get('provider')
        wire.require(provider is None or (isinstance(provider, str)
                     and any(s['provider'] == provider for s in self.methods.values())), 'unsupported_method')
        with self.db.transaction() as cur:
            cur.execute(ACCOUNT + """WHERE k.state NOT IN ('removed','storing') AND (%s IS NULL OR k.provider=%s)
                                     ORDER BY k.created_at, k.account_id""", (provider, provider))
            rows = [self.visible_binding(cur, row) for row in cur.fetchall()]
        overlay = self.overlay()
        return {'accounts': [self.view(row, overlay) for row in rows]}

    def status(self, data):
        shape(data)
        account = wire.identifier(data['account_id'])
        with self.db.transaction() as cur:
            row = self.visible_binding(cur, self.account(cur, account))
        return self.view(row, self.overlay())

    def store(self, data):
        shape(data)
        key = key_text(data.pop('credential'))
        provider, method = data['provider'], data['access_method']
        wire.require(isinstance(provider, str) and isinstance(method, str))
        wire.method_for(provider, method, self.methods)
        wire.require(wire.principal(provider) in self.worker_uids, 'unsupported_method')
        consent = consent_of(data, key)
        wire.require(label_ok(data['label'], key), 'label_invalid')
        model = model_of(data.get('model'), key)
        rid = wire.identifier(data['request_id'])
        fp = fingerprint(data)
        with self.db.transaction() as cur:
            prior = self.prior(cur, rid, 'store', fp)
        if prior is not None and prior['phase'] == 'done':
            return json.loads(prior['response'])
        self.vault.ready()
        if prior is None:
            account = str(uuid.uuid4())
            ref = local_vault.reference(self.vault.cluster_id, wire.principal(provider), provider, method, account)
            with self.db.transaction() as cur:
                self.begin(cur, rid, 'store', fp, account)
                cur.execute("""INSERT INTO k9_account(account_id,provider,access_method,worker,secret_ref,label,model,
                               state,generation,kv_version,created_at,state_changed_at) VALUES
                               (%s,%s,%s,%s,%s,%s,%s,'storing',1,0,UTC_TIMESTAMP(3),UTC_TIMESTAMP(3))""",
                            (account, provider, method, wire.principal(provider), ref, data['label'], model))
                self.consent(cur, rid, account, 'store', 1, provider, method, consent)
        else:
            account = prior['account_id']
        with self.fence(account):
            with self.db.transaction() as cur:
                cur.execute('SELECT * FROM k9_account WHERE account_id=%s FOR UPDATE', (account,))
                row = cur.fetchone()
            wire.require(row is not None and row['state'] == 'storing', 'conflict')
            version = self.put(row['secret_ref'], key, 0, prior is not None)
            del key
            with self.db.transaction() as cur:
                connection = self.connect(cur, provider, method, account, 1)
                cur.execute("""UPDATE k9_account SET state='key_saved',kv_version=%s,key_saved_at=UTC_TIMESTAMP(3),
                               state_changed_at=UTC_TIMESTAMP(3),
                               access_granted_at=IF(%s,UTC_TIMESTAMP(3),NULL)
                               WHERE account_id=%s AND state='storing'""",
                            (version, 1 if connection else 0, account))
                row = self.account(cur, account)
                answer = {'account_id': account, 'provider': provider, 'access_method': method,
                          'label': row['label'], 'state': 'key_saved', 'key_saved_at': wire.stamp(row['key_saved_at']),
                          'generation': 1}
                self.finish(cur, rid, answer)
        return answer

    def rotate(self, data):
        shape(data)
        key = key_text(data.pop('credential'))
        account = wire.identifier(data['account_id'])
        expected = generation_of(data['expected_generation'])
        consent = consent_of(data, key)
        model = model_of(data.get('model'), key)
        rid = wire.identifier(data['request_id'])
        fp = fingerprint(data)
        with self.db.transaction() as cur:
            prior = self.prior(cur, rid, 'rotate', fp)
        if prior is not None and prior['phase'] == 'done':
            return json.loads(prior['response'])
        self.vault.ready()
        with self.fence(account):
            with self.db.transaction() as cur:
                row = self.account(cur, account, lock=True)
                wire.require(row['generation'] == expected, 'conflict')
                wire.require(row['state'] != 'verifying', 'busy')
                if prior is None:
                    self.begin(cur, rid, 'rotate', fp, account)
                    self.consent(cur, rid, account, 'rotate', expected + 1, row['provider'], row['access_method'],
                                 consent)
            version = self.put(row['secret_ref'], key, row['kv_version'], prior is not None)
            del key
            try:
                with self.db.transaction() as cur:
                    row = self.account(cur, account, lock=True)
                    wire.require(row['generation'] == expected, 'conflict')
                    rebind = self.is_current(cur, row['connection_id'])
                    cur.execute("""UPDATE k9_connection SET state='superseded',ended_at=UTC_TIMESTAMP(3)
                                   WHERE account_id=%s AND state='active'""", (account,))
                    connection = self.connect(cur, row['provider'], row['access_method'], account,
                                              expected + 1) if rebind else None
                    cur.execute("""UPDATE k9_account SET generation=%s,kv_version=%s,state='key_saved',reason=NULL,
                                   verified_at=NULL,model=COALESCE(%s,model),key_saved_at=UTC_TIMESTAMP(3),
                                   state_changed_at=UTC_TIMESTAMP(3),access_granted_at=IF(%s,UTC_TIMESTAMP(3),NULL)
                                   WHERE account_id=%s""", (expected + 1, version, model, 1 if connection else 0,
                                                            account))
                    row = self.account(cur, account)
                    answer = {'account_id': account, 'state': 'key_saved',
                              'key_saved_at': wire.stamp(row['key_saved_at']), 'generation': expected + 1}
                    self.finish(cur, rid, answer)
            except wire.Refused:
                # The vault already holds the new version, the database did not record it: the account waits as
                # failed/vault_unavailable (never ready on the replaced key) until the same request comes again or
                # the owner enters a key again. A database that is down too leaves it to the next reconcile.
                try:
                    with self.db.transaction() as cur:
                        self.hold(cur, account, expected)
                except wire.Refused:
                    pass
                raise
        try:
            self.vault.prune(row['secret_ref'], row['kv_version'])
        except wire.Refused:
            pass
        self.stop(row)
        return answer

    def verify(self, data):
        shape(data)
        account = wire.identifier(data['account_id'])
        expected = generation_of(data['expected_generation'])
        model = model_of(data.get('model'))
        rid = wire.identifier(data['request_id'])
        fp = fingerprint(data)
        with self.db.transaction() as cur:
            prior = self.prior(cur, rid, 'verify', fp)
        if prior is not None:
            if prior['phase'] == 'done':
                return json.loads(prior['response'])
            return {'account_id': account, 'state': 'verifying'}
        self.vault.ready()
        with self.fence(account):
            with self.db.transaction() as cur:
                row = self.account(cur, account, lock=True)
                wire.require(row['generation'] == expected, 'conflict')
                wire.require(row['state'] in ('key_saved', 'ready', 'failed'), 'busy')
                wire.require(row['worker'] in self.worker_uids, 'unsupported_method')
                if (row['provider'], row['access_method']) == ('grok', 'xai_vault_api'):
                    # Enrollment can finish after the key was stored. Recheck
                    # the exact authority before a potentially billable probe.
                    cid = row['connection_id'] or self.connect(cur, row['provider'], row['access_method'],
                                                               account, expected)
                    self.check_xai_target(cur, account, cid)
                    if not row['connection_id']:
                        cur.execute("UPDATE k9_account SET access_granted_at=UTC_TIMESTAMP(3) WHERE account_id=%s",
                                    (account,))
                        row = dict(row, connection_id=cid)
                self.begin(cur, rid, 'verify', fp, account, 'running')
                cur.execute("""UPDATE k9_account SET state='verifying',reason=NULL,state_changed_at=UTC_TIMESTAMP(3)
                               WHERE account_id=%s""", (account,))
                row = dict(row, state='verifying')
            ticket = self.ticket(row, 'probe')
        threading.Thread(target=self.probe, args=(row, rid, ticket, model or row['model'] or ''),
                         daemon=True).start()
        return {'account_id': account, 'state': 'verifying'}

    def probe(self, row, rid, ticket, model):
        account = row['account_id']
        try:
            answer = wire.rpc(self.worker_socket(row), {'action': 'probe', 'ticket': ticket, 'account_id': account,
                                                        'model': model},
                              timeout=PROBE_TIMEOUT, expect_uid=self.worker_uid(row))
        except wire.Refused:
            answer = {'error': 'unavailable'}
        finally:
            redeemed = self.drop_ticket(ticket)
        code = answer.get('error')
        # Success counts only when the account's worker UID redeemed this very ticket.
        if code is None and isinstance(answer.get('text'), str) and redeemed:
            state, reason = 'ready', None
        elif code in ('provider_rejected_key', 'model_unavailable', 'vault_locked', 'vault_unavailable'):
            state, reason = 'failed', code
        else:
            state, reason = 'failed', 'provider_unreachable'
            # A lease refused because the vault does not hold the recorded version (a restore of either side, a
            # write stopped between the vault and the database) is the vault's state, not the provider's.
            try:
                if self.vault_differs(row):
                    reason = 'vault_unavailable'
            except wire.Refused:
                pass
        try:
            with self.fence(account), self.db.transaction() as cur:
                cur.execute("""UPDATE k9_account SET state=%s,reason=%s,state_changed_at=UTC_TIMESTAMP(3),
                               verified_at=IF(%s='ready',UTC_TIMESTAMP(3),verified_at)
                               WHERE account_id=%s AND state='verifying' AND generation=%s""",
                            (state, reason, state, account, row['generation']))
                if cur.rowcount != 1:
                    state, reason = 'failed', 'provider_unreachable'
                result = {'account_id': account, 'state': state}
                if reason:
                    result['reason'] = reason
                self.finish(cur, rid, result)
        except wire.Refused:
            pass

    def remove(self, data):
        shape(data)
        account = wire.identifier(data['account_id'])
        expected = generation_of(data['expected_generation'])
        wire.require(data.get('confirm') is True)
        rid = wire.identifier(data['request_id'])
        fp = fingerprint(data)
        with self.db.transaction() as cur:
            prior = self.prior(cur, rid, 'remove', fp)
        if prior is not None and prior['phase'] == 'done':
            return json.loads(prior['response'])
        self.vault.ready()
        with self.fence(account):
            with self.db.transaction() as cur:
                # Read again under the fence (2000965): a retry that waited here while the first attempt or the
                # sweep finished this removal answers as that one did instead of repeating the vault step.
                prior = self.prior(cur, rid, 'remove', fp)
                if prior is not None and prior['phase'] == 'done':
                    return json.loads(prior['response'])
                cur.execute('SELECT * FROM k9_account WHERE account_id=%s FOR UPDATE', (account,))
                row = cur.fetchone()
                wire.require(row is not None and row['state'] != 'storing', 'not_found')
                if prior is None:
                    wire.require(row['state'] != 'removed', 'not_found')
                    wire.require(row['generation'] == expected, 'conflict')
                    self.begin(cur, rid, 'remove', fp, account)
                    cur.execute("SELECT connection_id FROM k9_connection WHERE account_id=%s AND state='active'",
                                (account,))
                    active = cur.fetchone()
                    current = active is not None and self.is_current(cur, active['connection_id'])
                    cur.execute("""UPDATE k9_connection SET state='removed',ended_at=UTC_TIMESTAMP(3)
                                   WHERE account_id=%s AND state='active'""", (account,))
                    cur.execute("""UPDATE k9_account SET state='removed',removed_at=UTC_TIMESTAMP(3),
                                   state_changed_at=UTC_TIMESTAMP(3) WHERE account_id=%s""", (account,))
                    if current and (row['provider'], row['access_method']) != ('grok', 'xai_vault_api'):
                        cur.execute('CALL readiness_personal_transition(%s,%s,%s,NULL)',
                                    (row['provider'], 'api', row['access_method']))
                        self.drain(cur)
            self.stop(row)
            self.release(account=account)
            self.vault.remove(row['secret_ref'])
            answer = {'account_id': account, 'state': 'removed'}
            with self.db.transaction() as cur:
                self.finish(cur, rid, answer)
        return answer

    def result(self, data):
        shape(data)
        rid = wire.identifier(data['request_id'])
        with self.db.transaction() as cur:
            cur.execute('SELECT * FROM k9_request WHERE request_id=%s', (rid,))
            row = cur.fetchone()
        if row is not None and row['phase'] == 'done':
            return json.loads(row['response'])
        if row is not None and row['action'] == 'verify':
            return {'account_id': row['account_id'], 'state': 'verifying'}
        return {'state': 'unknown'}

    # ---- work (k9_client in the dispatch process) ----------------------------------------------------------
    @staticmethod
    def check_xai_target(cur, account, connection):
        wire.require(connection is not None, 'conflict')
        cur.execute('SELECT connection_id FROM xai_k9_account_target WHERE account_id=%s AND connection_id=%s',
                    (account, connection))
        wire.require(cur.fetchone() is not None, 'conflict')

    def admit(self, cur, connection, generation):
        """The exact current readiness row behind an active binding of a verified account (contract d8201d30)."""
        cur.execute('SELECT * FROM k9_work_scope WHERE connection_id=%s', (connection,))
        scope = cur.fetchone()
        wire.require(scope is not None, 'not_found')
        cur.execute('SELECT * FROM k9_account WHERE account_id=%s', (scope['account_id'],))
        row = cur.fetchone()
        wire.require(row is not None and row['state'] != 'removed' and scope['binding_state'] == 'active',
                     'not_found')
        wire.require(int(scope['connection_generation']) == generation and scope['is_current'] == 1
                     and scope['is_active'] == 1 and scope['access_mode'] == 'api'
                     and scope['access_method'] == row['access_method'] and scope['provider_key'] == row['provider']
                     and scope['account_generation'] == row['generation'] and row['state'] == 'ready', 'conflict')
        wire.method_for(row['provider'], row['access_method'], self.methods)
        wire.require(row['account_id'] not in self.unreconciled, 'vault_unavailable')
        if (row['provider'], row['access_method']) == ('grok', 'xai_vault_api'):
            self.check_xai_target(cur, row['account_id'], connection)
        return row

    def work(self, data):
        shape(data)
        connection = wire.identifier(data['connection_id'])
        generation = data['generation']
        wire.require(type(generation) is int and generation > 0)
        model = data['model']
        wire.require(model == '' or (isinstance(model, str) and wire.MODEL.fullmatch(model) is not None))
        prompt = data['prompt']
        wire.require(isinstance(prompt, str) and 1 <= len(prompt) <= MAX_PROMPT)
        self.vault.ready()
        with self.db.transaction() as cur:
            row = self.admit(cur, connection, generation)
        ticket = self.ticket(row, 'work', connection, generation)
        try:
            answer = wire.rpc(self.worker_socket(row), {'action': 'work', 'ticket': ticket,
                                                        'account_id': row['account_id'], 'connection_id': connection,
                                                        'model': model, 'prompt': prompt},
                              timeout=WORK_TIMEOUT, expect_uid=self.worker_uid(row))
        except wire.Refused as exc:
            answer = {'error': exc.code}
        finally:
            redeemed = self.drop_ticket(ticket)
        if set(answer) == {'text'} and isinstance(answer['text'], str) and redeemed:
            return {'text': answer['text']}
        code = answer.get('error')
        return {'error': code if code in wire.ERRORS or code in wire.ADAPTER_ERRORS else 'unavailable'}

    def balance(self, data):
        """One DeepSeek wallet read of an admitted selection. The owner's valid wallet grant (2001318) is required in
        the same transaction as the admission, before the ticket, and again after the read: a grant revoked, expired or
        no longer matching meanwhile discards the answer (consent_required)."""
        shape(data)
        connection = wire.identifier(data['connection_id'])
        generation = data['generation']
        wire.require(type(generation) is int and generation > 0)
        with self.db.transaction() as cur:
            row = self.admit(cur, connection, generation)
            wire.require((row['provider'], row['access_method']) == GRANT_METHOD, 'unsupported_method')
            wire.require(self.granted(cur, row, connection, generation) is True, 'consent_required')
        self.vault.ready()
        ticket = self.ticket(row, 'balance', connection, generation)
        try:
            answer = wire.rpc(self.worker_socket(row), {'action': 'balance', 'ticket': ticket,
                              'account_id': row['account_id'], 'connection_id': connection, 'model': ''},
                              timeout=60, expect_uid=self.worker_uid(row))
        finally:
            redeemed = self.drop_ticket(ticket)
        if set(answer) != {'text'} or not isinstance(answer['text'], str) or not redeemed:
            code = answer.get('error')
            return {'error': code if isinstance(code, str) and
                    (code in wire.ERRORS or code in wire.ADAPTER_ERRORS) else 'unavailable'}
        with self.db.transaction() as cur:
            current = self.admit(cur, connection, generation)
            still = self.granted(cur, current, connection, generation) is True
        wire.require(all(current[k] == row[k] for k in ('account_id', 'generation', 'kv_version', 'secret_ref')),
                     'conflict')
        wire.require(still, 'consent_required')
        try:
            value = json.loads(answer['text'])
        except (ValueError, RecursionError):
            return {'error': 'provider_invalid_output'}
        if not isinstance(value, dict) or set(value) != {'is_available', 'balance_infos'}:
            return {'error': 'provider_invalid_output'}
        return {'balance': value}

    # ---- wallet grants (2001318) -------------------------------------------------------------------------------
    def granted(self, cur, row, connection, generation, owner=None):
        """True for the one valid wallet grant behind an admitted row: not revoked, not expired, for exactly this
        connection, its readiness generation and the account's current credential generation, with the exclusive
        wallet scope, made by this owner when one is named. A shared or unclear wallet is refused: another valid grant
        of the account or on the connection, or not exactly one active binding of the account. An API key, a probe or
        api_allowed is never a grant."""
        if (row['provider'], row['access_method']) != GRANT_METHOD:
            return False
        cur.execute(VALID_GRANTS + '(account_id=%s OR connection_id=%s)', (row['account_id'], connection))
        grants = cur.fetchall()
        cur.execute("SELECT COUNT(*) AS n FROM k9_connection WHERE account_id=%s AND state='active'",
                    (row['account_id'],))
        bindings = cur.fetchone()
        if len(grants) != 1 or bindings is None or int(bindings['n']) != 1:
            return False
        grant, = grants
        return (grant['account_id'] == row['account_id'] and grant['connection_id'] == connection
                and int(grant['connection_generation']) == generation
                and int(grant['account_generation']) == int(row['generation'])
                and grant['wallet_scope'] == 'connection_exclusive' and (owner is None or grant['actor'] == owner))

    def grant_effective(self, cur, grant, owner):
        """Whether a listed valid grant is in effect now: its selection is admitted and granted() holds."""
        try:
            row = self.admit(cur, grant['connection_id'], int(grant['connection_generation']))
        except wire.Refused:
            return False
        return self.granted(cur, row, grant['connection_id'], int(grant['connection_generation']), owner) is True

    @staticmethod
    def grant_view(row):
        return {'grant_id': row['grant_id'], 'connection_id': row['connection_id'],
                'expires_at': wire.stamp(row['expires_at']), 'revoked': row['revoked_at'] is not None}

    def wallet_grant(self, data):
        """The owner grants the DeepSeek wallet read behind exactly one selected connection and attests that the whole
        wallet belongs to it (wallet_scope connection_exclusive). Refused (conflict) for another credential generation
        than expected and for not exactly one active binding of the account (shared or unclear wallet). Every valid
        grant of the account or on this connection is replaced: the one of this connection, stale ones of a connection
        the account is no longer bound to and stale ones of an account that was bound to this connection before (a
        replaced key) are revoked, then the new one is recorded, each with its event. The same request_id again
        answers its recorded grant."""
        shape(data)
        connection = wire.identifier(data['connection_id'])
        rid = wire.identifier(data['request_id'])
        generation, expected = data['generation'], data['expected_generation']
        wire.require(type(generation) is int and generation > 0 and type(expected) is int and expected > 0)
        wire.require(data['wallet_scope'] == 'connection_exclusive')
        days = data.get('expires_in_days', GRANT_DAYS)
        wire.require(type(days) is int and 1 <= days <= GRANT_DAYS_MAX)
        actor = data['actor']
        wire.require(isinstance(actor, str) and ACTOR_TEXT.fullmatch(actor) is not None)
        with self.db.transaction() as cur:
            cur.execute('SELECT * FROM k9_grant WHERE grant_id=%s', (rid,))
            prior = cur.fetchone()
            if prior is not None:
                wire.require(prior['connection_id'] == connection and prior['actor'] == actor
                             and int(prior['connection_generation']) == generation
                             and int(prior['account_generation']) == expected, 'conflict')
                return self.grant_view(prior)
            row = self.admit(cur, connection, generation)
            wire.require((row['provider'], row['access_method']) == GRANT_METHOD, 'unsupported_method')
            wire.require(int(row['generation']) == expected, 'conflict')
            cur.execute('SELECT account_id FROM k9_account WHERE account_id=%s FOR UPDATE', (row['account_id'],))
            cur.execute("SELECT COUNT(*) AS n FROM k9_connection WHERE account_id=%s AND state='active'",
                        (row['account_id'],))
            wire.require(int(cur.fetchone()['n']) == 1, 'conflict')
            cur.execute(VALID_GRANTS + '(account_id=%s OR connection_id=%s) FOR UPDATE',
                        (row['account_id'], connection))
            current = cur.fetchall()
            # The account has exactly one active binding, this connection, and connection_id is the primary key of
            # k9_connection, so the admitted row names the only account bound to it: a grant of this account on another
            # connection or of another account on this connection is stale.
            for g in current:
                self.grant_event(cur, g['grant_id'], 'revoked', actor)
            cur.execute("""INSERT INTO k9_grant(grant_id,operation,account_id,account_generation,connection_id,
                connection_generation,wallet_scope,actor,granted_at,expires_at) VALUES (%s,'deepseek_balance',%s,%s,%s,
                %s,'connection_exclusive',%s,UTC_TIMESTAMP(3),UTC_TIMESTAMP(3) + INTERVAL %s DAY)""",
                        (rid, row['account_id'], expected, connection, generation, actor, days))
            self.grant_event(cur, rid, 'granted', actor)
            cur.execute('SELECT * FROM k9_grant WHERE grant_id=%s', (rid,))
            return self.grant_view(cur.fetchone())

    @staticmethod
    def grant_event(cur, grant, kind, actor):
        """A revocation ends the grant first; every grant and revocation appends its event (revision counter)."""
        if kind == 'revoked':
            cur.execute('UPDATE k9_grant SET revoked_at=UTC_TIMESTAMP(3) WHERE grant_id=%s AND revoked_at IS NULL',
                        (grant,))
        cur.execute('INSERT INTO k9_grant_event(grant_id,kind,actor,at) VALUES (%s,%s,%s,UTC_TIMESTAMP(3))',
                    (grant, kind, actor))

    def wallet_revoke(self, data):
        """The owner revokes every unrevoked wallet grant of one connection, expired ones included, each with its
        event. Needs no current binding; nothing to revoke answers revoked 0."""
        shape(data)
        connection = wire.identifier(data['connection_id'])
        actor = data['actor']
        wire.require(isinstance(actor, str) and ACTOR_TEXT.fullmatch(actor) is not None)
        with self.db.transaction() as cur:
            cur.execute('SELECT grant_id FROM k9_grant WHERE connection_id=%s AND revoked_at IS NULL FOR UPDATE',
                        (connection,))
            grants = [g['grant_id'] for g in cur.fetchall()]
            for grant in grants:
                self.grant_event(cur, grant, 'revoked', actor)
        return {'revoked': len(grants)}

    def wallet_status(self, data):
        """The owner card's view of one connection's wallet grant: the newest valid grant on the connection (not
        revoked, not expired) or null, and effective, whether the broker reads the wallet behind it for this owner now
        (the check of wallet_check and balance). Nothing is written, no provider is asked and no value is read."""
        shape(data)
        connection = wire.identifier(data['connection_id'])
        actor = data['actor']
        wire.require(isinstance(actor, str) and ACTOR_TEXT.fullmatch(actor) is not None)
        with self.db.transaction() as cur:
            cur.execute(VALID_GRANTS + 'connection_id=%s ORDER BY granted_at DESC, grant_id LIMIT 1', (connection,))
            grant = cur.fetchone()
            if grant is None:
                return {'grant': None, 'effective': False}
            return {'grant': self.grant_view(dict(grant, revoked_at=None)),
                    'effective': self.grant_effective(cur, grant, actor)}

    def wallet_check(self, data):
        """Whether this owner may read the wallet behind exactly this selection now (hook of /owner-limits). Reads the
        current state on every call; anything not admitted or not granted answers allowed false."""
        shape(data)
        connection = wire.identifier(data['connection_id'])
        generation = data['generation']
        wire.require(type(generation) is int and generation > 0)
        owner = data['owner']
        wire.require(isinstance(owner, str) and ACTOR_TEXT.fullmatch(owner) is not None)
        with self.db.transaction() as cur:
            try:
                row = self.admit(cur, connection, generation)
            except wire.Refused:
                return {'allowed': False}
            return {'allowed': self.granted(cur, row, connection, generation, owner) is True}

    def wallet_revision(self, data):
        """A non-secret local revision of this owner's valid grants (hook of /owner-limits and /owner-limits/scope):
        the release, the grant event counter and every unrevoked, unexpired grant of the owner with whether it is in
        effect now. It changes on a grant, revocation, expiry, rotation, reassignment and a new release, also after a
        revocation and a new grant that restore the same grants. No provider is asked; a fault raises, never an old
        revision."""
        shape(data)
        owner = data['owner']
        wire.require(isinstance(owner, str) and ACTOR_TEXT.fullmatch(owner) is not None)
        try:
            release = hashlib.sha256((Path(__file__).resolve().parent / 'SHA256SUMS').read_bytes()).hexdigest()
        except OSError:
            raise wire.Refused('unavailable') from None
        with self.db.transaction() as cur:
            cur.execute('SELECT COALESCE(MAX(event_id), 0) AS seq FROM k9_grant_event')
            seq = int(cur.fetchone()['seq'])
            cur.execute(VALID_GRANTS + 'actor=%s ORDER BY grant_id', (owner,))
            material = [[g['grant_id'], g['account_id'], int(g['account_generation']), g['connection_id'],
                         int(g['connection_generation']), wire.stamp(g['expires_at'])] for g in cur.fetchall()]
            for item in material:
                grant = dict(grant_id=item[0], account_id=item[1], connection_id=item[3], connection_generation=item[4])
                item.append(self.grant_effective(cur, grant, owner))
        return {'revision': hashlib.sha256(json.dumps([release, seq, material]).encode()).hexdigest()}

    # ---- tickets and leases (readers socket) ---------------------------------------------------------------
    def ticket(self, row, purpose, connection=None, generation=None):
        value = str(uuid.uuid4())
        with self.guard:
            self.tickets[value] = {'row': dict(row), 'purpose': purpose, 'connection': connection,
                                   'generation': generation, 'expires': time.monotonic() + TICKET_SECONDS}
        return value

    def drop_ticket(self, ticket):
        """Forget the ticket and its lease. Returns whether the account's worker redeemed it."""
        with self.guard:
            self.tickets.pop(ticket, None)
            redeemed = ticket in self.redeemed
            self.redeemed.discard(ticket)
        self.release(ticket=ticket)
        return redeemed

    def acquire(self, account, ticket, ref, uid):
        deadline = time.monotonic() + LEASE_SECONDS
        with self.guard:
            while account in self.leases:
                left = deadline - time.monotonic()
                wire.require(left > 0, 'busy')
                self.guard.wait(left)
            self.leases[account] = {'ticket': ticket, 'ref': ref, 'uid': uid,
                                    'deadline': time.monotonic() + LEASE_SECONDS}

    def delete_lease_file(self, ref):
        """True only when the lease-files service answers that the file is gone."""
        try:
            answer = wire.rpc(self.run_dir / 'lease-files.sock', {'action': 'delete', 'ref': ref}, timeout=10,
                              expect_uid=0)
        except wire.Refused:
            return False
        return answer.get('deleted') is True

    def release(self, ticket=None, account=None):
        """Delete the lease files of the matching leases (Codex R7 24e4ac10, finding 2). A lease is forgotten only
        after the lease-files service confirms its file is gone. Otherwise it stays: its account gets no new lease
        (acquire waits, then busy), housekeeping retries every second and the journal shows the count of files not
        removed (no reference, no path). Returns True when no matching lease is left."""
        with self.guard:
            found = [(a, e) for a, e in self.leases.items() if a == account or (ticket and e['ticket'] == ticket)]
        left = 0
        for name, entry in found:
            deleted = self.delete_lease_file(entry['ref'])
            with self.guard:
                if deleted:
                    if self.leases.get(name) is entry:
                        del self.leases[name]
                else:
                    entry['deadline'] = min(entry['deadline'], time.monotonic())
                    entry['failed'] = True
                    left += 1
                self.guard.notify_all()
            if deleted and entry.get('failed'):
                print('k9-broker: lease file removed after a retry', file=sys.stderr, flush=True)
        if left and time.monotonic() >= self.reported + 60:
            self.reported = time.monotonic()
            print('k9-broker: lease files not removed=%d, retried every second' % left, file=sys.stderr, flush=True)
        return left == 0

    def reader(self, uid, data):
        action, ticket = data.get('action'), data.get('ticket')
        # Only the ticket names what is leased: a request that also names an account, a reference or a connection
        # is refused (Codex condition 1), so no changed UUID can point a lease at another account.
        wire.require(set(data) == {'action', 'ticket'} and action in ('lease', 'consume') and isinstance(ticket, str))
        if action == 'consume':
            # Only the worker UID that holds this ticket's lease may end it, and released means the file is gone
            # (Codex R7 24e4ac10, finding 2). A foreign or unknown ticket is not_found and deletes nothing.
            with self.guard:
                held = [e for e in self.leases.values() if e['ticket'] == ticket]
            wire.require(len(held) == 1 and held[0]['uid'] == uid, 'not_found')
            wire.require(self.release(ticket=ticket), 'unavailable')
            return {'released': True}
        with self.guard:
            entry = self.tickets.pop(ticket, None)
        wire.require(entry is not None and entry['expires'] > time.monotonic(), 'not_found')
        row = entry['row']
        wire.require(self.workers.get(uid) == row['worker'], 'not_found')
        self.vault.ready()
        account = row['account_id']
        self.acquire(account, ticket, row['secret_ref'], uid)
        try:
            with self.db.transaction() as cur:
                current = self.account(cur, account)
                wire.require(current['generation'] == row['generation'] and current['kv_version'] == row['kv_version'],
                             'conflict')
                if entry['purpose'] == 'probe':
                    wire.require(current['state'] == 'verifying', 'conflict')
                    if (current['provider'], current['access_method']) == ('grok', 'xai_vault_api'):
                        wire.require(current['connection_id'] == row['connection_id'], 'conflict')
                        self.check_xai_target(cur, account, current['connection_id'])
                else:
                    admitted = self.admit(cur, entry['connection'], entry['generation'])
                    if entry['purpose'] == 'balance':
                        wire.require(admitted['account_id'] == account, 'conflict')
            version, versions = self.vault.versions(row['secret_ref'])
            meta = versions.get(str(version)) or {}
            # Below the database the vault lost the owner's key in a restore (Codex condition 3): the older restored
            # key is never leased; the account fails with vault_unavailable until the owner enters the key again.
            wire.require(version >= row['kv_version'], 'vault_unavailable')
            wire.require(version == row['kv_version'] and not meta.get('destroyed') and not meta.get('deletion_time'),
                         'conflict')
            token = self.vault.issue(row['access_method'], account)
            answer = wire.rpc(self.run_dir / 'lease-files.sock', {'action': 'put', 'ref': row['secret_ref'],
                                                                  'token': token}, timeout=10, expect_uid=0)
            del token
            wire.require(answer.get('written') is True, 'vault_unavailable')
            with self.guard:
                self.redeemed.add(ticket)
            return {'ref': row['secret_ref']}
        except BaseException:
            self.release(ticket=ticket)
            raise

    # ---- service -------------------------------------------------------------------------------------------
    def recover(self):
        """Verifications interrupted by a restart end as failed/provider_unreachable, never silently ready; stale
        lease files go. With the vault ready the broker reconciles at once, else when the vault becomes ready (after
        the unseal of a reboot), before housekeeping does anything else."""
        with self.db.transaction() as cur:
            cur.execute("SELECT request_id,account_id FROM k9_request WHERE phase='running' FOR UPDATE")
            for row in cur.fetchall():
                self.finish(cur, row['request_id'], {'account_id': row['account_id'], 'state': 'failed',
                                                     'reason': 'provider_unreachable'})
            cur.execute("""UPDATE k9_account SET state='failed',reason='provider_unreachable',
                           state_changed_at=UTC_TIMESTAMP(3) WHERE state='verifying'""")
            cur.execute("""SELECT account_id,secret_ref FROM k9_account
                           WHERE state<>'removed' OR removed_at > UTC_TIMESTAMP(3) - INTERVAL 1 DAY""")
            accounts = cur.fetchall()
        # Lease files of an earlier broker process are deleted before any new lease is issued. A file that is not
        # confirmed gone stays a lease without a ticket: its account gets no lease until housekeeping removes it.
        cleared = failed = 0
        for row in accounts:
            if self.delete_lease_file(row['secret_ref']):
                cleared += 1
                continue
            failed += 1
            with self.guard:
                self.leases[row['account_id']] = {'ticket': None, 'ref': row['secret_ref'], 'uid': None,
                                                  'deadline': 0.0, 'failed': True}
        print('k9-broker: start lease files cleared=%d not removed=%d' % (cleared, failed), file=sys.stderr,
              flush=True)
        self.reconciled = False
        try:
            if self.vault.state() == 'ready':
                # Done only with no account skipped (Codex, posudok 24.6 v2); else housekeeping tries again.
                self.reconciled = self.reconcile()['skipped'] == 0
        except wire.Refused:
            pass

    def reconcile(self):
        """MariaDB against OpenBao (posudok r4, point 6), at a start with the vault ready and again whenever the
        vault becomes ready: replaced versions a stop left behind are destroyed; an account whose key the vault does
        not hold as recorded (a restore of either side, a write stopped between them) waits as failed/
        vault_unavailable at once; what a restored vault brought back for a removed account is destroyed;
        unfinished removals and abandoned stores are finished (sweep). The journal gets the counts and, for each
        account the vault refused, its UUID and code (never a value); such an account is not reconciled: it gets no
        work until a later reconcile covers it, and the pass is not done while one is skipped (Codex, posudok 24.6
        v2)."""
        with self.db.transaction() as cur:
            cur.execute("""SELECT account_id FROM k9_account WHERE state IN ('key_saved','ready','failed','removed')
                           ORDER BY account_id""")
            accounts = [row['account_id'] for row in cur.fetchall()]
        counts = {'held': 0, 'destroyed': 0, 'skipped': 0}
        skipped = {}
        for account in accounts:
            try:
                with self.fence(account), self.db.transaction() as cur:
                    cur.execute("""SELECT account_id,state,reason,generation,kv_version,secret_ref FROM k9_account
                                   WHERE account_id=%s FOR UPDATE""", (account,))
                    row = cur.fetchone()
                    if row is None or row['state'] not in ('key_saved', 'ready', 'failed', 'removed'):
                        continue
                    if row['state'] == 'removed':
                        _, versions = self.vault.versions(row['secret_ref'])
                        if versions:
                            live = [n for n, v in versions.items() if not v.get('destroyed')]
                            self.vault.remove(row['secret_ref'])
                            counts['destroyed'] += 1 if live else 0
                        continue
                    if row['kv_version'] > 1:
                        self.vault.prune(row['secret_ref'], row['kv_version'])
                    if self.vault_differs(row):
                        counts['held'] += self.hold(cur, account, row['generation'])
            except wire.Refused as exc:
                counts['skipped'] += 1
                skipped[account] = exc.code
        self.unreconciled = frozenset(skipped)
        for account, code in sorted(skipped.items()):
            print('k9-broker: reconcile skipped account=%s code=%s' % (account, code), file=sys.stderr, flush=True)
        self.sweep()
        print('k9-broker: reconcile held=%(held)d destroyed=%(destroyed)d skipped=%(skipped)d' % counts,
              file=sys.stderr, flush=True)
        return counts

    def sweep(self):
        """Finish removals stopped after their database step and drop stores abandoned for over an hour. The
        candidates are read without a fence; each is read again under its account's fence before the vault is
        touched, because a removal or store still running holds that fence and is finished once it lets it go
        (2000965: a removal that finished while the sweep waited for its fence was repeated in the vault)."""
        with self.db.transaction() as cur:
            cur.execute("""SELECT r.request_id, k.account_id, k.secret_ref FROM k9_request r
                           JOIN k9_account k ON k.account_id=r.account_id
                           WHERE r.action='remove' AND r.phase='pending' AND k.state='removed'""")
            removals = cur.fetchall()
            cur.execute("""SELECT account_id, secret_ref FROM k9_account
                           WHERE state='storing' AND created_at < UTC_TIMESTAMP(3) - INTERVAL 1 HOUR""")
            abandoned = cur.fetchall()
        for row in removals:
            with self.fence(row['account_id']):
                with self.db.transaction() as cur:
                    cur.execute('SELECT phase FROM k9_request WHERE request_id=%s FOR UPDATE', (row['request_id'],))
                    request = cur.fetchone()
                if request is None or request['phase'] != 'pending':
                    continue
                self.vault.remove(row['secret_ref'])
                with self.db.transaction() as cur:
                    self.finish(cur, row['request_id'], {'account_id': row['account_id'], 'state': 'removed'})
        for row in abandoned:
            with self.fence(row['account_id']):
                with self.db.transaction() as cur:
                    cur.execute('SELECT state FROM k9_account WHERE account_id=%s FOR UPDATE', (row['account_id'],))
                    account = cur.fetchone()
                if account is None or account['state'] != 'storing':
                    continue
                self.vault.remove(row['secret_ref'])
                with self.db.transaction() as cur:
                    cur.execute("""UPDATE k9_account SET state='removed',removed_at=UTC_TIMESTAMP(3),
                                   state_changed_at=UTC_TIMESTAMP(3) WHERE account_id=%s AND state='storing'""",
                                (row['account_id'],))

    def housekeeping(self, stop=None):
        retry = 0.0
        sweep_at = time.monotonic() + 60
        while stop is None or not stop.is_set():
            now = time.monotonic()
            if now >= sweep_at:
                sweep_at = now + 60
                try:
                    if self.vault.state() == 'ready':
                        self.sweep()
                except wire.Refused:
                    pass
            with self.guard:
                for ticket in [t for t, e in self.tickets.items() if e['expires'] <= now]:
                    del self.tickets[ticket]
                late = [a for a, e in self.leases.items() if e['deadline'] <= now]
            for account in late:
                self.release(account=account)
            if now >= retry:
                try:
                    ready = self.vault.state() == 'ready'
                    # The first time the vault answers ready after a start with it sealed, an unseal or a vault
                    # restart, MariaDB and OpenBao are reconciled before anything else (posudok r4, point 6).
                    if ready and not self.reconciled:
                        self.reconciled = self.reconcile()['skipped'] == 0
                        if not self.reconciled:
                            retry = now + 30
                except wire.Refused:
                    ready = False
                    retry = now + 30
                if not ready:
                    self.reconciled = False
                    # The renewal is due at once when the vault answers ready again (2000924): an unseal or a vault
                    # restart without a broker restart no longer waits up to RENEW_EVERY for it.
                    self.vault.due()
                else:
                    try:
                        self.vault.renew()
                    except wire.Refused:
                        # The first RENEW_QUICK refusals after the vault answered ready are retried 1 s apart,
                        # later ones after 30 s (incident 4.1, architect 8. 12. 2026); the vault logs each.
                        retry = max(retry, now + (1 if self.vault.refused < RENEW_QUICK else 30))
            time.sleep(1)


def credential(directory):
    """(token, cluster_id) from $CREDENTIALS_DIRECTORY/k9-broker-token, else None. Never echoes the file. The
    cluster_id is required: without it the credential is invalid (exit 78); the broker never takes the identity of
    the first vault that answers (Codex, posudok 24.6 v2)."""
    try:
        doc = json.loads((Path(directory) / wire.CREDENTIAL).read_bytes().decode('ascii'))
        token, cluster = doc['token'], doc['cluster_id']
        if not (isinstance(token, str) and TOKEN_TEXT.fullmatch(token)):
            return None
        wire.identifier(cluster, 'unavailable')
        return token, cluster
    except Exception:
        return None


def main(argv=None):
    parser = argparse.ArgumentParser(prog='k9_broker.py')
    parser.add_argument('--mariadb-socket', default='/run/mysqld/mysqld.sock')
    args = parser.parse_args(argv)
    directory = os.environ.get('CREDENTIALS_DIRECTORY')
    found = credential(directory) if directory else None
    if found is None:
        print('k9-broker: credential %s is missing or invalid' % wire.CREDENTIAL, file=sys.stderr)
        return 78
    vault = k9_vault.Vault(*found)
    broker = Broker(Database(args.mariadb_socket), vault)
    sockets = wire.activated(('console', 'readers'))
    console_uid = wire.uid_of(wire.CONSOLE)
    broker.recover()
    readers = wire.Server(sockets['readers'], broker.reader, lambda uid: uid in broker.workers)
    threading.Thread(target=readers.serve_forever, daemon=True).start()
    threading.Thread(target=broker.housekeeping, daemon=True).start()
    wire.Server(sockets['console'], broker.console, lambda uid: uid == console_uid).serve_forever()
    return 0


if __name__ == '__main__':
    sys.exit(main())
