#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Focused tests of k9_ziva_skuska_kluca.py (R374) without a product. Root in a disposable container, python3 -I.

K9_ZIVA_SKRIPT names the script under test (default: the one next to this file): the same tests run against the base
revision show which of them fail there. K9_TEST_MARIADB names the socket of a disposable MariaDB for the lock and
read-only tests. K9_TEST_VYSLEDKY names a file for the outcome of every test as JSON. The check itself runs against a
fake database, fake systemd and fake console answers shaped as R4 gives them (Modes, Check), the forked console call
against a stub k9_console as another user (Console), the gap lock and the read-only snapshot against a real MariaDB
(Locks). Test names carry the R374 point they cover (n1-n8; x = the additional points of the review). Every key is a
fresh fictitious value; no assertion prints one (leaked() counts)."""
import base64
import contextlib
import hashlib
import importlib.util
import inspect
import io
import itertools
import json
import os
from pathlib import Path
import pwd
import resource
import secrets
import socket
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.parse
import uuid
import warnings
import zipfile

HERE = Path(__file__).resolve().parent
SCRIPT = Path(os.environ.get('K9_ZIVA_SKRIPT') or HERE / 'k9_ziva_skuska_kluca.py')
SPEC = importlib.util.spec_from_file_location('k9_ziva', SCRIPT)
live = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(live)
ROOT = os.geteuid() == 0
MAIN_OK = ROOT and sys.flags.isolated == 1
MARIADB = os.environ.get('K9_TEST_MARIADB')
ACCOUNT = str(uuid.UUID(int=7))
OTHER_A, OTHER_B = str(uuid.UUID(int=101)), str(uuid.UUID(int=102))
METHODS = {'methods': {'openai_vault_api': {'provider': 'codex'}, 'xai_vault_api': {'provider': 'grok'},
                       'groq_vault_api': {'provider': 'groq'}, 'mistral_vault_api': {'provider': 'mistral'}}}
STATE = {
    'readiness_selected': {('11', 'c-1')},
    'readiness_connection': {('c-1', '11', '21', '31', 'subscription', 'claude_app')},
    'app_client': {('31', 'signed_in', '21'), ('32', 'unknown', None)},
    'agent': {('11', '21'), ('12', None)},
    'k9_connection': set(),
    'k9_account': {(OTHER_A, 'key_saved', '1', '1', '1'), (OTHER_B, 'failed', '1', '1', '1')},
    'prve_vlakno': {('claude',), ('codex',)},
}

STUB = r'''
import ctypes
import json
import os
import resource
import socket
import uuid
STATE = {'removed': False}
ACCOUNT = str(uuid.UUID(int=7))


def note(**fields):
    with open(os.environ['K9_STUB_LOG'], 'a') as log:
        log.write(json.dumps(fields) + '\n')


def probe():
    try:
        os.fstat(int(os.environ.get('K9_STUB_SENTINEL', '-1')))
        sentinel = 1
    except OSError:
        sentinel = 0
    return {'uid': os.getuid(), 'euid': os.geteuid(), 'gid': os.getgid(), 'egid': os.getegid(),
            'groups': os.getgroups(), 'sentinel': sentinel, 'core': list(resource.getrlimit(resource.RLIMIT_CORE)),
            'dumpable': ctypes.CDLL(None).prctl(3, 0, 0, 0, 0)}


def handle(body, socket_path=None, actor=None):
    action = body.get('action')
    note(action=action, actor=actor, credential=int('credential' in body),
         **(probe() if action == 'consent_text' else {}))
    try:
        if action == 'consent_text':
            return 200, {'version': 'k9-pripojit-3', 'lang': 'sk', 'text': 't', 'sha256': '0' * 64}
        if action == 'store':
            key = body['credential']
            if os.environ.get('K9_STUB_LEAK'):
                print(key, flush=True)
                os.write(1, key.encode())
                os.write(2, key.encode())
            if os.environ.get('K9_STUB_BROKER'):
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
                    conn.connect(os.environ['K9_STUB_BROKER'])
                    conn.sendall(json.dumps({'action': 'store', 'credential': key}).encode() + b'\n')
                    assert json.loads(conn.makefile('rb').readline()) == {'ok': True}
            del key
            assert actor == 'unix:0:k9-kontrola'
            assert body['api_consent'] is True and body['consent_version'] == 'k9-pripojit-3'
            uuid.UUID(body['request_id'])
            return 200, {'account_id': ACCOUNT, 'state': 'key_saved', 'generation': 1}
        if action == 'status':
            if STATE['removed']:
                return 404, {'error': 'not_found'}
            return 200, {'state': 'key_saved', 'generation': 1}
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


def leaked(key, *blobs):
    """How many encodings of the key occur in the blobs (a count, so a failure never prints the value)."""
    return sum(1 for form in live.forms(key) for blob in blobs if form in blob)


@contextlib.contextmanager
def patched(target=None, **attrs):
    target = live if target is None else target
    missing = object()
    saved = {name: getattr(target, name, missing) for name in attrs}
    for name, item in attrs.items():
        setattr(target, name, item)
    try:
        yield
    finally:
        for name, old in saved.items():
            if old is missing:
                delattr(target, name)
            else:
                setattr(target, name, old)


@contextlib.contextmanager
def captured_fds():
    """Descriptors 1 and 2 of this process (and of a forked child that keeps them) into two files."""
    files = [tempfile.TemporaryFile(), tempfile.TemporaryFile()]
    sys.stdout.flush()
    sys.stderr.flush()
    saved = [os.dup(1), os.dup(2)]
    os.dup2(files[0].fileno(), 1)
    os.dup2(files[1].fileno(), 2)
    try:
        yield files
    finally:
        sys.stdout.flush()
        sys.stderr.flush()
        os.dup2(saved[0], 1)
        os.dup2(saved[1], 2)
        for fd in saved:
            os.close(fd)


def read_all(handle):
    handle.seek(0)
    return handle.read()


def make_release(root, top='r1/', tamper=None, extra=None, drop=None, duplicate=None, zip_manifest=None):
    """root/releases/r1 with SHA256SUMS, root/current -> it, and the archive root/r1.zip (variants for R374 point 8;
    the product's archive is flat, top='', a top directory is accepted too)."""
    files = {'k9_console.py': b"CONSENT = 'k9-pripojit-3'\n", 'k9-methods.json': json.dumps(METHODS).encode(),
             'units/redimo-nexus-k9.service': b'[Unit]\nDescription=k9\n'}
    current = root / 'releases' / 'r1'
    for name, data in files.items():
        (current / name).parent.mkdir(parents=True, exist_ok=True)
        (current / name).write_bytes(data)
    manifest = ''.join('%s  %s\n' % (hashlib.sha256(data).hexdigest(), name)
                       for name, data in sorted(files.items())).encode()
    (current / 'SHA256SUMS').write_bytes(manifest)
    (root / 'current').symlink_to(current, target_is_directory=True)
    archive = root / 'r1.zip'
    with zipfile.ZipFile(archive, 'w') as bundle:
        for name, data in sorted(files.items()):
            if name != drop:
                bundle.writestr(top + name, (tamper or {}).get(name, data))
        bundle.writestr(top + 'SHA256SUMS', zip_manifest if zip_manifest is not None else manifest)
        if extra:
            bundle.writestr(top + extra, b'extra')
        if duplicate:
            with warnings.catch_warnings():
                warnings.simplefilter('ignore')
                bundle.writestr(top + duplicate, files[duplicate])
    return root / 'current', archive


def r4_steps(account, remove_rid):
    return [['consent_text', 200], ['store', 200, 'key_saved', 1, account, None], ['status', 200, 'key_saved', 1, None],
            ['remove_request', remove_rid], ['remove', 200, 'removed', None], ['status_after', 404, None, 'not_found']]


def scenario(**changes):
    sc = {'member': 0, 'bind': 0, 'slot': 0, 'guard_rows': 0, 'linked': 0, 'requests': 2, 'final_state': 'removed',
          'store_happens': True, 'steps': r4_steps, 'after': None, 'stop_after': None, 'ops': {},
          'files_failed': {}, 'tables': [('nexus', 'a')], 'finish_row': None, 'record_check': False}
    sc.update(changes)
    return sc


def finish_argv(run_id, account, remove_rid):
    """--finish-remove as the revision under test takes it (0ee220d9: ACCOUNT_ID REQUEST_ID and no run record)."""
    return ['--finish-remove', run_id] if hasattr(live, 'Record') else ['--finish-remove', account, remove_rid]


class FakeCursor:
    def __init__(self, db, con, as_dict):
        self.db, self.con, self.as_dict, self.rows = db, con, as_dict, []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, args=()):
        text = ' '.join(sql.split())
        rows = list(self.db.answer(self.con, text, tuple(args or ())))
        if self.as_dict and rows:
            columns = [c.strip().split()[-1] for c in text[len('SELECT '):text.index(' FROM ')].split(',')]
            rows = [dict(zip(columns, row)) for row in rows]
        self.rows = rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return list(self.rows)

    def __iter__(self):
        return iter(self.rows)

    def close(self):
        pass


class FakeConnection:
    def __init__(self, db, cursorclass, serial):
        self.db, self.cursorclass, self.serial = db, cursorclass, serial

    def cursor(self, cursorclass=None):
        name = getattr(cursorclass or self.cursorclass, '__name__', '')
        return FakeCursor(self.db, self, name in ('DictCursor', 'SSDictCursor'))

    def rollback(self):
        self.db.events.append(('rollback', self.serial))

    def commit(self):
        self.db.events.append(('commit', self.serial))

    def close(self):
        self.db.events.append(('close', self.serial))


class FakeDB:
    """Answers the SQL of both revisions from a scenario: counts, identities, the slot lock, k9 requests."""

    def __init__(self, sc):
        self.sc = sc
        self.state = {name: set(rows) for name, rows in STATE.items()}
        self.events = []
        self.read_tables = []
        self.captured = {}
        self.serials = itertools.count(1)
        self.identity = {' '.join(sql.split()): name for name, sql in getattr(live, 'IDENTITY', {}).items()}

    def connect(self, cursorclass=None, autocommit=True):
        con = FakeConnection(self, cursorclass, next(self.serials))
        self.events.append(('connect', con.serial))
        return con

    def account_state(self, account):
        rows = [row for row in self.state['k9_account'] if row[0] == account]
        return rows[0][1] if rows else None

    def answer(self, con, s, args):
        sc, state = self.sc, self.state
        if s.startswith(('SET SESSION', 'START TRANSACTION')):
            self.events.append(('sql', con.serial, s))
            return []
        if 'LOCK IN SHARE MODE' in s:
            self.events.append(('lock', con.serial))
            return [(7,)] * sc['guard_rows']
        if s.startswith('SELECT id FROM provider'):
            return [(7,)]
        if 'identity_map' in s:
            return [(sc['bind'],)]
        if s.startswith('SELECT COUNT(*) FROM readiness_personal_slot'):
            return [(sc['slot'],)]
        if s.startswith('SELECT COUNT(*) FROM owner_thread'):
            return [(sc['member'],)]
        if s in self.identity:
            return sorted(state[self.identity[s]], key=str)
        if s == 'SELECT COUNT(*) FROM readiness_selected':
            return [(len(state['readiness_selected']),)]
        if s == 'SELECT COUNT(*) FROM readiness_connection':
            return [(len(state['readiness_connection']),)]
        if s.startswith('SELECT auth_state, COUNT(*) FROM app_client'):
            return self.grouped(state['app_client'], 1)
        if s == "SELECT COUNT(*) FROM k9_connection WHERE state='active'":
            return [(sum(1 for row in state['k9_connection'] if row[3] == 'active'),)]
        if s.startswith('SELECT state, COUNT(*) FROM k9_account'):
            return self.grouped(state['k9_account'], 1)
        if s == 'SELECT COUNT(*) FROM k9_connection WHERE account_id=%s':
            return [(sc['linked'],)]
        if s == 'SELECT COUNT(*) FROM k9_account WHERE account_id=%s AND access_granted_at IS NULL':
            return [(1,)]
        if s.startswith('SELECT COUNT(*) FROM k9_request WHERE request_id IN'):
            return [(sc['requests'],)]
        if s == 'SELECT provider, access_method, label FROM k9_account WHERE account_id=%s':
            c = self.captured
            return [(c.get('provider'), c.get('method'), c.get('label'))]
        if s == 'SELECT action, account_id FROM k9_request WHERE request_id=%s':
            if args[0] == self.captured.get('store_rid') and sc['store_happens']:
                return [('store', ACCOUNT)]
            if args[0] == self.captured.get('remove_rid') and self.account_state(ACCOUNT) == 'removed':
                return [('remove', ACCOUNT)]
            return []
        if s == 'SELECT state FROM k9_account WHERE account_id=%s':
            found_state = self.account_state(args[0])
            return [(found_state,)] if found_state else []
        if s.startswith('SELECT provider, access_method, label, generation, state FROM k9_account'):
            return [sc['finish_row']] if sc['finish_row'] else []
        if 'information_schema.tables' in s:
            self.events.append(('schemas', con.serial))
            return list(sc['tables'])
        if s.startswith('SELECT * FROM `'):
            name = s[len('SELECT * FROM '):].replace('`', '')
            self.read_tables.append(name)
            self.events.append(('read', con.serial, name))
            return [('x', b'y')]
        raise AssertionError('unexpected SQL ' + s[:80])

    @staticmethod
    def grouped(rows, column):
        out = {}
        for row in rows:
            out[row[column]] = out.get(row[column], 0) + 1
        return sorted(out.items())


class Harness:
    """main()/cli() of the script under test on a fake product: a real release with its archive, a fake database,
    systemd, logger and console, the sources answering clean unless the scenario says otherwise."""

    def __init__(self, root, sc, **release):
        self.root, self.sc = root, sc
        self.base, self.archive = make_release(root, **release)
        self.db = FakeDB(sc)
        self.out = io.StringIO()
        self.logger = []
        self.console = []
        (root / 'machine-id').write_text('f' * 32 + '\n')

    def run(self, argv, timeout=120):
        if argv[:2] == ['systemctl', 'show']:
            text = 'ActiveState=active\nSubState=running\nNRestarts=0\nMainPID=42\nActiveEnterTimestampMonotonic=1\n'
            return types.SimpleNamespace(stdout=text, returncode=0)
        if argv[:2] == ['systemctl', 'is-active']:
            return types.SimpleNamespace(stdout='active\n', returncode=0)
        if argv[:1] == ['logger']:
            self.logger.append(len(self.out.getvalue()))
            self.db.events.append(('logger',))
            return types.SimpleNamespace(stdout='', returncode=0)
        raise AssertionError('unexpected command ' + argv[0])

    def as_console(self, work, *args, on_step=None):
        self.db.events.append(('console',))
        self.console.append((work.__name__, args[:2] if work.__name__ == 'console_actions' else args))
        sc = self.sc
        if work.__name__ == 'console_actions':
            provider, method, _key, label = args[:4]
            store_rid = args[4] if len(args) > 4 else str(uuid.uuid4())
            remove_rid = args[5] if len(args) > 5 else str(uuid.uuid4())
            self.db.captured.update(provider=provider, method=method, label=label, store_rid=store_rid,
                                    remove_rid=remove_rid)
            if sc['record_check']:
                folder = self.root / 'runs'
                records = list(folder.glob('*.jsonl')) if folder.is_dir() else []
                lines = [json.loads(x) for x in records[0].read_text().splitlines()] if len(records) == 1 else []
                head = lines[0][1] if lines else {}
                sc['record_before'] = (head.get('store_rid'), head.get('remove_rid')) == (store_rid, remove_rid)
            steps = sc['steps'](ACCOUNT, remove_rid)
        else:
            steps = [['remove_request', args[1]], ['remove', 200, 'removed', None]]
            self.db.captured.update(store_rid=sc.get('finish_store_rid'))
        if sc['store_happens']:
            self.db.state['k9_account'] = {r for r in self.db.state['k9_account'] if r[0] != ACCOUNT}
            self.db.state['k9_account'].add((ACCOUNT, sc['final_state'], '1', '1', '1'))
        if sc['after']:
            sc['after'](self.db.state)
        done = []
        for step in steps:
            done.append(step)
            if on_step is not None:
                on_step(step)
            if sc['stop_after'] == step[0]:
                raise RuntimeError('parent stopped')
        return done

    def journal(self, groups, since=None, units=()):
        counts = {name: 0 for name in groups}
        counts['zaznamy'] = 3
        if 'pozitivna' in counts:
            counts['pozitivna'] = 1
        return True, counts

    def files(self, groups, roots, since, skip=()):
        counts = {name: 0 for name in groups}
        return 3, self.sc['files_failed'].get(tuple(roots), 0), counts

    def tables(self, groups):
        return {'schemy': 1, 'tabulky': 4, 'riadky': 9, 'chyby_citania': 0}, {'kluc': 0, 'negativna': 0, 'pozitivna': 1}

    def audit(self, groups, account):
        ops = {'zapis_ok': 1, 'zmazanie_ok': 1, 'chyby': 0, 'zapis_data': 1, 'znicenie': 1, 'zmazanie_metadata': 1,
               'citanie_metadata': 2, 'ine': 0, 'neplatne': 0}
        ops.update(self.sc['ops'])
        return {'kluc': 0, 'negativna': 0, 'pozitivna': 1}, ops

    def release(self, groups, archive):
        with zipfile.ZipFile(archive) as bundle:
            members = len([i for i in bundle.infolist() if not i.is_dir()])
        clean = {'kluc': 0, 'negativna': 0, 'pozitivna': 1}
        if hasattr(live, 'verify_release'):
            return (5, 0, dict(clean)), (members, dict(clean))
        return (5, 0, dict(clean)), (members, True, dict(clean))

    def main(self, argv):
        fake_pwd = types.SimpleNamespace(getpwnam=lambda name: types.SimpleNamespace(pw_uid=65534, pw_gid=65534))
        if hasattr(live, 'INFLIGHT'):
            live.INFLIGHT.clear()
        with patched(BASE=self.base, RUNS=self.root / 'runs', MACHINE_ID=self.root / 'machine-id',
                     database=self.db.connect, run=self.run, pwd=fake_pwd, as_console=self.as_console,
                     journal=self.journal, files=self.files, tables=self.tables, audit=self.audit,
                     release=self.release, no_dumps=lambda: None), \
                patched(time, sleep=lambda seconds: None), contextlib.redirect_stdout(self.out):
            entry = getattr(live, 'cli', None) or live.main
            try:
                return entry(argv)
            except SystemExit as exc:
                return ('exit', exc.code)

    def records(self):
        folder = self.root / 'runs'
        return {p.stem: [json.loads(x) for x in p.read_text().splitlines()] for p in folder.glob('*.jsonl')} \
            if folder.is_dir() else {}

    def release_id(self):
        return hashlib.sha256((self.base.resolve() / 'SHA256SUMS').read_bytes()).hexdigest()

    def check(self, *extra):
        return self.main(list(extra) + ['--provider', 'groq', '--zip', str(self.archive)])


def harness(test, sc=None, **release):
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    return Harness(Path(tmp.name), sc or scenario(), **release)


# ---- search, walk, output (base of zs2, kept) ----------------------------------------------------------------------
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

    def test_n6_file_swapped_for_a_symlink_is_not_read(self):
        """A file replaced by a symlink between its listing and its opening is an error, never the link's target.
        0ee220d9: open() follows the swapped symlink and reads the file outside the tree."""
        key = value().encode()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'root'
            root.mkdir()
            outside = Path(tmp) / 'outside.txt'
            outside.write_bytes(key)
            target = root / 'swap.txt'
            target.write_bytes(b'harmless content ' * 4)
            link = Path(tmp) / 'link'
            link.symlink_to(outside)
            swapped = []
            real_open, real_os_open = open, os.open

            def swap(path):
                if str(path).endswith('swap.txt') and not swapped:
                    os.replace(link, target)
                    swapped.append(1)

            def fake_open(path, *args, **kwargs):
                swap(path)
                return real_open(path, *args, **kwargs)

            def fake_os_open(path, flags, mode=0o777, *, dir_fd=None):
                swap(path)
                return real_os_open(path, flags, mode, dir_fd=dir_fd)
            with patched(live, open=fake_open), patched(os, open=fake_os_open):
                seen, failed, counts = live.files({'kluc': live.forms(key.decode())}, [str(root)], time.time() - 60)
        self.assertEqual(swapped, [1])
        self.assertEqual((counts['kluc'], failed), (0, 1))


class Output(unittest.TestCase):
    def test_numbers_ids_and_state_names_only(self):
        """Condition 2 of the architect (zs2): the output holds IDs, numbers and state names only."""
        self.assertEqual([live.safe(x) for x in (200, None, True, 'key_saved', ACCOUNT, 'Kľúč sk-abc', 'a b', b'x')],
                         [200, None, True, 'key_saved', ACCOUNT, 'iny', 'iny', 'iny'])


# ---- release and archive (n1, n8) ----------------------------------------------------------------------------------
class Release(unittest.TestCase):
    def listing(self, root):
        return sorted(str(p) for p in root.rglob('*'))

    def test_n1_release_and_archive_are_read_in_memory(self):
        """0ee220d9: Finder.bytes does not exist, an ordinary archive ends in AttributeError."""
        key = value()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base, archive = make_release(root)
            before = self.listing(root)
            groups = {'kluc': live.forms(key), 'negativna': live.forms(value()), 'pozitivna': [b'k9-pripojit-3']}
            with patched(BASE=base):
                (seen, failed, counts), zpart = live.release(groups, archive)
            self.assertEqual(self.listing(root), before)
        members, zcounts = zpart[0], zpart[-1]
        self.assertEqual((seen, failed, counts['pozitivna'], counts['kluc'], counts['negativna']), (4, 0, 1, 0, 0))
        self.assertEqual((members, zcounts['pozitivna'], zcounts['kluc'], zcounts['negativna']), (4, 1, 0, 0))

    def test_n8_archive_is_verified_member_by_member_without_extracting(self):
        """Every member's SHA-256 against the release's manifest, the names exactly the manifest's, nothing written.
        0ee220d9: no verification at all (one SHA256SUMS compared after the store)."""
        cases = {'same': {}, 'tamper': {'tamper': {'k9_console.py': b"CONSENT = 'k9-pripojit-4'\n"}},
                 'extra': {'extra': 'k9_extra.py'}, 'drop': {'drop': 'units/redimo-nexus-k9.service'},
                 'duplicate': {'duplicate': 'k9_console.py'}, 'manifest': {'zip_manifest': b'0' * 64 + b'  x\n'},
                 'flat': {'top': ''}, 'deep': {'top': 'a/b/'}}
        results = {}
        for name, variant in cases.items():
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                base, archive = make_release(root, **variant)
                before = self.listing(root)
                with patched(BASE=base):
                    results[name] = live.verify_release(archive)
                self.assertEqual(self.listing(root), before, name)
        self.assertTrue(results['same']['ok'])
        self.assertTrue(results['flat']['ok'])
        self.assertEqual((results['same']['clenov'], results['same']['zhodnych'], results['same']['vydanie_zhodnych']),
                         (4, 4, 3))
        for name in ('tamper', 'extra', 'drop', 'duplicate', 'manifest', 'deep'):
            self.assertFalse(results[name]['ok'], name)
        self.assertEqual(results['tamper']['nezhodnych'], 1)
        self.assertEqual(results['extra']['navyse'], 1)
        self.assertEqual(results['drop']['chybajucich'], 1)
        self.assertEqual(results['duplicate']['duplicitnych'], 1)
        self.assertEqual(results['manifest']['zhodny_manifest'], 0)


# ---- the vault audit (n3) ------------------------------------------------------------------------------------------
class Audit(unittest.TestCase):
    @staticmethod
    def entry(kind, op, path, error=None):
        item = {'time': '2026-12-09T08:30:00.000Z', 'type': kind, 'auth': {'token_type': 'service'},
                'request': {'id': str(uuid.uuid4()), 'operation': op, 'mount_point': 'nexus/', 'mount_type': 'kv',
                            'path': path}}
        if kind == 'response':
            item['response'] = {'mount_point': 'nexus/', 'mount_type': 'kv'}
        if error:
            item['error'] = error
        return json.dumps(item).encode() + b'\n'

    def lines(self, account, extra=b''):
        """One store and one remove as OpenBao 2.7.3 logs them for R4 (workshop, 8. 12. 2026): store = read metadata
        (404, no error) + create data; remove = read metadata + update destroy + delete metadata. Around them a token
        renewal and another account's write."""
        leaf = 'nxv-groq/groq/groq_vault_api/' + account
        calls = [('read', 'nexus/metadata/' + leaf), ('create', 'nexus/data/' + leaf), ('read', 'nexus/metadata/' + leaf),
                 ('update', 'nexus/destroy/' + leaf), ('delete', 'nexus/metadata/' + leaf)]
        out = self.entry('response', 'update', 'auth/token/renew-self')
        for op, path in calls:
            out += self.entry('request', op, path) + self.entry('response', op, path)
        out += self.entry('response', 'create', 'nexus/data/nxv-groq/groq/groq_vault_api/' + OTHER_A)
        return out + extra

    def audit(self, data, account):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'requests.audit'
            path.write_bytes(data)
            with patched(AUDIT=path):
                return live.audit({'kluc': [b'k' * 16], 'negativna': [b'n' * 16], 'pozitivna': [account.encode()]},
                                  account)

    def test_n3_vault_audit_of_the_test_account_gates_pass(self):
        """The test account's responses counted by path and operation: one data write, one destroy, one metadata
        delete, no error, nothing else; an error, another operation on its leaf or a broken line stops a PASS.
        0ee220d9: counts by operation only (any path), never required."""
        counts, ops = self.audit(self.lines(ACCOUNT), ACCOUNT)
        self.assertGreaterEqual(counts['pozitivna'], 1)
        names = ('zapis_data', 'znicenie', 'zmazanie_metadata', 'citanie_metadata', 'ine', 'chyby', 'neplatne')
        self.assertEqual({name: ops[name] for name in names},
                         {'zapis_data': 1, 'znicenie': 1, 'zmazanie_metadata': 1, 'citanie_metadata': 2, 'ine': 0,
                          'chyby': 0, 'neplatne': 0})
        self.assertTrue(live.audit_ok(ops))
        leaf = 'nexus/data/nxv-groq/groq/groq_vault_api/' + ACCOUNT
        for extra, name in ((self.entry('response', 'update', leaf, error='1 error occurred'), 'chyby'),
                            (self.entry('response', 'read', leaf), 'ine'),
                            (b'{"type": "response", "request": {"path": "' + ACCOUNT.encode() + b'"\n', 'neplatne')):
            _, ops = self.audit(self.lines(ACCOUNT, extra), ACCOUNT)
            self.assertEqual(ops[name], 1, name)
            self.assertFalse(live.audit_ok(ops), name)


# ---- modes (n2, n7, x) ---------------------------------------------------------------------------------------------
@unittest.skipUnless(MAIN_OK, 'main() runs as root under python3 -I only')
class Modes(unittest.TestCase):
    def test_n2_modes_exclude_each_other(self):
        """0ee220d9: --list and --sucho combine, --finish-remove wins over both."""
        h = harness(self)
        rid, z = str(uuid.uuid4()), str(h.archive)
        bad = [['--list', '--sucho'], ['--list', '--finish-remove', rid], ['--sucho', '--finish-remove', rid],
               ['--list', '--provider', 'groq'], ['--finish-remove', rid, '--provider', 'groq', '--zip', z],
               ['--finish-remove', ACCOUNT, rid], ['--finish-remove', 'nie-uuid'], ['--provider', 'groq'],
               ['--sucho', '--zip', z], ['--list', '--zip', z, '--finish-remove', rid, '--sucho']]
        for argv in bad:
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(h.main(argv), ('exit', 2), argv)
        self.assertEqual(h.console, [])
        self.assertEqual([e for e in h.db.events if e[0] in ('connect', 'logger')], [])

    def test_n2_finish_remove_needs_a_record_of_this_run(self):
        """0ee220d9: any two UUIDs are enough for a console remove."""
        h = harness(self)
        code = h.main(finish_argv(str(uuid.uuid4()), ACCOUNT, str(uuid.uuid4())))
        self.assertEqual(h.console, [])
        self.assertEqual(code, 2)
        self.assertIn('neexistuje', h.out.getvalue())

    def write_record(self, h, provider='groq', lines=()):
        run_id, store_rid, remove_rid = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
        folder = h.root / 'runs'
        folder.mkdir(mode=0o700)
        header = {'beh': run_id, 'cas': '2026-12-09T08:30:00Z', 'stroj': 'f' * 32, 'vydanie': h.release_id(),
                  'poskytovatel': provider, 'metoda': '%s_vault_api' % provider, 'stitok': 'k9-kontrola-t',
                  'store_rid': store_rid, 'remove_rid': remove_rid, 'nastroj_sha256': '0' * 64}
        text = [json.dumps(['zaciatok', header])] + [json.dumps(x) for x in lines]
        (folder / (run_id + '.jsonl')).write_text('\n'.join(text) + '\n')
        (folder / (run_id + '.jsonl')).chmod(0o600)
        h.sc['finish_store_rid'] = store_rid
        h.db.captured.update(store_rid=store_rid, remove_rid=remove_rid)
        return run_id, store_rid, remove_rid

    def test_n2_finish_remove_checks_the_record_against_the_database(self):
        """Only the prepared remove of the run's own account: another account in the database stops it, the recorded
        one is removed once and the run is closed. 0ee220d9: the remove goes out without any check."""
        stored = [['krok', ['store', 200, 'key_saved', 1, ACCOUNT, None]]]
        h = harness(self, scenario(finish_row=('mistral', 'mistral_vault_api', 'k9-kontrola-t', 1, 'key_saved')))
        h.db.state['k9_account'].add((ACCOUNT, 'key_saved', '1', '1', '1'))
        run_id, _, remove_rid = self.write_record(h, lines=stored)
        code = h.main(finish_argv(run_id, ACCOUNT, remove_rid))
        self.assertEqual(h.console, [])
        self.assertEqual(code, 2)
        self.assertIn('nezhoduje', h.out.getvalue())

        h = harness(self, scenario(finish_row=('groq', 'groq_vault_api', 'k9-kontrola-t', 1, 'key_saved')))
        h.db.state['k9_account'].add((ACCOUNT, 'key_saved', '1', '1', '1'))
        run_id, _, remove_rid = self.write_record(h, lines=stored)
        self.assertEqual(h.main(finish_argv(run_id, ACCOUNT, remove_rid)), 0, h.out.getvalue())
        self.assertEqual(h.console, [('finish_remove', (ACCOUNT, remove_rid))])
        lines = h.records()[run_id]
        self.assertEqual([x[0] for x in lines], ['zaciatok', 'krok', 'dokoncenie', 'krok', 'krok', 'vysledok'])
        self.assertEqual(lines[-1][1], {'kod': 0, 'stav_uctu': 'removed'})
        # A closed run (its result is not 4) is never finished again.
        self.assertEqual(h.main(finish_argv(run_id, ACCOUNT, remove_rid)), 2)
        self.assertEqual(len(h.console), 1)

    def test_n7_codex_grok_and_xai_stop_before_the_database(self):
        """0ee220d9: neither codex nor grok (xai_vault_api, a branch of its own in R4) is excluded."""
        h = harness(self)
        for provider in ('codex', 'grok', 'xai'):
            h.out = io.StringIO()
            self.assertEqual(h.main(['--provider', provider, '--zip', str(h.archive)]), 2, provider)
            self.assertIn('je vylucene', h.out.getvalue())
        # The method alone excludes too: xai_vault_api under another provider name.
        methods = dict(METHODS['methods'], xai_vault_api={'provider': 'xai2'})
        (h.base.resolve() / 'k9-methods.json').write_text(json.dumps({'methods': methods}))
        h.out = io.StringIO()
        self.assertEqual(h.main(['--provider', 'xai2', '--zip', str(h.archive)]), 2)
        self.assertIn('je vylucene', h.out.getvalue())
        self.assertEqual([e for e in h.db.events if e[0] == 'connect'], [])
        self.assertEqual(h.console, [])

    def test_x_list_exit_status_says_whether_a_provider_is_suitable(self):
        """0ee220d9: --list ends with 0 also when no provider is suitable, and never names the personal slot."""
        h = harness(self, scenario(member=1))
        self.assertEqual(h.main(['--list']), 2)
        self.assertIn('vhodnych=0', h.out.getvalue())
        h = harness(self, scenario(slot=1))
        self.assertEqual(h.main(['--list']), 2)
        h = harness(self)
        self.assertEqual(h.main(['--list']), 0)
        self.assertIn('poskytovatel groq metoda groq_vault_api vylucene=0', h.out.getvalue())
        self.assertIn('poskytovatel grok metoda xai_vault_api vylucene=1', h.out.getvalue())
        self.assertIn('vhodnych=2', h.out.getvalue())
        self.assertEqual(h.console, [])
        self.assertEqual(h.logger, [])


# ---- the check on a fake product (n3, n4, n5, n6, n8, x) ----------------------------------------------------------
@unittest.skipUnless(MAIN_OK, 'main() runs as root under python3 -I only')
class Check(unittest.TestCase):
    def test_clean_run_passes(self):
        """The harness is fair: the clean R4 answers pass on both revisions."""
        h = harness(self)
        self.assertEqual(h.check(), 0, h.out.getvalue())
        self.assertIn('VYSLEDOK PASS', h.out.getvalue())
        self.assertEqual(len(h.logger), 1)

    def test_n3_temp_read_error_is_not_pass(self):
        """0ee220d9: a read error under /run, /tmp or /var/tmp still counts as ok (line 498)."""
        h = harness(self, scenario(files_failed={tuple(live.SCRATCH): 1}))
        self.assertEqual(h.check(), 3, h.out.getvalue())

    def test_n3_audit_counts_gate_pass(self):
        """0ee220d9: the audit counts are printed, never required."""
        for ops in ({'zapis_ok': 0, 'zapis_data': 0}, {'zmazanie_ok': 0, 'znicenie': 0, 'zmazanie_metadata': 0},
                    {'chyby': 1}):
            h = harness(self, scenario(ops=ops))
            self.assertEqual(h.check(), 1, ops)

    def test_n3_status_answers_gate_pass(self):
        """0ee220d9: neither status answer is checked."""
        def failed_status(account, remove_rid):
            steps = r4_steps(account, remove_rid)
            steps[2] = ['status', 200, 'failed', 1, None]
            return steps

        def found_after(account, remove_rid):
            steps = r4_steps(account, remove_rid)
            steps[5] = ['status_after', 200, 'key_saved', None]
            return steps
        for steps in (failed_status, found_after):
            h = harness(self, scenario(steps=steps))
            self.assertEqual(h.check(), 1, steps.__name__)

    def test_n3_identities_gate_pass(self):
        """0ee220d9: equal counts pass although two other accounts swapped their states."""
        def swap(state):
            state['k9_account'] = {(OTHER_A, 'failed', '1', '1', '1'), (OTHER_B, 'key_saved', '1', '1', '1'),
                                   (ACCOUNT, 'removed', '1', '1', '1')}
        h = harness(self, scenario(after=swap))
        self.assertEqual(h.check(), 1, h.out.getvalue())
        self.assertIn('identita k9_account pred=2 po=3 zhodna=0', h.out.getvalue())

    def test_n4_record_before_the_store_survives_a_stop_after_it(self):
        """0ee220d9: no record; a stop after the store leaves neither the account nor the prepared remove."""
        h = harness(self, scenario(stop_after='store', final_state='key_saved', record_check=True))
        self.assertEqual(h.check(), 4, h.out.getvalue())
        self.assertTrue(h.sc.get('record_before'))
        (run_id, lines), = h.records().items()
        self.assertEqual([x[0] for x in lines], ['zaciatok', 'krok', 'krok'])
        self.assertEqual(lines[1][1], ['consent_text', 200])
        self.assertEqual(lines[2][1], ['store', 200, 'key_saved', 1, ACCOUNT, None])
        self.assertEqual(lines[0][1]['store_rid'], h.db.captured['store_rid'])
        self.assertEqual(lines[0][1]['remove_rid'], h.db.captured['remove_rid'])
        self.assertIn('--finish-remove ' + run_id, h.out.getvalue())
        mode = os.stat(h.root / 'runs' / (run_id + '.jsonl')).st_mode & 0o777
        self.assertEqual((mode, os.stat(h.root / 'runs').st_mode & 0o777), (0o600, 0o700))

    def test_n5_store_runs_under_the_slot_lock(self):
        """0ee220d9: nothing holds the personal slot between the check and the store."""
        h = harness(self)
        self.assertEqual(h.check(), 0, h.out.getvalue())
        events = h.db.events
        lock = next(i for i, e in enumerate(events) if e[0] == 'lock')
        guard = events[lock][1]
        console = next(i for i, e in enumerate(events) if e[0] == 'console')
        released = next(i for i, e in enumerate(events) if e[0] == 'rollback' and e[1] == guard)
        self.assertLess(lock, console)
        self.assertLess(console, released)
        self.assertIn(('sql', guard, 'SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ'), events[:lock])

    def test_n5_a_slot_that_appears_stops_before_any_write(self):
        """0ee220d9: a slot added after the check would be bound by the store."""
        h = harness(self, scenario(guard_rows=1))
        self.assertEqual(h.check(), 2, h.out.getvalue())
        self.assertEqual((h.logger, h.console, h.records()), ([], [], {}))

    def test_n8_archive_mismatch_stops_before_any_write(self):
        """0ee220d9: only one copy of SHA256SUMS is compared, after the store."""
        variants = ({'tamper': {'k9_console.py': b'CONSENT = 0\n'}}, {'extra': 'k9_extra.py'},
                    {'drop': 'k9_console.py'}, {'duplicate': 'k9_console.py'})
        for variant in variants:
            h = harness(self, **variant)
            self.assertEqual(h.check(), 2, variant)
            self.assertEqual((h.logger, h.console, h.records()), ([], [], {}), variant)
            self.assertEqual([e for e in h.db.events if e[0] in ('connect', 'lock')], [], variant)

    def test_x_sucho_declares_its_single_write_first(self):
        """0ee220d9: the journal marker of --sucho is not declared before it is written."""
        h = harness(self)
        self.assertEqual(h.check('--sucho'), 0, h.out.getvalue())
        self.assertEqual(len(h.logger), 1)
        self.assertIn('plan_zapisov logger=1 zaznam_behu=0 ucty_konzoly=0', h.out.getvalue()[:h.logger[0]])
        self.assertEqual((h.console, h.records()), ([], {}))
        self.assertIn('VYSLEDOK SUCHO PASS', h.out.getvalue())

    def test_n6_tables_reads_only_the_product_schemas_in_one_read_only_snapshot(self):
        """0ee220d9: every non-system schema, in separate autocommit reads."""
        db = FakeDB(scenario(tables=[('nexus', 'a'), ('other', 'b'), ('nexus_qa', 'c'), ('mysql', 'user')]))
        with patched(database=db.connect):
            counted, counts = live.tables({'kluc': [b'k' * 16], 'negativna': [b'n' * 16], 'pozitivna': [b'x']})
        self.assertEqual(db.read_tables, ['nexus.a', 'nexus_qa.c'])
        start = next(i for i, e in enumerate(db.events)
                     if e[0] == 'sql' and e[2] == 'START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY')
        reads = [i for i, e in enumerate(db.events) if e[0] in ('schemas', 'read')]
        self.assertTrue(all(i > start for i in reads))
        self.assertEqual({e[1] for e in db.events if e[0] in ('schemas', 'read')}, {db.events[start][1]})
        self.assertEqual((counted['schemy'], counted['tabulky'], counts['pozitivna']), (2, 2, 2))

    def test_x_unhandled_error_is_5_or_4_while_an_account_may_remain(self):
        """0ee220d9: every unhandled error ends with a traceback, as if nothing could remain."""
        def broken(argv=None):
            raise RuntimeError('x')
        with patched(main=broken, INFLIGHT={}), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(live.cli([]), 5)
        db = FakeDB(scenario(final_state='key_saved'))
        db.captured['store_rid'] = str(uuid.uuid4())
        db.state['k9_account'].add((ACCOUNT, 'key_saved', '1', '1', '1'))
        inflight = {'run': str(uuid.uuid4()), 'store_rid': db.captured['store_rid']}
        with patched(main=broken, database=db.connect, INFLIGHT=inflight), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(live.cli([]), 4)
        self.assertIn('--finish-remove ' + inflight['run'], out.getvalue())


# ---- the forked console call (n4, n8, x) ---------------------------------------------------------------------------
@unittest.skipUnless(ROOT, 'the forked console call drops to another user: root only')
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
        self.base = base
        saved = live.BASE, live.CONSOLE_USER
        live.BASE, live.CONSOLE_USER = base, 'nobody'

        def restore():
            live.BASE, live.CONSOLE_USER = saved
            for name in ('K9_STUB_LOG', 'K9_STUB_SENTINEL', 'K9_STUB_LEAK', 'K9_STUB_BROKER'):
                os.environ.pop(name, None)
        self.addCleanup(restore)
        os.environ['K9_STUB_LOG'] = str(self.log)

    def args(self, key):
        """console_actions arguments of the revision under test (0ee220d9 takes no request IDs)."""
        base = ('groq', 'groq_vault_api', key, 'k9-kontrola-test')
        extra = (str(uuid.uuid4()), str(uuid.uuid4()))
        return base + extra if len(inspect.signature(live.console_actions).parameters) == 6 else base

    def notes(self):
        return [json.loads(x) for x in self.log.read_text().splitlines()]

    def test_actions_run_as_the_console_user_and_return_no_value(self):
        key = value()
        steps = live.as_console(live.console_actions, *self.args(key))
        self.assertEqual([s[0] for s in steps],
                         ['consent_text', 'store', 'status', 'remove_request', 'remove', 'status_after'])
        self.assertEqual(steps[1][:5], ['store', 200, 'key_saved', 1, ACCOUNT])
        notes = self.notes()
        self.assertEqual([n['action'] for n in notes], ['consent_text', 'store', 'status', 'remove', 'status'])
        self.assertEqual([n['credential'] for n in notes], [0, 1, 0, 0, 0])
        self.assertEqual(notes[1]['actor'], 'unix:0:k9-kontrola')
        self.assertEqual(notes[0]['uid'], pwd.getpwnam('nobody').pw_uid)
        self.assertEqual(leaked(key, json.dumps(steps).encode(), self.log.read_bytes()), 0)

    def test_finish_remove_repeats_the_prepared_request(self):
        request = str(uuid.uuid4())
        steps = live.as_console(live.finish_remove, ACCOUNT, request)
        self.assertEqual(steps[-1][:3], ['remove', 200, 'removed'])
        self.assertEqual([n['action'] for n in self.notes()], ['remove'])

    def test_child_failure_is_reported_without_raising(self):
        (live.BASE / 'k9_console.py').write_text('raise RuntimeError("broken")\n', encoding='utf-8')
        steps = live.as_console(live.console_actions, *self.args(value()))
        self.assertEqual(steps, [['error', 'RuntimeError']])

    def test_n4_steps_stream_and_the_remove_still_runs_after_a_parent_stop(self):
        """Each step reaches the parent the moment it exists; a parent that stops after the store does not stop the
        child's remove. 0ee220d9: the steps come back only at the end (no on_step), nothing exists before."""
        seen = []

        def record(step):
            seen.append(step)
            if step[0] == 'store':
                raise RuntimeError('parent stopped')
        with self.assertRaises(RuntimeError):
            live.as_console(live.console_actions, *self.args(value()), on_step=record)
        self.assertEqual([s[0] for s in seen], ['consent_text', 'store'])
        self.assertEqual(seen[1][4], ACCOUNT)
        self.assertEqual([n['action'] for n in self.notes()], ['consent_text', 'store', 'status', 'remove', 'status'])

    def test_x_child_is_hardened(self):
        """0ee220d9: inherited descriptors stay open, core dumps stay allowed, stdout and stderr are the operator's."""
        sentinel = os.open(self.base / 'sentinel', os.O_RDONLY | os.O_CREAT, 0o600)
        os.environ['K9_STUB_SENTINEL'] = str(sentinel)
        os.environ['K9_STUB_LEAK'] = '1'
        soft, hard = resource.getrlimit(resource.RLIMIT_CORE)
        resource.setrlimit(resource.RLIMIT_CORE, (4096 if hard == resource.RLIM_INFINITY else min(4096, hard), hard))
        key = value()
        try:
            with captured_fds() as (out, err):
                live.as_console(live.console_actions, *self.args(key))
            streams = read_all(out) + read_all(err)
        finally:
            resource.setrlimit(resource.RLIMIT_CORE, (soft, hard))
            os.close(sentinel)
        probe = self.notes()[0]
        nobody = pwd.getpwnam('nobody')
        self.assertEqual((probe['uid'], probe['euid'], probe['gid'], probe['egid'], probe['groups']),
                         (nobody.pw_uid, nobody.pw_uid, nobody.pw_gid, nobody.pw_gid, []))
        self.assertEqual((probe['sentinel'], probe['core'], probe['dumpable']), (0, [0, 0], 0))
        self.assertEqual(leaked(key, streams), 0)

    def test_n8_value_reaches_the_broker_over_the_unix_socket_only(self):
        """The transfer the check exercises (R374 point 8): the stub console sends the value over a real Unix socket
        to a stub broker, which keeps its SHA-256 (its 'vault'); the steps, the parent's record and both streams hold
        none. 0ee220d9 makes the same transfer (no on_step there, so no record to compare)."""
        path = self.base / 'console.sock'
        vault = []
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(str(path))
        path.chmod(0o777)
        server.listen(1)

        def broker():
            conn, _ = server.accept()
            with conn:
                body = json.loads(conn.makefile('rb').readline())
                vault.append(hashlib.sha256(body.pop('credential').encode()).hexdigest())
                conn.sendall(b'{"ok": true}\n')
        thread = threading.Thread(target=broker, daemon=True)
        thread.start()
        os.environ['K9_STUB_BROKER'] = str(path)
        key = value()
        record = []
        streaming = 'on_step' in inspect.signature(live.as_console).parameters
        try:
            with captured_fds() as (out, err):
                steps = live.as_console(live.console_actions, *self.args(key),
                                        **({'on_step': record.append} if streaming else {}))
            streams = read_all(out) + read_all(err)
        finally:
            thread.join(10)
            server.close()
        self.assertEqual(vault, [hashlib.sha256(key.encode()).hexdigest()])
        if streaming:
            self.assertEqual(record, steps)
        self.assertEqual(leaked(key, json.dumps(steps).encode(), json.dumps(record).encode(), streams,
                                self.log.read_bytes()), 0)


# ---- a real MariaDB (n5, n6) ---------------------------------------------------------------------------------------
@unittest.skipUnless(MARIADB and ROOT, 'K9_TEST_MARIADB names a disposable MariaDB socket')
class Locks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import pymysql
        con = pymysql.connect(unix_socket=MARIADB, user='root', autocommit=True)
        with con.cursor() as cur:
            cur.execute('DROP DATABASE IF EXISTS nexus')
            cur.execute('CREATE DATABASE nexus')
            cur.execute('USE nexus')
            cur.execute("""CREATE TABLE provider (id BIGINT UNSIGNED PRIMARY KEY,
                           provider_key VARCHAR(40) CHARACTER SET ascii NOT NULL UNIQUE) ENGINE=InnoDB""")
            # As agent-readiness.sql: the provider's id is the primary key of the slot.
            cur.execute("""CREATE TABLE readiness_personal_slot (provider_id BIGINT UNSIGNED PRIMARY KEY,
                           agent_id BIGINT UNSIGNED NOT NULL UNIQUE, app_id BIGINT UNSIGNED NOT NULL UNIQUE)
                           ENGINE=InnoDB""")
            cur.execute("INSERT INTO provider VALUES (1,'claude'),(5,'groq'),(9,'mistral'),(12,'zz')")
            cur.execute('INSERT INTO readiness_personal_slot VALUES (1,101,201),(9,109,209)')
        con.close()

    def other(self):
        import pymysql
        con = pymysql.connect(unix_socket=MARIADB, user='root', database='nexus', autocommit=False)
        with con.cursor() as cur:
            cur.execute('SET SESSION innodb_lock_wait_timeout=1')
            cur.execute('START TRANSACTION')
        return con

    def test_n5_gap_lock_blocks_a_new_slot_and_no_lock_of_the_store(self):
        """The guard's shared gap lock makes an insert of the provider's slot wait (1205 after 1 s) and lets every
        locking read of the store's procedure through at once; released, the insert goes through."""
        import pymysql
        with patched(MARIADB=MARIADB):
            guard = live.Guard('groq')
        try:
            self.assertEqual(guard.slots, 0)
            con = self.other()
            with con.cursor() as cur:
                with self.assertRaises(pymysql.err.OperationalError) as caught:
                    cur.execute('INSERT INTO readiness_personal_slot VALUES (5,105,205)')
                self.assertEqual(caught.exception.args[0], 1205)
            con.rollback()
            with con.cursor() as cur:
                cur.execute('START TRANSACTION')
                started = time.monotonic()
                cur.execute("""SELECT p.id FROM provider p JOIN readiness_personal_slot ps ON ps.provider_id=p.id
                               WHERE BINARY p.provider_key=BINARY 'groq' FOR UPDATE""")
                cur.execute('SELECT * FROM readiness_personal_slot FOR UPDATE')
                cur.execute("SELECT * FROM provider WHERE provider_key='groq' FOR UPDATE")
                cur.execute('SELECT * FROM provider FOR UPDATE')
                self.assertLess(time.monotonic() - started, 0.9)
            con.rollback()
            con.close()
        finally:
            guard.release()
        con = self.other()
        with con.cursor() as cur:
            cur.execute('INSERT INTO readiness_personal_slot VALUES (5,105,205)')
        con.rollback()
        con.close()
        with patched(MARIADB=MARIADB):
            guard = live.Guard('claude')
        guard.release()
        self.assertEqual(guard.slots, 1)

    def test_n6_reads_are_one_read_only_snapshot(self):
        """reading(): one consistent snapshot (a row committed meanwhile is not seen) in which the server refuses
        any write (1792)."""
        import pymysql
        with patched(MARIADB=MARIADB):
            with live.reading() as con:
                with con.cursor() as cur:
                    cur.execute('SELECT COUNT(*) FROM provider')
                    first = cur.fetchone()[0]
                    other = self.other()
                    with other.cursor() as ocur:
                        ocur.execute("INSERT INTO provider VALUES (20,'nova')")
                    other.commit()
                    other.close()
                    cur.execute('SELECT COUNT(*) FROM provider')
                    self.assertEqual(cur.fetchone()[0], first)
                    with self.assertRaises(pymysql.err.MySQLError) as caught:
                        cur.execute("INSERT INTO provider VALUES (21,'x')")
                    self.assertEqual(caught.exception.args[0], 1792)
        con = self.other()
        with con.cursor() as cur:
            cur.execute('DELETE FROM provider WHERE id IN (20,21)')
        con.commit()
        con.close()

    def test_n6_tables_reads_only_the_product_schemas(self):
        """tables() on the server itself: the schema list goes in as a parameter, nexus and nexus_qa are read, a third
        schema is not (its marker counts 0)."""
        import pymysql
        admin = pymysql.connect(unix_socket=MARIADB, user='root', autocommit=True)
        try:
            with admin.cursor() as cur:
                for schema, mark in (('nexus_qa', 'k9-qa-znacka'), ('iny_k9', 'k9-iny-znacka')):
                    cur.execute('CREATE DATABASE `%s`' % schema)
                    cur.execute('CREATE TABLE `%s`.t (v VARCHAR(80)) ENGINE=InnoDB' % schema)
                    cur.execute('INSERT INTO `%s`.t VALUES (%%s)' % schema, (mark,))
            with patched(MARIADB=MARIADB):
                counted, counts = live.tables({'kluc': [b'k9-iny-znacka'], 'negativna': [b'n' * 16],
                                               'pozitivna': [b'k9-qa-znacka']})
        finally:
            with admin.cursor() as cur:
                cur.execute('DROP DATABASE IF EXISTS nexus_qa')
                cur.execute('DROP DATABASE IF EXISTS iny_k9')
            admin.close()
        self.assertEqual((counted['schemy'], counted['tabulky'], counted['chyby_citania']), (2, 3, 0))
        self.assertEqual((counts['pozitivna'], counts['kluc'], counts['negativna']), (1, 0, 0))


class Outcomes(unittest.TextTestResult):
    """The outcome of every test by its id, for the table of the wrapper."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.outcome = {}

    def addSuccess(self, test):
        super().addSuccess(test)
        self.outcome[test.id()] = 'ok'

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.outcome[test.id()] = 'FAIL'

    def addError(self, test, err):
        super().addError(test, err)
        self.outcome[test.id()] = 'ERROR'

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.outcome[test.id()] = 'skip'


def ids(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from ids(item)
        else:
            yield item.id()


if __name__ == '__main__':
    target = os.environ.get('K9_TEST_VYSLEDKY')
    if not target:
        unittest.main(verbosity=2)
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    names = list(ids(suite))  # before the run: a suite drops its tests once they have run
    result = unittest.TextTestRunner(verbosity=2, resultclass=Outcomes).run(suite)

    def short(name):
        return name[len('__main__.'):] if name.startswith('__main__.') else name
    table = {short(name): result.outcome.get(name, 'nespustene') for name in names}
    for name, kind in result.outcome.items():
        if name not in names:
            table[short(name)] = kind
    Path(target).write_text(json.dumps(table, indent=1, sort_keys=True) + '\n')
    sys.exit(0 if result.wasSuccessful() else 1)
