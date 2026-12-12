#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 unit tests without OpenBao or MariaDB: method selection, vault policies, adapter channel, validation.

  python3 -m unittest tools/test_k9_unit.py      (also runs under pytest)"""
import contextlib
import datetime
import errno
import hashlib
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
from unittest import mock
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

    def test_structured_error_on_failure_is_invalid_output(self):
        """Codex R7 07c0c52, F1: a non-zero exit whose error is not a string (or no JSON at all) is the stable code
        provider_invalid_output, never an exception and never any text of the answer."""
        parse = k9_runtime.parse_output
        marker = 'answer-text-' + os.urandom(6).hex()
        for error in ({'code': marker}, [marker], [], {}, None, 7, 0, True, 1.5):
            raw = (json.dumps({'error': error}) + '\n').encode('ascii')
            for rc in (1, 2, 255):
                answer = parse(raw, rc, KEY, 'work')
                self.assertEqual(answer, {'error': 'provider_invalid_output'}, (error, rc))
                self.assertNotIn(marker, json.dumps(answer))
        for raw in (b'{"error": ', b'{"error": "' + marker.encode() + b'"', b'error ' + marker.encode(), b'\xff\xfe'):
            for action in ('work', 'probe'):
                answer = parse(raw, 1, KEY, action)
                self.assertEqual(answer, {'error': 'provider_invalid_output'}, raw)
                self.assertNotIn(marker, json.dumps(answer))

    @staticmethod
    def spellings(word):
        """The same synthetic answer 'echo <word>' in valid JSON spellings that decode to the same text."""
        def escape(text, which):
            return ''.join('\\u%04x' % ord(c) if which(i, c) else c for i, c in enumerate(text))
        return {
            'plain': '{"text": "echo %s"}' % word,
            'first character escaped': '{"text": "echo %s"}' % escape(word, lambda i, c: i == 0),
            'every other character escaped': '{"text": "echo %s"}' % escape(word, lambda i, c: i % 2 == 1),
            'all characters escaped': '{"text": "echo %s"}' % escape(word, lambda i, c: True),
            'upper-case hex escapes': '{"text": "echo %s"}' % ''.join('\\u%04X' % ord(c) for c in word),
            'escaped solidus': '{"text": "echo %s"}' % word.replace('/', '\\/'),
            'whole text escaped': '{"text": "%s"}' % escape('echo ' + word, lambda i, c: True),
            'json.dumps': json.dumps({'text': 'echo ' + word}),
            'a later duplicate key': '{"text": "ok", "text": "echo %s"}' % escape(word, lambda i, c: True),
        }

    def test_key_in_any_json_spelling_is_refused(self):
        """Codex R7 24e4ac10, finding 1: a harmless marker stands for the key; the same synthetic output spelled in
        several valid JSON forms is refused in every form and the answer never holds the marker, while the same
        forms of another word pass unchanged (the check is about the key, not about escapes)."""
        parse = k9_runtime.parse_output
        marker = 'k9/marker-' + os.urandom(6).hex()
        for name, text in self.spellings(marker).items():
            self.assertEqual(json.loads(text)['text'], 'echo ' + marker, name)
            answer = parse((text + '\n').encode('ascii'), 0, marker, 'work')
            self.assertEqual(answer, {'error': 'provider_invalid_output'}, name)
            self.assertNotIn(marker, json.dumps(answer))
        for name, text in self.spellings('hello/world-7').items():
            self.assertEqual(parse((text + '\n').encode('ascii'), 0, marker, 'work'), {'text': 'echo hello/world-7'},
                             name)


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


def installed_adapters(case, *methods):
    """An adapters directory as install-k9.sh leaves it (0755, owned here by the test's own UID) with the named
    methods (0755); the broker only checks them and never runs them."""
    folder = tempfile.TemporaryDirectory()
    case.addCleanup(folder.cleanup)
    adapters = Path(folder.name) / 'adapters'
    adapters.mkdir()
    adapters.chmod(0o755)
    for method in methods:
        path = adapters / method
        path.write_text('#!/bin/sh\nexit 1\n', encoding='utf-8')
        path.chmod(0o755)
    return adapters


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

    def test_consent_needs_version_language_digest_and_actor(self):
        current = k9_broker.consent_text()
        good = {'api_consent': True, 'consent_version': current['version'], 'consent_lang': current['lang'],
                'consent_sha256': current['sha256'], 'actor': 'unix:1000:owner'}
        self.assertEqual(k9_broker.consent_of(dict(good), KEY),
                         ('unix:1000:owner', 'k9-pripojit-3', 'sk', current['sha256']))
        for missing in ('api_consent', 'consent_version', 'consent_lang', 'consent_sha256'):
            with self.assertRaises(wire.Refused) as caught:
                k9_broker.consent_of({k: v for k, v in good.items() if k != missing}, KEY)
            self.assertEqual(caught.exception.code, 'consent_required')
        for field, value in (('api_consent', 'true'), ('consent_version', 'K9 x'), ('consent_version', 'k' * 41),
                             ('consent_lang', 'SK'), ('consent_lang', 'sk-sk'), ('actor', 'root'),
                             ('actor', 'unix:1:' + KEY), ('consent_version', KEY.lower()),
                             ('consent_sha256', current['sha256'].upper()), ('consent_sha256', current['sha256'][:63]),
                             ('consent_sha256', 7), ('consent_sha256', None)):
            with self.assertRaises(wire.Refused) as caught:
                k9_broker.consent_of(dict(good, **{field: value}), KEY)
            want = 'consent_required' if field == 'api_consent' else 'invalid_request'
            self.assertEqual(caught.exception.code, want, (field, value))
        # Well formed, but not the sentence the broker serves now: the owner saw another wording.
        for field, value in (('consent_version', 'k9-pripojit-1'), ('consent_version', 'k9-pripojit-2'),
                             ('consent_lang', 'en'), ('consent_lang', 'en-GB'),
                             ('consent_sha256', hashlib.sha256(b'another sentence').hexdigest())):
            with self.assertRaises(wire.Refused) as caught:
                k9_broker.consent_of(dict(good, **{field: value}), KEY)
            self.assertEqual(caught.exception.code, 'consent_stale', (field, value))
        self.assertEqual(k9_console.handle({'action': 'work'}), (400, {'error': 'invalid_request'}))
        self.assertEqual(k9_console.handle(['x']), (400, {'error': 'invalid_request'}))

    def test_consent_sentence_is_served_and_pinned(self):
        """The wizard shows the text consent_text serves; a version names one wording for good (the record names it
        by version, language and SHA-256), so the text of every version is pinned here byte for byte. The current
        k9-pripojit-3 is empty: nothing above "Pripojiť", the click is the consent (architect, 8. 12.)."""
        pins = {'k9-pripojit-2': 'e3b78b48cb77249cfe55c02156b44a911c602992fec45dda0fe2653d6fbbfe06',
                'k9-pripojit-3': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'}
        self.assertEqual(set(k9_broker.CONSENT_TEXTS), set(pins))
        for version, (lang, text) in k9_broker.CONSENT_TEXTS.items():
            self.assertEqual(hashlib.sha256(text.encode('utf-8')).hexdigest(), pins[version], version)
        served = k9_broker.Broker.__new__(k9_broker.Broker).console(0, {'action': 'consent_text'})
        self.assertEqual(served, {'version': 'k9-pripojit-3', 'lang': 'sk', 'sha256': pins['k9-pripojit-3'],
                                  'text': ''})
        self.assertEqual(k9_broker.CONSENT_CURRENT, 'k9-pripojit-3')
        with self.assertRaises(wire.Refused) as caught:
            k9_broker.Broker.__new__(k9_broker.Broker).console(0, {'action': 'consent_text', 'lang': 'en'})
        self.assertEqual(caught.exception.code, 'invalid_request')
        self.assertIn('consent_text', k9_console.ACTIONS)
        self.assertEqual(k9_console.STATUS['consent_stale'], 409)
        self.assertEqual(wire.Refused('consent_stale').code, 'consent_stale')
        self.assertEqual(k9_console.handle({'action': 'consent_text'}, socket_path='/nonexistent/k9.sock'),
                         (424, {'error': 'vault_unavailable'}))



class ConsentCursor:
    """The statements of Broker.store and Broker.rotate on k9_request, k9_account and k9_consent, in memory. Writes
    take effect at once (no rollback), so a refused request that wrote anything would show it."""
    NOW = datetime.datetime(2026, 12, 8, 10, 0, 0)
    CONSENT_NAMES = ('request_id', 'account_id', 'action', 'generation', 'provider', 'access_method', 'actor',
                     'consent_version', 'consent_lang', 'consent_sha256')

    def __init__(self, db):
        self.db, self.result = db, []

    def execute(self, sql, args=()):
        text, db = ' '.join(sql.split()), self.db
        if text.startswith('SELECT * FROM k9_request WHERE request_id=%s'):
            row = db.requests.get(args[0])
            self.result = [dict(row)] if row else []
        elif text.startswith('INSERT INTO k9_request'):
            rid, action, fp, account, phase = args
            assert rid not in db.requests, 'a second k9_request row for one request_id'
            db.requests[rid] = {'request_id': rid, 'action': action, 'fingerprint': fp, 'account_id': account,
                                'phase': phase, 'response': None}
        elif text.startswith('INSERT INTO k9_account'):
            account, provider, method, worker, ref, label, model = args
            db.accounts[account] = {'account_id': account, 'provider': provider, 'access_method': method,
                                    'worker': worker, 'secret_ref': ref, 'label': label, 'model': model,
                                    'state': 'storing', 'generation': 1, 'kv_version': 0, 'reason': None,
                                    'key_saved_at': None, 'state_changed_at': self.NOW, 'access_granted_at': None,
                                    'verified_at': None}
        elif text.startswith('INSERT INTO k9_consent'):
            assert all(row['request_id'] != args[0] for row in db.consents), 'a second consent row for one request_id'
            db.consents.append(dict(zip(self.CONSENT_NAMES, args)))
        elif text.startswith(('SELECT * FROM k9_account WHERE account_id=%s',
                              'SELECT k.*, b.connection_id FROM k9_account')):
            row = db.accounts.get(args[0])
            self.result = [dict(row, connection_id=None)] if row else []
        elif text.startswith('CALL readiness_personal_transition'):
            self.result = [{'bound': 0}]
        elif text.startswith("UPDATE k9_account SET state='key_saved'"):
            version, _, account = args
            db.accounts[account].update(state='key_saved', kv_version=version, key_saved_at=self.NOW)
        elif text.startswith("UPDATE k9_connection SET state='superseded'"):
            pass
        elif text.startswith('UPDATE k9_account SET generation=%s'):
            generation, version, _, _, account = args
            db.accounts[account].update(generation=generation, kv_version=version, state='key_saved',
                                        key_saved_at=self.NOW)
        elif text.startswith("UPDATE k9_request SET phase='done'"):
            response, rid = args
            db.requests[rid].update(phase='done', response=response)
        else:
            raise AssertionError(text)

    def fetchone(self):
        return self.result[0] if self.result else None

    def nextset(self):
        return None


class ConsentDatabase:
    def __init__(self):
        self.requests, self.accounts, self.consents = {}, {}, []

    @contextlib.contextmanager
    def transaction(self):
        yield ConsentCursor(self)


class ConsentVault:
    """The broker's vault side for store and rotate; every call is recorded."""
    cluster_id = str(uuid.UUID(int=42))

    def __init__(self):
        self.calls, self.leaves = [], {}

    def ready(self):
        self.calls.append('ready')

    def versions(self, ref):
        self.calls.append('versions')
        current = self.leaves.get(ref, 0)
        return current, ({str(current): {}} if current else {})

    def write(self, ref, key, expected):
        self.calls.append('write')
        self.leaves[ref] = expected + 1
        return expected + 1

    def prune(self, ref, keep):
        self.calls.append('prune')


class ConsentPerActor(unittest.TestCase):
    """Codex R7 07c0c52, F5 (broker side): a request_id names one request of one actor, account, action and
    generation. The same actor repeating the same request gets the recorded answer and no second row; the same
    request_id from another actor or for another account, action or generation is conflict before any database row or
    vault call; a consent with an earlier wording is consent_stale without a row."""

    ALICE, BOB = 'unix:1000:owner-a', 'unix:1001:owner-b'

    def setUp(self):
        broker = k9_broker.Broker.__new__(k9_broker.Broker)
        broker.db, broker.vault = ConsentDatabase(), ConsentVault()
        broker.methods = {'groq_vault_api': {'provider': 'groq', 'env': 'GROQ_API_KEY'}}
        broker.worker_uids = {wire.principal('groq'): 1}
        broker.fences = [threading.RLock() for _ in range(64)]
        broker.stop = lambda row: None
        # The console checks the adapter file before store and verify (AdapterGuard); groq has its adapter here.
        broker.adapters = installed_adapters(self, 'groq_vault_api')
        self.broker, self.current = broker, k9_broker.consent_text()

    def consent(self):
        return {'api_consent': True, 'consent_version': self.current['version'],
                'consent_lang': self.current['lang'], 'consent_sha256': self.current['sha256']}

    @staticmethod
    def key():
        return 'sk-unit-' + os.urandom(8).hex()

    def store(self, actor, rid, label='Ucet'):
        return dict({'action': 'store', 'provider': 'groq', 'access_method': 'groq_vault_api', 'label': label,
                     'credential': self.key(), 'request_id': rid, 'actor': actor}, **self.consent())

    def rotate(self, actor, rid, account, generation, consent=None):
        return dict({'action': 'rotate', 'account_id': account, 'expected_generation': generation,
                     'credential': self.key(), 'request_id': rid, 'actor': actor}, **(consent or self.consent()))

    def snapshot(self):
        db = self.broker.db
        return (json.dumps(db.consents, sort_keys=True), json.dumps(db.requests, sort_keys=True),
                json.dumps(db.accounts, sort_keys=True, default=str), list(self.broker.vault.calls))

    def accepted(self, data, actor, action, generation, account=None):
        answer = self.broker.console(0, dict(data))
        account = account or answer['account_id']
        self.assertEqual(answer['generation'], generation)
        rows = [r for r in self.broker.db.consents if r['request_id'] == data['request_id']]
        self.assertEqual(rows, [{'request_id': data['request_id'], 'account_id': account, 'action': action,
                                 'generation': generation, 'provider': 'groq', 'access_method': 'groq_vault_api',
                                 'actor': actor, 'consent_version': self.current['version'],
                                 'consent_lang': self.current['lang'], 'consent_sha256': self.current['sha256']}])
        # The same actor repeats the same request (another key value): the recorded answer, no row, no vault call.
        before = self.snapshot()
        self.assertEqual(self.broker.console(0, dict(data, credential=self.key())), answer)
        self.assertEqual(self.snapshot(), before)
        return answer

    def refused(self, data, code):
        before = self.snapshot()
        with self.assertRaises(wire.Refused) as caught:
            self.broker.console(0, dict(data))
        self.assertEqual(caught.exception.code, code)
        self.assertEqual(self.snapshot(), before)

    def test_a_request_id_belongs_to_one_actor_account_action_and_generation(self):
        rid = [str(uuid.uuid4()) for _ in range(6)]
        store_x = self.store(self.ALICE, rid[0])
        account_x = self.accepted(store_x, self.ALICE, 'store', 1)['account_id']
        self.refused(dict(store_x, actor=self.BOB), 'conflict')
        self.refused(dict(store_x, label='Iny ucet'), 'conflict')
        account_y = self.accepted(self.store(self.BOB, rid[1]), self.BOB, 'store', 1)['account_id']
        self.refused(self.rotate(self.ALICE, rid[0], account_x, 1), 'conflict')
        rotate_x = self.rotate(self.ALICE, rid[2], account_x, 1)
        self.accepted(rotate_x, self.ALICE, 'rotate', 2, account_x)
        for other in (dict(rotate_x, actor=self.BOB), dict(rotate_x, account_id=account_y),
                      dict(rotate_x, expected_generation=2), self.store(self.ALICE, rid[2])):
            self.refused(other, 'conflict')
        self.accepted(self.rotate(self.BOB, rid[3], account_x, 2), self.BOB, 'rotate', 3, account_x)
        lang, text = k9_broker.CONSENT_TEXTS['k9-pripojit-2']
        stale = {'api_consent': True, 'consent_version': 'k9-pripojit-2', 'consent_lang': lang,
                 'consent_sha256': hashlib.sha256(text.encode('utf-8')).hexdigest()}
        self.refused(self.rotate(self.ALICE, rid[4], account_y, 1, stale), 'consent_stale')
        self.assertNotIn(rid[4], self.broker.db.requests)
        self.accepted(self.rotate(self.ALICE, rid[5], account_y, 1), self.ALICE, 'rotate', 2, account_y)
        consents = self.broker.db.consents
        self.assertEqual([(r['request_id'], r['actor'], r['account_id'], r['action'], r['generation'])
                          for r in consents],
                         [(rid[0], self.ALICE, account_x, 'store', 1), (rid[1], self.BOB, account_y, 'store', 1),
                          (rid[2], self.ALICE, account_x, 'rotate', 2), (rid[3], self.BOB, account_x, 'rotate', 3),
                          (rid[5], self.ALICE, account_y, 'rotate', 2)])
        self.assertNotIn('sk-unit-', json.dumps(consents) + json.dumps(self.broker.db.requests))


class AdapterGuard(unittest.TestCase):
    """The wizard offered a key for kimi_vault_api and xai_vault_api, the broker stored it and the verification
    failed as provider_unreachable, since neither method has an adapter. The console now answers store, rotate and
    verify of a method whose adapter file (<adapters>/<method>, the path k9_runtime.Worker.adapter runs) does not
    exist with unsupported_method before the handler runs: no vault call, no request, account or consent row (rotate
    since R6, 2000951: an account stored before the guard or whose adapter was taken away). Every other outcome of
    the check (an adapter the worker would refuse, a path the broker may not read), every other action, a malformed
    request, a method outside the table or of another provider, an account that is unknown, removed or storing, and
    a database fault go to the handler unchanged; the journal records an error of the check itself."""

    TABLE = {'groq_vault_api': {'provider': 'groq', 'env': 'GROQ_API_KEY'},
             'kimi_vault_api': {'provider': 'kimi', 'env': None}}
    ACTIONS = ('consent_text', 'list', 'status', 'store', 'rotate', 'verify', 'remove', 'result', 'work')

    def setUp(self):
        broker = k9_broker.Broker.__new__(k9_broker.Broker)
        broker.db, broker.vault = ConsentDatabase(), ConsentVault()
        broker.methods = dict(self.TABLE)
        broker.adapters = installed_adapters(self, 'groq_vault_api')
        self.handled = []
        for action in self.ACTIONS:
            setattr(broker, action, lambda data, action=action: self.handled.append(action) or {'handled': action})
        self.broker = broker

    def account(self, provider, method, state='failed'):
        account = str(uuid.uuid4())
        self.broker.db.accounts[account] = {'account_id': account, 'provider': provider, 'access_method': method,
                                            'state': state, 'generation': 1}
        return account

    def ask(self, data):
        """The handler console() called, or the code it refused with; a refusal never reaches a handler."""
        self.handled.clear()
        try:
            answer = self.broker.console(0, dict(data))
        except wire.Refused as exc:
            self.assertEqual(self.handled, [])
            return exc.code
        self.assertEqual(self.handled, [answer['handled']])
        return answer['handled']

    def test_store_rotate_and_verify_need_the_adapter_file_of_the_method(self):
        store = {'action': 'store', 'provider': 'kimi', 'access_method': 'kimi_vault_api', 'credential': KEY}
        self.assertEqual(self.ask(store), 'unsupported_method')
        self.assertEqual(self.ask(dict(store, provider='groq', access_method='groq_vault_api')), 'store')
        kimi, groq = self.account('kimi', 'kimi_vault_api'), self.account('groq', 'groq_vault_api', 'ready')
        # rotate since R6 (2000951): an account of a method without its adapter gets no new key in the vault.
        for action in ('verify', 'rotate'):
            data = {'action': action, 'account_id': kimi, 'expected_generation': 1, 'credential': KEY}
            self.assertEqual(self.ask(data), 'unsupported_method', action)
            self.assertEqual(self.ask(dict(data, account_id=groq)), action)
        # An account stored earlier keeps its view and can be removed.
        for action in ('list', 'status', 'remove', 'result', 'work', 'consent_text'):
            self.assertEqual(self.ask({'action': action, 'account_id': kimi, 'provider': 'kimi', 'credential': KEY}),
                             action)
        self.assertEqual(self.ask({'action': 'nope'}), 'invalid_request')
        self.assertEqual((self.broker.db.requests, self.broker.db.consents, self.broker.vault.calls), ({}, [], []))

    def test_requests_the_handler_judges_on_its_own(self):
        kimi = 'kimi_vault_api'
        for data in ({'action': 'store', 'provider': 'kimi', 'access_method': [kimi]},
                     {'action': 'store', 'provider': 'kimi'},
                     {'action': 'store', 'provider': 'kimi', 'access_method': 'nope_vault_api'},
                     {'action': 'store', 'provider': 'groq', 'access_method': kimi},
                     {'action': 'store', 'provider': None, 'access_method': kimi},
                     {'action': 'verify', 'account_id': 'not-an-id'},
                     {'action': 'verify', 'account_id': 5},
                     {'action': 'rotate'},
                     {'action': 'verify', 'account_id': str(uuid.uuid4())},
                     {'action': 'verify', 'account_id': self.account('kimi', kimi, 'removed')},
                     {'action': 'verify', 'account_id': self.account('kimi', kimi, 'storing')},
                     {'action': 'rotate', 'account_id': 'not-an-id'},
                     {'action': 'rotate', 'account_id': str(uuid.uuid4())},
                     {'action': 'rotate', 'account_id': self.account('kimi', kimi, 'removed')},
                     {'action': 'rotate', 'account_id': self.account('kimi', kimi, 'storing')}):
            journal = io.StringIO()
            with contextlib.redirect_stderr(journal):
                self.assertEqual(self.ask(data), data['action'], data)
            self.assertEqual(journal.getvalue(), '', data)  # the handler's own judgement is no error of the check

        class Down:
            @contextlib.contextmanager
            def transaction(self):
                raise wire.Refused('unavailable')
                yield  # pragma: no cover

        self.broker.db = Down()
        for action in ('verify', 'rotate'):
            journal = io.StringIO()
            with contextlib.redirect_stderr(journal):
                self.assertEqual(self.ask({'action': action, 'account_id': str(uuid.uuid4())}), action)
            # A database that does not answer the check is an error of the check, which the journal records.
            self.assertEqual(journal.getvalue(), 'k9-broker: adapter check skipped action=%s code=unavailable\n'
                             % action)

    def test_only_a_missing_adapter_file_refuses(self):
        """The broker refuses only where the worker's own check (k9_runtime.Worker.adapter) would find no file at all;
        an adapter the worker refuses for another reason is still the worker's to judge, as before."""
        uid = os.getuid()

        def folder(adapters, mode=0o755):
            adapters.mkdir()
            adapters.chmod(mode)

        def adapter(adapters, mode=0o755, method='kimi_vault_api'):
            path = adapters / method
            path.write_text('#!/bin/sh\nexit 1\n', encoding='utf-8')
            path.chmod(mode)
            return path

        def case(name, prepare, trusted=uid):
            holder = tempfile.TemporaryDirectory()
            self.addCleanup(holder.cleanup)
            root = Path(holder.name)
            adapters = root / 'adapters'
            prepare(root, adapters)
            self.broker.adapters = adapters
            worker = k9_runtime.Worker('kimi', table=self.TABLE, adapters=adapters, trusted_uid=trusted,
                                       broker_uid=-1, run=root)
            try:
                worker.adapter('kimi_vault_api')
                runs = True
            except wire.Refused:
                runs = False
            missing = self.broker.adapter_missing('kimi_vault_api')
            self.assertFalse(missing and runs, name)  # never refused where the worker would run the adapter
            answer = self.ask({'action': 'store', 'provider': 'kimi', 'access_method': 'kimi_vault_api'})
            self.assertEqual(answer, 'unsupported_method' if missing else 'store', name)
            return missing, runs

        self.assertEqual(case('installed', lambda r, a: (folder(a), adapter(a))), (False, True))
        for name, prepare in {'missing': lambda r, a: folder(a), 'folder missing': lambda r, a: None}.items():
            self.assertEqual(case(name, prepare), (True, False), name)
        worker_judges = {
            'not executable': lambda r, a: (folder(a), adapter(a, 0o644)),
            'group writable': lambda r, a: (folder(a), adapter(a, 0o775)),
            'other writable': lambda r, a: (folder(a), adapter(a, 0o757)),
            'a link': lambda r, a: (folder(a), (a / 'kimi_vault_api').symlink_to(adapter(a, 0o755, 'real'))),
            'a dangling link': lambda r, a: (folder(a), (a / 'kimi_vault_api').symlink_to(a / 'nothing')),
            'a directory': lambda r, a: (folder(a), (a / 'kimi_vault_api').mkdir()),
            'folder group writable': lambda r, a: (folder(a, 0o775), adapter(a)),
            'folder is a file': lambda r, a: a.write_text('x', encoding='utf-8'),
            'folder is a link': lambda r, a: (folder(r / 'real'), adapter(r / 'real'), a.symlink_to(r / 'real')),
        }
        journal = io.StringIO()
        with contextlib.redirect_stderr(journal):
            for name, prepare in worker_judges.items():
                self.assertEqual(case(name, prepare), (False, False), name)
        # Only a folder that is a file makes the check itself fail (ENOTDIR): the journal records it, here twice.
        line = 'k9-broker: adapter check method=kimi_vault_api errno=%d, the worker judges the request as before'
        self.assertEqual(journal.getvalue().splitlines(), [line % errno.ENOTDIR] * 2)
        self.assertEqual(case('another owner', lambda r, a: (folder(a), adapter(a)), trusted=uid + 1), (False, False))

    def test_a_path_the_broker_may_not_read_is_left_to_the_worker(self):
        store = {'action': 'store', 'provider': 'kimi', 'access_method': 'kimi_vault_api'}
        journal = io.StringIO()
        with mock.patch.object(type(self.broker.adapters), 'lstat', side_effect=PermissionError(13, 'denied')), \
                contextlib.redirect_stderr(journal):
            self.assertFalse(self.broker.adapter_missing('kimi_vault_api'))
            self.assertEqual(self.ask(store), 'store')
        line = 'k9-broker: adapter check method=kimi_vault_api errno=13, the worker judges the request as before'
        self.assertEqual(journal.getvalue().splitlines(), [line, line])
        self.assertEqual(self.ask(store), 'unsupported_method')

    def test_an_error_of_the_check_leaves_the_request_to_its_handler(self):
        """Any other error of the check itself changes nothing (variant A): the handler judges the request, and the
        journal names the action and the error class, never a field of the request."""
        store = {'action': 'store', 'provider': 'kimi', 'access_method': 'kimi_vault_api', 'credential': KEY}
        journal = io.StringIO()
        with mock.patch.object(k9_broker.Broker, 'adapter_missing', side_effect=RuntimeError(KEY)), \
                contextlib.redirect_stderr(journal):
            self.assertEqual(self.ask(store), 'store')
        self.broker.methods = {'kimi_vault_api': {'env': None}}  # a table row without its provider
        with contextlib.redirect_stderr(journal):
            self.assertEqual(self.ask(store), 'store')
        self.assertEqual(journal.getvalue().splitlines(), [
            'k9-broker: adapter check failed action=store error=RuntimeError, the request goes on unchanged',
            'k9-broker: adapter check failed action=store error=KeyError, the request goes on unchanged'])
        self.assertNotIn(KEY, journal.getvalue())

    def test_every_method_of_k9_methods_json(self):
        """Each vault method of the released catalogue and k9-methods.json: refused without its adapter file, passed
        to the handler with it, for store and for verify of an account of that method; the decision is the one
        k9_runtime.Worker.adapter takes on the same directory (no file: unavailable, the installed file: runs)."""
        table = wire.load_methods()
        self.assertEqual(len(table), 11)
        self.assertTrue({'kimi_vault_api', 'xai_vault_api', 'anthropic_vault_api', 'openai_vault_api',
                         'cerebras_vault_api'} <= set(table))
        self.broker.methods = table
        self.broker.adapters = installed_adapters(self)
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)

        def runs(method, provider):
            worker = k9_runtime.Worker(provider, table=table, adapters=self.broker.adapters, trusted_uid=os.getuid(),
                                       broker_uid=-1, run=Path(holder.name))
            try:
                worker.adapter(method)
            except wire.Refused:
                return False
            return True

        for method, spec in sorted(table.items()):
            account = self.account(spec['provider'], method)
            store = {'action': 'store', 'provider': spec['provider'], 'access_method': method}
            self.assertFalse(runs(method, spec['provider']), method)
            self.assertEqual(self.ask(store), 'unsupported_method', method)
            self.assertEqual(self.ask({'action': 'verify', 'account_id': account}), 'unsupported_method', method)
            path = self.broker.adapters / method
            path.write_text('#!/bin/sh\nexit 1\n', encoding='utf-8')
            path.chmod(0o755)
            self.assertTrue(runs(method, spec['provider']), method)
            self.assertEqual(self.ask(store), 'store', method)
            self.assertEqual(self.ask({'action': 'verify', 'account_id': account}), 'verify', method)

    def test_a_refused_store_writes_nothing_and_never_names_the_key(self):
        """With the adapters this release installs (foundation/k9-adapter-<method>.py as <adapters>/<method>),
        exactly the vault methods without one are refused; anthropic and openai are among them (kimi has one since R6f,
        xai since 5d0470a7). A refused store or verify writes no vault leaf, request, account or consent row and never
        names the key."""
        foundation = Path(__file__).resolve().parents[1] / 'foundation'
        released = sorted(path.name[len('k9-adapter-'):-len('.py')] for path in foundation.glob('k9-adapter-*.py'))
        table = wire.load_methods()
        self.assertTrue(set(released) <= set(table))
        self.assertIn('groq_vault_api', released)
        broker = k9_broker.Broker.__new__(k9_broker.Broker)
        broker.db, broker.vault = ConsentDatabase(), ConsentVault()
        broker.methods = table
        broker.worker_uids = {wire.principal('groq'): 1, wire.principal('kimi'): 2}
        broker.fences = [threading.RLock() for _ in range(64)]
        broker.adapters = installed_adapters(self, *released)
        refused = sorted(method for method, spec in table.items()
                         if broker.adapter_guard({'action': 'store', 'provider': spec['provider'],
                                                  'access_method': method}))
        self.assertEqual(refused, sorted(set(table) - set(released)))
        self.assertIn('kimi_vault_api', released)
        self.assertIn('xai_vault_api', released)
        without = ('anthropic_vault_api', 'openai_vault_api')
        self.assertTrue(set(without) <= set(refused))
        current = k9_broker.consent_text()
        data = {'action': 'store', 'label': 'Key 1', 'credential': KEY, 'actor': 'unix:1000:owner-a',
                'api_consent': True, 'consent_version': current['version'], 'consent_lang': current['lang'],
                'consent_sha256': current['sha256']}
        for method in without:
            provider = table[method]['provider']
            with self.assertRaises(wire.Refused) as caught:
                broker.console(0, dict(data, provider=provider, access_method=method, request_id=str(uuid.uuid4())))
            self.assertEqual(caught.exception.code, 'unsupported_method', method)
            self.assertNotIn(KEY, repr(caught.exception.args) + str(caught.exception))
            account = str(uuid.uuid4())  # an account stored before the guard
            broker.db.accounts[account] = {'account_id': account, 'provider': provider, 'access_method': method,
                                           'state': 'failed', 'generation': 1}
            with self.assertRaises(wire.Refused) as caught:
                broker.console(0, {'action': 'verify', 'account_id': account})
            self.assertEqual(caught.exception.code, 'unsupported_method', method)
            del broker.db.accounts[account]
        self.assertEqual((broker.db.requests, broker.db.accounts, broker.db.consents, broker.vault.calls),
                         ({}, {}, [], []))
        # The same request for a released method is stored as before.
        answer = broker.console(0, dict(data, provider='groq', access_method='groq_vault_api', label='Groq 1',
                                        request_id=str(uuid.uuid4())))
        self.assertEqual(answer['state'], 'key_saved')
        self.assertIn('write', broker.vault.calls)
        self.assertEqual([row['access_method'] for row in broker.db.consents], ['groq_vault_api'])


class MethodsAction(unittest.TestCase):
    """methods (route contract version 2, architect 12. 12. for Konzola 2000938): every vault method of the table with
    whether the adapter file the worker would run exists, from the broker's one adapter check (adapter_present), which
    also guards store and verify: true, false, or null when the check itself fails. No database, vault, account,
    reference, path or key; a body with any other field is invalid_request."""

    TABLE = {'groq_vault_api': {'provider': 'groq', 'env': 'GROQ_API_KEY'},
             'kimi_vault_api': {'provider': 'kimi', 'env': None},
             'anthropic_vault_api': {'provider': 'claude', 'env': 'ANTHROPIC_API_KEY'}}
    PROVIDER = {method: spec['provider'] for method, spec in TABLE.items()}

    def broker(self, adapters):
        broker = k9_broker.Broker.__new__(k9_broker.Broker)
        broker.db = broker.vault = None  # methods reads neither: any use would fail the test
        broker.methods = dict(self.TABLE)
        broker.adapters = adapters
        broker.store = lambda data: {'handled': 'store'}
        broker.verify = lambda data: {'handled': 'verify'}
        return broker

    def ask(self, broker, data):
        """The answer of console() and what the journal got meanwhile."""
        journal = io.StringIO()
        with contextlib.redirect_stderr(journal):
            answer = broker.console(0, dict(data))
        return answer, journal.getvalue()

    def store(self, broker, method):
        """What console() makes of a store of the method: the handler, or the code it refused with."""
        try:
            return self.ask(broker, {'action': 'store', 'provider': self.PROVIDER[method], 'access_method': method,
                                     'credential': KEY})[0]['handled']
        except wire.Refused as exc:
            return exc.code

    def test_every_method_of_the_table_with_its_adapter(self):
        broker = self.broker(installed_adapters(self, 'groq_vault_api', 'anthropic_vault_api'))
        answer, journal = self.ask(broker, {'action': 'methods'})
        self.assertEqual(answer, {'methods': [{'id': 'anthropic_vault_api', 'adapter': True},
                                              {'id': 'groq_vault_api', 'adapter': True},
                                              {'id': 'kimi_vault_api', 'adapter': False}]})
        self.assertEqual(journal, '')
        # The method listed without its adapter is the one the guard refuses; the others reach the handler.
        for item in answer['methods']:
            self.assertEqual(self.store(broker, item['id']),
                             'unsupported_method' if item['adapter'] is False else 'store', item)
        # The check runs at every request: an adapter installed or taken away shows at once.
        (broker.adapters / 'kimi_vault_api').write_text('#!/bin/sh\nexit 1\n', encoding='utf-8')
        (broker.adapters / 'groq_vault_api').unlink()
        self.assertEqual(self.ask(broker, {'action': 'methods'})[0]['methods'],
                         [{'id': 'anthropic_vault_api', 'adapter': True}, {'id': 'groq_vault_api', 'adapter': False},
                          {'id': 'kimi_vault_api', 'adapter': True}])
        self.assertEqual((self.store(broker, 'groq_vault_api'), self.store(broker, 'kimi_vault_api')),
                         ('unsupported_method', 'store'))
        # Without an adapter folder no method has its adapter.
        broker.adapters = broker.adapters.parent / 'none'
        self.assertEqual({item['adapter'] for item in self.ask(broker, {'action': 'methods'})[0]['methods']}, {False})

    def test_methods_and_the_guard_read_one_check(self):
        """adapter comes from no second list: whatever the one check answers, methods and the guard follow it."""
        broker = self.broker(installed_adapters(self))
        states = {'anthropic_vault_api': True, 'groq_vault_api': None, 'kimi_vault_api': False}
        with mock.patch.object(k9_broker.Broker, 'adapter_present', lambda self, method: states[method]):
            answer, journal = self.ask(broker, {'action': 'methods'})
            self.assertEqual(answer, {'methods': [{'id': method, 'adapter': states[method]}
                                                  for method in sorted(states)]})
            for method, state in states.items():
                self.assertEqual(broker.adapter_missing(method), state is False, method)
                self.assertEqual(self.store(broker, method), 'unsupported_method' if state is False else 'store',
                                 method)
        self.assertEqual(journal, '')

    def test_an_error_of_the_check_is_null(self):
        # The adapter folder is a file: every check fails (ENOTDIR), every method is null and the journal names each.
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        folder = Path(holder.name) / 'adapters'
        folder.write_text('x', encoding='utf-8')
        answer, journal = self.ask(self.broker(folder), {'action': 'methods'})
        self.assertEqual(answer, {'methods': [{'id': method, 'adapter': None} for method in sorted(self.TABLE)]})
        line = 'k9-broker: adapter check method=%s errno=%d, the worker judges the request as before'
        self.assertEqual(journal.splitlines(), [line % (method, errno.ENOTDIR) for method in sorted(self.TABLE)])
        # A path the broker may not read is null too; the guard leaves such a store to the worker, as before.
        broker = self.broker(installed_adapters(self, 'groq_vault_api'))
        with mock.patch.object(type(broker.adapters), 'lstat', side_effect=PermissionError(13, 'denied')):
            answer, journal = self.ask(broker, {'action': 'methods'})
            self.assertEqual({item['adapter'] for item in answer['methods']}, {None})
            self.assertEqual(self.store(broker, 'kimi_vault_api'), 'store')
        self.assertEqual(len(journal.splitlines()), len(self.TABLE))
        # Any other error of one method's check makes only that method null; the journal names its class only.
        real = k9_broker.Broker.adapter_present

        def present(self, method):
            if method == 'kimi_vault_api':
                raise RuntimeError(KEY)
            return real(self, method)

        with mock.patch.object(k9_broker.Broker, 'adapter_present', present):
            answer, journal = self.ask(broker, {'action': 'methods'})
        self.assertEqual(answer, {'methods': [{'id': 'anthropic_vault_api', 'adapter': False},
                                              {'id': 'groq_vault_api', 'adapter': True},
                                              {'id': 'kimi_vault_api', 'adapter': None}]})
        self.assertEqual(journal, 'k9-broker: adapter check failed method=kimi_vault_api error=RuntimeError, '
                                  'methods answers null\n')

    def test_shape_and_nothing_secret(self):
        broker = self.broker(installed_adapters(self, 'groq_vault_api'))
        for data in ({'action': 'methods', 'provider': 'groq'}, {'action': 'methods', 'credential': KEY},
                     {'action': 'methods', 'account_id': str(uuid.uuid4())}, {'action': 'methods', 'actor': 'x'}):
            with self.assertRaises(wire.Refused) as caught:
                self.ask(broker, data)
            self.assertEqual(caught.exception.code, 'invalid_request', data)
        answer, _ = self.ask(broker, {'action': 'methods'})
        self.assertEqual(set(answer), {'methods'})
        self.assertEqual([item['id'] for item in answer['methods']], sorted(self.TABLE))
        for item in answer['methods']:
            self.assertEqual(set(item), {'id', 'adapter'})
            self.assertIn(item['adapter'], (True, False, None))
        text = json.dumps(answer)
        for mark in (KEY, 'bao:', str(broker.adapters), '/etc/', '/run/', 'account', 'provider', 'env', 'API_KEY'):
            self.assertNotIn(mark, text)

    def test_the_route_forwards_methods_like_every_read(self):
        """The console forwards methods like list and consent_text: no actor added, a body naming one refused, and
        an unreachable broker is vault_unavailable. The owner check of nexus.py runs before the body is read."""
        self.assertIn('methods', k9_console.ACTIONS)
        self.assertNotIn('methods', k9_console.CONSENTED)
        self.assertEqual(k9_console.handle({'action': 'methods'}, socket_path='/nonexistent/k9.sock'),
                         (424, {'error': 'vault_unavailable'}))
        self.assertEqual(k9_console.handle({'action': 'methods', 'actor': 'unix:0:root'},
                                           socket_path='/nonexistent/k9.sock'), (400, {'error': 'invalid_request'}))
        self.assertEqual(k9_broker.FIELDS['methods'], ({'action'}, set()))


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

    @staticmethod
    def scope_cursor(account, row):
        """The two reads of Broker.admit (k9_work_scope, then k9_account) for one active current binding."""
        scope = {'account_id': account, 'binding_state': 'active', 'connection_generation': 1, 'is_current': 1,
                 'is_active': 1, 'access_mode': 'api', 'access_method': 'groq_vault_api', 'provider_key': 'groq',
                 'account_generation': row['generation']}

        class Cursor:
            def __init__(self):
                self.answers = [scope, dict(row, account_id=account, access_method='groq_vault_api',
                                            provider='groq')]

            def execute(self, sql, args=()):
                pass

            def fetchone(self):
                return self.answers.pop(0)
        return Cursor()

    @staticmethod
    def shown(broker, account, row):
        """The state list and status report to the owner for this account (vault ready, no other overlay)."""
        stamp = datetime.datetime(2026, 12, 8, 10, 0, 0)
        full = dict(row, account_id=account, provider='groq', access_method='groq_vault_api', label='unit',
                    state_changed_at=stamp, key_saved_at=stamp, access_granted_at=stamp, verified_at=stamp,
                    connection_id=None)
        return broker.view(full, None)['state']

    def test_reconcile_skips_an_account_the_vault_refuses(self):
        """Codex R7 07c0c52, F6 (posudok 24.6 v2): a transient vault refusal while an account is checked leaves the
        account unchecked, not verified: it gets no work, the journal names its UUID and code (no value), the pass is
        not complete and the owner is not shown ready. The housekeeping retry 30 s later, with no other event,
        covers it once the fault is gone; then it gets work and is shown as recorded again."""
        ids = [str(uuid.UUID(int=n)) for n in (1, 2)]
        rows = {ids[0]: {'state': 'ready', 'reason': None, 'generation': 1, 'kv_version': 1, 'secret_ref': 'ref-1'},
                ids[1]: {'state': 'ready', 'reason': None, 'generation': 1, 'kv_version': 1, 'secret_ref': 'ref-2'}}
        broker = self.broker(rows, {'ref-1': (1, {'1': {}})}, refuse=('ref-1',))
        broker.methods = RestoreChecks.METHODS
        broker.guard, broker.tickets, broker.leases, broker.reconciled = threading.Condition(), {}, {}, False
        broker.vault.state = lambda: 'ready'
        broker.vault.renew = lambda: None
        passes, seen = [], {}
        reconcile = broker.reconcile

        def counted():
            passes.append(clock[0])
            return reconcile()
        broker.reconcile = counted
        clock, stop = [0.0], threading.Event()

        def sleep(seconds):
            clock[0] += seconds
            if clock[0] == 5:
                # (1) after the first pass, the fault still there
                seen['unreconciled'] = broker.unreconciled
                seen['reconciled'] = broker.reconciled
                seen['db_state'] = rows[ids[0]]['state']
                seen['shown'] = self.shown(broker, ids[0], rows[ids[0]])
                try:
                    broker.admit(self.scope_cursor(ids[0], rows[ids[0]]), 'c', 1)
                    seen['admit'] = 'admitted'
                except wire.Refused as exc:
                    seen['admit'] = exc.code
            if clock[0] == 10:
                broker.vault.refuse = ()  # the fault goes away; nothing else happens
            if clock[0] >= 120:
                stop.set()
        journal = io.StringIO()
        fake = mock.Mock(monotonic=lambda: clock[0], sleep=sleep)
        with mock.patch.object(k9_broker, 'time', fake), contextlib.redirect_stderr(journal):
            broker.housekeeping(stop)
        self.assertEqual(seen, {'unreconciled': frozenset({ids[0]}), 'reconciled': False, 'db_state': 'ready',
                                'shown': 'vault_unavailable', 'admit': 'vault_unavailable'})
        # (1) the journal: the account's UUID and code, then the counts with skipped=1; the other account was held.
        self.assertEqual((rows[ids[1]]['state'], rows[ids[1]]['reason']), ('failed', 'vault_unavailable'))
        lines = journal.getvalue().splitlines()
        self.assertEqual(lines[:2], ['k9-broker: reconcile skipped account=%s code=vault_unavailable' % ids[0],
                                     'k9-broker: reconcile held=1 destroyed=0 skipped=1'])
        # (2) the retry 30 s later without another event covers it and the pass is complete; no further pass.
        self.assertEqual(passes, [0.0, 30.0])
        self.assertEqual(lines[2:], ['k9-broker: reconcile held=0 destroyed=0 skipped=0'])
        self.assertTrue(broker.reconciled)
        self.assertEqual(broker.unreconciled, frozenset())
        self.assertEqual(broker.admit(self.scope_cursor(ids[0], rows[ids[0]]), 'c', 1)['account_id'], ids[0])
        # (3) shown as recorded again only now.
        self.assertEqual(self.shown(broker, ids[0], rows[ids[0]]), 'ready')
        self.assertNotIn('ref-1', journal.getvalue())


class SweepDatabase:
    """k9_request and k9_account rows in memory, answering the queries of Broker.sweep and Broker.remove as MariaDB
    would; any other statement fails the test. Reading the sweep's candidates sets an event for the race tests."""

    def __init__(self, requests, accounts):
        self.requests, self.accounts, self.finished = requests, accounts, []
        self.events = {'removals': threading.Event(), 'abandoned': threading.Event(), 'prior': threading.Event()}

    @contextlib.contextmanager
    def transaction(self):
        yield SweepCursor(self)


class SweepCursor:
    def __init__(self, db):
        self.db, self.result = db, []

    def execute(self, sql, args=()):
        text, db = ' '.join(sql.split()), self.db
        if text.startswith('SELECT r.request_id, k.account_id, k.secret_ref FROM k9_request r'):
            self.result = [{'request_id': rid, 'account_id': r['account_id'],
                            'secret_ref': db.accounts[r['account_id']]['secret_ref']}
                           for rid, r in sorted(db.requests.items())
                           if r['action'] == 'remove' and r['phase'] == 'pending'
                           and db.accounts[r['account_id']]['state'] == 'removed']
            db.events['removals'].set()
        elif text.startswith("SELECT account_id, secret_ref FROM k9_account WHERE state='storing'"):
            self.result = [{'account_id': a, 'secret_ref': r['secret_ref']} for a, r in sorted(db.accounts.items())
                           if r['state'] == 'storing' and r['old']]
            db.events['abandoned'].set()
        elif text == 'SELECT * FROM k9_request WHERE request_id=%s FOR UPDATE':
            r = db.requests.get(args[0])
            self.result = [dict(r, request_id=args[0])] if r else []
            db.events['prior'].set()
        elif text == 'SELECT phase FROM k9_request WHERE request_id=%s FOR UPDATE':
            r = db.requests.get(args[0])
            self.result = [{'phase': r['phase']}] if r else []
        elif text == 'SELECT state FROM k9_account WHERE account_id=%s FOR UPDATE':
            r = db.accounts.get(args[0])
            self.result = [{'state': r['state']}] if r else []
        elif text == 'SELECT * FROM k9_account WHERE account_id=%s FOR UPDATE':
            r = db.accounts.get(args[0])
            self.result = [dict(r, account_id=args[0], provider='groq', access_method='groq_vault_api')] if r else []
        elif text.startswith("UPDATE k9_request SET phase='done'"):
            db.requests[args[1]].update(phase='done', response=args[0])
            db.finished.append(args[1])
        elif text.startswith("UPDATE k9_account SET state='removed'") and text.endswith("AND state='storing'"):
            if db.accounts[args[0]]['state'] == 'storing':
                db.accounts[args[0]]['state'] = 'removed'
        else:
            raise AssertionError(text)

    def fetchall(self):
        return self.result

    def fetchone(self):
        return self.result[0] if self.result else None


class SweepVault:
    def __init__(self, leaves):
        self.leaves, self.removed = leaves, []

    def ready(self):
        return None

    def remove(self, ref):
        self.removed.append(ref)
        self.leaves.pop(ref, None)


class Sweep(unittest.TestCase):
    """2000965: the sweep reads its candidates without the account's fence, and a removal or store still running
    holds that fence; once it lets the fence go the row no longer qualifies and the vault is left alone. A retried
    removal that waited for the fence answers as the finished one. Work nobody finishes (a broker restart) is
    finished once."""

    A, B = str(uuid.UUID(int=1)), str(uuid.UUID(int=2))
    RID = str(uuid.UUID(int=11))

    @staticmethod
    def broker(requests, accounts, leaves):
        broker = k9_broker.Broker.__new__(k9_broker.Broker)
        broker.db, broker.vault = SweepDatabase(requests, accounts), SweepVault(leaves)
        broker.fences = [threading.RLock() for _ in range(64)]
        broker.stop = lambda row: None
        broker.release = lambda ticket=None, account=None: None
        return broker

    def race(self, broker, call, event, finish):
        """call runs in a thread while this thread holds account A's fence, as a running removal or store does; once
        the thread has read what it acts on, the running one finishes and lets the fence go."""
        out = []

        def run():
            try:
                out.append(('ok', call()))
            except BaseException as exc:  # reported by the assertion below
                out.append(('error', exc))
        with broker.fence(self.A):
            worker = threading.Thread(target=run)
            worker.start()
            self.assertTrue(broker.db.events[event].wait(10))
            finish()
        worker.join(10)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0][0], 'ok', out[0][1])
        return out[0][1]

    def finish_removal(self, broker):
        """What Broker.remove does after its database step: the vault, then the answer."""
        broker.vault.remove('ref-A')
        with broker.db.transaction() as cur:
            broker.finish(cur, self.RID, {'account_id': self.A, 'state': 'removed'})

    def removal(self):
        requests = {self.RID: {'action': 'remove', 'phase': 'pending', 'account_id': self.A, 'response': None,
                               'fingerprint': k9_broker.fingerprint(self.request())}}
        accounts = {self.A: {'state': 'removed', 'secret_ref': 'ref-A', 'old': False, 'generation': 1}}
        return self.broker(requests, accounts, {'ref-A': 1})

    def request(self):
        return {'action': 'remove', 'account_id': self.A, 'expected_generation': 1, 'request_id': self.RID,
                'confirm': True}

    def test_sweep_leaves_a_removal_finished_while_it_waited(self):
        broker = self.removal()
        self.race(broker, broker.sweep, 'removals', lambda: self.finish_removal(broker))
        self.assertEqual(broker.vault.removed, ['ref-A'])
        self.assertEqual(broker.db.finished, [self.RID])

    def test_sweep_leaves_a_store_finished_while_it_waited(self):
        accounts = {self.A: {'state': 'storing', 'secret_ref': 'ref-A', 'old': True, 'generation': 1}}
        broker = self.broker({}, accounts, {})

        def finish():  # a store retried after an hour writes the key and records it
            broker.vault.leaves['ref-A'] = 1
            accounts[self.A]['state'] = 'key_saved'
        self.race(broker, broker.sweep, 'abandoned', finish)
        self.assertEqual(broker.vault.removed, [])
        self.assertEqual(broker.vault.leaves, {'ref-A': 1})
        self.assertEqual(accounts[self.A]['state'], 'key_saved')

    def test_retried_removal_answers_as_the_finished_one(self):
        broker = self.removal()
        answer = self.race(broker, lambda: broker.remove(self.request()), 'prior',
                           lambda: self.finish_removal(broker))
        self.assertEqual(answer, {'account_id': self.A, 'state': 'removed'})
        self.assertEqual(broker.vault.removed, ['ref-A'])
        self.assertEqual(broker.db.finished, [self.RID])

    def test_unfinished_work_is_finished_once(self):
        broker = self.removal()
        broker.db.accounts[self.B] = {'state': 'storing', 'secret_ref': 'ref-B', 'old': True, 'generation': 1}
        broker.vault.leaves['ref-B'] = 1
        broker.sweep()
        broker.sweep()
        self.assertEqual(broker.vault.removed, ['ref-A', 'ref-B'])
        self.assertEqual(broker.db.finished, [self.RID])
        self.assertEqual(broker.db.accounts[self.B]['state'], 'removed')
        self.assertEqual(broker.vault.leaves, {})
        self.assertEqual(json.loads(broker.db.requests[self.RID]['response']), {'account_id': self.A,
                                                                                 'state': 'removed'})


class Leases(unittest.TestCase):
    """Codex R7 24e4ac10, finding 2: only the worker UID that holds a ticket's lease ends it; released means the lease
    file is gone; a file the lease-files service does not confirm keeps the lease, blocks a new lease for the account
    and is retried; the journal shows counts only, never a reference."""

    @staticmethod
    def broker(deleted):
        broker = k9_broker.Broker.__new__(k9_broker.Broker)
        broker.guard = threading.Condition()
        broker.leases = {}
        broker.reported = float('-inf')
        broker.deletes = []

        def delete(ref):
            broker.deletes.append(ref)
            return deleted[0]
        broker.delete_lease_file = delete
        return broker

    def test_consume_needs_the_holder_and_a_removed_file(self):
        deleted = [True]
        broker = self.broker(deleted)
        account = str(uuid.UUID(int=1))
        broker.acquire(account, 'ticket-1', 'ref-1', 1001)
        for uid, ticket in ((1002, 'ticket-1'), (1001, 'ticket-2'), (0, 'ticket-1')):
            with self.assertRaises(wire.Refused) as caught:
                broker.reader(uid, {'action': 'consume', 'ticket': ticket})
            self.assertEqual(caught.exception.code, 'not_found', (uid, ticket))
        self.assertEqual(broker.deletes, [])
        deleted[0] = False
        journal = io.StringIO()
        with contextlib.redirect_stderr(journal):
            with self.assertRaises(wire.Refused) as caught:
                broker.reader(1001, {'action': 'consume', 'ticket': 'ticket-1'})
            self.assertEqual(caught.exception.code, 'unavailable')
            self.assertIn(account, broker.leases)
            with mock.patch.object(k9_broker, 'LEASE_SECONDS', 0.2), self.assertRaises(wire.Refused) as caught:
                broker.acquire(account, 'ticket-2', 'ref-1', 1001)
            self.assertEqual(caught.exception.code, 'busy')
        self.assertEqual(journal.getvalue(), 'k9-broker: lease files not removed=1, retried every second\n')
        self.assertLessEqual(broker.leases[account]['deadline'], time.monotonic())
        deleted[0] = True
        journal = io.StringIO()
        with contextlib.redirect_stderr(journal):
            self.assertEqual(broker.reader(1001, {'action': 'consume', 'ticket': 'ticket-1'}), {'released': True})
        self.assertEqual(broker.leases, {})
        self.assertEqual(journal.getvalue(), 'k9-broker: lease file removed after a retry\n')
        self.assertEqual(broker.deletes, ['ref-1', 'ref-1'])

    def test_housekeeping_retries_until_the_file_is_gone(self):
        deleted = [False]
        broker = self.broker(deleted)
        account = str(uuid.UUID(int=2))
        broker.acquire(account, 'ticket-1', 'ref-2', 1001)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertFalse(broker.release(account=account))
            self.assertFalse(broker.release(account=account))
        self.assertIn(account, broker.leases)
        deleted[0] = True
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertTrue(broker.release(account=account))
        self.assertEqual(broker.leases, {})
        self.assertTrue(broker.release(account=account))

    def test_start_keeps_a_lease_file_it_cannot_remove(self):
        ids = [str(uuid.UUID(int=n)) for n in (3, 4)]

        class Cursor:
            def __init__(self):
                self.result = []

            def execute(self, sql, args=()):
                text = ' '.join(sql.split())
                self.result = ([{'account_id': a, 'secret_ref': 'ref-' + a} for a in ids]
                               if text.startswith('SELECT account_id,secret_ref FROM k9_account') else [])

            def fetchall(self):
                return self.result

        class Database:
            @contextlib.contextmanager
            def transaction(self):
                yield Cursor()

        broker = self.broker([True])
        broker.db = Database()
        broker.vault = mock.Mock(state=mock.Mock(return_value='sealed'))
        broker.delete_lease_file = lambda ref: ref != 'ref-' + ids[1]
        journal = io.StringIO()
        with contextlib.redirect_stderr(journal):
            broker.recover()
        self.assertEqual(journal.getvalue(), 'k9-broker: start lease files cleared=1 not removed=1\n')
        self.assertEqual(list(broker.leases), [ids[1]])
        self.assertIsNone(broker.leases[ids[1]]['ticket'])
        with self.assertRaises(wire.Refused) as caught:
            broker.reader(0, {'action': 'consume', 'ticket': 'None'})
        self.assertEqual(caught.exception.code, 'not_found')


class Provision(unittest.TestCase):
    def test_earlier_broker_tokens_by_mark_or_policy(self):
        """Codex R7 24e4ac10, finding 2: the provision revokes every earlier token that can act as the broker, the
        K9 mark or the broker policy (token or identity policies); an unrelated token and a reader token stay."""
        tokens = {'marked': {'meta': {'k9': 'k9-broker'}, 'policies': ['k9-broker']},
                  'policy-without-mark': {'meta': None, 'policies': ['k9-broker']},
                  'identity-policy': {'meta': {}, 'policies': ['default'], 'identity_policies': ['k9-broker']},
                  'unrelated': {'meta': {'k9': 'other'}, 'policies': ['default']},
                  'reader': {'policies': ['k9-reader-groq_vault_api']},
                  'gone': None}

        def call(method, path, data=None, token=None):
            if method == 'LIST':
                return {'data': {'keys': list(tokens)}}
            info = tokens[data['accessor']]
            if info is None:
                # Ended between the listing and its lookup (a used reader token): no longer listed afterwards.
                del tokens[data['accessor']]
                raise k9_vault.vault.VaultError(400)
            return {'data': info}
        with mock.patch.object(k9_vault.vault, 'call', call):
            self.assertEqual(k9_vault.broker_accessors('admin'), ['marked', 'policy-without-mark', 'identity-policy'])


class RestoreChecks(unittest.TestCase):
    """Codex, posudok 24.6 v2: the vault identity comes only with the credential and is checked before a provision;
    a provision ends every earlier broker token or issues nothing; an account the reconcile skipped gets no work."""

    CLUSTER = str(uuid.UUID(int=42))
    OTHER = str(uuid.UUID(int=43))
    TOKEN = 's.' + 'Ab1' * 8
    METHODS = {'groq_vault_api': {'provider': 'groq', 'env': 'GROQ_API_KEY'}}
    BROKER = {'policies': ['k9-broker'], 'meta': {'k9': 'k9-broker'}}
    OTHER_ROLE = {'policies': ['default'], 'meta': {'k9': 'other'}}

    class Bao:
        """The token API as an administrator sees it; every change is recorded in order."""

        def __init__(self, tokens, cluster, sealed=False):
            self.tokens, self.cluster, self.sealed = dict(tokens), cluster, sealed
            self.fail, self.vanish, self.keep, self.writes, self.made = set(), set(), set(), [], 0
            # How a lookup of a listed token in fail ends (an HTTP status or 'timeout'); list_error fails the LIST.
            self.error, self.list_error = 400, None

        def raise_error(self, error):
            if error == 'timeout':
                raise TimeoutError('timed out')
            raise k9_vault.vault.VaultError(error)

        def call(self, method, path, data=None, token=None, timeout=None):
            if path == 'sys/seal-status':
                return {'sealed': self.sealed, 'cluster_id': self.cluster}
            if method == 'LIST':
                if self.list_error is not None:
                    self.raise_error(self.list_error)
                return {'data': {'keys': sorted(self.tokens)}}
            if path == 'auth/token/lookup-accessor':
                accessor = data['accessor']
                if accessor in self.vanish:
                    del self.tokens[accessor]
                if accessor not in self.tokens:
                    raise k9_vault.vault.VaultError(400)
                if accessor in self.fail:
                    self.raise_error(self.error)
                return {'data': self.tokens[accessor]}
            if path == 'sys/auth':
                return {'data': {'token/': {'accessor': 'auth_token_1'}}}
            self.writes.append(path)
            if path == 'auth/token/create-orphan':
                self.made += 1
                self.tokens['new-%d' % self.made] = {'policies': data['policies'], 'meta': data['meta']}
                return {'auth': {'client_token': 's.new%d' % self.made, 'accessor': 'new-%d' % self.made}}
            if path == 'auth/token/revoke-accessor' and data['accessor'] not in self.keep:
                self.tokens.pop(data['accessor'], None)
            return {}

    def provision(self, bao, **kw):
        with mock.patch.object(k9_vault.vault, 'call', bao.call):
            return k9_vault.provision('s.admin', self.METHODS, **kw)

    def test_credential_needs_the_cluster_id(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / wire.CREDENTIAL
            for doc, want in (({'token': self.TOKEN, 'cluster_id': self.CLUSTER}, (self.TOKEN, self.CLUSTER)),
                              ({'token': self.TOKEN}, None), ({'token': self.TOKEN, 'cluster_id': None}, None),
                              ({'token': self.TOKEN, 'cluster_id': ''}, None),
                              ({'token': self.TOKEN, 'cluster_id': 'not-a-cluster'}, None)):
                path.write_text(json.dumps(doc), encoding='ascii')
                self.assertEqual(k9_broker.credential(folder), want, doc)
        for cluster in (None, ''):
            with self.assertRaises(ValueError):
                k9_vault.Vault(self.TOKEN, cluster)

    def test_the_broker_never_adopts_a_vault_identity(self):
        """Ready only for the active node with the cluster_id of the credential, read from sys/health (incident 4.1:
        sys/seal-status already says unsealed while the node is a standby that cannot persist a write)."""
        vault = k9_vault.Vault(self.TOKEN, self.CLUSTER)
        active = {'initialized': True, 'sealed': False, 'standby': False, 'cluster_id': self.CLUSTER}
        error = k9_vault.vault.VaultError
        for answer, want in ((dict(active, cluster_id=self.OTHER), 'vault_unavailable'), (active, 'ready'),
                             (error(503), 'vault_locked'), (error(501), 'vault_locked'),
                             (error(429), 'vault_unavailable'), (error(473), 'vault_unavailable'),
                             (dict(active, standby=True), 'vault_unavailable'), (OSError('down'), 'vault_unavailable')):
            with mock.patch.object(k9_vault.vault, 'call', side_effect=[answer]) as call:
                self.assertEqual(vault.state(), want, answer)
            call.assert_called_once_with('GET', 'sys/health', timeout=5)
        self.assertEqual(vault.cluster_id, self.CLUSTER)

    def test_identity_is_checked_before_any_change(self):
        for sealed, cluster, kw, reason in (
                (False, self.CLUSTER, {'expect_cluster': self.OTHER}, 'identity differs'),
                (False, self.CLUSTER, {}, 'broker tokens exist'),
                (True, self.CLUSTER, {'expect_cluster': self.CLUSTER}, 'sealed'),
                (False, None, {'expect_cluster': self.CLUSTER}, 'no identity')):
            bao = self.Bao({'old': self.BROKER, 'other': self.OTHER_ROLE}, cluster, sealed)
            with self.assertRaises(k9_vault.ProvisionStopped) as caught:
                self.provision(bao, **kw)
            self.assertIn(reason, str(caught.exception))
            self.assertEqual((bao.writes, sorted(bao.tokens)), ([], ['old', 'other']))

    def test_provision_ends_every_earlier_broker_token(self):
        unmarked = {'policies': ['default'], 'identity_policies': ['k9-broker'], 'meta': None}
        reader = {'policies': ['k9-reader-groq_vault_api']}
        bao = self.Bao({'old': self.BROKER, 'unmarked': unmarked, 'other': self.OTHER_ROLE, 'reader': reader,
                        'used': reader}, self.CLUSTER)
        bao.vanish = {'used'}  # a reader token used up between the listing and its lookup: gone, not a failure
        report = {}
        doc = self.provision(bao, expect_cluster=self.CLUSTER, report=report)
        self.assertEqual(doc, {'token': 's.new1', 'accessor': 'new-1', 'cluster_id': self.CLUSTER})
        self.assertEqual(sorted(bao.tokens), ['new-1', 'other', 'reader'])
        self.assertEqual(report, {'cluster_id': self.CLUSTER, 'revoked': 2, 'broker_tokens': 1})
        first = self.Bao({'other': self.OTHER_ROLE}, self.CLUSTER)
        report = {}
        self.assertEqual(self.provision(first, report=report)['accessor'], 'new-1')
        self.assertEqual(report, {'cluster_id': self.CLUSTER, 'revoked': 0, 'broker_tokens': 1})

    def test_a_failed_check_or_a_token_left_issues_nothing(self):
        bao = self.Bao({'old': self.BROKER, 'odd': self.OTHER_ROLE}, self.CLUSTER)
        bao.fail = {'odd'}
        with self.assertRaises(k9_vault.ProvisionStopped) as caught:
            self.provision(bao, expect_cluster=self.CLUSTER)
        self.assertIn('could not be checked', str(caught.exception))
        self.assertEqual(bao.writes, [])
        bao = self.Bao({'old': self.BROKER}, self.CLUSTER)
        bao.keep = {'old'}
        with self.assertRaises(k9_vault.ProvisionStopped) as caught:
            self.provision(bao, expect_cluster=self.CLUSTER)
        self.assertIn('earlier broker token is left', str(caught.exception))

    def test_a_failed_lookup_of_a_listed_token_stops_before_any_change(self):
        """Codex R7 07c0c52, F2: a lookup of a token that is still listed fails (403, 500, 503, a timeout): the
        provision stops before any change, nothing is created or revoked; once the fault is gone the same provision
        ends with exactly one broker token. Synthetic accessors only."""
        for error in (403, 500, 503, 'timeout'):
            bao = self.Bao({'old': self.BROKER, 'odd': self.OTHER_ROLE}, self.CLUSTER)
            bao.fail, bao.error = {'odd'}, error
            with self.assertRaises(k9_vault.ProvisionStopped) as caught:
                self.provision(bao, expect_cluster=self.CLUSTER)
            self.assertIn('could not be checked', str(caught.exception), error)
            self.assertEqual((bao.writes, bao.made, sorted(bao.tokens)), ([], 0, ['odd', 'old']), error)
            bao.fail = set()
            report = {}
            doc = self.provision(bao, expect_cluster=self.CLUSTER, report=report)
            self.assertEqual(doc['accessor'], 'new-1', error)
            self.assertEqual(report, {'cluster_id': self.CLUSTER, 'revoked': 1, 'broker_tokens': 1}, error)
            self.assertEqual(sorted(bao.tokens), ['new-1', 'odd'], error)

    def test_a_listing_error_stops_before_any_change(self):
        for error in (403, 500, 'timeout'):
            bao = self.Bao({'old': self.BROKER}, self.CLUSTER)
            bao.list_error = error
            with self.assertRaises(k9_vault.ProvisionStopped) as caught:
                self.provision(bao, expect_cluster=self.CLUSTER)
            self.assertIn('could not be listed', str(caught.exception), error)
            self.assertEqual((bao.writes, sorted(bao.tokens)), ([], ['old']), error)

    def test_a_partial_final_inventory_issues_no_credential(self):
        """The check after the revocation fails on a token still listed (here the new one): no credential, no
        report; the next provision revokes that token as an earlier one and ends with one broker token."""
        bao = self.Bao({'old': self.BROKER}, self.CLUSTER)
        bao.fail, bao.error = {'new-1'}, 500
        report = {}
        with self.assertRaises(k9_vault.ProvisionStopped) as caught:
            self.provision(bao, expect_cluster=self.CLUSTER, report=report)
        self.assertIn('could not be checked', str(caught.exception))
        self.assertEqual(report, {})
        bao.fail = set()
        doc = self.provision(bao, expect_cluster=self.CLUSTER, report=report)
        self.assertEqual(doc['accessor'], 'new-2')
        self.assertEqual(sorted(bao.tokens), ['new-2'])
        self.assertEqual(report, {'cluster_id': self.CLUSTER, 'revoked': 1, 'broker_tokens': 1})

    def test_an_account_the_reconcile_skipped_gets_no_work(self):
        account = str(uuid.UUID(int=7))
        scope = {'account_id': account, 'binding_state': 'active', 'connection_generation': 1, 'is_current': 1,
                 'is_active': 1, 'access_mode': 'api', 'access_method': 'groq_vault_api', 'provider_key': 'groq',
                 'account_generation': 1}
        row = {'account_id': account, 'state': 'ready', 'access_method': 'groq_vault_api', 'provider': 'groq',
               'generation': 1}

        class Cursor:
            def __init__(self):
                self.answers = [scope, row]

            def execute(self, sql, args=()):
                pass

            def fetchone(self):
                return self.answers.pop(0)
        broker = k9_broker.Broker.__new__(k9_broker.Broker)
        broker.methods = self.METHODS
        self.assertEqual(broker.admit(Cursor(), 'c', 1)['account_id'], account)
        broker.unreconciled = frozenset({account})
        with self.assertRaises(wire.Refused) as caught:
            broker.admit(Cursor(), 'c', 1)
        self.assertEqual(caught.exception.code, 'vault_unavailable')


def load_admin():
    """foundation/k9-admin.py as a module (its file name is not an identifier)."""
    import importlib.util
    path = Path(__file__).resolve().parents[1] / 'foundation' / 'k9-admin.py'
    spec = importlib.util.spec_from_file_location('k9_admin', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Readiness(unittest.TestCase):
    """Incident 4.1 (architect, 8. 12. 2026): the vault is ready for the broker only as the active node of its
    installation (sys/health 200); the first renewals after it answers ready are retried 1 s apart, later ones after
    30 s, each in the journal without a value; grant-socket (ExecStartPre) waits at most 60 s in all for the socket
    and the active vault and fails only when the socket does not appear."""

    CLUSTER = RestoreChecks.CLUSTER
    OTHER = RestoreChecks.OTHER
    TOKEN = RestoreChecks.TOKEN
    ACTIVE = {'initialized': True, 'sealed': False, 'standby': False, 'performance_standby': False,
              'cluster_id': RestoreChecks.CLUSTER, 'version': '2.7.3'}

    def test_health_words(self):
        error = k9_vault.vault.VaultError
        bare = {k: v for k, v in self.ACTIVE.items() if k != 'performance_standby'}
        for answer, want in ((self.ACTIVE, ('active', self.CLUSTER)), (bare, ('active', self.CLUSTER)),
                             (dict(self.ACTIVE, cluster_id=self.OTHER), ('active', self.OTHER)),
                             (dict(self.ACTIVE, standby=True), ('unavailable', None)),
                             (dict(self.ACTIVE, performance_standby=True), ('unavailable', None)),
                             (dict(self.ACTIVE, initialized=False), ('unavailable', None)),
                             (dict(self.ACTIVE, sealed=True), ('unavailable', None)),
                             (dict(self.ACTIVE, sealed=None), ('unavailable', None)),
                             (dict(self.ACTIVE, cluster_id=''), ('unavailable', None)),
                             (dict(self.ACTIVE, cluster_id=None), ('unavailable', None)),
                             ([], ('unavailable', None)), ({}, ('unavailable', None)),
                             (error(503), ('sealed', None)), (error(501), ('sealed', None)),
                             (error(429), ('standby', None)), (error(472), ('standby', None)),
                             (error(473), ('standby', None)), (error(500), ('unavailable', None)),
                             (error(404), ('unavailable', None)), (error('oversized'), ('unavailable', None)),
                             (OSError('refused'), ('unavailable', None)), (TimeoutError('slow'), ('unavailable', None)),
                             (ValueError('not json'), ('unavailable', None))):
            with mock.patch.object(k9_vault.vault, 'call', side_effect=[answer]) as call:
                self.assertEqual(k9_vault.health(), want, answer)
            call.assert_called_once_with('GET', 'sys/health', timeout=5)

    def housekeeping(self, renew_ok_from, health=lambda t: None, until=60):
        """Run Broker.housekeeping with the real broker client against a simulated OpenBao and clock. health(t)
        returns an HTTP status for sys/health other than 200 at time t, or None for the active node; renew-self
        succeeds from renew_ok_from on and fails with 500 before (readonly storage). Returns the times of the
        renew-self requests, the journal lines and the times of the reconcile passes."""
        clock, stop, asked, passes = [0.0], threading.Event(), [], []

        def call(method, route, payload=None, token=None, timeout=20):
            if route == 'sys/health':
                status = health(clock[0])
                if status is not None:
                    raise k9_vault.vault.VaultError(status)
                return dict(self.ACTIVE)
            self.assertEqual((method, route, payload, token), ('POST', 'auth/token/renew-self', {}, self.TOKEN))
            asked.append(clock[0])
            if clock[0] < renew_ok_from:
                raise k9_vault.vault.VaultError(500)
            return {'auth': {'lease_duration': 604800, 'renewable': True}}

        def sleep(seconds):
            clock[0] += seconds
            if clock[0] >= until:
                stop.set()
        broker = k9_broker.Broker.__new__(k9_broker.Broker)
        broker.vault = k9_vault.Vault(self.TOKEN, self.CLUSTER)
        broker.guard, broker.tickets, broker.leases, broker.reconciled = threading.Condition(), {}, {}, True
        broker.sweep = lambda: None

        def reconcile():
            passes.append(clock[0])
            return {'held': 0, 'destroyed': 0, 'skipped': 0}
        broker.reconcile = reconcile
        fake = mock.Mock(monotonic=lambda: clock[0], sleep=sleep)
        journal = io.StringIO()
        with mock.patch.object(k9_vault.vault, 'call', call), mock.patch.object(k9_broker, 'time', fake), \
                mock.patch.object(k9_vault, 'time', fake), contextlib.redirect_stderr(journal):
            broker.housekeeping(stop)
        return asked, journal.getvalue().splitlines(), passes

    @staticmethod
    def refused(*attempts):
        return ['k9-broker: vault renew attempt=%d refused code=vault_unavailable' % n for n in attempts]

    def test_first_renewals_are_retried_one_second_apart(self):
        asked, lines, passes = self.housekeeping(renew_ok_from=3)
        self.assertEqual(asked, [0, 1, 2, 32])
        self.assertEqual(lines, self.refused(1, 2, 3) + ['k9-broker: vault renew attempt=4 ok'])
        self.assertEqual(passes, [])
        asked, lines, _ = self.housekeeping(renew_ok_from=1)
        self.assertEqual(asked, [0, 1])
        self.assertEqual(lines, self.refused(1) + ['k9-broker: vault renew attempt=2 ok'])
        # Renewed: the next renewal is due an hour later (RENEW_EVERY), none within the minute.
        asked, lines, _ = self.housekeeping(renew_ok_from=0, until=3700)
        self.assertEqual(asked, [0, 3600])
        self.assertEqual(lines, ['k9-broker: vault renew attempt=1 ok'] * 2)

    def test_no_renewal_while_the_node_is_a_standby_or_sealed(self):
        """A standby after the unseal (429) or a sealed vault (503) is not ready: no renew-self reaches it, and the
        reconcile runs before the first renewal once the node is active."""
        for status in (429, 473, 503, 501):
            asked, lines, passes = self.housekeeping(renew_ok_from=0, health=lambda t, s=status: s if t < 5 else None)
            self.assertEqual((asked, passes), ([5], [5]), status)
            self.assertEqual(lines, ['k9-broker: vault renew attempt=1 ok'], status)

    def test_quick_retries_start_again_after_the_vault_was_not_ready(self):
        sealed = lambda t: 503 if 30 <= t < 40 else None  # noqa: E731
        asked, lines, passes = self.housekeeping(renew_ok_from=41, health=sealed)
        self.assertEqual(asked, [0, 1, 2, 40, 41])
        self.assertEqual(lines, self.refused(1, 2, 3, 1) + ['k9-broker: vault renew attempt=2 ok'])
        self.assertEqual(passes, [40])

    def test_the_renewal_is_due_at_once_after_the_vault_was_not_ready(self):
        """2000924: a renewal OpenBao accepted sets the next one an hour later; while the vault is not ready (sealed,
        a standby, no initialized node) housekeeping marks it due, so the first renewal after the vault answers ready
        again goes at once, right after the reconcile, not up to RENEW_EVERY later."""
        for status in (503, 429, 473, 501):
            down = lambda t, s=status: s if 100 <= t < 110 else None  # noqa: E731
            asked, lines, passes = self.housekeeping(renew_ok_from=0, health=down, until=200)
            self.assertEqual((asked, passes), ([0, 110], [110]), status)
            self.assertEqual(lines, ['k9-broker: vault renew attempt=1 ok'] * 2, status)
        # A vault that stays ready is renewed only when the renewal is due.
        asked, _, passes = self.housekeeping(renew_ok_from=0, until=200)
        self.assertEqual((asked, passes), ([0], []))
        # due() takes the lock of renew (a renewal in another thread ends first) and renews nothing itself.
        vault = k9_vault.Vault(self.TOKEN, self.CLUSTER)
        vault.next_renewal, vault.refused = 3600.0, 2
        with mock.patch.object(k9_vault.vault, 'call') as call:
            with vault.lock:
                marker = threading.Thread(target=vault.due)
                marker.start()
                marker.join(0.2)
                self.assertTrue(marker.is_alive())
                self.assertEqual((vault.next_renewal, vault.refused), (3600.0, 2))
            marker.join(5)
        self.assertFalse(marker.is_alive())
        self.assertEqual((vault.next_renewal, vault.refused), (0.0, 0))
        call.assert_not_called()

    def test_renewal_answer_without_lease_is_refused(self):
        vault = k9_vault.Vault(self.TOKEN, self.CLUSTER)
        journal = io.StringIO()
        for answer in ({}, {'auth': None}, {'auth': {}}):
            with mock.patch.object(k9_vault.vault, 'call', return_value=answer), contextlib.redirect_stderr(journal):
                with self.assertRaises(wire.Refused) as caught:
                    vault.renew()
            self.assertEqual(caught.exception.code, 'vault_unavailable')
        self.assertEqual(journal.getvalue().splitlines(), self.refused(1, 2, 3))
        self.assertEqual((vault.refused, vault.next_renewal), (3, 0.0))
        self.assertNotIn(self.TOKEN, journal.getvalue())

    def grant(self, socket_at, health, budget=60, methods=None):
        """grant_socket with a simulated clock: the socket appears at socket_at (None: never), health(t) gives the
        health word at time t. Returns (result or the exception, setfacl calls, health calls as (t, timeout), end t)."""
        admin = load_admin()
        clock, acls, asked = [0.0], [], []

        class Socket:
            def is_socket(self):
                return socket_at is not None and clock[0] >= socket_at

            def __str__(self):
                return '/run/redimo-nexus-vault/bao.sock'

        def sleep(seconds):
            clock[0] += seconds

        def run(argv, **kw):
            acls.append(argv)

        def word(timeout=5):
            asked.append((clock[0], timeout))
            return health(clock[0]), None
        uids = {wire.BROKER: 991, wire.principal('groq'): 992}

        def uid_of(name):
            if name not in uids:
                raise wire.Refused('unavailable')
            return uids[name]
        methods = RestoreChecks.METHODS if methods is None else methods
        fake = mock.Mock(monotonic=lambda: clock[0], sleep=sleep)
        with mock.patch.object(admin, 'time', fake), mock.patch.object(admin.vault, 'SOCKET', Socket()), \
                mock.patch.object(admin.subprocess, 'run', run), mock.patch.object(admin.k9_vault, 'health', word), \
                mock.patch.object(wire, 'methods', lambda: methods), mock.patch.object(wire, 'uid_of', uid_of):
            try:
                result = admin.grant_socket(budget)
            except Exception as exc:
                result = exc
        return result, acls, asked, clock[0]

    def test_grant_socket_active_vault_returns_at_once(self):
        result, acls, asked, end = self.grant(0, lambda t: 'active')
        self.assertEqual(result, {'granted': [wire.BROKER, wire.principal('groq')], 'vault': 'active', 'waited_s': 0})
        self.assertEqual(acls, [['/usr/bin/setfacl', '-m', 'u:991:rw', '/run/redimo-nexus-vault/bao.sock'],
                                ['/usr/bin/setfacl', '-m', 'u:992:rw', '/run/redimo-nexus-vault/bao.sock']])
        self.assertEqual((asked, end), ([(0, 5.0)], 0))

    def test_grant_socket_waits_for_the_active_node(self):
        """The socket appears 3 s after the vault started (unit restarted through PartOf), the node is a standby
        until 7.2 s: the broker starts only with the active vault, checked every 0.5 s."""
        result, acls, asked, end = self.grant(3, lambda t: 'standby' if t < 7.2 else 'active')
        self.assertEqual((result['vault'], result['waited_s'], len(acls)), ('active', 7.5, 2))
        self.assertAlmostEqual(asked[0][0], 3.0)
        self.assertEqual(len(asked), 10)
        self.assertAlmostEqual(asked[-1][0], 7.5)
        self.assertEqual({timeout for _, timeout in asked}, {5.0})

    def test_grant_socket_sealed_is_no_failure_after_the_budget(self):
        result, acls, asked, end = self.grant(2, lambda t: 'sealed')
        self.assertEqual((result['vault'], len(acls)), ('sealed', 2))
        self.assertGreaterEqual(end, 59.4)
        self.assertLessEqual(end, 60.01)
        self.assertEqual(result['waited_s'], round(end, 1))
        # No health request may run past the budget by more than its minimum timeout.
        self.assertTrue(all(t + timeout <= 60.51 for t, timeout in asked), asked[-3:])

    def test_grant_socket_fails_only_without_the_socket(self):
        result, acls, asked, end = self.grant(None, lambda t: 'active')
        self.assertIsInstance(result, RuntimeError)
        self.assertEqual(str(result), 'vault socket missing')
        self.assertEqual((acls, asked), ([], []))
        self.assertLessEqual(end, 60.4)
        # The socket at the very end of the budget: granted, one health check, no failure.
        result, acls, asked, end = self.grant(59.8, lambda t: 'unavailable')
        self.assertEqual((result['vault'], len(acls), len(asked)), ('unavailable', 2, 1))
        self.assertEqual(asked[0][1], 0.5)

    def test_unit_requires_and_orders_the_vault(self):
        """The broker unit pulls in and orders the vault (Requires= with After=) and restarts with it (PartOf=)."""
        text = (Path(__file__).resolve().parents[1] / 'foundation' / 'redimo-nexus-k9.service').read_text()
        lines = {}
        for line in text.splitlines():
            if '=' in line and not line.startswith('#'):
                key, value = line.split('=', 1)
                lines.setdefault(key, []).extend(value.split())
        for key in ('Requires', 'After', 'PartOf'):
            self.assertIn('redimo-nexus-vault.service', lines[key], key)
        self.assertEqual(lines['ExecStartPre'][-1], 'grant-socket')
        self.assertLess(load_admin().WAIT_SECONDS + 5, 90)  # below the default TimeoutStartSec of the unit
        self.assertNotIn('TimeoutStartSec', lines)


if __name__ == '__main__':
    unittest.main()
