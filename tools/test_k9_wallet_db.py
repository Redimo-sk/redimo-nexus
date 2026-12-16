#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 2001318: wallet grants on a real MariaDB with the registered schema (unit 0094 included).

Run only as root in a disposable container without network (K9 workshop):
    NEXUS_K9_WALLET_QA=1 python3 -I -B tools/test_k9_wallet_db.py
It installs a throwaway MariaDB, applies the whole chain with nexus_migrate.py, seeds DeepSeek selections the way the
readiness harness seeds its rows (no key, no vault entry) and drives the broker as a login with only the nexus_k9 role:
real grant records, expiry without a write, revocation, reassignment, rotation, a shared wallet, the request_id
replay, the balance read before and after its grant check and at the lease of its key, the rights of the role, the
data classes and a rerun of the unit. No provider and no network: the balance read goes to a stand-in worker.
Output: test names and counts."""
import functools
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

ROOT = Path(__file__).resolve().parents[1]
FOUNDATION = ROOT / 'foundation'
sys.path.insert(0, str(FOUNDATION))
import k9_broker as broker  # noqa: E402
import k9_protocol as wire  # noqa: E402

PREFIX = Path('/usr')
OWNER = 'unix:101:owner'
OTHER = 'unix:102:other'
METHOD = 'deepseek_vault_api'
TABLE = {METHOD: {'provider': 'deepseek', 'env': 'DEEPSEEK_API_KEY'}}
CLUSTER = '00000000-0000-4000-8000-0000000000c1'
DB = None


class Maria:
    """A throwaway MariaDB with the registered schema and a broker login holding only the role nexus_k9."""

    def __init__(self):
        self.work = Path(tempfile.mkdtemp(prefix='k9-wallet-'))
        self.work.chmod(0o755)
        self.sock = self.work / 'db.sock'
        self.log = (self.work / 'db.log').open('wb')
        datadir = '--datadir=' + str(self.work / 'db')
        subprocess.run([str(PREFIX / 'bin/mariadb-install-db'), '--no-defaults', '--force', '--skip-test-db',
                        '--basedir=' + str(PREFIX), datadir], stdout=self.log, stderr=self.log, check=True)
        self.server = subprocess.Popen([str(PREFIX / 'sbin/mariadbd'), '--no-defaults', '--skip-networking',
                                        '--user=root', '--basedir=' + str(PREFIX), datadir,
                                        '--socket=' + str(self.sock), '--pid-file=' + str(self.work / 'pid')],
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
        # A throwaway login of this container only; the password goes through stdin and the driver, never argv.
        self.password = secrets.token_hex(24)
        self.sql("SET GLOBAL init_connect=''; CREATE USER 'k9qa'@'localhost' IDENTIFIED BY '%s'; "
                 "GRANT nexus_k9 TO 'k9qa'@'localhost'; SET DEFAULT ROLE nexus_k9 FOR 'k9qa'@'localhost';"
                 % self.password)
        self.client = self.work / 'k9qa.cnf'
        fd = os.open(self.client, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, 'w') as stream:
            stream.write('[client]\nuser=k9qa\npassword=%s\nsocket=%s\n' % (self.password, self.sock))
        self.sql("""SET @o=(SELECT id FROM person WHERE person_key='foundation-owner'),
                        @p=(SELECT id FROM provider WHERE provider_key='deepseek');
INSERT INTO subscription(subscription_key,provider_id,plan_name,account_label,billing_kind,payer_label,source,created_by)
 VALUES ('k9qa',@p,'fixture','fixture','usage','fixture','fixture','fixture');
INSERT INTO provider_rule(provider_id,product,usage_mode,decision,source_url,source_checked_at,source,created_by)
 VALUES (@p,'k9qa','api_worker','allowed','https://example.invalid',UTC_TIMESTAMP(),'fixture','fixture');
INSERT INTO seat(seat_key,subscription_id,provider_id,product,allowed_rule_id,status,source,owner_person_id,created_by)
 SELECT 'k9qa',id,@p,'k9qa',(SELECT id FROM provider_rule WHERE product='k9qa'),'active','fixture',@o,'fixture'
 FROM subscription WHERE subscription_key='k9qa';
INSERT INTO device(device_key,display_name,device_class,device_kind,status,user_consent,source,owner_person_id,created_by)
 VALUES ('k9qa','QA','K1','server','active','granted','fixture',@o,'fixture');""")

    def sql(self, query, check=True):
        run = subprocess.run([str(PREFIX / 'bin/mariadb'), '--no-defaults', '--socket=' + str(self.sock),
                              '--user=root', '--batch', '--skip-column-names'], input='USE nexus;\n' + query,
                             text=True, capture_output=True)
        if check and run.returncode != 0:
            raise AssertionError(('sql', run.stderr[-800:]))
        return run

    def value(self, query):
        return self.sql(query).stdout.strip()

    def selection(self, label):
        """One DeepSeek selection: an agent, its readiness connection (current), a ready account and its binding."""
        connection, account, tag = str(uuid.uuid4()), str(uuid.uuid4()), uuid.uuid4().hex[:8]
        ref = 'bao:%s:nxv-deepseek:deepseek:%s:%s' % (CLUSTER, METHOD, account)
        self.sql("""SET @o=(SELECT id FROM person WHERE person_key='foundation-owner'),
                        @s=(SELECT id FROM seat WHERE seat_key='k9qa');
INSERT INTO agent(agent_key,display_name,agent_kind,model_family,seat_id,status,source,owner_person_id,created_by)
 VALUES ('k9qa-%(tag)s','%(label)s','worker','deepseek',@s,'active','fixture',@o,'fixture');
SET @a=LAST_INSERT_ID();
INSERT INTO app_client(device_id,product,signed_in_seat_id,agent_id,auth_state,source,owner_person_id,created_by)
 VALUES ((SELECT id FROM device WHERE device_key='k9qa'),'fixture',@s,@a,'signed_in','fixture',@o,'fixture');
INSERT INTO readiness_connection(connection_id,agent_id,seat_id,app_id,reporter,access_mode,access_method,
 required_windows,quota_policy) VALUES ('%(c)s',@a,@s,LAST_INSERT_ID(),'daemon','api','%(m)s','',
 'official_api_unpublished');
INSERT INTO readiness_selected(agent_id,connection_id) VALUES (@a,'%(c)s');
INSERT INTO k9_account(account_id,provider,access_method,worker,secret_ref,label,state,generation,kv_version,created_at,
 state_changed_at) VALUES ('%(a)s','deepseek','%(m)s','nxv-deepseek','%(r)s','%(label)s','ready',1,1,UTC_TIMESTAMP(3),
 UTC_TIMESTAMP(3));
INSERT INTO k9_connection(connection_id,account_id,account_generation,state,bound_at)
 VALUES ('%(c)s','%(a)s',1,'active',UTC_TIMESTAMP(3));""" % dict(tag=tag, label=label, c=connection, m=METHOD,
                                                                 a=account, r=ref))
        generation = int(self.value("SELECT generation FROM readiness_connection WHERE connection_id='%s'"
                                    % connection))
        return connection, generation, account

    def rebind(self, connection, account):
        """Reassignment as K9 sees it: a new readiness connection of the same agent becomes current and the account's
        binding moves to it; the old binding ends superseded (No-Delete)."""
        new = str(uuid.uuid4())
        self.sql("""SELECT agent_id, seat_id, app_id INTO @a, @s, @app FROM readiness_connection WHERE connection_id='%(o)s';
INSERT INTO readiness_connection(connection_id,agent_id,seat_id,app_id,reporter,access_mode,access_method,
 required_windows,quota_policy) VALUES ('%(n)s',@a,@s,@app,'daemon','api','%(m)s','','official_api_unpublished');
UPDATE readiness_selected SET connection_id='%(n)s' WHERE agent_id=@a;
UPDATE k9_connection SET state='superseded', ended_at=UTC_TIMESTAMP(3) WHERE connection_id='%(o)s';
INSERT INTO k9_connection(connection_id,account_id,account_generation,state,bound_at)
 VALUES ('%(n)s','%(acc)s',1,'active',UTC_TIMESTAMP(3));""" % dict(o=connection, n=new, m=METHOD, acc=account))
        return new, int(self.value("SELECT generation FROM readiness_connection WHERE connection_id='%s'" % new))

    def stop(self):
        self.server.terminate()
        self.server.wait(60)
        self.log.close()
        shutil.rmtree(self.work, ignore_errors=True)


class Vault:
    def ready(self):
        return True


def setUpModule():
    global DB
    assert os.geteuid() == 0 and os.environ.get('NEXUS_K9_WALLET_QA') == '1', \
        'run only as root in a disposable container: NEXUS_K9_WALLET_QA=1 python3 -I -B tools/test_k9_wallet_db.py'
    DB = Maria()


def tearDownModule():
    if DB is not None:
        DB.stop()


class WalletGrants(unittest.TestCase):
    def setUp(self):
        import pymysql
        connect = functools.partial(pymysql.connect, password=DB.password)
        patcher = patch.object(pymysql, 'connect', connect)
        patcher.start()
        self.addCleanup(patcher.stop)
        run = Path(tempfile.mkdtemp(prefix='k9-run-'))
        self.addCleanup(shutil.rmtree, run, True)
        self.broker = broker.Broker(broker.Database(str(DB.sock), user='k9qa'), Vault(), table=TABLE, run=run,
                                    adapters=run)
        self.calls = []

    def ask(self, **data):
        try:
            return self.broker.console(0, data)
        except wire.Refused as exc:
            return {'error': exc.code}

    def grant(self, connection, generation, rid=None, actor=OWNER, expected=1, **extra):
        return self.ask(action='wallet_grant', connection_id=connection, generation=generation,
                        expected_generation=expected, wallet_scope='connection_exclusive',
                        request_id=rid or str(uuid.uuid4()), actor=actor, **extra)

    def status(self, connection, actor=OWNER):
        return self.ask(action='wallet_status', connection_id=connection, actor=actor)

    def check(self, connection, generation, owner=OWNER):
        return self.ask(action='wallet_check', connection_id=connection, generation=generation, owner=owner)

    def revision(self, owner=OWNER):
        answer = self.ask(action='wallet_revision', owner=owner)
        self.assertEqual(set(answer), {'revision'})
        return answer['revision']

    def events(self):
        return int(DB.value('SELECT COUNT(*) FROM k9_grant_event'))

    def test_grant_record_check_and_replay(self):
        connection, generation, account = DB.selection('A')
        self.assertEqual(self.check(connection, generation), {'allowed': False})
        rid = str(uuid.uuid4())
        before = self.events()
        answer = self.grant(connection, generation, rid=rid)
        self.assertEqual(set(answer), {'grant_id', 'connection_id', 'expires_at', 'revoked'})
        self.assertEqual((answer['grant_id'], answer['connection_id'], answer['revoked']), (rid, connection, False))
        row = DB.value("SELECT CONCAT_WS(',',operation,account_id,account_generation,connection_id,connection_generation,"
                       "wallet_scope,actor,revoked_at IS NULL,TIMESTAMPDIFF(DAY,granted_at,expires_at)) FROM k9_grant "
                       "WHERE grant_id='%s'" % rid)
        self.assertEqual(row, ','.join(('deepseek_balance', account, '1', connection, str(generation),
                                        'connection_exclusive', OWNER, '1', '90')))
        self.assertEqual(self.events(), before + 1)
        self.assertEqual(self.check(connection, generation), {'allowed': True})
        self.assertEqual(self.check(connection, generation, owner=OTHER), {'allowed': False})
        self.assertEqual(self.check(connection, generation + 1), {'allowed': False})
        # The same request again answers the recorded grant without a second row or event.
        self.assertEqual(self.grant(connection, generation, rid=rid), answer)
        self.assertEqual(self.events(), before + 1)
        other, other_generation, _ = DB.selection('B')
        self.assertEqual(self.grant(other, other_generation, rid=rid), {'error': 'conflict'})
        self.assertEqual(self.grant(connection, generation, rid=rid, actor=OTHER), {'error': 'conflict'})
        # Refused before any write: another credential generation, a bad scope, a bad period, a body actor.
        for bad in (dict(expected=2), dict(expires_in_days=0), dict(expires_in_days=367)):
            self.assertIn('error', self.grant(connection, generation, **bad))
        self.assertEqual(self.ask(action='wallet_grant', connection_id=connection, generation=generation,
                                  expected_generation=1, wallet_scope='shared', request_id=str(uuid.uuid4()),
                                  actor=OWNER), {'error': 'invalid_request'})
        self.assertEqual(self.events(), before + 1)

    def test_revision_expiry_without_write_and_revocation(self):
        connection, generation, _ = DB.selection('A')
        empty = self.revision()
        self.assertEqual(self.revision(), empty)  # unchanged state, same answer for both routes
        rid = self.grant(connection, generation, expires_in_days=1)['grant_id']
        granted = self.revision()
        self.assertNotEqual(granted, empty)
        self.assertEqual(self.revision(), granted)
        self.assertNotEqual(self.revision(owner=OTHER), granted)
        # Expiry without a write: the end is moved close (setup write), then nothing writes until after the check.
        DB.sql("UPDATE k9_grant SET expires_at=UTC_TIMESTAMP(3) + INTERVAL 2 SECOND WHERE grant_id='%s'" % rid)
        near = self.revision()
        self.assertEqual(self.check(connection, generation), {'allowed': True})
        events = self.events()
        time.sleep(2.5)
        self.assertEqual(self.check(connection, generation), {'allowed': False})
        expired = self.revision()
        self.assertNotIn(expired, (near, granted))
        self.assertEqual(self.events(), events)
        # A new grant, its revocation and another grant: each step changes the revision, never back to an old one.
        seen = {empty, granted, near, expired}
        rid = self.grant(connection, generation)['grant_id']
        after_grant = self.revision()
        self.assertNotIn(after_grant, seen)
        seen.add(after_grant)
        # The expired, unrevoked grant is revoked together with the current one.
        self.assertEqual(self.ask(action='wallet_revoke', connection_id=connection, actor=OWNER), {'revoked': 2})
        self.assertEqual(self.check(connection, generation), {'allowed': False})
        revoked = self.revision()
        self.assertNotIn(revoked, seen)
        seen.add(revoked)
        self.assertEqual(self.ask(action='wallet_revoke', connection_id=connection, actor=OWNER), {'revoked': 0})
        self.assertEqual(self.revision(), revoked)
        self.grant(connection, generation)
        self.assertNotIn(self.revision(), seen)
        self.assertEqual(DB.value("SELECT revoked_at IS NOT NULL FROM k9_grant WHERE grant_id='%s'" % rid), '1')

    def test_regrant_replaces_and_reassignment_and_rotation_end_the_grant(self):
        connection, generation, account = DB.selection('A')
        first = self.grant(connection, generation)['grant_id']
        second = self.grant(connection, generation)['grant_id']
        self.assertEqual(DB.value("SELECT COUNT(*) FROM k9_grant WHERE connection_id='%s' AND revoked_at IS NULL"
                                  % connection), '1')
        self.assertEqual(DB.value("SELECT revoked_at IS NOT NULL FROM k9_grant WHERE grant_id='%s'" % first), '1')
        self.assertEqual(self.check(connection, generation), {'allowed': True})
        before = self.revision()
        # Reassignment: the account is bound to a new readiness connection (new generation) of the same agent and the
        # old binding is superseded. The grant names the old connection and generation.
        new, new_generation = DB.rebind(connection, account)
        self.assertGreater(new_generation, generation)
        self.assertEqual(self.check(connection, generation), {'allowed': False})
        self.assertEqual(self.check(new, new_generation), {'allowed': False})
        reassigned = self.revision()
        self.assertNotEqual(reassigned, before)
        # A grant of the new connection revokes the stale grant of the old one.
        self.assertNotIn('error', self.grant(new, new_generation))
        self.assertEqual(DB.value("SELECT COUNT(*) FROM k9_grant WHERE account_id='%s' AND revoked_at IS NULL"
                                  % account), '1')
        self.assertEqual(self.check(new, new_generation), {'allowed': True})
        self.assertNotIn(self.revision(), (before, reassigned))
        connection, generation = new, new_generation
        # Rotation: the account's credential generation moves on; the grant covers generation 1 only.
        DB.sql("UPDATE k9_account SET generation=2, kv_version=2 WHERE account_id='%s'; UPDATE k9_connection SET "
               "account_generation=2 WHERE connection_id='%s'" % (account, connection))
        self.assertEqual(self.check(connection, generation), {'allowed': False})
        self.assertNotEqual(self.revision(), before)
        self.assertEqual(self.grant(connection, generation, expected=1), {'error': 'conflict'})
        self.assertNotIn('error', self.grant(connection, generation, expected=2))
        self.assertEqual(self.check(connection, generation), {'allowed': True})
        self.assertNotEqual(second, first)

    def test_shared_or_unclear_wallet_is_refused(self):
        connection, generation, account = DB.selection('A')
        other, other_generation, other_account = DB.selection('B')
        self.grant(connection, generation)
        # A second active binding of the same account (the same key behind two selections): unclear wallet.
        DB.sql("UPDATE k9_connection SET account_id='%s', account_generation=1 WHERE connection_id='%s'"
               % (account, other))
        self.assertEqual(self.check(connection, generation), {'allowed': False})
        self.assertEqual(self.grant(other, other_generation), {'error': 'conflict'})
        DB.sql("UPDATE k9_connection SET account_id='%s' WHERE connection_id='%s'" % (other_account, other))
        self.assertEqual(self.check(connection, generation), {'allowed': True})
        # Two valid grants of one account (written around the broker): neither counts.
        DB.sql("INSERT INTO k9_grant(grant_id,operation,account_id,account_generation,connection_id,"
               "connection_generation,wallet_scope,actor,granted_at,expires_at) VALUES ('%s','deepseek_balance','%s',"
               "1,'%s',%d,'connection_exclusive','%s',UTC_TIMESTAMP(3),UTC_TIMESTAMP(3) + INTERVAL 1 DAY)"
               % (uuid.uuid4(), account, other, other_generation, OWNER))
        self.assertEqual(self.check(connection, generation), {'allowed': False})

    def test_status_and_replaced_key(self):
        connection, generation, account = DB.selection('A')
        self.assertEqual(self.status(connection), {'grant': None, 'effective': False})
        granted = self.grant(connection, generation)
        self.assertEqual(self.status(connection), {'grant': granted, 'effective': True})
        self.assertEqual(self.status(connection, actor='unix:501:other'), {'grant': granted, 'effective': False})
        # A replaced key: another ready account is bound to this connection; the grant names the old account.
        spare, _, replacement = DB.selection('B')
        DB.sql("""UPDATE k9_connection SET state='superseded', ended_at=UTC_TIMESTAMP(3) WHERE connection_id='%s';
UPDATE k9_connection SET account_id='%s', account_generation=1 WHERE connection_id='%s'""" % (spare, replacement,
                                                                                         connection))
        self.assertEqual(self.status(connection), {'grant': granted, 'effective': False})
        self.assertEqual(self.check(connection, generation), {'allowed': False})
        # A grant for the new account replaces the stale grant of the old one.
        regranted = self.grant(connection, generation)
        self.assertNotIn('error', regranted)
        self.assertEqual(self.status(connection), {'grant': regranted, 'effective': True})
        self.assertEqual(DB.value("SELECT COUNT(*) FROM k9_grant WHERE account_id='%s' AND revoked_at IS NULL"
                                  % account), '0')
        self.assertEqual(self.ask(action='wallet_revoke', connection_id=connection, actor=OWNER), {'revoked': 1})
        self.assertEqual(self.status(connection), {'grant': None, 'effective': False})
        self.assertEqual(self.status(connection, actor='nobody'), {'error': 'invalid_request'})

    def test_balance_needs_the_grant_before_and_after_the_read(self):
        connection, generation, account = DB.selection('A')
        b = self.broker
        b.ticket = lambda row, action, conn, gen: 'ticket'
        b.drop_ticket = lambda ticket: True
        b.worker_socket = lambda row: 'worker'
        b.worker_uid = lambda row: 0
        after = []

        def worker(path, message, **options):
            self.calls.append(message['action'])
            for step in after:
                step()
            return {'text': json.dumps({'is_available': True, 'balance_infos': []})}

        with patch.object(wire, 'rpc', worker):
            self.assertEqual(self.ask(action='balance', connection_id=connection, generation=generation),
                             {'error': 'consent_required'})
            self.assertEqual(self.calls, [])
            self.grant(connection, generation)
            self.assertEqual(set(self.ask(action='balance', connection_id=connection, generation=generation)),
                             {'balance'})
            self.assertEqual(self.calls, ['balance'])
            # Revoked while the provider is read: the answer is discarded.
            after.append(lambda: self.assertEqual(
                self.ask(action='wallet_revoke', connection_id=connection, actor=OWNER), {'revoked': 1}))
            self.assertEqual(self.ask(action='balance', connection_id=connection, generation=generation),
                             {'error': 'consent_required'})
            self.assertEqual(self.calls, ['balance', 'balance'])

    def test_balance_lease_needs_the_admitted_grant(self):
        """Codex on 2001318: the reader leases the key of a balance ticket only while the grant admitted with the
        ticket still holds for the exact binding. Revoked, replaced or expired between the admission and the lease: no
        key lease, no lease file, no wallet request and no answer, and the grant of another account (B) stays as it
        was. The real ticket and reader run; only the worker, the lease files and the vault are stand-ins."""
        a_connection, a_generation, a_account = DB.selection('A')
        b_connection, b_generation, b_account = DB.selection('B')
        b = self.broker
        b.worker_socket = lambda row: 'worker'
        b.worker_uid = lambda row: 0
        uid = 4242
        b.workers[uid] = 'nxv-deepseek'
        issued, written, requests, before_lease, after_lease = [], [], [], [], []

        class Keys(Vault):
            def versions(self, ref):
                return 1, {'1': {}}

            def issue(self, method, account):
                issued.append(account)
                return 'token'

        b.vault = Keys()

        def rpc(path, message, **options):
            if str(path).endswith('lease-files.sock'):
                if message['action'] == 'put':
                    written.append(message['ref'])
                    return {'written': True}
                return {'deleted': True}
            self.assertEqual((path, message['action']), ('worker', 'balance'))
            while before_lease:
                before_lease.pop(0)()
            try:
                b.reader(uid, {'action': 'lease', 'ticket': message['ticket']})
            except wire.Refused as exc:
                return {'error': exc.code}
            requests.append(message['account_id'])
            while after_lease:
                after_lease.pop(0)()
            b.reader(uid, {'action': 'consume', 'ticket': message['ticket']})
            return {'text': json.dumps({'is_available': True, 'balance_infos': []})}

        def balance(connection, generation):
            return self.ask(action='balance', connection_id=connection, generation=generation)

        def counts():
            return len(issued), len(written), list(requests)

        def b_state():
            return (DB.value("SELECT GROUP_CONCAT(CONCAT_WS(',',grant_id,revoked_at IS NULL,expires_at) ORDER BY "
                             "grant_id) FROM k9_grant WHERE connection_id='%s'" % b_connection),
                    self.check(b_connection, b_generation))

        def revoke():
            self.assertEqual(self.ask(action='wallet_revoke', connection_id=a_connection, actor=OWNER), {'revoked': 1})

        def replace():
            self.assertIn('grant_id', self.grant(a_connection, a_generation))

        def expire():
            current = DB.value("SELECT grant_id FROM k9_grant WHERE connection_id='%s' AND revoked_at IS NULL"
                               % a_connection)
            DB.sql("UPDATE k9_grant SET expires_at=UTC_TIMESTAMP(3) + INTERVAL 1 SECOND WHERE grant_id='%s'"
                   % current)
            time.sleep(1.5)

        with patch.object(wire, 'rpc', rpc):
            self.assertIn('grant_id', self.grant(a_connection, a_generation))
            self.assertIn('grant_id', self.grant(b_connection, b_generation))
            # The control: the admitted grant still holds at the lease, so one key lease and one wallet request.
            self.assertEqual(set(balance(a_connection, a_generation)), {'balance'})
            self.assertEqual(counts(), (1, 1, [a_account]))
            before = b_state()
            self.assertEqual(before[1], {'allowed': True})
            for name, step in (('revoked', revoke), ('replaced', replace), ('expired', expire)):
                with self.subTest(before_the_lease=name):
                    if self.check(a_connection, a_generation) != {'allowed': True}:
                        replace()
                    before_lease.append(step)
                    self.assertEqual(balance(a_connection, a_generation), {'error': 'consent_required'})
                    self.assertEqual(counts(), (1, 1, [a_account]))
                    self.assertEqual((b.tickets, b.redeemed, b.leases), ({}, set(), {}))
                    self.assertEqual(b_state(), before)
            # Replaced after the lease, during the read: the request was made, its answer is discarded.
            self.assertEqual(self.check(a_connection, a_generation), {'allowed': False})
            replace()
            after_lease.append(replace)
            self.assertEqual(balance(a_connection, a_generation), {'error': 'consent_required'})
            self.assertEqual(counts(), (2, 2, [a_account, a_account]))
            self.assertEqual(b_state(), before)
            # B reads its wallet as before: its grant was never touched.
            self.assertEqual(set(balance(b_connection, b_generation)), {'balance'})
            self.assertEqual(counts(), (3, 3, [a_account, a_account, b_account]))
            self.assertEqual((b.tickets, b.redeemed, b.leases), ({}, set(), {}))

    def test_role_rights_classes_and_rerun(self):
        def as_broker(statement):
            run = subprocess.run([str(PREFIX / 'bin/mariadb'), '--defaults-file=' + str(DB.client), '--batch',
                                  'nexus'], input=statement, text=True, capture_output=True)
            return run.returncode
        connection, generation, _ = DB.selection('A')
        rid = self.grant(connection, generation)['grant_id']
        self.assertEqual(as_broker("SELECT COUNT(*) FROM k9_grant; SELECT COUNT(*) FROM k9_grant_event;"), 0)
        for statement in ("DELETE FROM k9_grant WHERE grant_id='%s'" % rid,
                          "DELETE FROM k9_grant_event WHERE grant_id='%s'" % rid,
                          "UPDATE k9_grant_event SET kind='revoked' WHERE grant_id='%s'" % rid):
            self.assertNotEqual(as_broker(statement), 0, statement)
        unclassified = DB.value("""SELECT COUNT(*) FROM information_schema.COLUMNS c
 LEFT JOIN data_class d1 ON d1.table_name=c.TABLE_NAME AND d1.column_name=c.COLUMN_NAME
 LEFT JOIN data_class d0 ON d0.table_name=c.TABLE_NAME AND d0.column_name=''
 WHERE c.TABLE_SCHEMA='nexus' AND c.TABLE_NAME IN ('k9_grant','k9_grant_event') AND d1.class IS NULL""")
        self.assertEqual(unclassified, '0')
        self.assertEqual(DB.value("SELECT COUNT(*) FROM data_class WHERE unit_id='0094'"), '18')
        counts = DB.value("SELECT CONCAT((SELECT COUNT(*) FROM k9_grant),'/',(SELECT COUNT(*) FROM k9_grant_event))")
        DB.sql((FOUNDATION / 'k9-wallet-grant.sql').read_text(encoding='utf-8'))
        self.assertEqual(DB.value("SELECT CONCAT((SELECT COUNT(*) FROM k9_grant),'/',"
                                  "(SELECT COUNT(*) FROM k9_grant_event))"), counts)


if __name__ == '__main__':
    unittest.main(verbosity=2)
