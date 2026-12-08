#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 live check with a fictitious key on an installed product. Root only; run it with python3 -I.

One synthetic key goes through the local console path (consent_text, store, status, remove), the same call that
POST /api-key-account makes, for a provider that cannot bind the owner's personal slot: the store then never replaces
a personal connection (readiness_personal_transition returns bound=0). No verify, no probe, no provider contact.
Then four sources are searched for the key in this process: the journal; the service journals with the vault audit
and /var/log; every database table outside the vault (rows are read into the process, the value never reaches the
server in an SQL text) with the MariaDB files written during the run; the active release directory with the archive
of that release, read in memory (nothing is extracted, so no copy of the release is left in /run). Each source also
has a positive control (a known non-secret marker, at least 1) and a negative control (a fresh value that was never
used, 0). A source that cannot be read is unverified.

The value exists only in this process and in the child it forks: never in arguments, the environment, a file, a
pipe, an SQL text or the journal. The output holds IDs, times, counts and state names of fixed enumerations only: no
row, log line or message is printed, and a failure prints the type of the error only. Nothing is ever repeated.

Providers (condition 1 of the architect, 8. 12. 2026): Codex and Grok are excluded, as they join the owner's first
thread after the owner's sign-in; any other provider needs an active worker socket and no membership in that thread.

  python3 -I k9_ziva_skuska_kluca.py --list                                  # read only
  python3 -I k9_ziva_skuska_kluca.py --provider P --zip RELEASE.zip --sucho   # rehearsal: stores nothing
  python3 -I k9_ziva_skuska_kluca.py --provider P --zip RELEASE.zip           # the check
  python3 -I k9_ziva_skuska_kluca.py --finish-remove ACCOUNT_ID REQUEST_ID

The rehearsal (--sucho) runs every precondition, search and control without the console actions: the key is a second
fresh value that was never used, and the positive controls are markers that exist without a test account (the broker's
token renewals in the vault audit, the foundation owner in the database).

Exit status: 0 PASS (or --list), 1 FAIL, 2 STOP before anything was stored, 3 unverified source, 4 the remove did not
finish (--finish-remove with the printed IDs, only on the architect's decision: it repeats the same request)."""
import argparse
import base64
import datetime
import json
import os
from pathlib import Path
import pwd
import re
import secrets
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
BROKER = 'redimo-nexus-k9.service'
SOCKETS = ('redimo-nexus-k9-console.socket', 'redimo-nexus-k9-readers.socket')
CONSOLE_USER = 'nexus-console'
ACTOR = 'unix:0:k9-kontrola'
SYSTEM_SCHEMAS = {'information_schema', 'performance_schema', 'mysql', 'sys'}
SCRATCH = ('/run', '/tmp', '/var/tmp')
# Not read: journal files (read through journalctl), user sessions and systemd credentials (other secrets).
SKIP_SCRATCH = ('/run/log/journal', '/run/systemd/journal', '/run/user', '/run/credentials')
CHUNK = 1 << 20
SEPARATOR = b'\0\xff\0'
EXCLUDED = ('codex', 'grok')
STATE_NAME = re.compile(r'[a-z_]{1,32}')
UUID_TEXT = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')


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
SNAPSHOT = {
    'readiness_selected': 'SELECT COUNT(*) FROM readiness_selected',
    'readiness_connection': 'SELECT COUNT(*) FROM readiness_connection',
    'app_client': 'SELECT auth_state, COUNT(*) FROM app_client GROUP BY auth_state ORDER BY auth_state',
    'k9_connection_active': "SELECT COUNT(*) FROM k9_connection WHERE state='active'",
    'k9_account': 'SELECT state, COUNT(*) FROM k9_account GROUP BY state ORDER BY state',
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


def database(cursorclass=None):
    import pymysql
    return pymysql.connect(unix_socket=MARIADB, user='root', database='nexus', charset='utf8mb4',
                           connect_timeout=10, read_timeout=600, autocommit=True,
                           cursorclass=cursorclass or pymysql.cursors.Cursor)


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


def methods():
    table = json.loads((BASE / 'k9-methods.json').read_text(encoding='utf-8'))['methods']
    return {entry['provider']: method for method, entry in sorted(table.items())}


def eligible(con, provider):
    socket = 'redimo-nexus-k9-worker@%s.socket' % provider
    try:
        pwd.getpwnam('nxv-' + provider)
        worker = active(socket)
    except KeyError:
        worker = False
    return worker, scalar(con, MEMBER, (provider,)), scalar(con, WOULD_BIND, (provider,))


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


def console_actions(provider, method, key, label):
    """Runs in the forked child as nexus-console: the same k9_console.handle that POST /api-key-account calls."""
    sys.path.insert(0, str(BASE))
    import k9_console
    steps = []
    code, answer = k9_console.handle({'action': 'consent_text'}, actor=None)
    steps.append(['consent_text', code])
    if code != 200:
        return steps
    store = {'action': 'store', 'provider': provider, 'access_method': method, 'label': label, 'credential': key,
             'request_id': str(uuid.uuid4()), 'api_consent': True, 'consent_version': answer['version'],
             'consent_lang': answer['lang'], 'consent_sha256': answer['sha256']}
    code, answer = k9_console.handle(store, actor=ACTOR)
    del key, store
    steps.append(['store', code, answer.get('state'), answer.get('generation'), answer.get('account_id')])
    if code != 200:
        return steps
    account = answer['account_id']
    code, answer = k9_console.handle({'action': 'status', 'account_id': account})
    steps.append(['status', code, answer.get('state'), answer.get('generation')])
    remove = str(uuid.uuid4())
    steps.append(['remove_request', remove])
    code, answer = k9_console.handle({'action': 'remove', 'account_id': account, 'expected_generation': 1,
                                      'request_id': remove, 'confirm': True})
    steps.append(['remove', code, answer.get('state')])
    code, answer = k9_console.handle({'action': 'status', 'account_id': account})
    steps.append(['status_after', code, answer.get('state')])
    return steps


def finish_remove(account, request):
    sys.path.insert(0, str(BASE))
    import k9_console
    code, answer = k9_console.handle({'action': 'remove', 'account_id': account, 'expected_generation': 1,
                                      'request_id': request, 'confirm': True})
    return [['remove', code, answer.get('state')]]


def as_console(work, *args):
    """Forks; the child drops to nexus-console and returns the steps (codes, states, IDs) over a pipe."""
    user = pwd.getpwnam(CONSOLE_USER)
    read_end, write_end = os.pipe()
    sys.stdout.flush()
    sys.stderr.flush()
    child = os.fork()
    if child == 0:
        status = 0
        try:
            os.close(read_end)
            os.setgroups([])
            os.setgid(user.pw_gid)
            os.setuid(user.pw_uid)
            payload = json.dumps(work(*args)).encode()
        except BaseException as exc:
            payload = json.dumps([['error', type(exc).__name__]]).encode()
            status = 1
        try:
            os.write(write_end, payload)
        finally:
            os._exit(status)
    os.close(write_end)
    chunks = []
    while True:
        chunk = os.read(read_end, 65536)
        if not chunk:
            break
        chunks.append(chunk)
    os.close(read_end)
    os.waitpid(child, 0)
    return json.loads(b''.join(chunks).decode() or '[["error","no_answer"]]')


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


def files(groups, roots, since, skip=()):
    """Regular files changed since `since` under the roots; skipped trees are not entered; errors are counted."""
    finder = Finder(groups)
    seen = failed = 0

    def error(_):
        nonlocal failed
        failed += 1
    for root in roots:
        for top, dirs, names in os.walk(root, onerror=error):
            dirs[:] = [d for d in dirs if not any(os.path.join(top, d) == s or os.path.join(top, d).startswith(s + '/')
                                                  for s in skip) and not os.path.islink(os.path.join(top, d))]
            for name in names:
                path = os.path.join(top, name)
                try:
                    st = os.lstat(path)
                    if not os.path.isfile(path) or os.path.islink(path) or st.st_mtime < since:
                        continue
                    with open(path, 'rb') as handle:
                        finder.feed(handle.read)
                    seen += 1
                except FileNotFoundError:
                    continue
                except OSError:
                    failed += 1
    return seen, failed, finder.counts


def tables(groups):
    import pymysql
    finder = Finder(groups)
    counted = {'schemy': 0, 'tabulky': 0, 'riadky': 0, 'chyby_citania': 0}
    con = database()
    with con.cursor() as cur:
        cur.execute("""SELECT table_schema, table_name FROM information_schema.tables
                       WHERE table_type='BASE TABLE' ORDER BY table_schema, table_name""")
        names = [(s, t) for s, t in cur.fetchall() if s not in SYSTEM_SCHEMAS]
    con.close()
    counted['schemy'] = len({s for s, _ in names})
    stream = database(pymysql.cursors.SSCursor)
    for schema, table in names:
        try:
            block = bytearray()
            with stream.cursor() as cur:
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
            stream.close()
            stream = database(pymysql.cursors.SSCursor)
    stream.close()
    return counted, finder.counts


def audit(groups, account):
    finder = Finder(groups)
    ops = {'zapis_ok': 0, 'zmazanie_ok': 0, 'chyby': 0}
    with open(AUDIT, 'rb') as handle:
        finder.feed(handle.read)
    if account is None:
        return finder.counts, ops
    marker = account.encode()
    with open(AUDIT, 'rb') as handle:
        for line in handle:
            if marker not in line:
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if entry.get('type') != 'response':
                continue
            if entry.get('error'):
                ops['chyby'] += 1
            elif entry.get('request', {}).get('operation') in ('create', 'update'):
                ops['zapis_ok'] += 1
            elif entry.get('request', {}).get('operation') == 'delete':
                ops['zmazanie_ok'] += 1
    return finder.counts, ops


def release(groups, archive):
    """The active release directory and the archive of the same release (compared by SHA256SUMS), read in memory."""
    finder = Finder(groups)
    root = BASE.resolve()
    seen = failed = 0
    for path in sorted(root.rglob('*')):
        try:
            if path.is_file() and not path.is_symlink():
                with open(path, 'rb') as handle:
                    finder.feed(handle.read)
                seen += 1
        except OSError:
            failed += 1
    zfinder = Finder(groups)
    members = 0
    same = False
    manifest = (root / 'SHA256SUMS').read_bytes()
    with zipfile.ZipFile(archive) as bundle:
        for info in bundle.infolist():
            if info.is_dir():
                continue
            data = bundle.read(info)
            if info.filename.rsplit('/', 1)[-1] == 'SHA256SUMS' and data == manifest:
                same = True
            zfinder.scan(data)
            members += 1
    return (seen, failed, finder.counts), (members, same, zfinder.counts)


def verdict(name, readable, counts, positive='pozitivna', extra=''):
    ok = readable and counts.get(positive, 0) >= 1
    say('zdroj', name, 'citatelny=%d' % int(readable), '%s=%d' % (positive, counts.get(positive, 0)),
        'negativna=%d' % counts['negativna'], 'kluc=%d' % counts['kluc'], extra)
    return ('ok' if ok else 'neoverene'), counts['kluc'] + counts['negativna']


def main(argv=None):
    parser = argparse.ArgumentParser(prog='k9_ziva_skuska_kluca.py')
    parser.add_argument('--list', action='store_true')
    parser.add_argument('--provider')
    parser.add_argument('--zip', type=Path)
    parser.add_argument('--sucho', action='store_true')
    parser.add_argument('--finish-remove', nargs=2, metavar=('ACCOUNT_ID', 'REQUEST_ID'))
    args = parser.parse_args(argv)
    if os.geteuid() != 0 or sys.flags.isolated != 1:
        say('STOP spusti ako root cez python3 -I')
        return 2
    if args.finish_remove:
        account, request = (str(uuid.UUID(x)) for x in args.finish_remove)
        steps = as_console(finish_remove, account, request)
        say('akcia', *(safe(x) for x in steps[0]))
        return 0 if steps[0][1] == 200 and steps[0][2] == 'removed' else 4
    table = methods()
    if args.provider in EXCLUDED:
        say('STOP poskytovatel', args.provider, 'je vylucene (podmienka 1 architekta), nic sa neulozilo')
        return 2
    con = database()
    if args.list:
        for provider, method in sorted(table.items()):
            worker, member, bind = eligible(con, provider)
            excluded = provider in EXCLUDED
            say('poskytovatel', provider, 'metoda', method, 'vylucene=%d' % int(excluded),
                'soket_pracovnika=%d' % int(worker), 'clen_prveho_vlakna=%d' % member, 'vazba_by_vznikla=%d' % bind,
                'vhodny=%s' % ('ano' if worker and member == 0 and bind == 0 and not excluded else 'nie'))
        say('stav', json.dumps(snapshot(con), sort_keys=True))
        return 0
    if not args.provider or args.provider not in table or not args.zip or not args.zip.is_file():
        say('STOP chyba --provider z k9-methods.json alebo --zip s archivom aktivneho vydania')
        return 2
    provider, method = args.provider, table[args.provider]
    start = time.time()
    say('K9-ZIVA-SKUSKA start', stamp(start), 'poskytovatel', provider, 'metoda', method,
        'rezim', 'sucho' if args.sucho else 'ostry')

    broker = unit(BROKER, 'ActiveState', 'SubState', 'NRestarts', 'MainPID', 'ActiveEnterTimestampMonotonic')
    sockets = {name: active(name) for name in SOCKETS}
    worker, member, bind = eligible(con, provider)
    say('predpoklad broker', broker.get('ActiveState'), broker.get('SubState'), 'NRestarts=' + broker.get('NRestarts', '?'),
        'sokety_active=%d/%d' % (sum(sockets.values()), len(sockets)), 'soket_pracovnika=%d' % int(worker),
        'clen_prveho_vlakna=%d' % member, 'vazba_by_vznikla=%d' % bind)
    if (broker.get('ActiveState') != 'active' or broker.get('SubState') != 'running' or broker.get('NRestarts') != '0'
            or not all(sockets.values()) or not worker or member != 0 or bind != 0):
        say('STOP predpoklad nesplneny, nic sa neulozilo')
        return 2
    before = snapshot(con)
    con.close()

    key = 'sk-' + secrets.token_urlsafe(36)
    unused = 'sk-' + secrets.token_urlsafe(36)
    marker = 'k9kontrola-' + secrets.token_hex(16)
    label = 'k9-kontrola-' + time.strftime('%Y%m%dT%H%M%SZ', time.gmtime(start))
    logged = run(['logger', '-t', 'k9-kontrola', '--', marker]).returncode == 0
    if args.sucho:
        steps = []
        say('akcia sucho: konzola sa nevola, nic sa neuklada')
    else:
        steps = as_console(console_actions, provider, method, key, label)
    for step in steps:
        say('akcia', *(safe(x) for x in step))
    done = {step[0]: step for step in steps}
    account = done.get('store', [None] * 5)[4]
    stored = done.get('store', [None, None])[1] == 200 and account is not None
    removed = done.get('remove', [None, None, None])[1:3] == [200, 'removed']
    if stored and not removed:
        say('STOP odobratie nedobehlo: --finish-remove', account, done.get('remove_request', [None, '?'])[1])
    time.sleep(2)

    secret_forms, unused_forms = forms(key), forms(unused)
    del key, unused
    groups = {'kluc': secret_forms, 'negativna': unused_forms}
    results = []
    readable, counts = journal(dict(groups, pozitivna=[marker.encode()]), start - 60)
    results.append(verdict('a_journal', readable and logged, counts))

    units = [BROKER, 'redimo-nexus-k9-worker@%s.service' % provider, 'redimo-nexus-k9-lease-files.service',
             'redimo-nexus.service', 'redimo-nexus-vault.service']
    since = start - 60
    readable, counts = journal(groups, None, units)
    results.append(verdict('b_jednotky', readable, counts, positive='zaznamy'))
    audit_marker = account.encode() if stored else b'auth/token/renew-self'
    try:
        counts, ops = audit(dict(groups, pozitivna=[audit_marker]), account if stored else None)
        results.append(verdict('b_audit_trezoru', True, counts,
                               extra='zapis_ok=%(zapis_ok)d zmazanie_ok=%(zmazanie_ok)d chyby=%(chyby)d' % ops))
    except OSError:
        results.append(verdict('b_audit_trezoru', False, {'kluc': 0, 'negativna': 0}))
    seen, failed, counts = files(dict(groups, pozitivna=[marker.encode()]), ['/var/log'], since, ['/var/log/journal'])
    say('zdroj b_var_log subory=%d chyby_citania=%d pozitivna=%d negativna=%d kluc=%d (pozitivna len so syslogom)'
        % (seen, failed, counts['pozitivna'], counts['negativna'], counts['kluc']))
    results.append(('ok' if failed == 0 else 'neoverene', counts['kluc'] + counts['negativna']))

    counted, counts = tables(dict(groups, pozitivna=[label.encode() if stored else b'foundation-owner']))
    results.append(verdict('c_db', counted['chyby_citania'] == 0, counts,
                           extra=' '.join('%s=%d' % kv for kv in counted.items())))
    seen, failed, counts = files(groups, [str(MARIADB_FILES)], since)
    say('zdroj c_subory_mariadb subory=%d chyby_citania=%d negativna=%d kluc=%d'
        % (seen, failed, counts['negativna'], counts['kluc']))
    results.append(('ok' if failed == 0 else 'neoverene', counts['kluc'] + counts['negativna']))

    known = [b'k9-pripojit-3']
    (seen, failed, counts), (members, same, zcounts) = release(dict(groups, pozitivna=known), args.zip)
    results.append(verdict('d_vydanie', failed == 0 and seen > 0, counts, extra='subory=%d chyby_citania=%d' % (seen, failed)))
    results.append(verdict('d_zip', same and members > 0, zcounts, extra='clenov=%d zhodny_manifest=%d' % (members, int(same))))
    seen, failed, counts = files(groups, SCRATCH, since, SKIP_SCRATCH)
    say('zdroj e_docasne subory=%d chyby_citania=%d negativna=%d kluc=%d' % (seen, failed, counts['negativna'], counts['kluc']))
    results.append(('ok', counts['kluc'] + counts['negativna']))

    con = database()
    after = snapshot(con)
    linked = scalar(con, 'SELECT COUNT(*) FROM k9_connection WHERE account_id=%s', (account,)) if stored else 0
    granted = scalar(con, 'SELECT COUNT(*) FROM k9_account WHERE account_id=%s AND access_granted_at IS NULL',
                     (account,)) if stored else 0
    con.close()
    expected = dict(before)
    expected['k9_account'] = dict(before['k9_account'])
    expected['k9_account']['removed'] = expected['k9_account'].get('removed', 0) + (1 if removed else 0)
    bindings = all(after[k] == expected[k] for k in ('readiness_selected', 'readiness_connection', 'app_client',
                                                       'k9_connection_active'))
    say('vazby pred', json.dumps(before, sort_keys=True), 'po', json.dumps(after, sort_keys=True))
    say('vazby nezmenene=%d k9_account_ocakavany=%d k9_connection_uctu=%d access_granted_at_null=%d'
        % (int(bindings), int(after['k9_account'] == expected['k9_account']), linked, granted))
    say('koniec', stamp(time.time()))
    if args.sucho:
        same = all(after[k] == before[k] for k in before)
        if any(found for _, found in results) or not same:
            say('VYSLEDOK SUCHO FAIL')
            return 1
        if any(state != 'ok' for state, _ in results):
            say('VYSLEDOK SUCHO NEOVERENE')
            return 3
        say('VYSLEDOK SUCHO PASS')
        return 0
    if not stored or not removed:
        say('VYSLEDOK FAIL akcie')
        return 4 if stored else 1
    if any(found for _, found in results) or not bindings or linked or not granted:
        say('VYSLEDOK FAIL')
        return 1
    if any(state != 'ok' for state, _ in results):
        say('VYSLEDOK NEOVERENE')
        return 3
    say('VYSLEDOK PASS')
    return 0


if __name__ == '__main__':
    try:
        status = main()
    except Exception as exc:  # no traceback: an error text could carry a row or a log line
        say('VYSLEDOK CHYBA', type(exc).__name__, '(nic sa neopakuje)')
        status = 1
    sys.exit(status)
