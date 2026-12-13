# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 2001358, condition P6 of the R7 of unit 0095 v2 (finding N6) with condition C3 of its second round (R2-6). A
SIGNAL in a 0095 procedure undoes only its own statement, not the rows the procedure wrote before it, and an answer of 0
(approved, issued, bound, released) undoes nothing. After every k9_slot_* refusal and every answer of 0 the broker undoes
what the procedure wrote: the whole transaction (connect, remove, the identity approval of a store, a rotate or a
connect) or the binding step back to its savepoint (the binding of a store or a rotate, which keeps the key saved
without a binding, contract V2 point 1.2). No transaction stays open.

Each procedure the broker calls (k9_api_slot_bind, k9_xai_slot_issue, k9_xai_slot_approve, k9_api_slot_release) is
made, on demand and after all its writes, either to refuse with each k9_slot_* code or to answer 0 in place of its final
answer of 1. The test compares the tables the procedure writes before and after, checks that the fault came inside an
open transaction and that the broker's connection that got it is closed and holds no transaction. A table outside the
transaction (MyISAM) records each fault, so the record outlives the rollback. Without a fault the same paths write those
tables, and a key that a fault left without a binding binds on connect (controls).

Runs like test_k9_broker_slot_db, on its fixture and database: only as root in a disposable container without
network, with NEXUS_K9_SLOT_QA=1. The procedures change only in this throwaway database."""
from contextlib import contextmanager
from pathlib import Path
import re
import sys
import time
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_k9_broker_slot_db as slot  # noqa: E402

base, scalar = slot.base, slot.scalar
PROCEDURES = ('k9_api_slot_bind', 'k9_xai_slot_issue', 'k9_xai_slot_approve', 'k9_api_slot_release')
ZERO = 'qa_zero'  # the fault that answers 0 instead of refusing
WRITES = {}
WRITE = re.compile(r'\b(?:INSERT(?:\s+IGNORE)?\s+INTO|REPLACE\s+INTO|UPDATE|DELETE\s+FROM)\s+`?([a-z0-9_]+)', re.I)
FAULT = """BEGIN DECLARE qa_code VARCHAR(64) DEFAULT NULL;
 SET @qa_zero=NULL;
 SET qa_code=(SELECT f.code FROM qa_slot_fault f WHERE f.proc_name='{name}');
 IF qa_code IS NOT NULL THEN
  INSERT INTO qa_slot_fault_hit(proc_name,code,conn,in_trx) VALUES('{name}',qa_code,CONNECTION_ID(),@@in_transaction);
  IF qa_code='{zero}' THEN SET @qa_zero=1;
  ELSE SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT=qa_code;
  END IF;
 END IF;
END;
"""


def setUpModule():
    slot.setUpModule()
    inject()


def tearDownModule():
    slot.tearDownModule()


def load_tests(loader, tests, pattern):
    """Only the test of this file, not the ones BrokerRollback inherits from BrokerSlot."""
    return unittest.TestSuite([BrokerRollback('test_every_k9_slot_refusal_rolls_back_what_the_procedure_wrote')])


def inject():
    """Each procedure the broker calls refuses on demand (a row of qa_slot_fault) after all its writes, right before its
    final answer, or answers 0 there (ZERO). qa_slot_fault_hit is MyISAM: the record of a fault outlives the rollback."""
    with base.tx('root') as c:
        c.execute('CREATE TABLE qa_slot_fault(proc_name VARCHAR(64) PRIMARY KEY,code VARCHAR(64) NOT NULL) ENGINE=InnoDB')
        c.execute("""CREATE TABLE qa_slot_fault_hit(id INT AUTO_INCREMENT PRIMARY KEY,proc_name VARCHAR(64) NOT NULL,
                     code VARCHAR(64) NOT NULL,conn BIGINT NOT NULL,in_trx INT NOT NULL) ENGINE=MyISAM""")
        c.execute("""SELECT TABLE_NAME,ENGINE FROM information_schema.TABLES WHERE TABLE_SCHEMA='nexus'
                     AND TABLE_TYPE='BASE TABLE'""")
        engines = {row['TABLE_NAME']: row['ENGINE'] for row in c.fetchall()}
        assert engines['qa_slot_fault_hit'] == 'MyISAM', engines['qa_slot_fault_hit']
        for name in PROCEDURES:
            c.execute('SHOW CREATE PROCEDURE ' + name)
            shown = c.fetchone()
            body = shown['Create Procedure']
            WRITES[name] = frozenset(WRITE.findall(body)) & set(engines)
            assert all(engines[table] == 'InnoDB' for table in WRITES[name]), (name, WRITES[name])
            c.execute("""SELECT User,Host FROM mysql.procs_priv WHERE Db='nexus' AND Routine_name=%s
                         AND Routine_type='PROCEDURE'""", (name,))
            grantees = c.fetchall()
            assert body.startswith('CREATE DEFINER=`root`@`localhost` PROCEDURE'), (name, body[:80])
            at = body.rindex('\n SELECT 1 AS ') + 1
            end = body.index(';', at) + 1
            final = body[at:end]
            assert '\n' not in final and body[end:].strip() == 'END', (name, final, body[end:end + 40])
            answer = ' IF @qa_zero=1 THEN SET @qa_zero=NULL;%s\n ELSE%s\n END IF;' % (
                final.replace(' SELECT 1 AS ', ' SELECT 0 AS ', 1), final)
            c.execute('SET SESSION sql_mode=%s', (shown['sql_mode'],))
            c.execute('CREATE OR REPLACE' + body[len('CREATE'):at] + FAULT.format(name=name, zero=ZERO) + answer
                      + body[end:])
            for grantee in grantees:
                who = ('`%s`' % grantee['User'] if not grantee['Host']
                       else "'%s'@'%s'" % (grantee['User'], grantee['Host']))
                c.execute('GRANT EXECUTE ON PROCEDURE nexus.%s TO %s' % (name, who))
    assert all(WRITES.values()), WRITES
    print('INFO write sets ' + '; '.join('%s: %s' % (n, ','.join(sorted(WRITES[n]))) for n in PROCEDURES), flush=True)


class BrokerRollback(slot.BrokerSlot):
    @staticmethod
    def sums(tables):
        with base.tx('root') as c:
            c.execute('CHECKSUM TABLE ' + ','.join(sorted(tables)))
            return {row['Table'].split('.', 1)[1]: row['Checksum'] for row in c.fetchall()}

    @staticmethod
    def changed(before, after):
        return {table for table in before if after[table] != before[table]}

    @staticmethod
    def hits():
        return scalar('SELECT COUNT(*) FROM qa_slot_fault_hit')

    @staticmethod
    def generations(account):
        return [(r['account_generation'], r['state']) for r in BrokerRollback.binding(account)]

    def closed(self, conn, label):
        """The broker's database connection that got the fault ends, holds no InnoDB transaction, and no connection
        of the broker's database user holds one."""
        end = time.monotonic() + 10
        while scalar('SELECT COUNT(*) FROM information_schema.PROCESSLIST WHERE ID=%s', (conn,)):
            self.assertLess(time.monotonic(), end, label + ': the connection stays open')
            time.sleep(0.02)
        self.assertEqual(scalar('SELECT COUNT(*) FROM information_schema.INNODB_TRX WHERE trx_mysql_thread_id=%s',
                                (conn,)), 0, label)
        self.assertEqual(scalar("""SELECT COUNT(*) FROM information_schema.INNODB_TRX t
                                   JOIN information_schema.PROCESSLIST p ON p.ID=t.trx_mysql_thread_id
                                   WHERE p.USER='qak9'"""), 0, label)

    @contextmanager
    def faulted(self, proc, code, unchanged):
        """proc refuses once with code, or answers 0 (ZERO). Afterwards: exactly that fault, inside an open transaction;
        the tables in unchanged as before; the connection that got it closed, no transaction of the broker left."""
        label = '%s %s' % (proc, code)
        before, hits = self.sums(unchanged), self.hits()
        with base.tx('root') as c:
            c.execute('INSERT INTO qa_slot_fault(proc_name,code) VALUES(%s,%s)', (proc, code))
        try:
            yield
        finally:
            with base.tx('root') as c:
                c.execute('DELETE FROM qa_slot_fault')
        self.assertEqual(self.hits(), hits + 1, label)
        with base.tx('root') as c:
            c.execute('SELECT proc_name,code,conn,in_trx FROM qa_slot_fault_hit ORDER BY id DESC LIMIT 1')
            hit = c.fetchone()
        self.assertEqual((hit['proc_name'], hit['code'], hit['in_trx']), (proc, code, 1), label)
        self.assertEqual(self.changed(before, self.sums(unchanged)), set(), label)
        self.closed(hit['conn'], label)

    def rotation(self, account, **extra):
        return dict(action='rotate', account_id=account, expected_generation=1, request_id=base.uid(),
                    credential='qa-only-' + uuid.uuid4().hex, **self.consent, **extra)

    def test_every_k9_slot_refusal_rolls_back_what_the_procedure_wrote(self):
        bind, issue, approve, release = (WRITES[name] for name in PROCEDURES)
        own = {'k9_account', 'k9_request', 'k9_consent', 'k9_identity_approval'}
        every = bind | issue | approve | release
        # Control: without a fault the same paths write the tables compared below.
        before = self.sums(every)
        bound = self.store()
        self.assertEqual([r['state'] for r in self.binding(bound)], ['active'])
        middle = self.sums(every)
        self.assertTrue(self.changed(before, middle) & (bind - own))
        xai = self.store('grok', 'xai_vault_api', identity_confirm=self.confirm)
        self.assertEqual([r['state'] for r in self.binding(xai)], ['active'])
        after = self.sums(every)
        self.assertTrue(self.changed(middle, after) & (issue - own))
        self.assertIn('k9_identity_approval', self.changed(middle, after))
        unbound_xai = self.store('grok', 'xai_vault_api')  # saved without the identity confirmation: no place yet
        self.assertEqual(self.binding(unbound_xai), [])
        codes = sorted(base.broker.SLOT_CODES) + [ZERO]
        account = rotated = xai_rotated = None
        for code in codes:
            refused = base.broker.SLOT_CODES.get(code, 'conflict')
            # store, binding step (keep): back to its savepoint, the key stays saved without a binding.
            with self.faulted('k9_api_slot_bind', code, bind - own):
                account = self.store()
            self.assertEqual((self.binding(account), self.granted(account)), ([], 0), code)
            # connect: the whole transaction, its request record included.
            with self.faulted('k9_api_slot_bind', code, bind | {'k9_account', 'k9_request'}):
                self.refused(lambda d: self.b.connect(d), dict(action='connect', account_id=account,
                             expected_generation=1, request_id=base.uid(), actor=base.ACTOR), refused)
            # rotate, binding step (keep) after the old binding ended: back to its savepoint, the new generation stays
            # saved without a binding; of the binding tables only k9_connection changes (the old binding's end).
            rotated = self.store()
            with self.faulted('k9_api_slot_bind', code, bind - own - {'k9_connection'}):
                answer = self.b.rotate(self.rotation(rotated))
            self.assertEqual((answer['generation'], answer['state']), (2, 'key_saved'), code)
            self.assertEqual((self.generations(rotated), self.granted(rotated)), ([(1, 'superseded')], 0), code)
            # xAI store: the identity approval refused ends the store's first transaction; nothing is saved.
            with self.faulted('k9_xai_slot_approve', code, approve | {'k9_account', 'k9_request', 'k9_consent'}):
                self.refused(lambda d: self.b.store(d), dict(action='store', provider='grok',
                             access_method='xai_vault_api', label='QA', credential='qa-only-' + uuid.uuid4().hex,
                             request_id=base.uid(), **self.consent, identity_confirm=self.confirm), refused)
            # xAI store: the target issue refused goes back to the savepoint; the key stays saved without a binding.
            with self.faulted('k9_xai_slot_issue', code, (issue | bind) - own):
                saved = self.store('grok', 'xai_vault_api', identity_confirm=self.confirm)
            self.assertEqual((self.binding(saved), self.granted(saved)), ([], 0), code)
            # xAI rotate: the identity approval refused ends its first transaction, nothing is written and the old
            # binding stays; the target issue refused goes back to the savepoint, the new generation saved unbound.
            xai_rotated = self.store('grok', 'xai_vault_api', identity_confirm=self.confirm)
            with self.faulted('k9_xai_slot_approve', code,
                              approve | {'k9_account', 'k9_request', 'k9_consent', 'k9_connection'}):
                self.refused(lambda d: self.b.rotate(d), self.rotation(xai_rotated, identity_confirm=self.confirm),
                             refused)
            self.assertEqual(self.generations(xai_rotated), [(1, 'active')], code)
            with self.faulted('k9_xai_slot_issue', code, (issue | bind) - own - {'k9_connection'}):
                answer = self.b.rotate(self.rotation(xai_rotated, identity_confirm=self.confirm))
            self.assertEqual((answer['generation'], answer['state']), (2, 'key_saved'), code)
            self.assertEqual((self.generations(xai_rotated), self.granted(xai_rotated)), ([(1, 'superseded')], 0),
                             code)
            # xAI connect: the approval or the issue refused, the whole transaction (the approval row included).
            for proc in ('k9_xai_slot_approve', 'k9_xai_slot_issue'):
                with self.faulted(proc, code, approve | issue | bind | {'k9_account', 'k9_request'}):
                    self.refused(lambda d: self.b.connect(d), dict(action='connect', account_id=unbound_xai,
                                 expected_generation=1, request_id=base.uid(), actor=base.ACTOR,
                                 identity_confirm=self.confirm), refused)
            # remove: the release refused, the whole transaction; the account and its place stay.
            with self.faulted('k9_api_slot_release', code, release | {'k9_account', 'k9_connection', 'k9_request'}):
                self.refused(lambda d: self.b.remove(d), dict(action='remove', account_id=bound,
                             expected_generation=1, request_id=base.uid(), confirm=True), refused)
            self.assertEqual([r['state'] for r in self.binding(bound)], ['active'], code)
        self.assertEqual(self.hits(), 10 * len(codes))
        # Control: the faulted paths go through without a fault; a key a fault left without a binding (a store, a
        # rotation after the old binding ended, of DeepSeek and of xAI) binds on the owner's connect.
        self.assertTrue(self.connect(account)['bound'])
        self.assertTrue(self.connect(unbound_xai, identity_confirm=self.confirm)['bound'])
        self.assertTrue(self.connect(rotated, generation=2)['bound'])
        self.assertEqual(self.generations(rotated), [(1, 'superseded'), (2, 'active')])
        self.assertTrue(self.connect(xai_rotated, generation=2, identity_confirm=self.confirm)['bound'])
        self.assertEqual(self.generations(xai_rotated), [(1, 'superseded'), (2, 'active')])
        before = self.sums(release)
        removed = self.b.remove(dict(action='remove', account_id=bound, expected_generation=1,
                                     request_id=base.uid(), confirm=True))
        self.assertEqual(removed['state'], 'removed')
        self.assertTrue(self.changed(before, self.sums(release)))
        self.assertEqual(self.hits(), 10 * len(codes))


if __name__ == '__main__':
    unittest.main(verbosity=2)
