#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 live check with a fictitious key on an installed product. Root only; run it with python3 -I.

One synthetic key goes through the local console path (consent_text, store, status, remove, status), the same
k9_console.handle call that POST /api-key-account makes, for a provider that has no personal readiness slot: the
store's readiness_personal_transition then answers bound=0 and changes no personal binding. From the check of that
slot until the console actions have answered, the parent holds a shared gap lock on the primary key of
readiness_personal_slot at the provider's id: the owner's setup cannot add the slot meanwhile (its insert waits), and
the lock blocks no read and no lock of the store itself (R374 point 5). No verify, no probe, no provider contact.

Where the value goes, by design: the parent creates it in memory and hands it to the forked child (fork without
exec); the child, as nexus-console, sends it in the store body over the K9 console Unix socket to the broker, which
writes it to the product's own OpenBao. That transfer is what the check exercises (R374 point 8). The value is never
in arguments, the environment, a file, the pipe back to the parent, an SQL text, the run record or the output.

Before the first change (the journal marker) the archive of the active release is verified in memory: its
SHA256SUMS is byte-equal to the release's, its member names are exactly the names that manifest lists (plus
SHA256SUMS, under at most one top directory) and the SHA-256 of every member, streamed, is the manifest's; nothing is
extracted. After the console actions five sources are searched in this process for every encoding of the key: the
journal; the service journals with the vault audit and /var/log; the tables of the product's schemas (nexus,
nexus_qa; rows are read in one read-only consistent snapshot into the process, the value never reaches the server in
an SQL text) with the MariaDB files written during the run; the release directory with its archive; /run, /tmp and
/var/tmp. Each source has a positive control (a known non-secret marker, at least 1) and a negative control (a fresh
value that was never used, 0); a source that cannot be read completely is unverified. Files are opened below a
directory descriptor without following a symlink and must be the regular file that was listed.

Writes, declared before the first one: --sucho 1 journal marker; the check 1 journal marker, 1 run record
(/var/lib/redimo-nexus-k9-skuska/RUN_ID.jsonl, root 0600, written before the store and after every step) and the
console store and remove of one test account; --finish-remove the remove of the recorded account and its lines in
the record; --list nothing.

  python3 -I k9_ziva_skuska_kluca.py --list
  python3 -I k9_ziva_skuska_kluca.py --sucho --provider P --zip RELEASE.zip
  python3 -I k9_ziva_skuska_kluca.py --provider P --zip RELEASE.zip
  python3 -I k9_ziva_skuska_kluca.py --finish-remove RUN_ID

The modes exclude each other. --finish-remove takes only the record of an unfinished run of this machine and
release and repeats its prepared remove request only when the database shows that the run's store request made
exactly that account (provider, method, label, generation 1) and the account is not removed yet; anything else stops
without a call.

Providers (condition 1 of the architect, 8. 12. 2026; R374 point 7): codex, grok and xai and the method
xai_vault_api are excluded (grok/xai_vault_api binds through xai_k9_account_target, not the procedure); any other
provider needs exactly one method, an active worker socket, no membership in the owner's first thread and no personal
readiness slot. The output holds IDs, times, counts and state names of fixed enumerations only; a failure prints the
type of the error only. Nothing is ever repeated.

Exit status: 0 PASS (--list: at least one suitable provider), 1 FAIL, 2 STOP before any account change (--list: no
suitable provider), 3 unverified source, 4 a test account may remain (the remove did not finish or the outcome of the
store is unknown; this takes precedence over every other result; --finish-remove RUN_ID only on the architect's
decision), 5 internal error without a verdict and with nothing pending."""
import argparse
import base64
import contextlib
import ctypes
import datetime
import errno
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import resource
import secrets
import stat
import subprocess
import sys
import time
import urllib.parse
import uuid
import zipfile

BASE = Path('/opt/redimo-nexus/current')
AUDIT = Path('/var/lib/redimo-nexus-vault/requests.audit')
MARIADB = '/run/mysqld/mysqld.sock'
MARIADB_FILES = Path('/var/lib/mysql')
RUNS = Path('/var/lib/redimo-nexus-k9-skuska')
MACHINE_ID = Path('/etc/machine-id')
BROKER = 'redimo-nexus-k9.service'
SOCKETS = ('redimo-nexus-k9-console.socket', 'redimo-nexus-k9-readers.socket')
CONSOLE_USER = 'nexus-console'
ACTOR = 'unix:0:k9-kontrola'
# The product's own schemas (R4 foundation/foundation-mariadb.sql:8, foundation/qa-workspace.sql:4); no other schema
# of the server is read (R374 point 6).
SCHEMAS = ('nexus', 'nexus_qa')
SCRATCH = ('/run', '/tmp', '/var/tmp')
# Not read: journal files (read through journalctl), user sessions and systemd credentials (other secrets).
SKIP_SCRATCH = ('/run/log/journal', '/run/systemd/journal', '/run/user', '/run/credentials')
CHUNK = 1 << 20
SEPARATOR = b'\0\xff\0'
EXCLUDED = ('codex', 'grok', 'xai')
EXCLUDED_METHODS = ('xai_vault_api',)
STATE_NAME = re.compile(r'[a-z_]{1,32}')
UUID_TEXT = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
OPEN_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC | getattr(os, 'O_NOCTTY', 0)
PR_SET_DUMPABLE = 4
# The store request and the run of the check while the console may act: cli() reads it after an unhandled error to
# decide between 4 (a test account may remain) and 5.
INFLIGHT = {}


def safe(item):
    """What the output may hold: numbers, None, UUIDs and lower-case state names; any other text prints as 'iny'."""
    if item is None or isinstance(item, bool) or isinstance(item, int):
        return item
    if isinstance(item, str) and (STATE_NAME.fullmatch(item) or UUID_TEXT.fullmatch(item)):
        return item
    return 'iny'

# The exact SELECT of readiness_personal_transition (agent-readiness.sql) for a new connection, as a count: 0 means
# the procedure answers bound=0 and changes no personal binding.
WOULD_BIND = """SELECT COUNT(*) FROM owner_thread t
 JOIN person own ON own.id=t.owner_id AND own.person_key='foundation-owner' AND own.is_active=1
 JOIN provider p ON BINARY p.provider_key=BINARY %s JOIN readiness_personal_slot ps ON ps.provider_id=p.id
 JOIN owner_manager_identity identity_map ON identity_map.provider_id=p.id AND identity_map.agent_id=ps.agent_id
 JOIN agent a ON a.id=ps.agent_id AND a.owner_person_id=t.owner_id AND a.is_active=1
 WHERE t.thread_key='first' AND EXISTS (SELECT 1 FROM owner_console_thread_members m
 WHERE m.thread_id=t.id AND m.provider_key=p.provider_key)"""
MEMBER = """SELECT COUNT(*) FROM owner_thread t JOIN owner_console_thread_members m ON m.thread_id=t.id
 WHERE t.thread_key='first' AND BINARY m.provider_key=BINARY %s"""
SLOT = """SELECT COUNT(*) FROM readiness_personal_slot ps JOIN provider p ON p.id=ps.provider_id
 WHERE BINARY p.provider_key=BINARY %s"""
SNAPSHOT = {
    'readiness_selected': 'SELECT COUNT(*) FROM readiness_selected',
    'readiness_connection': 'SELECT COUNT(*) FROM readiness_connection',
    'app_client': 'SELECT auth_state, COUNT(*) FROM app_client GROUP BY auth_state ORDER BY auth_state',
    'k9_connection_active': "SELECT COUNT(*) FROM k9_connection WHERE state='active'",
    'k9_account': 'SELECT state, COUNT(*) FROM k9_account GROUP BY state ORDER BY state',
}
# Identities, not counts (R374): the bindings of the owner's first thread and every K9 account and connection, kept
# in this process only; the output gets the number of rows and whether they are the same.
IDENTITY = {
    'readiness_selected': 'SELECT agent_id, connection_id FROM readiness_selected',
    'readiness_connection': """SELECT connection_id, agent_id, seat_id, app_id, access_mode, access_method
                               FROM readiness_connection""",
    'app_client': 'SELECT id, auth_state, signed_in_seat_id FROM app_client',
    'agent': 'SELECT id, seat_id FROM agent',
    'k9_connection': 'SELECT connection_id, account_id, account_generation, state FROM k9_connection',
    'k9_account': 'SELECT account_id, state, generation, kv_version, access_granted_at IS NULL FROM k9_account',
    'prve_vlakno': """SELECT m.provider_key FROM owner_thread t JOIN owner_console_thread_members m ON m.thread_id=t.id
                      WHERE t.thread_key='first'""",
}


def say(*parts):
    print(' '.join(str(p) for p in parts), flush=True)


def stamp(epoch):
    return datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def run(argv, timeout=120):
    return subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)


def unit(name, *props):
    out = run(['systemctl', 'show', name, '-p', ','.join(props)]).stdout
    return dict(line.split('=', 1) for line in out.splitlines() if '=' in line)


def active(name):
    return run(['systemctl', 'is-active', name]).stdout.strip() == 'active'


def no_dumps():
    """No core dump of this process: it holds the value in memory (R374, child and parent)."""
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if ctypes.CDLL(None, use_errno=True).prctl(PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), 'prctl')


def database(cursorclass=None, autocommit=True):
    import pymysql
    return pymysql.connect(unix_socket=MARIADB, user='root', database='nexus', charset='utf8mb4',
                           connect_timeout=10, read_timeout=600, autocommit=autocommit,
                           cursorclass=cursorclass or pymysql.cursors.Cursor)


@contextlib.contextmanager
def reading(cursorclass=None):
    """One read-only transaction with a consistent snapshot: every SELECT of a phase sees one state and the server
    refuses any write in it (R374: an explicit read boundary for the root connection)."""
    con = database(cursorclass, autocommit=False)
    try:
        with con.cursor() as cur:
            cur.execute('SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ')
            cur.execute('START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY')
        yield con
    finally:
        try:
            con.rollback()
        finally:
            con.close()


def scalar(con, sql, args=()):
    with con.cursor() as cur:
        cur.execute(sql, args)
        return cur.fetchone()[0]


def snapshot(con):
    out = {}
    with con.cursor() as cur:
        for name, sql in SNAPSHOT.items():
            cur.execute(sql)
            rows = cur.fetchall()
            out[name] = rows[0][0] if len(rows) == 1 and len(rows[0]) == 1 else {safe(r[0]): r[1] for r in rows}
    return out


def identities(con):
    out = {}
    with con.cursor() as cur:
        for name, sql in IDENTITY.items():
            cur.execute(sql)
            out[name] = frozenset(tuple(None if v is None else str(v) for v in row) for row in cur.fetchall())
    return out


def accounts_as_expected(before, after, account):
    """k9_account after the check: the rows before plus exactly the test account, removed, generation 1, never
    granted access."""
    extra = {row for row in after if row[0] == account}
    if account is None or len(extra) != 1 or after - extra != before:
        return False
    row = next(iter(extra))
    return row[1] == 'removed' and row[2] == '1' and row[4] == '1'


class Guard:
    """The shared gap lock of R374 point 5 in a transaction of its own: the provider's id is read without a lock (the
    store's procedure takes that row FOR UPDATE), then readiness_personal_slot at that primary key LOCK IN SHARE MODE.
    With no row the lock is a gap lock: an insert of the provider's slot waits for it, a record or next-key lock of
    the procedure does not. slots is the number of slots found (the check needs 0)."""

    def __init__(self, provider):
        self.con = database(autocommit=False)
        with self.con.cursor() as cur:
            cur.execute('SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ')
            cur.execute('SET SESSION innodb_lock_wait_timeout=10')
            cur.execute('START TRANSACTION READ ONLY')
            cur.execute('SELECT id FROM provider WHERE BINARY provider_key=BINARY %s', (provider,))
            ids = cur.fetchall()
            self.slots = None
            if len(ids) == 1:
                cur.execute('SELECT provider_id FROM readiness_personal_slot WHERE provider_id=%s LOCK IN SHARE MODE',
                            (ids[0][0],))
                self.slots = len(cur.fetchall())

    def release(self):
        try:
            self.con.rollback()
        finally:
            self.con.close()


def read_file(path):
    with open_regular(path) as handle:
        return handle.read()


def open_regular(path, dir_fd=None, expect=None):
    """The regular file at path, opened without following a symlink at the moment of opening; with expect the
    descriptor must be the file (st_dev, st_ino) that was listed, else OSError."""
    fd = os.open(path, OPEN_FLAGS, dir_fd=dir_fd)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or (expect is not None and (st.st_dev, st.st_ino) != expect):
            raise OSError(errno.ESTALE, 'not the listed regular file')
        return os.fdopen(fd, 'rb')
    except BaseException:
        os.close(fd)
        raise


def methods():
    """provider -> method of the active release's k9-methods.json; a provider with more than one method maps to None
    (ambiguous, never chosen)."""
    table = json.loads(read_file(BASE / 'k9-methods.json').decode('utf-8'))['methods']
    out = {}
    for method, entry in sorted(table.items()):
        provider = entry['provider']
        out[provider] = None if provider in out else method
    return out


def excluded(provider, method):
    return provider in EXCLUDED or method is None or method in EXCLUDED_METHODS


def eligible(con, provider):
    socket = 'redimo-nexus-k9-worker@%s.socket' % provider
    try:
        pwd.getpwnam('nxv-' + provider)
        worker = active(socket)
    except KeyError:
        worker = False
    return {'worker': worker, 'member': scalar(con, MEMBER, (provider,)), 'slot': scalar(con, SLOT, (provider,)),
            'bind': scalar(con, WOULD_BIND, (provider,))}


def suitable(provider, method, found):
    return (not excluded(provider, method) and found['worker'] and found['member'] == 0 and found['slot'] == 0
            and found['bind'] == 0)


def forms(value):
    """The value and the encodings it could be logged in: JSON and URL escapes, hex, base64 at the three byte
    alignments (standard and URL alphabet) and UTF-16LE."""
    raw = value.encode('utf-8')
    out = {raw, json.dumps(value)[1:-1].encode(), urllib.parse.quote(value, safe='').encode(), raw.hex().encode(),
           raw.hex().upper().encode(), value.encode('utf-16-le')}
    for pad, start in ((0, 0), (1, 2), (2, 3)):
        core = base64.b64encode(b'\0' * pad + raw)[start:-4]
        out.update((core, core.translate(bytes.maketrans(b'+/', b'-_'))))
    return sorted(f for f in out if len(f) >= 16)


class Finder:
    """Counts occurrences of named pattern groups in byte streams without holding a whole source in memory."""

    def __init__(self, groups):
        self.groups = {name: [p for p in patterns] for name, patterns in groups.items()}
        self.keep = max(len(p) for patterns in self.groups.values() for p in patterns) - 1
        self.counts = {name: 0 for name in self.groups}

    def feed(self, read):
        tail = b''
        while True:
            block = read(CHUNK)
            if not block:
                return
            data = tail + block
            for name, patterns in self.groups.items():
                for pattern in patterns:
                    at = data.find(pattern)
                    while at >= 0:
                        if at + len(pattern) > len(tail):
                            self.counts[name] += 1
                        at = data.find(pattern, at + 1)
            tail = data[-self.keep:] if self.keep else b''

    def scan(self, data):
        """Counts in one self-contained block (database values joined by SEPARATOR, which no pattern contains)."""
        for name, patterns in self.groups.items():
            for pattern in patterns:
                self.counts[name] += data.count(pattern)


# ---- release and archive (R374 points 1 and 8) ----------------------------------------------------------------
def manifest_names(manifest):
    """{relative path: sha256} of a SHA256SUMS text ("<64 hex> <space or *><path>" per line)."""
    out = {}
    for line in manifest.decode('utf-8').splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r'([0-9a-f]{64}) [ *](.+)', line)
        if not match:
            raise ValueError('manifest line')
        name = match.group(2)
        name = name[2:] if name.startswith('./') else name
        if name in out or name.startswith('/') or '..' in name.split('/') or name == 'SHA256SUMS':
            raise ValueError('manifest name')
        out[name] = match.group(1)
    return out


def verify_release(archive):
    """Before any change: the archive's SHA256SUMS is byte-equal to the active release's, its member names (directory
    entries aside) are exactly the manifest's names plus SHA256SUMS under one common top directory or none, without a
    duplicate, and every member's SHA-256 (streamed in CHUNK blocks, nothing written) is the manifest's. The release
    directory is compared with the same manifest for the record (equal, different, missing, extra); only the archive
    decides. Returns a dict of counts with 'ok'."""
    out = {'ok': False, 'chyba': 0, 'clenov': 0, 'zhodnych': 0, 'nezhodnych': 0, 'chybajucich': 0, 'navyse': 0,
           'duplicitnych': 0, 'zhodny_manifest': 0, 'vydanie_zhodnych': 0, 'vydanie_inych': 0}
    try:
        root = BASE.resolve()
        manifest = read_file(root / 'SHA256SUMS')
        listed = manifest_names(manifest)
        with zipfile.ZipFile(open_regular(archive)) as bundle:
            members = [info for info in bundle.infolist() if not info.is_dir()]
            names = [info.filename for info in members]
            out['clenov'] = len(members)
            out['duplicitnych'] = len(names) - len(set(names))

            def wanted(top):
                return {top + name for name in listed} | {top + 'SHA256SUMS'}
            tops = sorted({name[:-len('SHA256SUMS')] for name in names if name.rsplit('/', 1)[-1] == 'SHA256SUMS'
                           and name.count('/') <= 1}, key=len)
            fits = [top for top in tops if wanted(top) == set(names)]
            if not tops:
                return out
            top = fits[0] if len(fits) == 1 else tops[0]
            expected = {top + name: digest for name, digest in listed.items()}
            expected[top + 'SHA256SUMS'] = hashlib.sha256(manifest).hexdigest()
            out['chybajucich'] = len(set(expected) - set(names))
            out['navyse'] = len(set(names) - set(expected))
            for info in members:
                if info.filename not in expected:
                    continue
                digest = hashlib.sha256()
                with bundle.open(info) as member:
                    for block in iter(lambda: member.read(CHUNK), b''):
                        digest.update(block)
                match = digest.hexdigest() == expected[info.filename]
                out['zhodnych' if match else 'nezhodnych'] += 1
                if info.filename == top + 'SHA256SUMS':
                    out['zhodny_manifest'] = int(match)
        for name, digest in listed.items():
            try:
                with open_regular(root / name) as handle:
                    found = hashlib.sha256()
                    for block in iter(lambda: handle.read(CHUNK), b''):
                        found.update(block)
                out['vydanie_zhodnych' if found.hexdigest() == digest else 'vydanie_inych'] += 1
            except OSError:
                out['vydanie_inych'] += 1
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, UnicodeDecodeError):
        out['chyba'] = 1
        return out
    out['ok'] = (len(fits) == 1 and out['duplicitnych'] == 0 and out['clenov'] == len(expected)
                 and out['zhodnych'] == len(expected) and out['nezhodnych'] == 0 and out['chybajucich'] == 0
                 and out['navyse'] == 0 and out['zhodny_manifest'] == 1)
    return out


def release(groups, archive):
    """The active release directory and its archive, read in memory (the archive was verified before)."""
    seen, failed, counts = files(groups, [str(BASE.resolve())], 0)
    zfinder = Finder(groups)
    members = 0
    with zipfile.ZipFile(open_regular(archive)) as bundle:
        for info in bundle.infolist():
            if info.is_dir():
                continue
            with bundle.open(info) as member:
                zfinder.feed(member.read)
            members += 1
    return (seen, failed, counts), (members, zfinder.counts)


# ---- the console (child) ----------------------------------------------------------------------------------------
def console_actions(provider, method, key, label, store_rid, remove_rid):
    """Runs in the forked child as nexus-console: the same k9_console.handle that POST /api-key-account calls. Yields
    each step (codes, states, IDs, error codes) the moment it exists."""
    sys.path.insert(0, str(BASE))
    import k9_console
    code, answer = k9_console.handle({'action': 'consent_text'}, actor=None)
    yield ['consent_text', code]
    if code != 200:
        return
    store = {'action': 'store', 'provider': provider, 'access_method': method, 'label': label, 'credential': key,
             'request_id': store_rid, 'api_consent': True, 'consent_version': answer['version'],
             'consent_lang': answer['lang'], 'consent_sha256': answer['sha256']}
    del key
    code, answer = k9_console.handle(store, actor=ACTOR)
    del store
    yield ['store', code, answer.get('state'), answer.get('generation'), answer.get('account_id'), answer.get('error')]
    if code != 200:
        return
    account = answer['account_id']
    code, answer = k9_console.handle({'action': 'status', 'account_id': account})
    yield ['status', code, answer.get('state'), answer.get('generation'), answer.get('error')]
    yield ['remove_request', remove_rid]
    code, answer = k9_console.handle({'action': 'remove', 'account_id': account, 'expected_generation': 1,
                                      'request_id': remove_rid, 'confirm': True})
    yield ['remove', code, answer.get('state'), answer.get('error')]
    code, answer = k9_console.handle({'action': 'status', 'account_id': account})
    yield ['status_after', code, answer.get('state'), answer.get('error')]


def finish_remove(account, request):
    sys.path.insert(0, str(BASE))
    import k9_console
    yield ['remove_request', request]
    code, answer = k9_console.handle({'action': 'remove', 'account_id': account, 'expected_generation': 1,
                                      'request_id': request, 'confirm': True})
    yield ['remove', code, answer.get('state'), answer.get('error')]


def harden(user, keep):
    """In the child: stdin, stdout and stderr to /dev/null, every other inherited descriptor but keep closed, the
    console user's IDs (never 0), no core dump (R374: privileges, descriptors, crash dumps)."""
    null = os.open('/dev/null', os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(null, fd)
    os.closerange(3, keep)
    os.closerange(keep + 1, max(keep + 2, os.sysconf('SC_OPEN_MAX')))
    os.setgroups([])
    os.setgid(user.pw_gid)
    os.setuid(user.pw_uid)
    ids = (os.getuid(), os.geteuid(), os.getgid(), os.getegid())
    if 0 in ids or ids != (user.pw_uid,) * 2 + (user.pw_gid,) * 2 or os.getgroups():
        raise PermissionError('ids')
    no_dumps()


def send(fd, step):
    data = (json.dumps(step, separators=(',', ':')) + '\n').encode()
    while data:
        data = data[os.write(fd, data):]


def as_console(work, *args, on_step=None):
    """Forks; the child hardens itself (harden) and runs work, sending each step as one JSON line over a pipe the
    moment it exists; on_step(step) runs in the parent for every step before the next is read (the run record). A
    child whose parent stopped reading finishes its steps all the same (a remove is never skipped). Returns the
    steps; a child that ends without its closing line adds ['error', <type or no_answer>]."""
    user = pwd.getpwnam(CONSOLE_USER)
    if user.pw_uid == 0 or user.pw_gid == 0:
        return [['error', 'console_user_root']]
    read_end, write_end = os.pipe()
    sys.stdout.flush()
    sys.stderr.flush()
    child = os.fork()
    if child == 0:
        status = 0
        alive = True
        try:
            os.close(read_end)
            harden(user, write_end)
            for step in work(*args):
                if alive:
                    try:
                        send(write_end, step)
                    except OSError:
                        alive = False
            if alive:
                send(write_end, ['koniec'])
        except BaseException as exc:
            status = 1
            with contextlib.suppress(BaseException):
                send(write_end, ['error', type(exc).__name__])
        finally:
            os._exit(status)
    os.close(write_end)
    steps = []
    ended = False
    try:
        with os.fdopen(read_end, 'rb') as pipe:
            for line in pipe:
                try:
                    step = json.loads(line)
                except ValueError:
                    steps.append(['error', 'invalid_line'])
                    break
                if step == ['koniec']:
                    ended = True
                    continue
                steps.append(step)
                if on_step is not None:
                    on_step(step)
    finally:
        os.waitpid(child, 0)
    if not ended and not (steps and steps[-1][0] == 'error'):
        steps.append(['error', 'no_answer'])
    return steps


# ---- the run record (R374 points 2 and 4) -----------------------------------------------------------------------
class Record:
    """RUNS/RUN_ID.jsonl, root 0600 in a root 0700 directory: the header before the store, every step the moment the
    parent reads it, the result. Each line is written and fsynced on its own, so a stop right after the store leaves
    the store request, the prepared remove request and (once its answer came) the account. Never a value."""

    def __init__(self, fd):
        self.fd = fd

    @staticmethod
    def directory():
        with contextlib.suppress(FileExistsError):
            os.mkdir(RUNS, 0o700)
            parent = os.open(RUNS.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(parent)
            finally:
                os.close(parent)
        st = os.lstat(RUNS)
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o077:
            raise PermissionError('record directory')

    @classmethod
    def create(cls, run_id, header):
        cls.directory()
        fd = os.open(RUNS / (run_id + '.jsonl'),
                     os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        record = cls(fd)
        record.write(['zaciatok', header])
        folder = os.open(RUNS, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)
        return record

    @classmethod
    def append(cls, run_id):
        cls.directory()
        return cls(os.open(RUNS / (run_id + '.jsonl'), os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC))

    def write(self, item):
        send(self.fd, item)
        os.fsync(self.fd)

    def step(self, step):
        self.write(['krok', step])

    def close(self):
        os.close(self.fd)


def read_record(run_id):
    """The lines of a run record; a last line cut by a stop is left out."""
    lines = []
    for raw in read_file(RUNS / (run_id + '.jsonl')).split(b'\n'):
        if not raw:
            continue
        try:
            lines.append(json.loads(raw))
        except ValueError:
            continue
    return lines


def machine():
    return read_file(MACHINE_ID).decode('ascii').strip()


def release_id():
    """The identity of the active release as the product's installers compute it: the SHA-256 of its SHA256SUMS."""
    return hashlib.sha256(read_file(BASE.resolve() / 'SHA256SUMS')).hexdigest()


def store_outcome(store_rid):
    """What the database holds for the run's store request: ('nevykonane', None) no request; ('removed', account);
    ('zostava', account) the account in any other state, storing included; ('nezname', account) unreadable or
    inconsistent."""
    import pymysql
    account = None
    try:
        with reading() as con:
            with con.cursor() as cur:
                cur.execute('SELECT action, account_id FROM k9_request WHERE request_id=%s', (store_rid,))
                rows = cur.fetchall()
                if not rows:
                    return 'nevykonane', None
                account = rows[0][1]
                if rows[0][0] != 'store' or account is None:
                    return 'nezname', account
                cur.execute('SELECT state FROM k9_account WHERE account_id=%s', (account,))
                rows = cur.fetchall()
        if not rows:
            return 'nezname', account
        return ('removed' if rows[0][0] == 'removed' else 'zostava'), account
    except (pymysql.MySQLError, OSError):
        return 'nezname', account


# ---- the sources --------------------------------------------------------------------------------------------------
def journal(groups, since=None, units=()):
    """journalctl export (decompressed fields) streamed into this process; since None = the current boot."""
    argv = ['journalctl', '-o', 'export', '--no-pager', '-q']
    argv += ['-b'] if since is None else ['--since', '@%d' % int(since)]
    for name in units:
        argv += ['-u', name]
    finder = Finder(dict(groups, zaznamy=[b'__CURSOR=']))
    with subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        finder.feed(proc.stdout.read)
    return proc.returncode == 0, finder.counts


def skipped(path, skip):
    return any(path == s or path.startswith(s + '/') for s in skip)


def files(groups, roots, since, skip=()):
    """Regular files changed since `since` under the roots, walked with directory descriptors (os.fwalk, symlinks
    neither followed nor read) and opened relative to them with open_regular; skipped trees are not entered; a file
    that is not the one listed, or cannot be read, is an error."""
    finder = Finder(groups)
    seen = failed = 0

    def error(_):
        nonlocal failed
        failed += 1
    for root in roots:
        for top, dirs, names, dir_fd in os.fwalk(root, onerror=error, follow_symlinks=False):
            dirs[:] = [d for d in dirs if not skipped(os.path.join(top, d), skip)]
            for name in names:
                try:
                    st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
                    if not stat.S_ISREG(st.st_mode) or st.st_mtime < since:
                        continue
                    with open_regular(name, dir_fd, (st.st_dev, st.st_ino)) as handle:
                        finder.feed(handle.read)
                    seen += 1
                except FileNotFoundError:
                    continue
                except OSError:
                    failed += 1
    return seen, failed, finder.counts


def tables(groups):
    """Every base table of the product's schemas, in one read-only consistent snapshot, rows streamed."""
    import pymysql
    finder = Finder(groups)
    counted = {'schemy': 0, 'tabulky': 0, 'riadky': 0, 'chyby_citania': 0}
    with reading(pymysql.cursors.SSCursor) as con:
        with con.cursor(pymysql.cursors.Cursor) as cur:
            cur.execute("""SELECT table_schema, table_name FROM information_schema.tables
                           WHERE table_type='BASE TABLE' AND table_schema IN %s ORDER BY table_schema, table_name""",
                        (SCHEMAS,))
            names = [(s, t) for s, t in cur.fetchall() if s in SCHEMAS]
        counted['schemy'] = len({s for s, _ in names})
        for schema, table in names:
            try:
                block = bytearray()
                with con.cursor() as cur:
                    cur.execute('SELECT * FROM `%s`.`%s`' % (schema.replace('`', '``'), table.replace('`', '``')))
                    for row in cur:
                        counted['riadky'] += 1
                        for value in row:
                            if isinstance(value, str):
                                block += value.encode('utf-8', 'surrogatepass') + SEPARATOR
                            elif isinstance(value, (bytes, bytearray)):
                                block += bytes(value) + SEPARATOR
                        if len(block) >= CHUNK:
                            finder.scan(bytes(block))
                            block.clear()
                finder.scan(bytes(block))
                counted['tabulky'] += 1
            except pymysql.MySQLError:
                counted['chyby_citania'] += 1
                break
    return counted, finder.counts


def audit(groups, account):
    """The vault audit searched for the value; with an account, its responses counted by path and operation (R4
    k9_vault: store = read metadata + create data; remove = read metadata + update destroy + delete metadata; a 404
    carries no error in OpenBao 2.7.3, every error does)."""
    finder = Finder(groups)
    ops = {'zapis_data': 0, 'znicenie': 0, 'zmazanie_metadata': 0, 'citanie_metadata': 0, 'ine': 0, 'chyby': 0,
           'neplatne': 0}
    with open_regular(AUDIT) as handle:
        finder.feed(handle.read)
    if account is None:
        return finder.counts, ops
    marker = account.encode()
    with open_regular(AUDIT) as handle:
        for line in handle:
            if marker not in line:
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                ops['neplatne'] += 1
                continue
            if entry.get('type') != 'response':
                continue
            request = entry.get('request') or {}
            path, operation = str(request.get('path') or ''), request.get('operation')
            if not path.endswith('/' + account):
                continue
            if entry.get('error'):
                ops['chyby'] += 1
            elif path.startswith('nexus/data/') and operation in ('create', 'update'):
                ops['zapis_data'] += 1
            elif path.startswith('nexus/destroy/') and operation == 'update':
                ops['znicenie'] += 1
            elif path.startswith('nexus/metadata/') and operation == 'delete':
                ops['zmazanie_metadata'] += 1
            elif path.startswith('nexus/metadata/') and operation == 'read':
                ops['citanie_metadata'] += 1
            else:
                ops['ine'] += 1
    return finder.counts, ops


def audit_ok(ops):
    return (ops['zapis_data'] == 1 and ops['znicenie'] == 1 and ops['zmazanie_metadata'] == 1 and ops['chyby'] == 0
            and ops['ine'] == 0 and ops['neplatne'] == 0)


def verdict(name, readable, counts, positive='pozitivna', extra=''):
    ok = readable and counts.get(positive, 0) >= 1
    say('zdroj', name, 'citatelny=%d' % int(readable), '%s=%d' % (positive, counts.get(positive, 0)),
        'negativna=%d' % counts['negativna'], 'kluc=%d' % counts['kluc'], extra)
    return ('ok' if ok else 'neoverene'), counts['kluc'] + counts['negativna']


def expected_steps(steps, store_rid, remove_rid, account):
    """Every console answer as R4 gives it for an unbound test account (R374: both status results, the account of
    the store request, the prepared remove)."""
    done = {step[0]: step for step in steps}
    return (len(steps) == 6 and done.get('consent_text') == ['consent_text', 200]
            and done.get('store') == ['store', 200, 'key_saved', 1, account, None]
            and done.get('status') == ['status', 200, 'key_saved', 1, None]
            and done.get('remove_request') == ['remove_request', remove_rid]
            and done.get('remove') == ['remove', 200, 'removed', None]
            and done.get('status_after') == ['status_after', 404, None, 'not_found'] and account is not None)


# ---- modes --------------------------------------------------------------------------------------------------------
def parse(argv):
    parser = argparse.ArgumentParser(prog='k9_ziva_skuska_kluca.py')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--list', action='store_true')
    mode.add_argument('--sucho', action='store_true')
    mode.add_argument('--finish-remove', metavar='RUN_ID')
    parser.add_argument('--provider')
    parser.add_argument('--zip', type=Path)
    args = parser.parse_args(argv)
    if args.list or args.finish_remove is not None:
        if args.provider is not None or args.zip is not None:
            parser.error('--list and --finish-remove take nothing else')
        if args.finish_remove is not None and not UUID_TEXT.fullmatch(args.finish_remove):
            parser.error('RUN_ID is a run UUID')
    elif args.provider is None or args.zip is None:
        parser.error('the check and --sucho need --provider and --zip')
    return args


def listing(table):
    found = 0
    with reading() as con:
        for provider, method in sorted(table.items()):
            row = eligible(con, provider)
            good = suitable(provider, method, row)
            found += int(good)
            say('poskytovatel', provider, 'metoda', safe(method), 'vylucene=%d' % int(excluded(provider, method)),
                'soket_pracovnika=%d' % int(row['worker']), 'clen_prveho_vlakna=%d' % row['member'],
                'osobny_slot=%d' % row['slot'], 'vazba_by_vznikla=%d' % row['bind'],
                'vhodny=%s' % ('ano' if good else 'nie'))
        say('stav', json.dumps(snapshot(con), sort_keys=True))
    say('zaver vhodnych=%d kod=%d metoda_overenia=bez_osobneho_slotu_zamok_medzery (len citanie, nie povolenie)'
        % (found, 0 if found else 2))
    return 0 if found else 2


def close_record(run_id, code, state):
    record = Record.append(run_id)
    try:
        record.write(['vysledok', {'kod': code, 'stav_uctu': state}])
    finally:
        record.close()


def finish(run_id):
    """--finish-remove RUN_ID: only the prepared remove of this run's own account (R374 point 2)."""
    import pymysql
    try:
        lines = read_record(run_id)
    except FileNotFoundError:
        say('STOP zaznam behu', run_id, 'neexistuje, nic sa nevolalo')
        return 2
    except OSError:
        say('STOP zaznam behu necitatelny, nic sa nevolalo')
        return 2
    header = lines[0][1] if lines and lines[0][0] == 'zaciatok' and isinstance(lines[0][1], dict) else {}
    results = [line[1] for line in lines if line[0] == 'vysledok']
    keys = ('beh', 'stroj', 'vydanie', 'poskytovatel', 'metoda', 'stitok', 'store_rid', 'remove_rid')
    if not all(isinstance(header.get(k), str) for k in keys) or header['beh'] != run_id:
        say('STOP zaznam behu bez platnej hlavicky, nic sa nevolalo')
        return 2
    if header['stroj'] != machine() or header['vydanie'] != release_id():
        say('STOP zaznam behu je z ineho stroja alebo vydania, nic sa nevolalo')
        return 2
    if results and results[-1].get('kod') != 4:
        say('STOP beh', run_id, 'nema nedokoncene odobratie, nic sa nevolalo')
        return 2
    stored = [line[1] for line in lines if line[0] == 'krok' and line[1][:1] == ['store']]
    with reading(pymysql.cursors.DictCursor) as con:
        with con.cursor() as cur:
            cur.execute('SELECT action, account_id FROM k9_request WHERE request_id=%s', (header['store_rid'],))
            store = cur.fetchone()
            if store is None:
                close_record(run_id, 0, 'nevykonane')
                say('dokoncenie beh', run_id, 'store sa nevykonal, nie je co odobrat')
                return 0
            account = store['account_id']
            cur.execute("""SELECT provider, access_method, label, generation, state FROM k9_account
                           WHERE account_id=%s""", (account,))
            row = cur.fetchone()
            cur.execute('SELECT action, account_id FROM k9_request WHERE request_id=%s', (header['remove_rid'],))
            removal = cur.fetchone()
    same = (store['action'] == 'store' and row is not None and row['provider'] == header['poskytovatel']
            and row['access_method'] == header['metoda'] and row['label'] == header['stitok']
            and int(row['generation']) == 1 and all(s[4] in (None, account) for s in stored)
            and (removal is None or (removal['action'] == 'remove' and removal['account_id'] == account)))
    if not same:
        say('STOP zaznam behu sa nezhoduje s databazou, nic sa nevolalo')
        return 2
    if row['state'] == 'removed':
        close_record(run_id, 0, 'removed')
        say('dokoncenie beh', run_id, 'ucet', account, 'uz je odstraneny')
        return 0
    if row['state'] not in ('key_saved', 'ready', 'failed'):
        say('STOP ucet', account, 'stav', safe(row['state']), '(storing odstrani broker sam po 1 h), nic sa nevolalo')
        return 2
    record = Record.append(run_id)
    try:
        record.write(['dokoncenie', {'cas': stamp(time.time())}])
        steps = as_console(finish_remove, account, header['remove_rid'], on_step=record.step)
        for step in steps:
            say('akcia', *(safe(x) for x in step))
        state, _ = store_outcome(header['store_rid'])
        code = 0 if state == 'removed' else 4
        record.write(['vysledok', {'kod': code, 'stav_uctu': state}])
    finally:
        record.close()
    say('VYSLEDOK DOKONCENIE', 'OK' if code == 0 else 'NEDOKONCENE', 'ucet', account)
    return code


def check(args, table):
    provider = args.provider
    method = table.get(provider)
    if provider in EXCLUDED or (provider in table and excluded(provider, method)):
        say('STOP poskytovatel', safe(provider), 'je vylucene (podmienka 1 architekta, R374 bod 7), nic sa neulozilo')
        return 2
    if provider not in table or not args.zip.is_file():
        say('STOP chyba --provider z k9-methods.json alebo --zip s archivom aktivneho vydania')
        return 2
    start = time.time()
    run_id = str(uuid.uuid4())
    store_rid, remove_rid = str(uuid.uuid4()), str(uuid.uuid4())
    label = 'k9-kontrola-' + time.strftime('%Y%m%dT%H%M%SZ', time.gmtime(start))
    say('K9-ZIVA-SKUSKA start', stamp(start), 'beh', run_id, 'poskytovatel', provider, 'metoda', method,
        'rezim', 'sucho' if args.sucho else 'ostry')
    say('plan_zapisov logger=1 zaznam_behu=%d ucty_konzoly=%d' % ((0, 0) if args.sucho else (1, 1)))

    integrity = verify_release(args.zip)
    say('zip', ' '.join('%s=%d' % (k, int(v)) for k, v in integrity.items()))
    if not integrity['ok']:
        say('STOP archiv sa nezhoduje s vydanim, nic sa nezapisalo')
        return 2

    broker = unit(BROKER, 'ActiveState', 'SubState', 'NRestarts', 'MainPID', 'ActiveEnterTimestampMonotonic')
    sockets = {name: active(name) for name in SOCKETS}
    with reading() as con:
        found = eligible(con, provider)
        before = identities(con)
    say('predpoklad broker', safe(broker.get('ActiveState')), safe(broker.get('SubState')),
        'NRestarts=%s' % safe(broker.get('NRestarts')), 'sokety_active=%d/%d' % (sum(sockets.values()), len(sockets)),
        'soket_pracovnika=%d' % int(found['worker']), 'clen_prveho_vlakna=%d' % found['member'],
        'osobny_slot=%d' % found['slot'], 'vazba_by_vznikla=%d' % found['bind'])
    if (broker.get('ActiveState') != 'active' or broker.get('SubState') != 'running' or broker.get('NRestarts') != '0'
            or not all(sockets.values()) or not suitable(provider, method, found)):
        say('STOP predpoklad nesplneny, nic sa nezapisalo')
        return 2

    no_dumps()
    key = 'sk-' + secrets.token_urlsafe(36)
    unused = 'sk-' + secrets.token_urlsafe(36)
    marker = 'k9kontrola-' + secrets.token_hex(16)
    guard = Guard(provider)
    try:
        say('ochrana zamok_medzery osobny_slot=%s' % safe(guard.slots))
        if guard.slots != 0:
            say('STOP poskytovatel ma osobny slot alebo neexistuje, nic sa nezapisalo')
            return 2
        if not args.sucho:
            record = Record.create(run_id, {
                'beh': run_id, 'cas': stamp(start), 'stroj': machine(), 'vydanie': release_id(),
                'poskytovatel': provider, 'metoda': method, 'stitok': label, 'store_rid': store_rid,
                'remove_rid': remove_rid, 'nastroj_sha256': hashlib.sha256(read_file(Path(__file__))).hexdigest()})
            say('zaznam_behu', run_id, 'store', store_rid, 'remove', remove_rid)
        logged = run(['logger', '-t', 'k9-kontrola', '--', marker]).returncode == 0
        if args.sucho:
            steps = []
            say('akcia sucho: konzola sa nevola, nic sa neuklada')
        else:
            INFLIGHT.update(run=run_id, store_rid=store_rid)
            steps = as_console(console_actions, provider, method, key, label, store_rid, remove_rid,
                               on_step=record.step)
    finally:
        guard.release()
    for step in steps:
        say('akcia', *(safe(x) for x in step))
    time.sleep(2)

    secret_forms, unused_forms = forms(key), forms(unused)
    del key, unused
    if args.sucho:
        state, account = 'nevykonane', None
    else:
        state, account = store_outcome(store_rid)
        say('ucet_podla_databazy', safe(account), 'stav', state)
        if state not in ('removed', 'nevykonane'):
            say('STOP odobratie nedobehlo alebo vysledok store je neznamy: --finish-remove', run_id)
    groups = {'kluc': secret_forms, 'negativna': unused_forms}
    results = []
    readable, counts = journal(dict(groups, pozitivna=[marker.encode()]), start - 60)
    results.append(verdict('a_journal', readable and logged, counts))

    units = [BROKER, 'redimo-nexus-k9-worker@%s.service' % provider, 'redimo-nexus-k9-lease-files.service',
             'redimo-nexus.service', 'redimo-nexus-vault.service']
    since = start - 60
    readable, counts = journal(groups, None, units)
    results.append(verdict('b_jednotky', readable, counts, positive='zaznamy'))
    audit_marker = account.encode() if account else b'auth/token/renew-self'
    ops = None
    try:
        counts, ops = audit(dict(groups, pozitivna=[audit_marker]), account)
        results.append(verdict('b_audit_trezoru', True, counts, extra=' '.join('%s=%d' % kv for kv in ops.items())))
    except OSError:
        results.append(verdict('b_audit_trezoru', False, {'kluc': 0, 'negativna': 0}))
    seen, failed, counts = files(dict(groups, pozitivna=[marker.encode()]), ['/var/log'], since, ['/var/log/journal'])
    say('zdroj b_var_log subory=%d chyby_citania=%d pozitivna=%d negativna=%d kluc=%d (pozitivna len so syslogom)'
        % (seen, failed, counts['pozitivna'], counts['negativna'], counts['kluc']))
    results.append(('ok' if failed == 0 else 'neoverene', counts['kluc'] + counts['negativna']))

    counted, counts = tables(dict(groups, pozitivna=[label.encode() if account else b'foundation-owner']))
    results.append(verdict('c_db', counted['chyby_citania'] == 0 and counted['schemy'] >= 1, counts,
                           extra=' '.join('%s=%d' % kv for kv in counted.items())))
    seen, failed, counts = files(groups, [str(MARIADB_FILES)], since)
    say('zdroj c_subory_mariadb subory=%d chyby_citania=%d negativna=%d kluc=%d'
        % (seen, failed, counts['negativna'], counts['kluc']))
    results.append(('ok' if failed == 0 else 'neoverene', counts['kluc'] + counts['negativna']))

    known = [b'k9-pripojit-3']
    (seen, failed, counts), (members, zcounts) = release(dict(groups, pozitivna=known), args.zip)
    results.append(verdict('d_vydanie', failed == 0 and seen > 0, counts, extra='subory=%d chyby_citania=%d'
                           % (seen, failed)))
    results.append(verdict('d_zip', members == integrity['clenov'] and members > 0, zcounts,
                           extra='clenov=%d' % members))
    seen, failed, counts = files(groups, SCRATCH, since, SKIP_SCRATCH)
    say('zdroj e_docasne subory=%d chyby_citania=%d negativna=%d kluc=%d'
        % (seen, failed, counts['negativna'], counts['kluc']))
    results.append(('ok' if failed == 0 else 'neoverene', counts['kluc'] + counts['negativna']))

    with reading() as con:
        after = identities(con)
        linked = scalar(con, 'SELECT COUNT(*) FROM k9_connection WHERE account_id=%s', (account,)) if account else 0
        requests = scalar(con, """SELECT COUNT(*) FROM k9_request WHERE request_id IN (%s,%s) AND account_id<=>%s
                                  AND phase='done'""", (store_rid, remove_rid, account)) if account else 0
        row = None
        if account:
            with con.cursor() as cur:
                cur.execute('SELECT provider, access_method, label FROM k9_account WHERE account_id=%s', (account,))
                row = cur.fetchone()
    same = {name: (accounts_as_expected(before[name], after[name], account) if name == 'k9_account' and account
                   else after[name] == before[name]) for name in IDENTITY}
    for name in IDENTITY:
        say('identita', name, 'pred=%d po=%d zhodna=%d' % (len(before[name]), len(after[name]), int(same[name])))
    found_any = any(found for _, found in results)
    unverified = any(state_ != 'ok' for state_, _ in results)
    say('koniec', stamp(time.time()))
    if args.sucho:
        if found_any or not all(same.values()):
            say('VYSLEDOK SUCHO FAIL')
            return 1
        if unverified:
            say('VYSLEDOK SUCHO NEOVERENE')
            return 3
        say('VYSLEDOK SUCHO PASS')
        return 0
    code = result_code(state, steps, store_rid, remove_rid, account, ops, same, linked, requests, row,
                       (provider, method, label), found_any, unverified)
    record.write(['vysledok', {'kod': code, 'stav_uctu': state}])
    record.close()
    INFLIGHT.clear()
    say('VYSLEDOK', {0: 'PASS', 1: 'FAIL', 3: 'NEOVERENE', 4: 'NEDOKONCENE'}[code])
    return code


def result_code(state, steps, store_rid, remove_rid, account, ops, same, linked, requests, row, expected_row,
                found_any, unverified):
    """4 before everything while a test account may remain; FAIL for any unexpected answer, audit count, identity,
    binding or occurrence of the value; 3 for an unverified source; else PASS (R374 point 3)."""
    if state not in ('removed', 'nevykonane'):
        return 4
    good = (state == 'removed' and expected_steps(steps, store_rid, remove_rid, account) and ops is not None
            and audit_ok(ops) and all(same.values()) and linked == 0 and requests == 2
            and row is not None and tuple(row) == expected_row)
    if found_any or not good:
        return 1
    return 3 if unverified else 0


def main(argv=None):
    args = parse(argv)
    if os.geteuid() != 0 or sys.flags.isolated != 1:
        say('STOP spusti ako root cez python3 -I')
        return 2
    if args.finish_remove is not None:
        return finish(args.finish_remove)
    table = methods()
    if args.list:
        return listing(table)
    return check(args, table)


def cli(argv=None):
    """No traceback (an error text could carry a row or a log line); 4 while a test account may remain, else 5."""
    try:
        return main(argv)
    except SystemExit:
        raise
    except BaseException as exc:
        say('VYSLEDOK CHYBA', type(exc).__name__, '(nic sa neopakuje)')
        if INFLIGHT.get('store_rid'):
            state, _ = store_outcome(INFLIGHT['store_rid'])
            if state not in ('removed', 'nevykonane'):
                say('STOP skusobny ucet moze ostat: --finish-remove', INFLIGHT['run'])
                return 4
        return 5


if __name__ == '__main__':
    sys.exit(cli())
