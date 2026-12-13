#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 data restore test (skúška obnovy údajov K9) for Infra L0 r5, scope of the Codex review r4 point 6.

Run it only through tools/test-k9-restore.sh (root in a disposable container without network). It reuses the K9
integration harness: real OpenBao 2.7.3 with the production configuration, real MariaDB with the registered schema,
the K9 units under their own Linux UIDs, a mock provider on loopback and synthetic canary keys only.

A copy is a cold copy of the whole MariaDB data directory and the whole OpenBao storage, taken while every service,
OpenBao and MariaDB are stopped, the same moment for both (as a snapshot of the whole disk). A restore puts one or
both directories back and boots in the order of VM 119: MariaDB, OpenBao sealed, the units with a fresh credential
(the broker starts with the vault sealed), the restore procedure's step when the case needs it
(k9-admin.py after-restore), unseal. The broker is not restarted: it reconciles MariaDB and OpenBao by itself when
the vault becomes ready, and the boot ends when its reconcile line (counts only) is in its journal.

The output is metadata only: yes/no, HTTP and error codes, states, generations, KV versions, times and synthetic
account UUIDs. Never a key, a token or a digest of a key."""
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
import k9_integration_qa as qa  # noqa: E402
from k9_integration_qa import QA, OVERLAY, CONSENT, sha, wait_for  # noqa: E402

KEYS = ('p1', 'q1', 'q2', 'q3', 'r1', 's1', 'n1', 'n2', 'u1', 'u2', 'x1', 'tmp')
COPIES = None
RESULTS, FAILED = [], []
# The cut of the database step right after the vault write of one rotation (item 2): the second transaction of
# rotate() raises, exactly as a stop or a lost database connection between the two writes would leave it.
CUT = ("CREATE TRIGGER qa_k9_cut BEFORE UPDATE ON k9_account FOR EACH ROW "
       "IF NEW.account_id = '%s' AND NEW.generation > OLD.generation THEN "
       "SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'qa: database step cut after the vault write'; END IF")


def utc():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


def mask(text):
    for item in list(QA.canaries.values()) + list(QA.tokens):
        text = text.replace(item, '<masked>')
    return text


def record(item, name, ok, critical=True, **meta):
    """One result line. critical=False marks an observation (zistenie) that does not fail the run."""
    entry = {'bod': str(item), 'kontrola': name, 'vysledok': 'ano' if ok else 'nie',
             'druh': 'kriticka' if critical else 'zistenie', 'cas': utc()}
    entry.update(meta)
    text = json.dumps(entry, ensure_ascii=False, sort_keys=True)
    if any(value in text for value in list(QA.canaries.values()) + list(QA.tokens)):
        raise AssertionError('a secret value reached a result line')
    RESULTS.append(entry)
    if not ok and critical:
        FAILED.append('%s: %s' % (item, name))
    print('RESULT ' + text, flush=True)
    return ok


class Restore(qa.Scenario):
    """The restore scenarios on one installation (machine = MariaDB + OpenBao + the K9 units)."""

    mariadb = None

    def __init__(self, *args):
        super().__init__(*args)
        self.acc = {}
        self.copy0 = self.copy1 = None
        self.p_connection = self.p_generation = None
        self.t0 = {}
        self.step = None

    # ---- machine -------------------------------------------------------------------------------------------
    def db_dir(self):
        return Path(self.sock).parent / 'db'

    def db_stop(self):
        import pymysql
        base = Path(self.sock).parent
        if not Path(self.sock).exists():
            return
        conn = pymysql.connect(unix_socket=self.sock, user='root')
        try:
            with conn.cursor() as cur:
                cur.execute('SHUTDOWN')
        except pymysql.MySQLError:
            pass
        finally:
            try:
                conn.close()
            except Exception:
                pass
        wait_for(lambda: not (base / 'pid').exists() and not Path(self.sock).exists(), 'MariaDB stop', 180)
        if self.mariadb is not None:
            self.mariadb.wait(60)
            self.mariadb = None

    def db_start(self):
        base = Path(self.sock).parent
        with open(QA.logs / 'mariadb.log', 'ab') as log:
            self.mariadb = subprocess.Popen(
                ['/usr/sbin/mariadbd', '--no-defaults', '--skip-networking', '--user=root', '--basedir=/usr',
                 '--datadir=' + str(base / 'db'), '--socket=' + self.sock, '--pid-file=' + str(base / 'pid')],
                env=self.env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        wait_for(lambda: Path(self.sock).is_socket() and self.sql('SELECT 1') == '1', 'MariaDB start', 180)

    def machine_stop(self):
        for name in list(self.services):
            self.services.pop(name).stop()
        self.bao.stop()
        for sock in self.sockets.values():
            sock.close()
        self.sockets.clear()
        for path in (qa.RUN, qa.LEASES):
            shutil.rmtree(path, ignore_errors=True)
        self.db_stop()

    @staticmethod
    def reconciles():
        log = QA.logs / 'broker.log'
        return log.read_bytes().count(b'k9-broker: reconcile held=') if log.exists() else 0

    def machine_start(self, before_unseal=None):
        """Boot order of VM 119: MariaDB, OpenBao (sealed), the units with a fresh credential (the broker starts with
        the vault sealed), the restore procedure's step if any, unseal; no broker restart. The broker reconciles by
        itself when the vault becomes ready; returns the step's output (counts) or None."""
        self.db_start()
        qa.runtime_dirs()
        self.bao.start()
        self.credential = self.deliver(self.doc)
        self.services_up()
        step = before_unseal() if before_unseal else None
        mark = self.reconciles()
        self.bao.unseal(self.key)
        wait_for(lambda: self.reconciles() > mark, 'broker reconcile after the unseal', 60)
        return step

    def copy(self, name):
        target = COPIES / name
        target.mkdir(mode=0o700)
        subprocess.run(['cp', '-a', str(self.db_dir()), str(target / 'db')], check=True)
        subprocess.run(['cp', '-a', str(qa.VAULT_DATA), str(target / 'vault')], check=True)
        return target

    def put_back(self, db=None, vault=None):
        if db is not None:
            shutil.rmtree(self.db_dir())
            subprocess.run(['cp', '-a', str(db / 'db'), str(self.db_dir())], check=True)
        if vault is not None:
            for child in qa.VAULT_DATA.iterdir():
                if child.is_dir() and not child.is_symlink():
                    shutil.rmtree(child)
                else:
                    child.unlink()
            subprocess.run(['cp', '-a', str(vault / 'vault') + '/.', str(qa.VAULT_DATA)], check=True)

    def restart_from(self, db=None, vault=None, before_unseal=None):
        """Stop the machine, put the copies back, boot; returns the boot seconds (and keeps the step's output)."""
        self.machine_stop()
        self.put_back(db, vault)
        began = time.monotonic()
        self.step = self.machine_start(before_unseal)
        return round(time.monotonic() - began, 1)

    def after_restore(self):
        """The restore procedure's step after a joint restore of an older copy, before the unseal."""
        return self.admin('after-restore', '--mariadb-socket', self.sock)

    # ---- metadata ------------------------------------------------------------------------------------------
    def db_row(self, account):
        row = self.sql("SELECT state, IFNULL(reason,'-'), generation, kv_version FROM k9_account "
                       "WHERE account_id='%s'" % account)
        if not row:
            return {'db_stav': 'nie je'}
        state, reason, generation, kv = row.split('\t')
        return {'db_stav': state, 'db_dovod': reason, 'db_generacia': int(generation), 'db_kv': int(kv)}

    def bao_meta(self, provider, account):
        try:
            meta = self.vault.call('GET', 'nexus/metadata/' + self.entry(provider, account), None, self.root)['data']
        except self.vault.VaultError as exc:
            assert exc.status == 404, exc.status
            return {'trezor_aktualna': 0, 'trezor_zive': []}
        live = sorted(int(n) for n, v in meta['versions'].items()
                      if not v.get('destroyed') and not v.get('deletion_time'))
        return {'trezor_aktualna': int(meta['current_version']), 'trezor_zive': live}

    def leaves(self):
        found = set()
        for provider, (method, _) in OVERLAY.items():
            try:
                keys = self.vault.call('LIST', 'nexus/metadata/nxv-%s/%s/%s' % (provider, provider, method), None,
                                       self.root)['data']['keys']
            except self.vault.VaultError as exc:
                assert exc.status == 404, exc.status
                keys = []
            found.update(key.rstrip('/') for key in keys)
        return found

    def holds(self, provider, account, name):
        """Whether the current vault version holds the named synthetic key (compared here, never printed)."""
        return self.stored(provider, account)[1] == QA.canaries[name]

    def state_of(self, account):
        status, answer = self.api({'action': 'status', 'account_id': account})
        if status != 200:
            return {'http': status, 'kod': answer.get('error')}
        out = {'http': 200, 'stav': answer['state'], 'generacia': answer['generation']}
        if 'reason' in answer:
            out['dovod'] = answer['reason']
        return out

    def describe(self, labels):
        out = {}
        for label in labels:
            provider, account = self.acc[label]
            entry = {'ucet': account}
            entry.update(self.db_row(account))
            entry.update(self.bao_meta(provider, account))
            entry.update({'konzola_' + k: v for k, v in self.state_of(account).items()})
            out[label] = entry
        return out

    def verify_result(self, account, generation):
        body = {'action': 'verify', 'account_id': account, 'expected_generation': generation,
                'request_id': str(uuid.uuid4())}
        status, answer = self.api(body)
        if status != 200:
            return {'http': status, 'kod': answer.get('error')}
        final = {}

        def done():
            final.clear()
            final.update(self.expect({'action': 'result', 'request_id': body['request_id']}, 200))
            return final.get('state') in ('ready', 'failed')
        wait_for(done, 'verification', 120)
        out = {'http': 200, 'stav': final['state']}
        if 'reason' in final:
            out['dovod'] = final['reason']
        return out

    def used(self, since, name):
        """Whether the provider received the named synthetic key since the given call count."""
        return sha(QA.canaries[name]) in [call[0] for call in self.provider.seen()[since:]]

    def alias(self, account):
        answer = self.vault.call('POST', 'sys/audit-hash/nexus', {'input': account}, self.root)
        return answer.get('hash') or answer['data']['hash']

    def minted(self, label):
        provider, account = self.acc[label]
        return self.readers_minted(OVERLAY[provider][0]).get(self.alias(account), 0)

    def rotate_body(self, label, generation, name):
        return {'action': 'rotate', 'account_id': self.acc[label][1], 'credential': QA.canaries[name], **CONSENT,
                'expected_generation': generation, 'request_id': str(uuid.uuid4())}

    def remove_account(self, label, generation):
        return self.api({'action': 'remove', 'account_id': self.acc[label][1], 'expected_generation': generation,
                         'confirm': True, 'request_id': str(uuid.uuid4())})

    def make(self, label, provider, name):
        _, answer = self.store(provider, QA.canaries[name], 'Obnova ' + label)
        self.acc[label] = (provider, answer['account_id'])
        self.verified(answer['account_id'], 1)
        assert self.last_key() == sha(QA.canaries[name])
        return answer['account_id']

    def work_p(self, prompt):
        answer = self.work(self.p_connection, self.p_generation, prompt)
        return answer == {'text': 'ok:' + sha(prompt)[:16]}, answer

    # ---- phases --------------------------------------------------------------------------------------------
    def phase_a(self):
        """T0: four synthetic accounts, P on DeepSeek (work path), Q, R, S on Groq, each in its own K9 place
        (unit 0095)."""
        self.make('P', 'deepseek', 'p1')
        self.p_connection = self.status(self.acc['P'][1])['connection_id']
        self.p_generation = self.generation(self.p_connection)
        for label, name in (('Q', 'q1'), ('R', 'r1'), ('S', 's1')):
            self.make(label, 'groq', name)
        ok, _ = self.work_p('Pred kópiou')
        self.t0 = self.describe('PQRS')
        record(0, 'východiskový stav T0: účty P, Q, R, S uložené a overené (ready), práca cez P', ok, ucty=self.t0)

    def phase_b(self):
        """Item 1: the joint copy T0 of MariaDB and OpenBao."""
        began = time.monotonic()
        self.machine_stop()
        self.copy0 = self.copy('T0')
        copied = time.monotonic()
        self.machine_start()
        ok, _ = self.work_p('Po kópii T0')
        record(1, 'spoločná kópia T0: MariaDB aj OpenBao v tom istom okamihu (všetko zastavené, celé dátové adresáre)',
               ok, zastavenie_a_kopia_s=round(copied - began, 1), start_s=round(time.monotonic() - copied, 1))

    def phase_c(self):
        """Changes after the copy: Q rotated q1 -> q2, R removed, N stored; then the later copy T1."""
        body = self.rotate_body('Q', 1, 'q2')
        status, answer = self.api(dict(body))
        rotated = status == 200 and answer.get('generation') == 2
        verified = self.verify_result(self.acc['Q'][1], 2)
        q_ok = verified.get('stav') == 'ready' and self.last_key() == sha(QA.canaries['q2'])
        q_versions = self.bao_meta('groq', self.acc['Q'][1])
        status, answer = self.remove_account('R', 1)
        r_ok = status == 200 and answer.get('state') == 'removed' and self.stored('groq', self.acc['R'][1]) == (0, None)
        self.make('N', 'groq', 'n1')
        p_ok, _ = self.work_p('Po zmenách')
        record(3, 'zmeny po kópii T0: Q rotovaný (generácia 2, verzia 1 zničená), R odobratý (list zničený), N nový, '
                  'práca cez P', rotated and q_ok and r_ok and p_ok, Q_trezor=q_versions,
               R_trezor=self.bao_meta('groq', self.acc['R'][1]), N=self.describe('N')['N'])
        self.machine_stop()
        self.copy1 = self.copy('T1')
        record(4, 'neskoršia kópia T1 (MariaDB a OpenBao po zmenách) pre skúšky nesúladu', True)

    def phase_d(self):
        """Items 3 and 4: MariaDB T1 with OpenBao T0 (a later database write than the vault, PITR forward)."""
        boot = self.restart_from(vault=self.copy0)
        seen = len(self.provider.seen())
        P, Q, R, S, N = (self.acc[k][1] for k in 'PQRSN')
        minted = {label: self.minted(label) for label in 'QN'}
        view = self.describe('QSN')
        r_view, r_bao, r_db = self.state_of(R), self.bao_meta('groq', R), self.db_row(R)
        listing = [entry['account_id'] for entry in self.expect({'action': 'list'}, 200)['accounts']]
        record(4, 'MariaDB T1 + OpenBao T0: nesúlad rozpoznaný v údajoch (kv_version v MariaDB > verzia v trezore pre '
                  'Q a N)', view['Q']['db_kv'] > view['Q']['trezor_aktualna'] and view['N']['db_kv'] > view['N'][
                      'trezor_aktualna'], boot_s=boot, Q=view['Q'], N=view['N'])
        record(4, 'zreteľný stav účtu hneď po odpečatení, bez overenia: konzola ukazuje Q a N failed/vault_unavailable, '
                  'S ready', all(view[k].get('konzola_stav') == 'failed' and view[k].get('konzola_dovod') ==
                                 'vault_unavailable' for k in 'QN') and view['S'].get('konzola_stav') == 'ready',
               Q_konzola=[view['Q'].get('konzola_stav'), view['Q'].get('konzola_dovod')],
               N_konzola=[view['N'].get('konzola_stav'), view['N'].get('konzola_dovod')],
               S_konzola=view['S'].get('konzola_stav'))
        record(3, 'starý kľúč q1 vrátený obnovou trezoru: broker ho pri zosúladení po odpečatení zničil (verzia 1 už '
                  'nie je živá)', view['Q']['trezor_zive'] == [],
               Q_trezor={k: view['Q'][k] for k in ('trezor_aktualna', 'trezor_zive')})
        verified_q = self.verify_result(Q, 2)
        verified_n = self.verify_result(N, 1)
        quiet = len(self.provider.seen()) == seen and all(self.minted(label) == minted[label] for label in 'QN')
        record(4, 'overenie Q a N: failed/vault_unavailable, poskytovateľ nevolaný, žiadny čítací token',
               verified_q == {'http': 200, 'stav': 'failed', 'dovod': 'vault_unavailable'}
               and verified_n == {'http': 200, 'stav': 'failed', 'dovod': 'vault_unavailable'} and quiet,
               Q=verified_q, N=verified_n, Q_stav_po=self.state_of(Q), N_stav_po=self.state_of(N))
        record(3, 'odobratý R ostáva odobratý: stav 404 not_found, nie je v zozname', r_view == {
            'http': 404, 'kod': 'not_found'} and R not in listing, R_db=r_db, R_konzola=r_view)
        record(3, 'list odobratého R, ktorý obnova trezoru vrátila, broker pri zosúladení zničil', r_bao ==
               {'trezor_aktualna': 0, 'trezor_zive': []}, R_trezor=r_bao)
        verified_s = self.verify_result(S, 1)
        s_key = self.last_key() == sha(QA.canaries['s1'])
        p_ok, _ = self.work_p('Po obnove trezoru T0')
        record(4, 'nezmenené účty fungujú bez nového kľúča: overenie S ready s jeho kľúčom, práca cez P',
               verified_s == {'http': 200, 'stav': 'ready'} and s_key and p_ok, S=verified_s)
        record(3, 'po obnove trezoru sa nepoužil starý q1 ani kľúč odobratého r1',
               not self.used(seen, 'q1') and not self.used(seen, 'r1'))
        # The authorized remedy: the owner enters the key again.
        body = self.rotate_body('Q', 2, 'q3')
        status, answer = self.api(dict(body))
        q_rot = status == 200 and answer.get('generation') == 3 and answer.get('state') == 'key_saved'
        q_ver = self.verify_result(Q, 3)
        q_ok = q_rot and q_ver == {'http': 200, 'stav': 'ready'} and self.last_key() == sha(QA.canaries['q3']) \
            and self.holds('groq', Q, 'q3')
        body = self.rotate_body('N', 1, 'n2')
        status, answer = self.api(dict(body))
        n_rot = status == 200 and answer.get('generation') == 2
        n_ver = self.verify_result(N, 2)
        n_ok = n_rot and n_ver == {'http': 200, 'stav': 'ready'} and self.last_key() == sha(QA.canaries['n2'])
        self.no_leases()
        record(4, 'autorizovaná náprava: vlastník zadá kľúč znova (Q generácia 3, N generácia 2), overenie ready s novým '
                  'kľúčom, starší obsah trezoru zničený', q_ok and n_ok, Q=self.describe('Q')['Q'],
               N=self.describe('N')['N'])

    def phase_d2(self):
        """Mismatch the other way (MariaDB T0 with OpenBao T1, the restore order forbids it): no key is used."""
        boot = self.restart_from(db=self.copy0, vault=self.copy1)
        seen = len(self.provider.seen())
        Q, R, N = (self.acc[k][1] for k in 'QRN')
        minted = {label: self.minted(label) for label in 'QR'}
        view = self.describe('QR')
        n_bao, n_db = self.bao_meta('groq', N), self.db_row(N)
        record(3, 'opačný nesúlad: zreteľný stav hneď po odpečatení, konzola ukazuje Q a R failed/vault_unavailable',
               all(view[k].get('konzola_stav') == 'failed' and view[k].get('konzola_dovod') == 'vault_unavailable'
                   for k in 'QR'), boot_s=boot,
               Q_konzola=[view['Q'].get('konzola_stav'), view['Q'].get('konzola_dovod')],
               R_konzola=[view['R'].get('konzola_stav'), view['R'].get('konzola_dovod')])
        verified_q = self.verify_result(Q, 1)
        verified_r = self.verify_result(R, 1)
        quiet = len(self.provider.seen()) == seen and all(self.minted(label) == minted[label] for label in 'QR')
        record(3, 'opačný nesúlad (MariaDB T0 staršia ako OpenBao T1; postup obnovy ho zakazuje): Q ani R sa '
                  'nepoužijú, overenie failed/vault_unavailable, poskytovateľ nevolaný, žiadny čítací token',
               verified_q == verified_r == {'http': 200, 'stav': 'failed', 'dovod': 'vault_unavailable'} and quiet,
               Q=dict(view['Q'], overenie=verified_q), R=dict(view['R'], overenie=verified_r))
        record(3, 'kľúče q1 a r1 sú v OpenBao T1 už zničené, nemožno ich znova aktivovať',
               view['Q']['trezor_zive'] == [2] and view['R']['trezor_zive'] == [])
        record(3, 'list N bez riadku v MariaDB (sirota zo zakázaného smeru obnovy) je zničený', n_db ==
               {'db_stav': 'nie je'} and n_bao['trezor_zive'] == [], critical=False, N_db=n_db, N_trezor=n_bao,
               poznamka='zvyškové riziko zakázaného smeru: broker zámerne nemá LIST (podmienka Codexa), sirotu nevie '
                        'nájsť; nepoužije sa, lebo bez riadku nie je účet ani čítací token')
        record(3, 'q1, r1 ani n1 sa pri opačnom nesúlade nepoužili',
               not any(self.used(seen, name) for name in ('q1', 'r1', 'n1')))

    def phase_e(self):
        """Items 1, 3 and 6: the joint restore of the older copy T0 (MariaDB and OpenBao from the same moment)."""
        began = time.monotonic()
        boot = self.restart_from(db=self.copy0, vault=self.copy0)
        seen = len(self.provider.seen())
        P, Q, R, S = (self.acc[k][1] for k in 'PQRS')
        ids_db = set(self.sql("SELECT account_id FROM k9_account WHERE state NOT IN ('removed','storing')").split())
        ids_bao = self.leaves()
        record(1, 'spoločná obnova T0: identifikátory účtov v MariaDB a v OpenBao súhlasia',
               ids_db == ids_bao == {P, Q, R, S}, ucty_db=len(ids_db), listy_trezor=len(ids_bao), boot_s=boot)
        now = self.describe('PQRS')
        agree = all(row['db_kv'] == row['trezor_aktualna'] and row['trezor_aktualna'] in row['trezor_zive']
                    for row in now.values())
        same = all(now[k][f] == self.t0[k][f] for k in 'PQRS'
                   for f in ('db_generacia', 'db_kv', 'trezor_aktualna', 'trezor_zive', 'db_stav'))
        record(1, 'verzie súhlasia: kv_version v MariaDB = aktuálna živá verzia v OpenBao; generácie, verzie a stavy '
                  'ako v T0', agree and same, ucty=now)
        record('3b', 'K9 sám rozpozná spoločnú obnovu staršej kópie (Q je opäť v stave T0 s kľúčom q1, odobratý R '
                     'je späť)', now['Q']['konzola_stav'] != 'ready' or now['R']['konzola_stav'] != 'ready',
               critical=False, Q_konzola=now['Q'].get('konzola_stav'), Q_generacia=now['Q']['db_generacia'],
               R_konzola=now['R'].get('konzola_stav'), Q_trezor_drzi_q1='ano' if self.holds('groq', Q, 'q1') else 'nie',
               poznamka='obe úložiská sú zo spoločnej staršej kópie navzájom v súlade, nič v nich nerozlíši obnovu; '
                        'rieši to krok postupu obnovy k9-admin.py after-restore pred odpečatením')
        # The restore procedure's step after a joint restore of an older copy, in its place in the boot (before the
        # unseal): k9-admin.py after-restore; every account waits for its owner, nothing is used before that.
        self.restart_from(before_unseal=self.after_restore)
        step = self.step
        held = self.describe('PQRS')
        p_refused = self.work(self.p_connection, self.p_generation, 'Pred rozhodnutím vlastníka')
        record('3b', 'krok postupu obnovy k9-admin.py after-restore pred odpečatením: všetky účty failed/'
                     'vault_unavailable aj po zosúladení, práca odmietnutá, poskytovateľ nevolaný',
               step == {'held': 4, 'accounts': 4, 'vault': 'sealed'}
               and all(row.get('konzola_stav') == 'failed' and row.get('konzola_dovod') == 'vault_unavailable'
                       for row in held.values()) and p_refused == {'error': 'conflict'}
               and len(self.provider.seen()) == seen, krok=step, praca=p_refused)
        # The owner decides per account.
        verified_s = self.verify_result(S, 1)
        s_ok = verified_s == {'http': 200, 'stav': 'ready'} and self.last_key() == sha(QA.canaries['s1'])
        back = round(time.monotonic() - began, 1)
        record(6, 'konkrétna syntetická položka S: po spoločnej obnove T0 generácia 1, kv_version 1 = verzia 1 v '
                  'OpenBao, overenie ready, poskytovateľ dostal očakávaný kľúč S',
               s_ok and now['S']['db_generacia'] == 1 and now['S']['db_kv'] == 1 and now['S']['trezor_aktualna'] == 1,
               ucet=S, pred_kopiou={k: self.t0['S'][k] for k in ('db_generacia', 'db_kv', 'trezor_aktualna')},
               po_obnove={k: now['S'][k] for k in ('db_generacia', 'db_kv', 'trezor_aktualna')},
               overenie=verified_s, poskytovatel_dostal_ocakavany_kluc='ano' if s_ok else 'nie',
               cas_od_zastavenia_po_ready_s=back)
        verified_p = self.verify_result(P, 1)
        p_ok, _ = self.work_p('Po spoločnej obnove T0')
        body = self.rotate_body('Q', 1, 'q2')
        status, answer = self.api(dict(body))
        q_rot = status == 200 and answer.get('generation') == 2
        verified_q = self.verify_result(Q, 2)
        q_ok = q_rot and verified_q == {'http': 200, 'stav': 'ready'} and self.last_key() == sha(QA.canaries['q2'])
        q_bao = self.bao_meta('groq', Q)
        status, answer = self.remove_account('R', 1)
        r_ok = status == 200 and answer.get('state') == 'removed' and self.stored('groq', R) == (0, None)
        record('3b', 'rozhodnutie vlastníka po obnove: P a S overené, Q dostal znova platný kľúč (generácia 2, q1 '
                     'zničený), R znova odobratý (list zničený)',
               verified_p == {'http': 200, 'stav': 'ready'} and p_ok and q_ok and q_bao['trezor_zive'] == [2] and r_ok,
               Q_trezor=q_bao)
        record('3b', 'po spoločnej obnove sa starý q1 ani kľúč odobratého r1 nepoužili',
               not self.used(seen, 'q1') and not self.used(seen, 'r1'))
        self.no_leases()

    def phase_f(self):
        """Item 2: interrupted writes (vault without database and database without vault) on the real broker path."""
        import pymysql
        U = self.make('U', 'groq', 'u1')
        body = self.rotate_body('U', 1, 'u2')
        conn = pymysql.connect(unix_socket=self.sock, user='root', database='nexus', autocommit=True)
        try:
            with conn.cursor() as cur:
                cur.execute(CUT % U)
            try:
                status, answer = self.api(dict(body))
            finally:
                with conn.cursor() as cur:
                    cur.execute('DROP TRIGGER qa_k9_cut')
        finally:
            conn.close()
        seen, minted = len(self.provider.seen()), self.minted('U')
        bao, db = self.bao_meta('groq', U), self.db_row(U)
        phase = self.sql("SELECT phase FROM k9_request WHERE request_id='%s'" % body['request_id'])
        consents = self.sql("SELECT COUNT(*) FROM k9_consent WHERE request_id='%s'" % body['request_id'])
        record(2, 'prerušený zápis – OpenBao bez MariaDB (rotácia U prerušená po zápise do trezoru): rozpoznaný v '
                  'údajoch (trezor verzia 2, MariaDB kv_version 1, požiadavka pending)',
               bao == {'trezor_aktualna': 2, 'trezor_zive': [1, 2]} and db.get('db_generacia') == 1
               and db.get('db_kv') == 1 and phase == 'pending', odpoved_http=status, odpoved_kod=answer.get('error'),
               trezor=bao, db=db, poziadavka=phase, suhlas_zaznamy=consents)
        view = self.state_of(U)
        record(2, 'zreteľný stav účtu hneď po prerušenom zápise: konzola failed/vault_unavailable (generácia 1)',
               view == {'http': 200, 'stav': 'failed', 'generacia': 1, 'dovod': 'vault_unavailable'}, konzola=view)
        verified = self.verify_result(U, 1)
        quiet = len(self.provider.seen()) == seen and self.minted('U') == minted
        record(2, 'počas nesúladu sa nepoužije starý u1 ani nový u2: overenie failed/vault_unavailable, žiadny čítací '
                  'token, poskytovateľ nevolaný',
               quiet and verified == {'http': 200, 'stav': 'failed', 'dovod': 'vault_unavailable'}, overenie=verified)
        self.broker(self.credential)
        after = self.state_of(U)
        record(2, 'reštart brokera počas nesúladu: zosúladenie ponechá U failed/vault_unavailable, trezor nezmenený',
               after == {'http': 200, 'stav': 'failed', 'generacia': 1, 'dovod': 'vault_unavailable'}
               and self.bao_meta('groq', U) == {'trezor_aktualna': 2, 'trezor_zive': [1, 2]}, konzola=after,
               trezor=self.bao_meta('groq', U))
        status, answer = self.api(dict(body))
        verified = self.verify_result(U, 2)
        bao = self.bao_meta('groq', U)
        ok = status == 200 and answer.get('generation') == 2 and verified == {'http': 200, 'stav': 'ready'} \
            and self.last_key() == sha(QA.canaries['u2']) and bao == {'trezor_aktualna': 2, 'trezor_zive': [2]} \
            and self.sql("SELECT phase FROM k9_request WHERE request_id='%s'" % body['request_id']) == 'done'
        record(2, 'autorizovaná náprava: tá istá požiadavka vlastníka znova (request_id) dokončí rotáciu, u1 zničený, '
                  'overenie ready s u2', ok, odpoved_http=status, trezor=bao, db=self.db_row(U))
        record(2, 'starý u1 sa po prerušení nepoužil', not self.used(seen, 'u1'))
        # Database without vault: the vault refuses the write of a store (a deny rule for the time of one request).
        policy = self.vault.call('GET', 'sys/policies/acl/k9-broker', None, self.root)['data']['policy']
        deny = policy + '\npath "nexus/data/nxv-groq/groq/groq_vault_api/*" { capabilities = ["deny"] }\n'
        body = {'action': 'store', 'provider': 'groq', 'access_method': OVERLAY['groq'][0], 'label': 'Obnova X',
                'credential': QA.canaries['x1'], **CONSENT, 'expected_model': qa.default_model('groq'),
                'request_id': str(uuid.uuid4())}
        self.vault.call('PUT', 'sys/policies/acl/k9-broker', {'policy': deny}, self.root)
        try:
            status, answer = self.api(dict(body))
        finally:
            self.vault.call('PUT', 'sys/policies/acl/k9-broker', {'policy': policy}, self.root)
        same = self.vault.call('GET', 'sys/policies/acl/k9-broker', None, self.root)['data']['policy'] == policy
        row = self.sql("SELECT account_id, state, kv_version FROM k9_account WHERE label='Obnova X'").split('\t')
        assert len(row) == 3, row
        X = row[0]
        self.acc['X'] = ('groq', X)
        bao = self.bao_meta('groq', X)
        listing = [entry['account_id'] for entry in self.expect({'action': 'list'}, 200)['accounts']]
        result = self.expect({'action': 'result', 'request_id': body['request_id']}, 200)
        record(2, 'prerušený zápis – MariaDB bez OpenBao (uloženie X, zápis do trezoru odmietnutý): účet ostáva '
                  'neviditeľný v stave storing, v trezore nič',
               same and row[1] == 'storing' and bao == {'trezor_aktualna': 0, 'trezor_zive': []} and X not in listing,
               odpoved_http=status, odpoved_kod=answer.get('error'), db_stav=row[1], trezor=bao,
               v_zozname='ano' if X in listing else 'nie', vysledok_poziadavky=result.get('state'))
        status, answer = self.api(dict(body))
        verified = self.verify_result(X, 1)
        ok = status == 200 and answer.get('state') == 'key_saved' and answer.get('account_id') == X \
            and verified == {'http': 200, 'stav': 'ready'} and self.last_key() == sha(QA.canaries['x1']) \
            and self.bao_meta('groq', X) == {'trezor_aktualna': 1, 'trezor_zive': [1]}
        record(2, 'autorizovaná náprava: tá istá požiadavka uloženia znova dokončí účet X (verzia 1), overenie ready',
               ok, odpoved_http=status, db=self.db_row(X))
        self.no_leases()

    def phase_g(self):
        """Item 5: a sealed vault: every K9 action is unavailable with vault_locked; after unsealing no new key."""
        S = self.acc['S'][1]
        tmp = QA.canaries['tmp']
        self.vault.call('PUT', 'sys/seal', None, self.root)
        sealed = time.monotonic()
        answers = {
            'ulozenie': self.api({'action': 'store', 'provider': 'groq', 'access_method': OVERLAY['groq'][0],
                                  'label': 'Zapečatené QA', 'credential': tmp, **CONSENT,
                                  'request_id': str(uuid.uuid4())}),
            'overenie': self.api({'action': 'verify', 'account_id': S, 'expected_generation': 1,
                                  'request_id': str(uuid.uuid4())}),
            'rotacia': self.api({'action': 'rotate', 'account_id': S, 'credential': tmp, **CONSENT,
                                 'expected_generation': 1, 'request_id': str(uuid.uuid4())}),
            'odobratie': self.api({'action': 'remove', 'account_id': S, 'expected_generation': 1, 'confirm': True,
                                   'request_id': str(uuid.uuid4())})}
        codes = {name: [status, answer.get('error')] for name, (status, answer) in answers.items()}
        view = self.state_of(S)
        states = sorted({entry['state'] for entry in self.expect({'action': 'list'}, 200)['accounts']})
        work = self.work(self.p_connection, self.p_generation, 'Zapečatený trezor')
        stored = self.sql("SELECT COUNT(*) FROM k9_account WHERE label='Zapečatené QA'")
        record(5, 'zapečatený trezor: uloženie, overenie, rotácia, odobratie 423 vault_locked; stav a zoznam '
                  'vault_locked; práca vault_locked; nič sa neuložilo',
               all(code == [423, 'vault_locked'] for code in codes.values()) and view.get('stav') == 'vault_locked'
               and states == ['vault_locked'] and work == {'error': 'vault_locked'} and stored == '0',
               kody=codes, stav=view, zoznam=states, praca=work)
        record(5, 'upozornenie pri zapečatení posiela K9 samo', False, critical=False,
               poznamka='K9 nemá vlastný kanál upozornení; stav vault_locked je viditeľný v konzole (stav, zoznam, '
                        'kód 423); aktívne upozornenie dáva monitorovanie OpenBao (sys/seal-status) mimo K9')
        self.bao.unseal(self.key)
        unsealed = time.monotonic()
        ok, _ = self.work_p('Po odpečatení')
        record(5, 'po odpečatení práca cez P bez nového kľúča', ok and self.last_key() == sha(QA.canaries['p1']),
               zapecatene_s=round(unsealed - sealed, 1), navrat_po_odpecateni_s=round(time.monotonic() - unsealed, 1))
        self.no_leases()

    def phase_h(self):
        """No key value outside OpenBao: argv sampled during the run, every answer, a full MariaDB dump, the OpenBao
        audit, the logs and every regular file of the container including the copies."""
        needles = [value.encode() for value in QA.canaries.values()]
        tokens = [value.encode() for value in QA.tokens]
        self.sampler.halt.set()
        self.sampler.join(10)
        argv_ok = self.sampler.rounds > 100 and not self.sampler.hits
        answers_ok = not any(item in answer for answer in QA.answers for item in needles + tokens)
        # --single-transaction: no LOCK TABLES over every view's expansion (+6.8 GB of mariadbd on R6c2, 2001206).
        dump = subprocess.run(['/usr/bin/mariadb-dump', '--no-defaults', '--socket=' + self.sock, '--user=root',
                               '--all-databases', '--single-transaction', '--routines', '--triggers', '--events',
                               '--hex-blob', '--force'],
                              capture_output=True, timeout=600)
        dump_ok = len(dump.stdout) > 100000 and b'INSERT INTO `k9_account`' in dump.stdout \
            and not any(item in dump.stdout for item in needles + tokens)
        audit = (qa.VAULT_DATA / 'requests.audit').read_bytes()
        audit_ok = not any(item in audit for item in needles + tokens)
        logs_ok = all(not any(item in log.read_bytes() for item in needles + tokens) for log in QA.logs.iterdir())
        hits, files, size = qa.scan_files(needles)
        record(7, 'žiadna hodnota kľúča mimo OpenBao: argv počas behu, odpovede, výpis MariaDB, audit OpenBao, logy, '
                  'všetky súbory kontajnera vrátane kópií T0 a T1',
               argv_ok and answers_ok and dump_ok and audit_ok and logs_ok and not hits,
               vzorky_argv=self.sampler.rounds, odpovede=len(QA.answers), vypis_db_b=len(dump.stdout), subory=files,
               mb=size // 1048576, nalezy=len(hits))

    def phase_i(self):
        """Codex, posudok 24.6 v2: the whole order of the procedure on a joint restore of the older copy T0. Both stores
        back from the same copy; MariaDB, OpenBao sealed, k9-admin.py after-restore before the unseal (an account
        caught in a verification is held too: all four states); unseal; the vault identity against the scenario's
        record outside the restored pair; provision --expect-cluster-id (every earlier broker token ended, also the
        one the copy brought back); the broker restarted on the new credential and its reconcile with no account
        skipped; the owner's decision per account recorded (UUID, generation, decision, no value) before anything
        reaches a provider; then only the decided accounts are opened or removed."""
        P, Q, R, S = (self.acc[k][1] for k in 'PQRS')
        caught = []

        def held_in_verification():
            self.sql("UPDATE k9_account SET state='verifying' WHERE account_id='%s'" % S)
            caught.append(self.db_row(S)['db_stav'])
            return self.after_restore()
        self.restart_from(db=self.copy0, vault=self.copy0, before_unseal=held_in_verification)
        step, seen = self.step, len(self.provider.seen())
        held = self.describe('PQRS')
        record('24.6', 'after-restore pred odpečatením zadržal všetky účty vrátane účtu uprostred overenia '
                       '(verifying): failed/vault_unavailable', caught == ['verifying']
               and step == {'held': 4, 'accounts': 4, 'vault': 'sealed'}
               and all(row.get('konzola_stav') == 'failed' and row.get('konzola_dovod') == 'vault_unavailable'
                       for row in held.values()), krok=step, S_pred_krokom=caught)
        restored = self.doc['accessor']
        same = self.vault.call('GET', 'sys/seal-status')['cluster_id'] == self.cluster
        # The broker of the restored copy stops first, so the reconcile counted below is the new broker's own.
        self.services.pop('broker').stop()
        mark = self.reconciles()
        self.provision()
        evidence = dict(self.provision_report)
        self.broker(self.credential)
        wait_for(lambda: self.reconciles() > mark, 'broker reconcile on the new credential', 60)
        line = (QA.logs / 'broker.log').read_bytes().rsplit(b'k9-broker: reconcile held=', 1)[1].split(b'\n')[0]
        try:
            self.vault.call('POST', 'auth/token/lookup-accessor', {'accessor': restored}, self.root)
            ended = False
        except self.vault.VaultError:
            ended = True
        record('24.6', 'po odpečatení: identita trezora = údaj mimo obnovenej dvojice; nové poverenie ukončilo skorší '
                       'token brokera, ktorý vrátila kópia, a ostal len nový; zosúladenie bez vynechaného účtu; '
                       'poskytovateľ nevolaný', same and ended and line.endswith(b'skipped=0')
               and evidence.get('broker_tokens') == 1 and len(self.provider.seen()) == seen,
               dokaz=evidence, zosuladenie='held=' + line.decode('ascii', 'replace'))
        decisions = {'S': 'overiť', 'R': 'odobrať', 'P': 'bez rozhodnutia', 'Q': 'bez rozhodnutia'}
        record('24.6', 'rozhodnutie vlastníka zapísané pri každom zadržanom účte pred akýmkoľvek volaním '
                       'poskytovateľa (UUID, generácia, rozhodnutie; bez hodnoty)', len(self.provider.seen()) == seen,
               rozhodnutia={k: {'ucet': self.acc[k][1], 'generacia': self.t0[k]['db_generacia'], 'rozhodnutie': v}
                            for k, v in decisions.items()})
        verified_s = self.verify_result(S, 1)
        s_key = self.last_key() == sha(QA.canaries['s1'])
        status, answer = self.remove_account('R', 1)
        rest = self.describe('PQ')
        record('24.6', 'až po rozhodnutí: S overený (poskytovateľ dostal kľúč S), R odobratý; P a Q bez rozhodnutia '
                       'ostali zadržané a ich kľúče poskytovateľ nedostal',
               verified_s == {'http': 200, 'stav': 'ready'} and s_key and status == 200
               and answer.get('state') == 'removed' and not self.used(seen, 'p1') and not self.used(seen, 'q1')
               and all(row.get('konzola_stav') == 'failed' and row.get('konzola_dovod') == 'vault_unavailable'
                       for row in rest.values()), overenie_S=verified_s)
        self.no_leases()

    def run(self):
        self.setup_db()
        self.services_up()
        for phase in (self.phase_a, self.phase_b, self.phase_c, self.phase_d, self.phase_d2, self.phase_e,
                      self.phase_f, self.phase_g, self.phase_i):
            try:
                phase()
            except Exception as exc:
                record(phase.__name__, 'fáza skončila výnimkou', False, chyba=type(exc).__name__,
                       detail=mask(str(exc))[:300])
                traceback.print_exc()
                break
        try:
            self.phase_h()
        except Exception as exc:
            record('phase_h', 'fáza skončila výnimkou', False, chyba=type(exc).__name__, detail=mask(str(exc))[:300])

    def shutdown(self):
        super().shutdown()
        if self.mariadb is not None:
            try:
                self.db_stop()
            except Exception:
                pass


def restore_main(argv):
    global COPIES
    assert os.geteuid() == 0 and os.environ.get('NEXUS_K9_QA') == '1' and len(argv) == 1, \
        'run only through tools/test-k9-restore.sh <OpenBao 2.7.3 binary>'
    binary = argv[0]
    os.umask(0o022)
    began = time.monotonic()
    print('INFO K9 restore start %s' % utc(), flush=True)
    QA.root = Path(tempfile.mkdtemp(prefix='k9-obnova-'))
    QA.root.chmod(0o755)
    QA.logs = QA.root / 'logs'
    QA.logs.mkdir(mode=0o700)
    QA.qa = QA.root / 'k9_integration_qa.py'
    shutil.copyfile(qa.__file__, QA.qa)
    QA.qa.chmod(0o644)
    COPIES = Path(tempfile.mkdtemp(prefix='k9-obnova-kopie-', dir='/var/tmp'))
    COPIES.chmod(0o700)
    QA.canaries = {name: 'sk-k9qa-%s-%s' % (name, secrets.token_hex(20)) for name in KEYS}
    qa.prepare_tree()
    sampler = qa.Sampler(QA.canaries.values())
    sampler.start()
    sys.path[:0] = [str(QA.tree), str(qa.TOOLS)]
    import local_vault as vault
    import k9_protocol as wire
    bao = qa.OpenBao(binary, vault)
    bao.start()
    init = vault.call('PUT', 'sys/init', {'secret_shares': 1, 'secret_threshold': 1})
    key, root_token = init['keys_base64'][0], init['root_token']
    QA.tokens.extend([root_token, key])
    sampler.add(root_token)
    sampler.add(key)
    bao.unseal(key)
    vault.provision(root_token)
    provider = qa.Provider()
    provider.valid = {sha(QA.canaries[name]) for name in KEYS if name != 'tmp'}
    threading.Thread(target=provider.serve_forever, daemon=True).start()
    os.environ['NEXUS_QA_SWITCH_SHARED'] = '1'
    os.environ['NEXUS_QA_REGISTERED'] = '1'
    import test_agent_readiness
    done = []

    def check(local, sock, env, first_thread_id, other_connection):
        scenario = Restore(vault, wire, bao, root_token, key, provider, local, sock, env, sampler)
        scenario.codex_connection = other_connection
        scenario.provision()
        try:
            scenario.run()
        finally:
            scenario.shutdown()
        done.append(first_thread_id)
    try:
        test_agent_readiness.run(Path('/usr'), personal_thread_check=check, registered=True)
    except BaseException:
        qa.diagnose()
        raise
    finally:
        sampler.halt.set()
        bao.stop()
        provider.shutdown()
    critical = [entry for entry in RESULTS if entry['druh'] == 'kriticka']
    findings = [entry['bod'] + ' ' + entry['kontrola'] for entry in RESULTS
                if entry['druh'] == 'zistenie' and entry['vysledok'] == 'nie']
    print('SUMMARY ' + json.dumps({'kriticke_ano': len(critical) - len(FAILED), 'kriticke_spolu': len(critical),
                                   'kriticke_nie': FAILED, 'zistenia_nie': findings,
                                   'trvanie_s': round(time.monotonic() - began, 1), 'koniec': utc()},
                                  ensure_ascii=False), flush=True)
    assert len(done) == 1 and not FAILED, FAILED


def main(argv):
    if argv[:1] in (['--activate'], ['--console'], ['--impostor']):
        qa.main(argv)
    else:
        restore_main(argv)


if __name__ == '__main__':
    main(sys.argv[1:])
