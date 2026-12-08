#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 unit tests without OpenBao or MariaDB: method selection, vault policies, adapter channel, validation.

  python3 -m unittest tools/test_k9_unit.py      (also runs under pytest)"""
import contextlib
import io
import json
import os
from pathlib import Path
import signal
import stat
import sys
import tempfile
import threading
import time
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'foundation'))
import k9_broker  # noqa: E402
import k9_console  # noqa: E402
import k9_protocol as wire  # noqa: E402
import k9_runtime  # noqa: E402
import k9_vault  # noqa: E402

CATALOGUE = {'providers': {
    'groq': {'methods': [{'id': 'groq_vault_api', 'flow': 'vault_worker_api'}, {'id': 'groq_api', 'flow': 'api_key'}]},
    'claude': {'methods': [{'id': 'anthropic_vault_api', 'flow': 'vault_worker_api'}]},
    'codex': {'methods': [{'id': 'openai_vault_api', 'flow': 'vault_worker_api'}]},
    'meta': {'methods': [{'id': 'meta_vault_api', 'flow': 'vault_worker_api'}]},
    'newprov': {'methods': [{'id': 'newprov_vault_api', 'flow': 'vault_worker_api'}]},
    'other': {'methods': [{'id': 'kimi_vault_api', 'flow': 'vault_worker_api'}]},
}}
KEY = 'sk-unit-' + os.urandom(12).hex()


def fixture_methods(folder):
    path = Path(folder) / 'provider-access.json'
    path.write_text(json.dumps(CATALOGUE), encoding='utf-8')
    return wire.load_methods(path, wire.DESCRIPTORS)


class Methods(unittest.TestCase):
    def test_only_vault_worker_api_and_descriptors(self):
        with tempfile.TemporaryDirectory() as folder:
            table = fixture_methods(folder)
        self.assertEqual(table['groq_vault_api'], {'provider': 'groq', 'env': 'GROQ_API_KEY'})
        self.assertEqual(table['anthropic_vault_api']['env'], 'ANTHROPIC_API_KEY')
        self.assertEqual(table['openai_vault_api']['env'], 'OPENAI_API_KEY')
        self.assertIsNone(table['meta_vault_api']['env'])
        self.assertEqual(table['newprov_vault_api']['env'], 'NEXUS_PROVIDER_API_KEY')
        self.assertNotIn('groq_api', table)
        self.assertNotIn('kimi_vault_api', table)  # descriptor provider differs from the catalogue
        with self.assertRaises(wire.Refused) as caught:
            wire.method_for('groq', 'groq_api', table)
        self.assertEqual(caught.exception.code, 'unsupported_method')
        with self.assertRaises(wire.Refused):
            wire.method_for('claude', 'groq_vault_api', table)


class Policies(unittest.TestCase):
    def setUp(self):
        with tempfile.TemporaryDirectory() as folder:
            self.table = fixture_methods(folder)
        self.docs = k9_vault.policies(self.table, 'auth_token_0a1b2c3d')

    def test_reader_policy_is_one_templated_leaf(self):
        for method, spec in self.table.items():
            text = self.docs[k9_vault.reader_policy(method)]
            self.assertEqual(text.count('path "'), 1)
            self.assertIn('path "nexus/data/nxv-%s/%s/%s/{{identity.entity.aliases.auth_token_0a1b2c3d.name}}"'
                          % (spec['provider'], spec['provider'], method), text)
            self.assertIn('capabilities = ["read"]', text)

    def test_broker_cannot_read_revoke_or_administer(self):
        text = self.docs[k9_vault.BROKER_POLICY]
        for line in text.splitlines():
            if line.startswith('path "nexus/data/'):
                self.assertIn('capabilities = ["create", "update"]', line)
        self.assertNotIn('revoke', text)
        self.assertNotIn('sys/', text)
        self.assertNotIn('"auth/token/create"', text)
        self.assertNotIn('create-orphan', text)
        self.assertNotIn('roles', text)
        self.assertEqual(text.count('allowed_parameters'), len(self.table))
        self.assertEqual(text.count('"entity_alias" = []'), len(self.table))
        self.assertNotIn('"policies"', text)
        self.assertIn('path "auth/token/renew-self" { capabilities = ["update"] }', text)

    def test_reader_role_and_renewal(self):
        role = k9_vault.role('groq_vault_api')
        self.assertEqual((role['token_num_uses'], role['token_explicit_max_ttl'], role['renewable']), (1, 900, False))
        self.assertEqual(role['allowed_policies'], ['k9-reader-groq_vault_api'])
        self.assertEqual(role['allowed_entity_aliases'], ['*-*-*-*-*'])
        self.assertTrue(role['token_no_default_policy'])
        self.assertEqual(k9_vault.PERIOD, '168h')
        self.assertEqual(k9_vault.renewal_interval(168 * 3600), 3600)
        self.assertEqual(k9_vault.renewal_interval(6), 2)


class Output(unittest.TestCase):
    def test_strict_reading(self):
        parse = k9_runtime.parse_output
        self.assertEqual(parse(b'{"text": "hi"}\n', 0, KEY, 'work'), {'text': 'hi'})
        self.assertEqual(parse(b'{"error": "provider_rejected_key"}\n', 3, KEY, 'work'),
                         {'error': 'provider_rejected_key'})
        self.assertEqual(parse(b'', 0, KEY, 'probe'), {'text': ''})
        invalid = {'error': 'provider_invalid_output'}
        for raw, rc in ((b'', 0), (b'{"text": "a"}\n{"text": "b"}\n', 0), (b'{"text": 1}', 0),
                        (b'{"text": "a", "x": 1}', 0), (b'{"error": "made_up"}', 1), (b'{"text": "a"}', 2),
                        (b'{"error": "provider_failed"}', 0), (b'not json', 0), (b'[1]', 0),
                        (b'{"text": "' + b'a' * (k9_runtime.MAX_OUTPUT + 1) + b'"}', 0)):
            self.assertEqual(parse(raw, rc, KEY, 'work'), invalid, raw[:40])
        self.assertEqual(parse(('{"text": "%s"}' % KEY).encode(), 0, KEY, 'work'), invalid)


ADAPTER = """#!/usr/bin/python3 -I
import json, os, sys
request = os.environ['NEXUS_K9_REQUEST_FILE']
meta = os.stat(request)
folder = os.stat(os.path.dirname(request))
key = os.environ.get('GROQ_API_KEY') if MODE != 'stdin' else sys.stdin.readline().strip()
info = {'argv': sys.argv, 'env': {k: v for k, v in os.environ.items() if k != 'GROQ_API_KEY'},
        'request': json.load(open(request)), 'file_mode': meta.st_mode & 0o777, 'dir_mode': folder.st_mode & 0o777,
        'key_ok': key == EXPECTED, 'pgid': os.getpgid(0)}
json.dump(info, open(REPORT, 'w'))
if MODE == 'sleep':
    import subprocess, time
    child = subprocess.Popen(['/bin/sleep', '1000'])
    info['child'] = child.pid
    json.dump(info, open(REPORT, 'w'))
    time.sleep(1000)
if MODE == 'leak':
    print(json.dumps({'text': 'echo ' + key}))
else:
    print(json.dumps({'text': 'answer'}))
"""


def executable_folder():
    """A temporary directory whose mount allows running the test adapters (Docker mounts /tmp noexec)."""
    for base in (tempfile.gettempdir(), '/var/tmp', str(Path(__file__).resolve().parent)):
        if os.path.isdir(base) and os.access(base, os.W_OK) and not os.statvfs(base).f_flag & os.ST_NOEXEC:
            return tempfile.TemporaryDirectory(dir=base)
    raise unittest.SkipTest('no writable temporary directory that allows executing files')


class Channel(unittest.TestCase):
    def setUp(self):
        self.folder = executable_folder()
        root = Path(self.folder.name)
        self.adapters = root / 'adapters'
        self.adapters.mkdir(mode=0o755)
        (root / 'work-groq').mkdir(mode=0o700)
        (root / 'work-meta').mkdir(mode=0o700)
        self.report = root / 'report.json'
        self.table = {'groq_vault_api': {'provider': 'groq', 'env': 'GROQ_API_KEY'},
                      'meta_vault_api': {'provider': 'meta', 'env': None}}
        self.root = root

    def tearDown(self):
        self.folder.cleanup()

    def worker(self, provider, method, mode):
        path = self.adapters / method
        path.write_text(ADAPTER.replace('MODE', repr(mode)).replace('EXPECTED', repr(KEY))
                        .replace('REPORT', repr(str(self.report))), encoding='utf-8')
        path.chmod(0o755)
        return k9_runtime.Worker(provider, table=self.table, adapters=self.adapters, trusted_uid=os.getuid(),
                                 broker_uid=-1, run=self.root)

    def test_env_delivery_request_file_and_argv(self):
        worker = self.worker('groq', 'groq_vault_api', 'env')
        prompt = 'secret prompt ' + os.urandom(6).hex()
        cid = '0f0e0d0c-0b0a-4000-8000-000000000001'
        self.assertEqual(worker.run('0f0e0d0c-0b0a-4000-8000-0000000000aa', 'groq_vault_api', 'work', 'm-1', prompt,
                                    cid, KEY), {'text': 'answer'})
        info = json.loads(self.report.read_text())
        self.assertTrue(info['key_ok'])
        self.assertEqual(info['argv'][1:], ['work', 'm-1'])
        self.assertNotIn(prompt, json.dumps(info['argv']) + json.dumps(info['env']))
        self.assertNotIn(KEY, json.dumps(info['argv']) + json.dumps(info['env']))
        self.assertEqual(info['request'], {'prompt': prompt, 'model': 'm-1', 'connection_id': cid})
        self.assertEqual((info['file_mode'], info['dir_mode']), (0o600, 0o700))
        self.assertEqual(sorted(info['env']), ['HOME', 'LANG', 'NEXUS_K9_REQUEST_FILE', 'PATH'])
        self.assertEqual(list((self.root / 'work-groq').iterdir()), [])

    def test_stdin_delivery(self):
        worker = self.worker('meta', 'meta_vault_api', 'stdin')
        self.assertEqual(worker.run('0f0e0d0c-0b0a-4000-8000-0000000000ab', 'meta_vault_api', 'probe', '',
                                    k9_runtime.PROBE_PROMPT, '', KEY), {'text': 'answer'})
        info = json.loads(self.report.read_text())
        self.assertTrue(info['key_ok'])
        self.assertEqual(info['request']['prompt'], k9_runtime.PROBE_PROMPT)

    def test_key_in_stdout_is_discarded(self):
        worker = self.worker('groq', 'groq_vault_api', 'leak')
        self.assertEqual(worker.run('0f0e0d0c-0b0a-4000-8000-0000000000ac', 'groq_vault_api', 'work', 'm', 'p',
                                    '0f0e0d0c-0b0a-4000-8000-000000000002', KEY),
                         {'error': 'provider_invalid_output'})

    def test_timeout_kills_the_process_group(self):
        worker = self.worker('groq', 'groq_vault_api', 'sleep')
        saved = dict(k9_runtime.LIMITS)
        k9_runtime.LIMITS.update(work=2)
        try:
            started = time.monotonic()
            self.assertEqual(worker.run('0f0e0d0c-0b0a-4000-8000-0000000000ad', 'groq_vault_api', 'work', 'm', 'p',
                                        '0f0e0d0c-0b0a-4000-8000-000000000003', KEY), {'error': 'provider_timeout'})
            self.assertLess(time.monotonic() - started, 15)
        finally:
            k9_runtime.LIMITS.clear()
            k9_runtime.LIMITS.update(saved)
        info = json.loads(self.report.read_text())
        time.sleep(0.2)
        with self.assertRaises(ProcessLookupError):
            os.killpg(info['pgid'], 0)
        self.assertEqual(list((self.root / 'work-groq').iterdir()), [])

    def test_untrusted_adapter_is_refused(self):
        worker = self.worker('groq', 'groq_vault_api', 'env')
        (self.adapters / 'groq_vault_api').chmod(0o777)
        self.assertEqual(worker.run('0f0e0d0c-0b0a-4000-8000-0000000000ae', 'groq_vault_api', 'work', 'm', 'p',
                                    '0f0e0d0c-0b0a-4000-8000-000000000004', KEY), {'error': 'provider_failed'})


class Validation(unittest.TestCase):
    def test_shapes_and_values(self):
        k9_broker.shape({'action': 'list'})
        for bad in ({'action': 'nope'}, {'action': 'status'}, {'action': 'list', 'extra': 1},
                    {'action': 'store', 'provider': 'g', 'access_method': 'm', 'label': 'l', 'request_id': 'r'}):
            with self.assertRaises(wire.Refused):
                k9_broker.shape(bad)
        self.assertEqual(k9_broker.key_text('  ' + KEY + '\n'), KEY)
        for bad in ('short', 'has space inside', 'x' * 16385, 7):
            with self.assertRaises(wire.Refused):
                k9_broker.key_text(bad)
        self.assertTrue(k9_broker.label_ok('Firemny ucet', KEY))
        self.assertFalse(k9_broker.label_ok('kluc ' + KEY, KEY))
        self.assertFalse(k9_broker.label_ok(KEY[:10], KEY))
        self.assertFalse(k9_broker.label_ok('x' * 61, KEY))
        self.assertFalse(k9_broker.label_ok(' lead', KEY))
        one = {'action': 'store', 'request_id': 'r', 'credential': KEY}
        two = dict(one, credential='other-key-value')
        self.assertEqual(k9_broker.fingerprint(one), k9_broker.fingerprint(two))
        self.assertNotIn(KEY, k9_broker.fingerprint(one))

    def test_console_without_broker_drops_the_key(self):
        body = {'action': 'store', 'credential': KEY}
        status, answer = k9_console.handle(body, socket_path='/nonexistent/k9.sock', actor='unix:1000:owner')
        self.assertEqual((status, answer), (424, {'error': 'vault_unavailable'}))
        self.assertNotIn('credential', body)
        # store and rotate need the session's owner principal; the browser can never name one itself.
        for body, actor, want in (({'action': 'rotate', 'credential': KEY}, None, (403, {})),
                                  ({'action': 'store', 'credential': KEY, 'actor': 'unix:0:root'}, 'unix:1000:owner',
                                   (400, {'error': 'invalid_request'}))):
            self.assertEqual(k9_console.handle(body, socket_path='/nonexistent/k9.sock', actor=actor), want)
            self.assertNotIn('credential', body)

    def test_k9_never_unseals_or_holds_recovery(self):
        """Codex condition 2: no K9 component calls an unseal, rekey, root or recovery generation or raft
        snapshot endpoint, or handles key shares or a root token."""
        folder = Path(__file__).resolve().parents[1] / 'foundation'
        sources = sorted(folder.glob('k9*.py')) + [folder / 'k9-admin.py', folder / 'install-k9.sh']
        self.assertGreaterEqual(len(sources), 8)
        for path in sources:
            text = path.read_text(encoding='utf-8')
            for word in ('sys/unseal', 'sys/rekey', 'sys/generate-root', 'sys/generate-recovery', 'raft/snapshot',
                         'unseal_keys', 'recovery_keys', 'root_token', 'keys_base64'):
                self.assertNotIn(word, text, (path.name, word))

    def test_lease_request_names_only_the_ticket(self):
        """Codex condition 1: a lease or consume request that also names an account, a reference or a connection
        is refused before any ticket lookup."""
        broker = k9_broker.Broker.__new__(k9_broker.Broker)
        for extra in ({'account_id': '0f0e0d0c-0b0a-4000-8000-000000000001'}, {'ref': 'bao:x'}, {'connection_id': 'c'}):
            for action in ('lease', 'consume'):
                with self.assertRaises(wire.Refused) as caught:
                    broker.reader(0, dict({'action': action, 'ticket': 't'}, **extra))
                self.assertEqual(caught.exception.code, 'invalid_request')

    def test_consent_needs_version_language_and_actor(self):
        good = {'api_consent': True, 'consent_version': 'k9-pripojit-2', 'consent_lang': 'sk',
                'actor': 'unix:1000:owner'}
        self.assertEqual(k9_broker.consent_of(dict(good), KEY), ('unix:1000:owner', 'k9-pripojit-2', 'sk'))
        self.assertEqual(k9_broker.consent_of(dict(good, consent_lang='en-GB'), KEY)[2], 'en-GB')
        for missing in ('api_consent', 'consent_version', 'consent_lang'):
            with self.assertRaises(wire.Refused) as caught:
                k9_broker.consent_of({k: v for k, v in good.items() if k != missing}, KEY)
            self.assertEqual(caught.exception.code, 'consent_required')
        for field, value in (('api_consent', 'true'), ('consent_version', 'K9 x'), ('consent_version', 'k' * 41),
                             ('consent_lang', 'SK'), ('consent_lang', 'sk-sk'), ('actor', 'root'),
                             ('actor', 'unix:1:' + KEY), ('consent_version', KEY.lower())):
            with self.assertRaises(wire.Refused) as caught:
                k9_broker.consent_of(dict(good, **{field: value}), KEY)
            want = 'consent_required' if field == 'api_consent' else 'invalid_request'
            self.assertEqual(caught.exception.code, want, (field, value))
        self.assertEqual(k9_console.handle({'action': 'work'}), (400, {'error': 'invalid_request'}))
        self.assertEqual(k9_console.handle(['x']), (400, {'error': 'invalid_request'}))



class FakeVersions:
    def __init__(self, current, versions):
        self.current, self.doc, self.writes = current, versions, []

    def versions(self, ref):
        return self.current, self.doc

    def write(self, ref, key, expected):
        self.writes.append(expected)
        return expected + 1


class Versions(unittest.TestCase):
    """A rotation keeps no replaced key; a new request never inherits a version a stop abandoned."""

    @staticmethod
    def broker(vault):
        broker = k9_broker.Broker.__new__(k9_broker.Broker)
        broker.vault = vault
        return broker

    def test_put_retry_and_new_request(self):
        vault = FakeVersions(3, {'3': {}})
        self.assertEqual(self.broker(vault).put('ref', KEY, 3, False), 4)
        self.assertEqual(vault.writes, [3])
        vault = FakeVersions(4, {'4': {}})
        self.assertEqual(self.broker(vault).put('ref', KEY, 3, True), 4)
        self.assertEqual(vault.writes, [])
        self.assertEqual(self.broker(vault).put('ref', KEY, 3, False), 5)
        self.assertEqual(vault.writes, [4])
        for current, doc in ((4, {'4': {'destroyed': True}}), (4, {'4': {'deletion_time': 'x'}}), (5, {'5': {}})):
            with self.assertRaises(wire.Refused) as caught:
                self.broker(FakeVersions(current, doc)).put('ref', KEY, 3, True)
            self.assertEqual(caught.exception.code, 'conflict')

    def test_put_after_a_restore_writes_over_the_restored_version(self):
        """Codex condition 3: a vault restored from an older snapshot holds a version below the database (or no
        leaf); the owner's new key goes over it with CAS, retried or not, and a rotation prunes the older ones."""
        for retry in (False, True):
            vault = FakeVersions(2, {'2': {}})
            self.assertEqual(self.broker(vault).put('ref', KEY, 3, retry), 3)
            self.assertEqual(vault.writes, [2])
            vault = FakeVersions(0, {})
            self.assertEqual(self.broker(vault).put('ref', KEY, 1, retry), 1)
            self.assertEqual(vault.writes, [0])

    def test_prune_destroys_only_older_live_versions(self):
        vault = k9_vault.Vault.__new__(k9_vault.Vault)
        calls = []
        vault.versions = lambda ref: (3, {'1': {'destroyed': True}, '2': {}, '3': {}})
        vault.path = lambda ref, kind='data': 'nexus/%s/leaf' % kind
        vault.call = lambda method, route, payload=None, passthrough=(): calls.append((method, route, payload))
        vault.prune('ref', 3)
        self.assertEqual(calls, [('PUT', 'nexus/destroy/leaf', {'versions': [2]})])
        calls.clear()
        vault.prune('ref', 2)
        self.assertEqual(calls, [])


class FakeCursor:
    """The queries of Broker.reconcile and Broker.hold answered from k9_account rows in memory."""

    def __init__(self, rows):
        self.rows, self.result, self.rowcount = rows, [], 0

    def execute(self, sql, args=()):
        text = ' '.join(sql.split())
        if text.startswith('SELECT account_id FROM k9_account WHERE state IN'):
            self.result = [{'account_id': a} for a, r in sorted(self.rows.items())
                           if r['state'] in ('key_saved', 'ready', 'failed', 'removed')]
        elif text.startswith('SELECT account_id,state,reason,generation,kv_version,secret_ref'):
            self.result = [dict(self.rows[args[0]], account_id=args[0])] if args[0] in self.rows else []
        elif text.startswith("UPDATE k9_account SET state='failed',reason='vault_unavailable'"):
            row = self.rows[args[0]]
            self.rowcount = int(row['generation'] == args[1] and row['state'] in ('key_saved', 'ready', 'failed')
                                and not (row['state'] == 'failed' and row['reason'] == 'vault_unavailable'))
            if self.rowcount:
                row.update(state='failed', reason='vault_unavailable')
        else:
            raise AssertionError(text)

    def fetchall(self):
        return self.result

    def fetchone(self):
        return self.result[0] if self.result else None


class FakeDatabase:
    def __init__(self, rows):
        self.rows = rows

    @contextlib.contextmanager
    def transaction(self):
        yield FakeCursor(self.rows)


class FakeLeaves:
    def __init__(self, leaves, refuse=()):
        self.leaves, self.refuse, self.pruned, self.removed = leaves, refuse, [], []

    def versions(self, ref):
        if ref in self.refuse:
            raise wire.Refused('vault_unavailable')
        return self.leaves.get(ref, (0, {}))

    def prune(self, ref, keep):
        self.pruned.append((ref, keep))

    def remove(self, ref):
        self.removed.append(ref)
        self.leaves.pop(ref, None)


class Reconcile(unittest.TestCase):
    """Posudok r4, point 6: after a restore of either side or a write stopped between the vault and the database the
    account waits as failed/vault_unavailable at once; a removed account's restored leaf is destroyed; an account
    whose key the vault holds as recorded is left as it is; the journal gets one line of counts per pass."""

    @staticmethod
    def broker(rows, leaves, refuse=()):
        broker = k9_broker.Broker.__new__(k9_broker.Broker)
        broker.db, broker.vault = FakeDatabase(rows), FakeLeaves(leaves, refuse)
        broker.fences = [threading.RLock() for _ in range(64)]
        broker.swept = []
        broker.sweep = lambda: broker.swept.append(True)
        return broker

    def test_vault_differs(self):
        broker = Versions.broker(None)
        for current, doc, kv, want in ((2, {'2': {}}, 2, False), (3, {'2': {}, '3': {}}, 2, True),
                                       (1, {'1': {}}, 2, True), (2, {'2': {'destroyed': True}}, 2, True),
                                       (2, {'2': {'deletion_time': 'x'}}, 2, True), (0, {}, 1, True)):
            broker.vault = FakeVersions(current, doc)
            self.assertEqual(broker.vault_differs({'secret_ref': 'ref', 'kv_version': kv}), want, (current, doc, kv))

    def test_reconcile_holds_destroys_and_counts(self):
        ids = {name: str(uuid.UUID(int=n)) for n, name in enumerate('ABCDEFG', 1)}

        def row(name, state, generation, kv, reason=None):
            return {'state': state, 'reason': reason, 'generation': generation, 'kv_version': kv,
                    'secret_ref': 'ref-' + name}
        rows = {ids['A']: row('A', 'ready', 1, 1),                       # the vault holds it as recorded
                ids['B']: row('B', 'ready', 2, 2),                       # vault older than the database
                ids['C']: row('C', 'key_saved', 1, 1),                   # rotation stopped after the vault write
                ids['D']: row('D', 'failed', 1, 1, 'vault_unavailable'),  # already waiting, leaf lost
                ids['E']: row('E', 'removed', 1, 1),                     # removed, leaf back from a restore
                ids['F']: row('F', 'removed', 1, 1),                     # removed, nothing left
                ids['G']: row('G', 'storing', 1, 0)}                     # a store in progress: not touched
        leaves = {'ref-A': (1, {'1': {}}), 'ref-B': (1, {'1': {}}), 'ref-C': (2, {'1': {}, '2': {}}),
                  'ref-E': (1, {'1': {}})}
        broker = self.broker(rows, leaves)
        journal = io.StringIO()
        with contextlib.redirect_stderr(journal):
            counts = broker.reconcile()
        self.assertEqual(counts, {'held': 2, 'destroyed': 1, 'skipped': 0})
        self.assertEqual(journal.getvalue(), 'k9-broker: reconcile held=2 destroyed=1 skipped=0\n')
        self.assertEqual({name: (rows[ids[name]]['state'], rows[ids[name]]['reason']) for name in 'ABCDEFG'},
                         {'A': ('ready', None), 'B': ('failed', 'vault_unavailable'),
                          'C': ('failed', 'vault_unavailable'), 'D': ('failed', 'vault_unavailable'),
                          'E': ('removed', None), 'F': ('removed', None), 'G': ('storing', None)})
        self.assertEqual(broker.vault.pruned, [('ref-B', 2)])
        self.assertEqual(broker.vault.removed, ['ref-E'])
        self.assertEqual(broker.swept, [True])
        # A second pass finds nothing more to do; the journal line (counts only) marks every pass.
        journal = io.StringIO()
        with contextlib.redirect_stderr(journal):
            self.assertEqual(broker.reconcile(), {'held': 0, 'destroyed': 0, 'skipped': 0})
        self.assertEqual(journal.getvalue(), 'k9-broker: reconcile held=0 destroyed=0 skipped=0\n')

    def test_reconcile_skips_an_account_the_vault_refuses(self):
        ids = [str(uuid.UUID(int=n)) for n in (1, 2)]
        rows = {ids[0]: {'state': 'ready', 'reason': None, 'generation': 1, 'kv_version': 1, 'secret_ref': 'ref-1'},
                ids[1]: {'state': 'ready', 'reason': None, 'generation': 1, 'kv_version': 1, 'secret_ref': 'ref-2'}}
        broker = self.broker(rows, {}, refuse=('ref-1',))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(broker.reconcile(), {'held': 1, 'destroyed': 0, 'skipped': 1})
        self.assertEqual(rows[ids[0]]['state'], 'ready')
        self.assertEqual((rows[ids[1]]['state'], rows[ids[1]]['reason']), ('failed', 'vault_unavailable'))


if __name__ == '__main__':
    unittest.main()
