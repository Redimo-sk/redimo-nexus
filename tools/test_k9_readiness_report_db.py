#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 2001358/2001374: k9_readiness_report and k9_work_api_rule (proposed unit 0096) on a real MariaDB.

Run only as root in a disposable container without network (K9 workshop):
    NEXUS_K9_READINESS_QA=1 python3 -I -B tools/test_k9_readiness_report_db.py
It installs a throwaway MariaDB, applies the registered chain with nexus_migrate.py and, while unit 0096 is not
registered, tools/pending-migrations/k9-readiness-report.sql twice. It seeds the owner fixture of the xAI lifecycle
test and drives the 0095 slot procedures and k9_readiness_report through logins that hold only the role nexus_k9
(broker) or nexus_owner_console (console). Synthetic accounts only: no key, no vault, no provider, no network.
Cases P1-P3 and P5 of the 2001358/0096 interface; P4 (broker with a stand-in adapter) is in the broker's unit test."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[1]
FOUNDATION = ROOT / 'foundation'
PENDING = ROOT / 'tools' / 'pending-migrations'
sys.path.insert(0, str(FOUNDATION))

PREFIX = Path('/usr')
ACTOR = 'unix:1000:fixture'
CLUSTER = '00000000-0000-4000-8000-0000000000c9'
# Server options a QA run may add (the race of unit 0097 on a binary log), from this closed list only.
SERVER_ARGS = {'--log-bin=k9qa-bin', '--binlog-format=ROW', '--binlog-format=MIXED',
               '--binlog-format=STATEMENT', '--server-id=1'}
ROLES = {'qak9': 'nexus_k9', 'qak9b': 'nexus_k9', 'qaowner': 'nexus_owner_console'}
OLD_TYPE = "enum('store','rotate','verify','remove')"
NEW_TYPE = "enum('store','rotate','verify','remove','connect')"
# The owner fixture of tools/test-xai-account-lifecycle.sh with the instance of 2001357 (risk_owner_install carries
# instance_identity, as an installation records it).
FIXTURE = """SET @terms=SHA2('fixture terms',256);
INSERT INTO risk_owner_install SELECT 1,i.instance_uuid,t.owner_id,'unix:1000:fixture'
 FROM owner_thread t JOIN instance_identity i ON i.singleton=1 WHERE t.thread_key='first';
INSERT INTO risk_owner_terms VALUES(@terms,'fixture terms');
INSERT INTO risk_owner_decision(instance_id,owner_id,digest,accepted)
 SELECT instance_id,owner_id,@terms,1 FROM risk_owner_install;
CALL owner_change_setup_roster(UUID(),0,'managers','2','["claude","grok"]');
CALL readiness_bind_selected_managers();"""
DB = None
pymysql = broker = readiness = migrate = None


def uid():
    return str(uuid.uuid4())


def unit():
    """The registered unit when the integrator has registered it, else the pending file with its proposed entry."""
    doc = json.loads((FOUNDATION / 'schema-migrations.json').read_text(encoding='utf-8'))
    for entry in doc['units']:
        if entry['file'] == 'k9-readiness-report.sql':
            return entry, FOUNDATION / entry['file'], True
    entry = json.loads((PENDING / '0096-k9-readiness-report.entry.json').read_text(encoding='utf-8'))
    return entry, PENDING / 'k9-readiness-report.sql', False


class Maria:
    """A throwaway MariaDB with the registered schema, the unit and the owner fixture."""

    def __init__(self):
        self.work = Path(tempfile.mkdtemp(prefix='k9-ready-'))
        self.work.chmod(0o755)
        self.sock = self.work / 'db.sock'
        self.log = (self.work / 'db.log').open('wb')
        datadir = '--datadir=' + str(self.work / 'db')
        subprocess.run([str(PREFIX / 'bin/mariadb-install-db'), '--no-defaults', '--force', '--skip-test-db',
                        '--basedir=' + str(PREFIX), datadir], stdout=self.log, stderr=self.log, check=True)
        extra = os.environ.get('NEXUS_K9_QA_SERVER_ARGS', '').split()
        if not set(extra) <= SERVER_ARGS:
            raise RuntimeError('NEXUS_K9_QA_SERVER_ARGS: only %s' % sorted(SERVER_ARGS))
        self.server = subprocess.Popen([str(PREFIX / 'sbin/mariadbd'), '--no-defaults', '--skip-networking',
                                        '--user=root', '--basedir=' + str(PREFIX), datadir,
                                        '--socket=' + str(self.sock), '--pid-file=' + str(self.work / 'pid')]
                                       + extra,
                                       stdout=self.log, stderr=self.log)
        for _ in range(600):
            if self.sock.is_socket():
                break
            time.sleep(0.1)
        else:
            raise RuntimeError('mariadbd did not start')
        release = hashlib.sha256((FOUNDATION / 'SHA256SUMS').read_bytes()).hexdigest()
        run = subprocess.run([sys.executable, '-I', '-B', str(FOUNDATION / 'nexus_migrate.py'), 'apply', '--clean',
                              '--socket', str(self.sock), '--release', release, '--client',
                              str(PREFIX / 'bin/mariadb')], capture_output=True, text=True)
        assert run.returncode == 0, ('runner', run.stdout[-500:], run.stderr[-1500:])
        self.entry, self.unit, self.registered = unit()
        self.before = None
        if not self.registered:
            self.before = self.column()
            for _ in range(2):
                self.sql(self.unit.read_text(encoding='utf-8'))
        self.sql(FIXTURE)
        # Throwaway logins of this container only, without a password, reachable only through the private socket.
        for user, role in ROLES.items():
            self.sql("CREATE USER '%s'@'localhost'; GRANT %s TO '%s'@'localhost'; "
                     "SET DEFAULT ROLE %s FOR '%s'@'localhost';" % (user, role, user, role, user))

    def sql(self, query, check=True):
        run = subprocess.run([str(PREFIX / 'bin/mariadb'), '--no-defaults', '--socket=' + str(self.sock),
                              '--user=root', '--batch', '--skip-column-names'], input='USE nexus;\n' + query,
                             text=True, capture_output=True)
        if check and run.returncode != 0:
            raise AssertionError(('sql', run.stderr[-800:]))
        return run

    def column(self):
        return self.sql("SELECT CONCAT_WS('|',COLUMN_TYPE,CHARACTER_SET_NAME,COLLATION_NAME) FROM "
                        "information_schema.COLUMNS WHERE TABLE_SCHEMA='nexus' AND TABLE_NAME='k9_request' "
                        "AND COLUMN_NAME='action'").stdout.strip()

    def stop(self):
        self.server.terminate()
        try:
            self.server.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.server.kill()
        self.log.close()
        shutil.rmtree(self.work, ignore_errors=True)


def setUpModule():
    global DB, pymysql, broker, readiness, migrate
    if os.environ.get('NEXUS_K9_READINESS_QA') != '1':
        raise unittest.SkipTest('set NEXUS_K9_READINESS_QA=1 in a disposable container without network')
    if os.geteuid() != 0 or {name for _, name in socket.if_nameindex()} != {'lo'}:
        raise unittest.SkipTest('root in a disposable container without network required')
    import pymysql as driver
    import agent_readiness
    import k9_broker
    import nexus_migrate
    pymysql, broker, readiness, migrate = driver, k9_broker, agent_readiness, nexus_migrate
    DB = Maria()


def tearDownModule():
    if DB:
        DB.stop()


@contextmanager
def tx(user='root', autocommit=False):
    db = pymysql.connect(unix_socket=str(DB.sock), user=user, database='nexus', autocommit=autocommit,
                         cursorclass=pymysql.cursors.DictCursor, read_timeout=30, write_timeout=30)
    try:
        with db.cursor() as c:
            if user in ROLES:
                c.execute('SET ROLE ' + ROLES[user])
            yield c
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def one(c, query, args=()):
    c.execute(query, args)
    row = c.fetchone()
    assert c.fetchone() is None
    while c.nextset():
        pass
    return row


def now(c):
    return one(c, 'SELECT UTC_TIMESTAMP(3) AS t')['t']


def consent(c, r, action):
    a, rid, g, p, m = r
    broker.Broker.begin(c, rid, action, hashlib.sha256(rid.encode()).hexdigest(), a)
    text = broker.consent_text()
    broker.Broker.consent(c, rid, a, action, g, p, m, (ACTOR, text['version'], text['lang'], text['sha256']))


def finish(c, r):
    broker.Broker.finish(c, r[1], {'account_id': r[0], 'state': 'key_saved', 'generation': r[2]})


def account(c, provider='deepseek', state='key_saved', done=True):
    a, rid = uid(), uid()
    method = {'grok': 'xai_vault_api', 'claude': 'anthropic_vault_api'}.get(provider, provider + '_vault_api')
    worker = 'nxv-' + provider
    c.execute("""INSERT INTO k9_account(account_id,provider,access_method,worker,secret_ref,label,state,generation,
                 kv_version,key_saved_at,verified_at,created_at,state_changed_at)
                 VALUES(%s,%s,%s,%s,%s,'QA',%s,1,%s,IF(%s='storing',NULL,UTC_TIMESTAMP(3)),NULL,UTC_TIMESTAMP(3),
                 UTC_TIMESTAMP(3))""",
              (a, provider, method, worker, ':'.join(('bao', CLUSTER, worker, provider, method, a)), state,
               0 if state == 'storing' else 1, state))
    r = (a, rid, 1, provider, method)
    consent(c, r, 'store')
    if done:
        finish(c, r)
    return r


def bind(c, r, cid=None):
    return one(c, 'CALL k9_api_slot_bind(%s,%s,%s,%s,%s,%s,%s)', (r[0], r[2], r[3], r[4], CLUSTER, cid or uid(), r[1]))


def ready(c, account_id):
    c.execute("UPDATE k9_account SET state='ready',verified_at=UTC_TIMESTAMP(3),reason=NULL WHERE account_id=%s",
              (account_id,))
    assert c.rowcount == 1


def bound(provider='deepseek', verify=True):
    with tx('qak9') as c:
        r = account(c, provider)
        row = bind(c, r)
    assert row['bound'] == 1, row
    if verify:
        with tx('qak9') as c:
            ready(c, r[0])
    return r, row


def report(c, cid, acct, gen, cgen, reply='now'):
    if reply == 'now':
        reply = now(c)
    time.sleep(0.005)  # measured_at of one connection rises strictly
    c.execute('CALL k9_readiness_report(%s,%s,%s,%s,%s)', (cid, acct, gen, cgen, reply))
    while c.nextset():
        pass


def written(cid):
    with tx() as c:
        record = one(c, 'SELECT * FROM readiness_report WHERE connection_id=%s', (cid,))
        app = one(c, """SELECT app.auth_state,app.signed_in_seat_id,app.last_reported_at FROM app_client app
                        JOIN readiness_connection rc ON rc.app_id=app.id WHERE rc.connection_id=%s""", (cid,))
    return repr((record, app))


def grok_target_member(present):
    """The 0077 condition of an xAI target: Grok is a member of the owner's first thread. The owner changes the
    roster of the managers the way the console does it (a new setup revision)."""
    revision = int(DB.sql('SELECT MAX(revision) FROM owner_setup_commits').stdout.strip())
    roster, count = ('["claude","grok"]', '2') if present else ('["claude"]', '1')
    DB.sql("CALL owner_change_setup_roster(UUID(),%d,'managers','%s','%s');" % (revision, count, roster))
    members = DB.sql("""SELECT COUNT(*) FROM owner_console_thread_members m JOIN owner_thread t ON t.id=m.thread_id
                        AND t.thread_key='first' WHERE m.provider_key='grok'""").stdout.strip()
    assert members == ('1' if present else '0'), members


class ReadinessReport(unittest.TestCase):

    def refused(self, cid, call, user='qak9', code=(1644, 'k9_readiness_denied'), autocommit=False):
        before = written(cid)
        with self.assertRaises(pymysql.MySQLError) as caught:
            with tx(user, autocommit) as c:
                call(c)
        self.assertEqual(caught.exception.args[:2], code)
        self.assertEqual(written(cid), before)

    def decision(self, agent_id):
        with tx() as c:
            key = one(c, 'SELECT agent_key FROM agent WHERE id=%s', (agent_id,))['agent_key']
        with tx('qaowner') as c:
            c.execute('SELECT id,thread_key FROM owner_console_threads')
            threads = {row['thread_key']: row['id'] for row in c.fetchall()}
            return readiness.snapshot(c, threads['first'], key)

    def api_allowed(self, cid):
        with tx('qak9') as c:
            k9 = one(c, 'SELECT api_allowed FROM k9_work_api_rule WHERE connection_id=%s', (cid,))['api_allowed']
        with tx('qaowner') as c:
            c.execute('SELECT DISTINCT api_allowed FROM owner_readiness_scope WHERE connection_id=%s', (cid,))
            console = {row['api_allowed'] for row in c.fetchall()}
        self.assertEqual(console, {k9})
        return k9

    def test_p1_slot_report_signs_in_and_dispatches_only_by_rule(self):
        r, row = bound()
        cid, cgen = row['connection_id'], row['connection_generation']
        before = self.decision(row['agent_id'])
        self.assertIn('identity_unverified', before['reasons'])
        with tx('qak9') as c:
            reply = now(c)
            report(c, cid, r[0], 1, cgen, reply)
        with tx() as c:
            record = one(c, 'SELECT * FROM readiness_report WHERE connection_id=%s', (cid,))
            app = one(c, """SELECT app.auth_state,app.signed_in_seat_id,app.last_reported_at,rc.seat_id
                            FROM app_client app JOIN readiness_connection rc ON rc.app_id=app.id
                            WHERE rc.connection_id=%s""", (cid,))
            slot = one(c, """SELECT s.seat_id,st.provider_id,st.product FROM k9_api_slot s JOIN seat st ON st.id=s.seat_id
                             WHERE s.account_id=%s""", (r[0],))
        self.assertEqual((record['authenticated'], record['availability'], record['evidence'], record['last_ack_at']),
                         (1, 'ready', 'official_api', None))
        self.assertEqual(record['last_reply_at'], reply)
        self.assertLessEqual(reply, record['measured_at'])
        self.assertEqual((app['auth_state'], app['signed_in_seat_id'], app['last_reported_at']),
                         ('signed_in', app['seat_id'], record['measured_at']))
        # Without an allowing rule the report alone never makes an API worker dispatchable.
        self.assertEqual(self.api_allowed(cid), 0)
        result = self.decision(row['agent_id'])
        self.assertFalse(result['dispatchable'])
        self.assertNotIn('identity_unverified', result['reasons'])
        self.assertNotIn('stale', result['reasons'])
        self.assertEqual(result['quota'], 'unknown')
        with tx() as c:
            c.execute("""INSERT INTO provider_rule(provider_id,product,usage_mode,decision,source_url,source_checked_at,
                         source,created_by) VALUES(%s,%s,'api_worker','allowed','https://example.invalid',
                         UTC_TIMESTAMP(),'fixture','fixture')""", (slot['provider_id'], slot['product']))
            c.execute('UPDATE seat SET allowed_rule_id=LAST_INSERT_ID() WHERE id=%s', (slot['seat_id'],))
        self.assertEqual(self.api_allowed(cid), 1)
        result = self.decision(row['agent_id'])
        self.assertEqual((result['state'], result['quota'], result['dispatchable'], result['connection_id']),
                         ('ready', 'unpublished_verified', True, cid))

    def test_rule_read_by_a_lock_is_the_committed_one_and_held_to_the_commit(self):
        """Contract 2001341, freshness of the decision (the race Codex showed in 2bd5f576). In REPEATABLE READ a plain
        read keeps the snapshot of the transaction's first read. A locking read of k9_work_api_rule reads seat and
        provider_rule as committed, for both withdrawals (provider_rule.is_active = 0, seat.allowed_rule_id = NULL),
        and holds them: a withdrawal waits for the reader's commit. The K9 broker decides only by such a read
        (k9_broker.API_RULE); the view merges, so the lock reaches its base rows."""
        r, row = bound()
        cid = row['connection_id']
        query = 'SELECT api_allowed FROM k9_work_api_rule WHERE connection_id=%s'

        def allowed():
            with tx('qak9') as c:
                return one(c, query, (cid,))['api_allowed']

        def write(change, value, key, wait=None):
            with tx() as w:
                if wait:
                    w.execute('SET SESSION innodb_lock_wait_timeout=%s', (wait,))
                w.execute(change, (value, key))

        def reader():
            db = pymysql.connect(unix_socket=str(DB.sock), user='qak9', database='nexus', autocommit=False,
                                 cursorclass=pymysql.cursors.DictCursor, read_timeout=30, write_timeout=30)
            with db.cursor() as c:
                c.execute('SET ROLE nexus_k9')
            return db

        with tx() as c:
            slot = one(c, """SELECT s.seat_id,st.provider_id,st.product FROM k9_api_slot s JOIN seat st ON st.id=s.seat_id
                             WHERE s.account_id=%s""", (r[0],))
            c.execute("""INSERT INTO provider_rule(provider_id,product,usage_mode,decision,source_url,source_checked_at,
                         source,created_by) VALUES(%s,%s,'api_worker','allowed','https://example.invalid',
                         UTC_TIMESTAMP(),'fixture','fixture')""", (slot['provider_id'], slot['product']))
            rule = c.lastrowid
            c.execute('UPDATE seat SET allowed_rule_id=%s WHERE id=%s', (rule, slot['seat_id']))
        self.assertEqual(allowed(), 1)
        for change, off, on, key in (('UPDATE provider_rule SET is_active=%s WHERE id=%s', 0, 1, rule),
                                     ('UPDATE seat SET allowed_rule_id=%s WHERE id=%s', None, rule, slot['seat_id'])):
            db = reader()
            try:
                with db.cursor() as c:
                    self.assertEqual(one(c, query, (cid,))['api_allowed'], 1)  # this transaction's snapshot
                    write(change, off, key)  # another transaction withdraws the rule and commits
                    self.assertEqual(one(c, query, (cid,))['api_allowed'], 1, change)  # a plain read: the snapshot
                    for lock in (' LOCK IN SHARE MODE', ' FOR UPDATE'):
                        self.assertEqual(one(c, query + lock, (cid,))['api_allowed'], 0, change + lock)
            finally:
                db.rollback()
                db.close()
            write(change, on, key)
            db = reader()
            try:
                with db.cursor() as c:
                    self.assertEqual(one(c, query + ' LOCK IN SHARE MODE', (cid,))['api_allowed'], 1)
                    with self.assertRaises(pymysql.MySQLError) as waited:
                        write(change, off, key, wait=1)
                    self.assertEqual(waited.exception.args[0], 1205, change)
            finally:
                db.commit()
                db.close()
            self.assertEqual(allowed(), 1, change)  # the withdrawal did not land
            write(change, off, key, wait=1)  # after the reader's commit it lands at once
            self.assertEqual(allowed(), 0, change)
            write(change, on, key)
            self.assertEqual(allowed(), 1, change)
        with tx() as c:
            self.assertEqual(one(c, """SELECT ALGORITHM FROM information_schema.VIEWS WHERE TABLE_SCHEMA='nexus'
                                       AND TABLE_NAME='k9_work_api_rule'""")['ALGORITHM'], 'MERGE')

    def test_p1_xai_target_reports_and_loses_it_with_the_target(self):
        with tx('qak9') as c:
            r = account(c, 'grok', 'storing', done=False)
            self.assertEqual(one(c, 'CALL k9_xai_slot_approve(%s,%s,%s,%s,%s,%s,%s,%s)',
                                 (r[0], 1, r[1], r[1], ACTOR, 'identity-1', 'sk',
                                  hashlib.sha256(b'isolated identity confirmation').hexdigest())), {'approved': 1})
        proposed = uid()
        with tx('qak9') as c:
            c.execute("""UPDATE k9_account SET state='key_saved',kv_version=1,key_saved_at=UTC_TIMESTAMP(3)
                         WHERE account_id=%s""", (r[0],))
            self.assertEqual(one(c, 'CALL k9_xai_slot_issue(%s,%s,%s,%s,%s)', (r[0], 1, r[1], r[1], proposed)),
                             {'issued': 1, 'connection_id': proposed})
            row = bind(c, r, proposed)
            self.assertEqual((row['bound'], row['connection_id']), (1, proposed))
            finish(c, r)
        cid, cgen = row['connection_id'], row['connection_generation']
        self.refused(cid, lambda c: report(c, cid, r[0], 1, cgen))  # key_saved: not verified on this binding
        with tx('qak9') as c:
            ready(c, r[0])
        with tx('qak9') as c:
            report(c, cid, r[0], 1, cgen)
        self.assertNotIn('identity_unverified', self.decision(row['agent_id'])['reasons'])
        grok_target_member(False)
        try:
            self.refused(cid, lambda c: report(c, cid, r[0], 1, cgen))
        finally:
            grok_target_member(True)
        with tx('qak9') as c:
            report(c, cid, r[0], 1, cgen)

    def test_p2_reply_time_and_arguments(self):
        r, row = bound()
        cid, cgen = row['connection_id'], row['connection_generation']
        with tx() as c:
            start = one(c, 'SELECT bound_at FROM k9_connection WHERE connection_id=%s', (cid,))['bound_at']
        other, _ = bound()
        cases = {
            'reply before the binding': lambda c: report(c, cid, r[0], 1, cgen,
                                                         one(c, 'SELECT %s - INTERVAL 1 SECOND AS t', (start,))['t']),
            'reply in the future': lambda c: report(c, cid, r[0], 1, cgen,
                                                    one(c, 'SELECT UTC_TIMESTAMP(3) + INTERVAL 5 SECOND AS t')['t']),
            'no reply': lambda c: report(c, cid, r[0], 1, cgen, None),
            'other connection generation': lambda c: report(c, cid, r[0], 1, cgen + 1),
            'no connection generation': lambda c: report(c, cid, r[0], 1, None),
            'other account generation': lambda c: report(c, cid, r[0], 2, cgen),
            'other account': lambda c: report(c, cid, other[0], 1, cgen),
            'unknown connection': lambda c: report(c, uid(), r[0], 1, cgen),
        }
        for name, call in cases.items():
            with self.subTest(name):
                self.refused(cid, call)
        with self.subTest('another broker login'):
            self.refused(cid, lambda c: report(c, cid, r[0], 1, cgen), user='qak9b')
        with self.subTest('outside a transaction'):
            self.refused(cid, lambda c: report(c, cid, r[0], 1, cgen), autocommit=True)
        with tx('qak9') as c:
            report(c, cid, r[0], 1, cgen)

    def test_p2_reply_older_than_120_seconds(self):
        """The server clock of the reporting session runs ahead (session timestamp): a reply taken now is then 130 s
        or 100 s old at the observation. A connection's bound_at cannot be moved back (readiness_connection)."""
        r, row = bound()
        cid, cgen = row['connection_id'], row['connection_generation']

        def aged(c, seconds):
            reply = now(c)
            c.execute('SET timestamp=UNIX_TIMESTAMP(NOW(6))+%s', (seconds,))
            report(c, cid, r[0], 1, cgen, reply)

        self.refused(cid, lambda c: aged(c, 130))
        with tx('qak9') as c:
            aged(c, 100)

    def test_p2_key_not_verified_on_this_binding(self):
        r, row = bound(verify=False)
        cid, cgen = row['connection_id'], row['connection_generation']
        self.refused(cid, lambda c: report(c, cid, r[0], 1, cgen))  # key_saved
        with tx() as c:
            c.execute("""UPDATE k9_account k JOIN k9_connection b ON b.account_id=k.account_id AND b.connection_id=%s
                         SET k.state='ready',k.verified_at=b.bound_at - INTERVAL 1 SECOND""", (cid,))
        self.refused(cid, lambda c: report(c, cid, r[0], 1, cgen))  # ready from before the binding
        with tx() as c:
            c.execute("UPDATE k9_account SET state='failed',verified_at=UTC_TIMESTAMP(3) WHERE account_id=%s", (r[0],))
        self.refused(cid, lambda c: report(c, cid, r[0], 1, cgen))  # failed
        with tx('qak9') as c:
            ready(c, r[0])
        with tx('qak9') as c:
            report(c, cid, r[0], 1, cgen)

    def test_p2_removed_and_released(self):
        r, row = bound()
        cid, cgen = row['connection_id'], row['connection_generation']
        with tx('qak9') as c:
            report(c, cid, r[0], 1, cgen)
        with tx('qak9') as c:
            c.execute("UPDATE k9_connection SET state='removed',ended_at=UTC_TIMESTAMP(3) WHERE account_id=%s "
                      "AND state='active'", (r[0],))
            c.execute("UPDATE k9_account SET state='removed',removed_at=UTC_TIMESTAMP(3) WHERE account_id=%s", (r[0],))
            self.assertEqual(one(c, 'CALL k9_api_slot_release(%s,%s,%s)', (r[0], 1, cid))['released'], 1)
        self.refused(cid, lambda c: report(c, cid, r[0], 1, cgen))

    def test_p2_old_generation_after_rotation(self):
        r, row = bound()
        cid, cgen = row['connection_id'], row['connection_generation']
        nr = (r[0], uid(), 2, r[3], r[4])
        with tx('qak9') as c:
            consent(c, nr, 'rotate')
            c.execute("UPDATE k9_connection SET state='superseded',ended_at=UTC_TIMESTAMP(3) WHERE account_id=%s "
                      "AND state='active'", (r[0],))
            c.execute("""UPDATE k9_account SET state='key_saved',generation=2,kv_version=2,key_saved_at=UTC_TIMESTAMP(3),
                         verified_at=NULL,reason=NULL WHERE account_id=%s AND generation=1""", (r[0],))
            new = bind(c, nr)
            finish(c, nr)
        self.assertEqual(new['bound'], 1)
        self.assertNotEqual(new['connection_id'], cid)
        with tx('qak9') as c:
            ready(c, r[0])
        self.refused(cid, lambda c: report(c, cid, r[0], 1, cgen))
        self.refused(cid, lambda c: report(c, cid, r[0], 2, cgen))
        ncid, ncgen = new['connection_id'], new['connection_generation']
        self.refused(ncid, lambda c: report(c, ncid, r[0], 1, ncgen))
        with tx('qak9') as c:
            report(c, ncid, r[0], 2, ncgen)

    def test_p2_selection_changed(self):
        r, row = bound()
        cid, cgen = row['connection_id'], row['connection_generation']
        other = uid()
        with tx() as c:
            c.execute("""INSERT INTO readiness_connection(connection_id,agent_id,seat_id,app_id,reporter,access_mode,
                         access_method,required_windows,quota_policy) SELECT %s,agent_id,seat_id,app_id,reporter,
                         access_mode,access_method,required_windows,quota_policy FROM readiness_connection
                         WHERE connection_id=%s""", (other, cid))
            c.execute('UPDATE readiness_selected SET connection_id=%s WHERE agent_id=%s', (other, row['agent_id']))
        self.refused(cid, lambda c: report(c, cid, r[0], 1, cgen))

    def test_p2_p5_personal_manager_binding(self):
        """The previous broker's path: a K9 key bound to a new connection of the manager's personal slot."""
        with tx('qak9') as c:
            r = account(c, 'claude')
            cid = uid()
            c.execute('CALL readiness_personal_transition(%s,%s,%s,%s)', ('claude', 'api', r[4], cid))
            self.assertEqual(int(c.fetchone()['bound']), 1)
            while c.nextset():
                pass
            # the view shows only connections bound to a K9 account
            self.assertIsNone(one(c, 'SELECT * FROM k9_work_api_rule WHERE connection_id=%s', (cid,)))
            c.execute("""INSERT INTO k9_connection(connection_id,account_id,account_generation,state,bound_at)
                         VALUES (%s,%s,1,'active',UTC_TIMESTAMP(3))""", (cid, r[0]))
            self.assertEqual(one(c, 'SELECT api_allowed FROM k9_work_api_rule WHERE connection_id=%s', (cid,)),
                             {'api_allowed': 0})
        with tx('qak9') as c:
            ready(c, r[0])
        with tx() as c:
            cgen = one(c, 'SELECT generation,reporter FROM readiness_connection WHERE connection_id=%s', (cid,))
            self.assertEqual(cgen['reporter'], 'qak9')  # only the slot checks stand between it and a report
        self.refused(cid, lambda c: report(c, cid, r[0], 1, cgen['generation']))
        # P5: such a binding stops the unit before it changes anything; the account's removal lets it run.
        stopped = DB.sql(DB.unit.read_text(encoding='utf-8'), check=False)
        self.assertNotEqual(stopped.returncode, 0)
        self.assertIn('k9_existing_personal_api_binding', stopped.stderr)
        self.assertEqual(DB.column().split('|')[0], NEW_TYPE)
        with tx('qak9') as c:
            c.execute("UPDATE k9_connection SET state='removed',ended_at=UTC_TIMESTAMP(3) WHERE connection_id=%s",
                      (cid,))
            c.execute("UPDATE k9_account SET state='removed',removed_at=UTC_TIMESTAMP(3) WHERE account_id=%s", (r[0],))
        DB.sql(DB.unit.read_text(encoding='utf-8'))

    def test_p3_rights(self):
        r, row = bound()
        cid, cgen = row['connection_id'], row['connection_generation']
        denied_call = (1370,)
        for name, call in (
                ('readiness_put_report', lambda c: c.execute(
                    "CALL readiness_put_report(%s,UTC_TIMESTAMP(3),1,'ready','official_api',NULL,UTC_TIMESTAMP(3))",
                    (cid,))),
                ('readiness_put_window', lambda c: c.execute(
                    "CALL readiness_put_window(%s,UTC_TIMESTAMP(3),'daily',1,NULL,NULL,'provider_portal',0,NULL)",
                    (cid,)))):
            with self.subTest(name), self.assertRaises(pymysql.MySQLError) as caught:
                with tx('qak9') as c:
                    call(c)
            self.assertEqual(caught.exception.args[:1], denied_call)
        with self.assertRaises(pymysql.MySQLError) as caught:
            with tx('qaowner') as c:
                report(c, cid, r[0], 1, cgen)
        self.assertEqual(caught.exception.args[:1], denied_call)
        with self.assertRaises(pymysql.MySQLError) as caught:
            with tx('qaowner') as c:
                c.execute('SELECT * FROM k9_work_api_rule')
        self.assertEqual(caught.exception.args[:1], (1142,))
        grants = DB.sql('SHOW GRANTS FOR nexus_k9').stdout
        self.assertIn('GRANT EXECUTE ON PROCEDURE `nexus`.`k9_readiness_report` TO `nexus_k9`', grants)
        self.assertIn('GRANT SELECT ON `nexus`.`k9_work_api_rule` TO `nexus_k9`', grants)
        for forbidden in ('readiness_put_report', 'readiness_put_window', 'nexus_readiness_reporter'):
            self.assertNotIn(forbidden, grants)
        console = DB.sql('SHOW GRANTS FOR nexus_owner_console').stdout
        self.assertNotIn('k9_readiness_report', console)
        self.assertNotIn('k9_work_api_rule', console)

    def test_p5_unit_rules_enum_and_rerun(self):
        text = DB.unit.read_text(encoding='utf-8')
        self.assertEqual(migrate.lint_unit(DB.entry, text), [])
        bare = {k: v for k, v in DB.entry.items() if k != 'allow'}
        self.assertEqual(migrate.lint_unit(bare, text), ['change of an existing column'])
        column = DB.column().split('|')
        self.assertEqual(column[0], NEW_TYPE)
        if DB.before:
            old = DB.before.split('|')
            self.assertEqual((old[0], old[1:]), (OLD_TYPE, column[1:]))
        a, rid = uid(), uid()
        with tx() as c:
            c.execute("""INSERT INTO k9_request(request_id,action,fingerprint,account_id,phase,created_at)
                         VALUES (%s,'connect',%s,NULL,'pending',UTC_TIMESTAMP(3))""",
                      (rid, hashlib.sha256(a.encode()).hexdigest()))
        counts = DB.sql('SELECT (SELECT COUNT(*) FROM readiness_report),(SELECT COUNT(*) FROM k9_request)').stdout
        DB.sql(text)
        self.assertEqual(DB.sql('SELECT (SELECT COUNT(*) FROM readiness_report),(SELECT COUNT(*) FROM k9_request)')
                         .stdout, counts)
        self.assertEqual(DB.column().split('|')[0], NEW_TYPE)


if __name__ == '__main__':
    unittest.main(verbosity=2)
