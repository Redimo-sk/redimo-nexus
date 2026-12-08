#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Focused tests of k9_ziva_skuska_kluca.py without a product: the encodings and the chunked search, the block scan
of database values, the file walk, the release directory with its archive read in memory, what the output may hold,
the excluded providers, and the forked console call as another user. Root in a disposable container, python3 -I."""
import base64
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import pwd
import secrets
import sys
import tempfile
import time
import unittest
import urllib.parse
import uuid
import zipfile

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('k9_ziva', HERE / 'k9_ziva_skuska_kluca.py')
live = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(live)

STUB = r'''
import os
import uuid
STATE = {'removed': False}


def handle(body, socket_path=None, actor=None):
    action = body.get('action')
    with open(os.environ['K9_STUB_LOG'], 'a') as log:
        log.write('%d %s %s %d\n' % (os.getuid(), action, actor, int('credential' in body)))
    try:
        if action == 'consent_text':
            return 200, {'version': 'k9-pripojit-3', 'lang': 'sk', 'text': 't', 'sha256': '0' * 64}
        if action == 'store':
            assert body['credential'].startswith('sk-') and actor == 'unix:0:k9-kontrola'
            assert body['api_consent'] is True and body['consent_version'] == 'k9-pripojit-3'
            uuid.UUID(body['request_id'])
            return 200, {'account_id': str(uuid.UUID(int=7)), 'state': 'key_saved', 'generation': 1}
        if action == 'status':
            return 200, {'state': 'removed' if STATE['removed'] else 'key_saved', 'generation': 1}
        if action == 'remove':
            assert body['confirm'] is True and body['expected_generation'] == 1
            uuid.UUID(body['request_id'])
            STATE['removed'] = True
            return 200, {'account_id': body['account_id'], 'state': 'removed'}
        return 400, {'error': 'invalid_request'}
    finally:
        body.pop('credential', None)
'''


def value():
    return 'sk-' + secrets.token_urlsafe(36)


def found(text, data, chunk=5):
    finder = live.Finder({'kluc': live.forms(text)})
    saved, live.CHUNK = live.CHUNK, chunk
    try:
        offset = [0]

        def read(size):
            part = data[offset[0]:offset[0] + size]
            offset[0] += len(part)
            return part
        finder.feed(read)
    finally:
        live.CHUNK = saved
    return finder.counts['kluc']


class Search(unittest.TestCase):
    def test_every_encoding_is_found(self):
        key = value()
        raw = key.encode()
        carriers = {
            'raw': b'x' + raw + b'y',
            'json': json.dumps({'v': key, 'n': '"\\'}).encode(),
            'url': ('a=' + urllib.parse.quote(key, safe='')).encode(),
            'hex': b'0x' + raw.hex().encode(),
            'HEX': raw.hex().upper().encode(),
            'b64_0': base64.b64encode(raw),
            'b64_1': base64.b64encode(b'A' + raw + b'BC'),
            'b64_2': base64.b64encode(b'AB' + raw + b'C'),
            'b64url_1': base64.urlsafe_b64encode(b'\xfb' + raw + b'\xff'),
            'utf16': ('z' + key).encode('utf-16-le'),
        }
        for name, data in carriers.items():
            for chunk in (5, 7, 4096):
                self.assertGreaterEqual(found(key, data, chunk), 1, (name, chunk))
        for name, data in carriers.items():
            self.assertEqual(found(value(), data), 0, name)

    def test_each_occurrence_counts_once_across_chunks(self):
        key = value()
        data = b'--'.join([key.encode()] * 3)
        for chunk in (1, 3, 7, 50, 4096):
            self.assertEqual(found(key, data, chunk), 3, chunk)

    def test_block_scan_with_separator(self):
        key = value()
        finder = live.Finder({'kluc': live.forms(key), 'neg': live.forms(value())})
        finder.scan(b'a' + live.SEPARATOR + key.encode() + live.SEPARATOR + b'b' + live.SEPARATOR)
        self.assertEqual(finder.counts, {'kluc': 1, 'neg': 0})


class Walk(unittest.TestCase):
    def test_new_regular_files_only_and_skipped_trees_not_entered(self):
        key = value().encode()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'skip').mkdir()
            (root / 'deep' / 'er').mkdir(parents=True)
            (root / 'new.txt').write_bytes(b'n' + key)
            (root / 'deep' / 'er' / 'new2.bin').write_bytes(key + b'\0')
            (root / 'skip' / 'hidden.txt').write_bytes(key)
            (root / 'old.txt').write_bytes(key)
            os.utime(root / 'old.txt', (time.time() - 7200, time.time() - 7200))
            (root / 'link').symlink_to(root / 'new.txt')
            (root / 'dirlink').symlink_to(root / 'skip', target_is_directory=True)
            since = time.time() - 60
            seen, failed, counts = live.files({'kluc': live.forms(key.decode())}, [str(root)], since,
                                              [str(root / 'skip')])
        self.assertEqual((seen, failed, counts['kluc']), (2, 0, 2))


class Release(unittest.TestCase):
    def test_directory_and_archive_are_read_in_memory(self):
        key = value()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            current = root / 'releases' / 'r1'
            current.mkdir(parents=True)
            (current / 'k9_console.py').write_text("CONSENT = 'k9-pripojit-3'\n", encoding='utf-8')
            (current / 'SHA256SUMS').write_text('0' * 64 + '  k9_console.py\n', encoding='utf-8')
            (root / 'current').symlink_to(current, target_is_directory=True)
            archive = root / 'r1.zip'
            with zipfile.ZipFile(archive, 'w') as bundle:
                bundle.write(current / 'k9_console.py', 'r1/k9_console.py')
                bundle.write(current / 'SHA256SUMS', 'r1/SHA256SUMS')
            other = root / 'other.zip'
            with zipfile.ZipFile(other, 'w') as bundle:
                bundle.writestr('SHA256SUMS', 'another release\n')
            listing = sorted(str(p) for p in root.rglob('*'))
            groups = {'kluc': live.forms(key), 'negativna': live.forms(value()), 'pozitivna': [b'k9-pripojit-3']}
            saved, live.BASE = live.BASE, root / 'current'
            try:
                (seen, failed, counts), (members, same, zcounts) = live.release(groups, archive)
                _, (_, other_same, _) = live.release(groups, other)
            finally:
                live.BASE = saved
            self.assertEqual(sorted(str(p) for p in root.rglob('*')), listing)
        self.assertEqual((seen, failed, counts['pozitivna'], counts['kluc'], counts['negativna']), (2, 0, 1, 0, 0))
        self.assertEqual((members, same, zcounts['pozitivna'], zcounts['kluc'], zcounts['negativna']), (2, True, 1, 0, 0))
        self.assertFalse(other_same)


class Output(unittest.TestCase):
    def test_numbers_ids_and_state_names_only(self):
        account = str(uuid.UUID(int=7))
        self.assertEqual([live.safe(x) for x in (200, None, True, 'key_saved', account, 'Kľúč sk-abc', 'a b', b'x')],
                         [200, None, True, 'key_saved', account, 'iny', 'iny', 'iny'])

    @unittest.skipUnless(os.geteuid() == 0 and sys.flags.isolated == 1, 'main() runs as root under python3 -I only')
    def test_codex_and_grok_stop_before_the_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / 'k9-methods.json').write_text(json.dumps({'methods': {
                'codex_vault_api': {'provider': 'codex'}, 'grok_vault_api': {'provider': 'grok'},
                'groq_vault_api': {'provider': 'groq'}}}), encoding='utf-8')
            archive = base / 'r.zip'
            with zipfile.ZipFile(archive, 'w') as bundle:
                bundle.writestr('SHA256SUMS', '')

            def no_database(*_args, **_kwargs):
                raise AssertionError('the database was reached')
            saved = live.BASE, live.database
            live.BASE, live.database = base, no_database
            try:
                for provider in ('codex', 'grok'):
                    out = io.StringIO()
                    with contextlib.redirect_stdout(out):
                        status = live.main(['--provider', provider, '--zip', str(archive)])
                    self.assertEqual(status, 2, provider)
                    self.assertIn('je vylucene', out.getvalue())
            finally:
                live.BASE, live.database = saved


@unittest.skipUnless(os.geteuid() == 0, 'the forked console call drops to another user: root only')
class Console(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        base.chmod(0o755)
        (base / 'k9_console.py').write_text(STUB, encoding='utf-8')
        (base / 'k9_console.py').chmod(0o644)
        self.log = base / 'stub.log'
        self.log.write_text('')
        self.log.chmod(0o666)
        os.environ['K9_STUB_LOG'] = str(self.log)
        self.saved = live.BASE, live.CONSOLE_USER
        live.BASE, live.CONSOLE_USER = base, 'nobody'
        self.addCleanup(lambda: setattr(live, 'BASE', self.saved[0]) or setattr(live, 'CONSOLE_USER', self.saved[1]))

    def test_actions_run_as_the_console_user_and_return_no_value(self):
        key = value()
        steps = live.as_console(live.console_actions, 'groq', 'groq_vault_api', key, 'k9-kontrola-test')
        account = str(uuid.UUID(int=7))
        self.assertEqual([s[0] for s in steps],
                         ['consent_text', 'store', 'status', 'remove_request', 'remove', 'status_after'])
        self.assertEqual(steps[1], ['store', 200, 'key_saved', 1, account])
        self.assertEqual(steps[2], ['status', 200, 'key_saved', 1])
        self.assertEqual(steps[4], ['remove', 200, 'removed'])
        self.assertEqual(steps[5], ['status_after', 200, 'removed'])
        uid = pwd.getpwnam('nobody').pw_uid
        lines = [line.split() for line in self.log.read_text().splitlines()]
        self.assertEqual([int(line[0]) for line in lines], [uid] * 5)
        self.assertEqual([line[1] for line in lines], ['consent_text', 'store', 'status', 'remove', 'status'])
        self.assertEqual([line[3] for line in lines], ['0', '1', '0', '0', '0'])
        self.assertEqual(lines[1][2], 'unix:0:k9-kontrola')
        for form in live.forms(key):
            self.assertNotIn(form, json.dumps(steps).encode())
            self.assertNotIn(form, self.log.read_bytes())

    def test_finish_remove_repeats_the_same_request(self):
        request = str(uuid.uuid4())
        steps = live.as_console(live.finish_remove, str(uuid.UUID(int=7)), request)
        self.assertEqual(steps, [['remove', 200, 'removed']])

    def test_child_failure_is_reported_without_raising(self):
        (live.BASE / 'k9_console.py').write_text('raise RuntimeError("broken")\n', encoding='utf-8')
        steps = live.as_console(live.console_actions, 'groq', 'groq_vault_api', value(), 'k9-kontrola-test')
        self.assertEqual(steps, [['error', 'RuntimeError']])


if __name__ == '__main__':
    unittest.main(verbosity=2)
