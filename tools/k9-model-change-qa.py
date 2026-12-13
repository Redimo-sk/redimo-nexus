#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 model change measurement (meranie zmeny modelu K3, riadok 2000930): contract K3 v4 point 10 and addendum D1.

Run it only through tools/test-k9-model-change.sh (root in a disposable container without network). It reuses the K9
integration harness: real OpenBao 2.7.3 with the production configuration, real MariaDB with the registered schema,
the K9 units under their own Linux UIDs, a mock provider on loopback and synthetic canary keys only.

The broker runs through a small wrapper (k9_broker_qa.py in the run directory) that replaces its no-op test seam
Broker.checkpoint: a point the suite arms is claimed by the first request that reaches it, which then waits until the
suite releases it. So model_apply is ordered against rotate, remove and readiness changes without timing guesses.
The catalogue k9-methods.json of the test tree is rewritten per measurement and the broker restarted, as a new
release would do. The readiness selection is moved with root SQL, as the readiness side does.

C1-C5 and M-1 to M-14 print RESULT lines (metadata only: yes/no, HTTP and error codes, states, revisions, model ids
of the test catalogue, counts, times and synthetic UUIDs; never a key, a token, a digest of a key or a vault
reference) and a SUMMARY. M-5 is measured on the console layer and the route guard of nexus.py statically; the
dynamic route run is reported as open."""
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
import k9_integration_qa as qa  # noqa: E402
from k9_integration_qa import QA, CONSENT, CONSOLE_PORT, CONSOLE_PORT_B, OWNER_ACTOR, sha, wait_for  # noqa: E402

RESULTS, FAILED = [], []
EXPECT_DEFAULT = object()
# sha256 of foundation/k9-methods.json of release 5 (7499fb35), the confirmed_source the migration writes (M-10).
SHA5 = '282a0a395f0bf58afb883b7a3a2a83695bdf5f2fae08eb8ec275e403c792907c'
COUNTS = ('zmeny', 'ziadosti', 'suhlasy', 'ucty', 'trezor', 'poskytovatel', 'admit')
ZERO = dict.fromkeys(COUNTS, 0)
ADMIT = re.compile(r'k9-broker: admit action=(\w+) account=([0-9a-f-]{36}) model=(\S+) origin=(\w+) catalog=(\S+)'
                   r'(?: request=([0-9a-f-]{36}))?(?: selection=([0-9a-f-]{36}))?$')
PREVIEW_KEYS = {'target', 'record', 'revision', 'models', 'selectable', 'model_change', 'changes'}
APPLY_KEYS = {'request_id', 'target', 'record', 'revision', 'changes'}
RECORD_KEYS = {'agent_id', 'connection_id', 'generation', 'account_id', 'provider', 'access_method', 'label', 'model',
               'effective_model', 'confirmed_model', 'confirmed_origin', 'model_stale', 'model_unconfirmed', 'catalog',
               'state', 'account_generation', 'revision'}
STALE_REVISION_KEYS = {'error', 'record', 'revision', 'models', 'selectable'}
UNSUPPORTED = (400, {'error': 'unsupported_method'})
WRAPPER = '''import os
import sys
import time
from pathlib import Path
TREE, PAUSES = sys.argv.pop(1), Path(sys.argv.pop(1))
sys.path.insert(0, TREE)
import k9_broker


def checkpoint(self, point):
    armed, claimed = PAUSES / point, PAUSES / (point + '.claimed')
    try:
        os.rename(armed, claimed)
    except OSError:
        return
    end = time.monotonic() + 120
    while claimed.exists() and time.monotonic() < end:
        time.sleep(0.02)


k9_broker.Broker.checkpoint = checkpoint
sys.exit(k9_broker.main())
'''
CONSOLE_CALL = ('import json, sys\nsys.path.insert(0, sys.argv[1])\nimport k9_console\n'
                'print(json.dumps(list(k9_console.handle(json.loads(sys.stdin.read())))))\n')


def item(model, default=False):
    entry = {'id': model, 'label': 'QA ' + model, 'source': 'https://example.test/models', 'read_at': '2026-12-12'}
    if default:
        entry['default'] = True
    return entry


L1 = [item('qa-a', True), item('qa-b'), item('qa-c')]
L1_D2 = [item('qa-a'), item('qa-b', True), item('qa-c')]
GROQ = [item('qa-g1', True), item('qa-g2'), item('qa-g3')]
NO_DEFAULT = [item('qa-x'), item('qa-y')]


def broken_lists():
    """The 12 rules of a broken list (contract K3 point 10, M-6), each on its own in a test copy of the file."""
    good = item('qa-a', True)

    def without(name):
        return [{key: value for key, value in good.items() if key != name}, item('qa-b')]
    return [('dve položky default', [good, item('qa-b', True)]),
            ('default s inou hodnotou ako true', [dict(good, default=1), item('qa-b')]),
            ('duplicitné id', [good, item('qa-a')]),
            ('zlý tvar id', [dict(good, id='qa a'), item('qa-b')]),
            ('zlý label', [dict(good, label=' QA qa-a'), item('qa-b')]),
            ('iný kľúč', [dict(good, note='x'), item('qa-b')]),
            ('chýbajúci source', without('source')),
            ('zlý source', [dict(good, source='http://example.test/models'), item('qa-b')]),
            ('chýbajúci read_at', without('read_at')),
            ('zlý read_at', [dict(good, read_at='2026-02-30'), item('qa-b')]),
            ('prázdny zoznam', []),
            ('models nie je zoznam', {'id': 'qa-a'})]


def utc():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


def mask(text):
    for value in list(QA.canaries.values()) + list(QA.tokens):
        text = text.replace(value, '<masked>')
    return text


def record(item_id, name, ok, critical=True, **meta):
    """One result line. critical=False marks an observation (zistenie) that does not fail the run."""
    entry = {'bod': str(item_id), 'kontrola': name, 'vysledok': 'ano' if ok else 'nie',
             'druh': 'kriticka' if critical else 'zistenie', 'cas': utc()}
    entry.update(meta)
    text = json.dumps(entry, ensure_ascii=False, sort_keys=True, default=str)
    if any(value in text for value in list(QA.canaries.values()) + list(QA.tokens)):
        raise AssertionError('a secret value reached a result line')
    RESULTS.append(entry)
    if not ok and critical:
        FAILED.append('%s: %s' % (item_id, name))
    print('RESULT ' + text, flush=True)
    return ok


class HoldHandler(qa.ProviderHandler):
    """The mock provider of the harness; a prompt that starts with QA-HOLD waits until the suite releases it (M-4)."""

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', '0'))))
        auth = self.headers.get('Authorization', '')
        digest = sha(auth[7:] if auth.startswith('Bearer ') else '')
        model, prompt = body.get('model'), body['messages'][-1]['content']
        with self.server.lock:
            self.server.calls.append((digest, model, sha(prompt)))
        if prompt.startswith('QA-HOLD'):
            self.server.holding.set()
            self.server.hold.wait(60)
        if digest not in self.server.valid:
            return self.reply(401, {'error': {'message': 'invalid key'}})
        return self.reply(200, {'choices': [{'message': {'content': 'ok:' + sha(prompt)[:16]}}]})


class Measure(qa.Scenario):
    """C1-C5 and M-1 to M-14 on one installation (MariaDB + OpenBao + the K9 units)."""

    def __init__(self, *args):
        super().__init__(*args)
        self.pauses = QA.root / 'pauses'
        self.original = (QA.tree / 'k9-methods.json').read_bytes()
        self.methods_doc = json.loads(self.original.decode('utf-8'))
        self.acc, self.prompts, self.seq, self.unit_id = {}, [], 0, None
        # A marker of this run in every work prompt: the P4 search finds a prompt in any encoding that keeps ASCII,
        # and never in this file.
        self.marker = 'K9QA-OBSAH-' + secrets.token_hex(8)
        self.m9_total, self.m9_bad = 0, []

    # ---- broker, catalogue, pauses -------------------------------------------------------------------------
    def broker(self, directory, wait=True):
        """The broker unit as the harness starts it, through the pause wrapper."""
        if 'broker' in self.services:
            self.services['broker'].stop()
        self.admin('grant-socket')
        env = {} if directory is None else {'CREDENTIALS_DIRECTORY': str(directory)}
        service = qa.Service('broker', [qa.PYTHON, '-I', '-B', QA.root / 'k9_broker_qa.py', QA.tree, self.pauses,
                                        '--mariadb-socket', self.sock], 'nexus-k9', groups=['nexus-k9-workers'],
                             env=env, sockets=[('console', self.sockets['console']),
                                               ('readers', self.sockets['readers'])])
        self.services['broker'] = service.start()
        if wait:
            wait_for(lambda: self.api({'action': 'list'})[0] == 200, 'broker ready')
            wait_for(lambda: all(entry['state'] != 'vault_unavailable'
                                 for entry in self.api({'action': 'list'})[1]['accounts']), 'reconcile', 60)
        return service

    def catalogue(self, main, groq=GROQ, restart=True):
        """k9-methods.json of the test tree with these model lists (None: no field models), as a new release."""
        doc = json.loads(self.original.decode('utf-8'))
        for method, models in (('deepseek_vault_api', main), ('groq_vault_api', groq)):
            doc['methods'][method].pop('models', None)
            if models is not None:
                doc['methods'][method]['models'] = models
        (QA.tree / 'k9-methods.json').write_text(json.dumps(doc, ensure_ascii=False, indent=1) + '\n',
                                                 encoding='utf-8')
        self.methods_doc = doc
        if restart:
            self.broker(self.credential)

    def source(self):
        return hashlib.sha256((QA.tree / 'k9-methods.json').read_bytes()).hexdigest()

    def catalog_rev(self, account):
        method = self.sql("SELECT access_method FROM k9_account WHERE account_id='%s'" % account)
        return self.wire.model_list(self.methods_doc['methods'].get(method))[2] or '-'

    def arm(self, point):
        (self.pauses / point).write_text('1', encoding='ascii')

    def reached(self, point, timeout=60):
        wait_for(lambda: (self.pauses / (point + '.claimed')).exists(), 'pause ' + point, timeout)

    def release(self, point):
        for name in (point + '.claimed', point):
            (self.pauses / name).unlink(missing_ok=True)

    def release_all(self):
        for path in list(self.pauses.iterdir()):
            path.unlink(missing_ok=True)
        self.provider.hold.set()

    @staticmethod
    def background(function):
        box = {}

        def run():
            try:
                box['value'] = function()
            except Exception as exc:
                box['error'] = '%s: %s' % (type(exc).__name__, mask(str(exc))[:200])
            box['at'] = time.monotonic()
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread, box

    # ---- readiness -----------------------------------------------------------------------------------------
    def scope(self, account):
        """{agent_id, connection_id, generation} of the account's active binding (k9_work_scope), or None."""
        row = self.sql("SELECT agent_id, connection_id, connection_generation FROM k9_work_scope "
                       "WHERE account_id='%s' AND binding_state='active'" % account)
        if not row:
            return None
        agent, connection, generation = row.split('\t')
        return {'agent_id': int(agent), 'connection_id': connection, 'generation': int(generation)}

    def select(self, account):
        """The account's binding becomes the selected readiness connection of its agent (current target)."""
        target = self.scope(account)
        self.sql("START TRANSACTION; DELETE FROM readiness_selected WHERE agent_id=%d; INSERT INTO "
                 "readiness_selected(agent_id, connection_id) VALUES (%d, '%s'); COMMIT"
                 % (target['agent_id'], target['agent_id'], target['connection_id']))
        return target

    # ---- counts --------------------------------------------------------------------------------------------
    def admits(self):
        try:
            text = (QA.logs / 'broker.log').read_text(encoding='utf-8', errors='replace')
        except FileNotFoundError:
            return []
        return [line for line in text.splitlines() if line.startswith('k9-broker: admit ')]

    @staticmethod
    def refusals():
        """Codes of the binding refusals in the broker's journal so far ('k9 binding refused: <code>')."""
        try:
            text = (QA.logs / 'broker.log').read_text(encoding='utf-8', errors='replace')
        except FileNotFoundError:
            return []
        return [line.rsplit(': ', 1)[-1] for line in text.splitlines() if line.startswith('k9 binding refused: ')]

    def vault_writes(self):
        """KV writes under nexus/data that OpenBao answered without error (file audit device)."""
        found = 0
        for line in (qa.VAULT_DATA / 'requests.audit').read_text(encoding='utf-8', errors='replace').splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            request = entry.get('request') or {}
            if entry.get('type') == 'response' and not entry.get('error') \
                    and request.get('operation') in ('create', 'update') \
                    and str(request.get('path', '')).startswith('nexus/data/'):
                found += 1
        return found

    def counts(self):
        out = {}
        for name, table in (('zmeny', 'k9_model_change'), ('ziadosti', 'k9_request'), ('suhlasy', 'k9_consent'),
                            ('ucty', 'k9_account')):
            try:
                out[name] = int(self.sql('SELECT COUNT(*) FROM %s' % table))
            except Exception:
                out[name] = -1
        out['trezor'] = self.vault_writes()
        out['poskytovatel'] = len(self.provider.seen())
        out['admit'] = len(self.admits())
        return out

    def delta(self, before):
        now = self.counts()
        return {name: now[name] - before[name] for name in COUNTS}

    def row(self, account):
        """The model columns of an account; the vault reference only as a digest, never printed."""
        return json.loads(self.sql(
            "SELECT JSON_OBJECT('model', model, 'revision', model_revision, 'confirmed_model', confirmed_model, "
            "'confirmed_origin', confirmed_origin, 'confirmed_source', confirmed_source, 'generation', generation, "
            "'kv_version', kv_version, 'ref', SHA2(secret_ref, 256), 'state', state) FROM k9_account "
            "WHERE account_id='%s'" % account))

    def others(self, *skip):
        where = ' AND '.join("account_id<>'%s'" % account for account in skip) or '1'
        accounts = self.sql("SELECT SHA2(GROUP_CONCAT(CONCAT_WS('|', account_id, state, IFNULL(model, '-'), "
                            "model_revision, IFNULL(confirmed_model, '-'), IFNULL(confirmed_origin, '-'), generation, "
                            "kv_version, SHA2(secret_ref, 256)) ORDER BY account_id SEPARATOR ';'), 256) "
                            "FROM k9_account WHERE " + where)
        bindings = self.sql("SELECT SHA2(GROUP_CONCAT(CONCAT_WS('|', connection_id, account_id, account_generation, "
                            "state) ORDER BY connection_id SEPARATOR ';'), 256) FROM k9_connection")
        readiness = self.sql("SELECT SHA2(GROUP_CONCAT(connection_id ORDER BY connection_id SEPARATOR ';'), 256) "
                             "FROM readiness_connection")
        return accounts, bindings, readiness

    def change_row(self, rid):
        text = self.sql("SELECT JSON_OBJECT('actor', actor, 'agent_id', agent_id, 'connection_id', connection_id, "
                        "'connection_generation', connection_generation, 'account_id', account_id, "
                        "'account_generation', account_generation, 'from_model', from_model, 'to_model', to_model, "
                        "'from_revision', from_revision, 'to_revision', to_revision) FROM k9_model_change "
                        "WHERE request_id='%s'" % rid)
        return json.loads(text) if text else None

    def stored_change(self, rid):
        text = self.sql("SELECT HEX(response) FROM k9_model_change WHERE request_id='%s'" % rid)
        return json.loads(bytes.fromhex(text).decode('utf-8')) if text else None

    def k3_fingerprint(self):
        return (self.sql("SELECT SHA2(GROUP_CONCAT(CONCAT_WS('|', account_id, IFNULL(model, '-'), model_revision, "
                         "IFNULL(confirmed_model, '-'), IFNULL(confirmed_origin, '-'), IFNULL(confirmed_source, '-'), "
                         "generation, state) ORDER BY account_id SEPARATOR ';'), 256) FROM k9_account"),
                self.sql("SELECT COUNT(*) FROM data_class WHERE unit_id='%s'" % self.unit_id),
                self.sql("SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA='nexus' "
                         "AND TABLE_NAME IN ('k9_account', 'k9_model_change', 'k9_work_scope')"))

    def m9(self, what, ok, **meta):
        self.m9_total += 1
        if not ok:
            self.m9_bad.append(dict(meta, kontrola=what))
        return ok

    # ---- requests ------------------------------------------------------------------------------------------
    def new_key(self):
        self.seq += 1
        name = 'm%03d' % self.seq
        QA.canaries[name] = 'sk-k9qa-%s-%s' % (name, secrets.token_hex(20))
        self.sampler.add(QA.canaries[name])
        self.provider.valid.add(sha(QA.canaries[name]))
        return QA.canaries[name]

    def call(self, body, port=CONSOLE_PORT):
        return self.api(body, port=port)

    def store_raw(self, provider, label, model=None, expected=EXPECT_DEFAULT):
        """store as the R6 wizard sends it: expected_model = the model asked for, else the default item, else ''."""
        body = {'action': 'store', 'provider': provider, 'access_method': qa.OVERLAY[provider][0], 'label': label,
                'credential': self.new_key(), **CONSENT, 'request_id': str(uuid.uuid4())}
        if model is not None:
            body['model'] = model
        if expected is EXPECT_DEFAULT:
            body['expected_model'] = model or qa.default_model(provider)
        elif expected is not None:
            body['expected_model'] = expected
        return self.call(body)

    def make(self, provider, label, model=None, expected=EXPECT_DEFAULT, verify=True):
        status, answer = self.store_raw(provider, label, model, expected)
        assert status == 200, (status, answer)
        account = answer['account_id']
        if verify:
            status, final = self.verify(account, 1)
            assert status == 200 and final['state'] == 'ready', (status, final)
        return account

    # Every rotate goes through the owner's console (CONSOLE_PORT, OWNER_ACTOR): unit 0095 binds a rotated key only
    # with the consent of the owner who accepted the risk terms; through the other actor's console (CONSOLE_PORT_B) the
    # key would be stored without a K9 place. Concurrent previews and applies use the second console.
    def rotate_body(self, account, generation, expected_model=None, model=None):
        body = {'action': 'rotate', 'account_id': account, 'credential': self.new_key(), **CONSENT,
                'expected_generation': generation, 'request_id': str(uuid.uuid4())}
        if model is not None:
            body['model'] = model
        if expected_model is not None:
            body['expected_model'] = expected_model
        return body

    def remove(self, account):
        return self.call({'action': 'remove', 'account_id': account, 'confirm': True, 'request_id': str(uuid.uuid4()),
                          'expected_generation': self.row(account)['generation']})

    def preview(self, target, model=None, port=CONSOLE_PORT):
        body = {'action': 'model_preview', 'agent_id': target['agent_id'], 'connection_id': target['connection_id'],
                'generation': target['generation']}
        if model is not None:
            body['model'] = model
        return self.call(body, port)

    @staticmethod
    def apply_body(target, revision, model, rid=None):
        return {'action': 'model_apply', 'agent_id': target['agent_id'], 'connection_id': target['connection_id'],
                'generation': target['generation'], 'expected_revision': revision, 'model': model,
                'request_id': rid or str(uuid.uuid4())}

    def lost(self, body, port=CONSOLE_PORT):
        """The answer of an apply that never arrives: the client closes right after sending its request."""
        data = json.dumps(body).encode()
        with socket.create_connection(('127.0.0.1', port), 10) as sock:
            sock.sendall(b'POST /api-key-account HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n'
                         b'Content-Length: %d\r\nConnection: close\r\n\r\n' % len(data) + data)

    def verify(self, account, generation, model=None, expected_model=None, m9=True):
        """(HTTP status, final result or refusal). Checks M-9: one admit line for an accepted verify, none else."""
        body = {'action': 'verify', 'account_id': account, 'expected_generation': generation,
                'request_id': str(uuid.uuid4())}
        if model is not None:
            body['model'] = model
        if expected_model is not None:
            body['expected_model'] = expected_model
        lines = len(self.admits())
        status, answer = self.call(body)
        if status != 200:
            if m9:
                self.m9('odmietnuté verify bez riadku admit', len(self.admits()) == lines, ucet=account)
            return status, answer
        rid, final = body['request_id'], {}

        def done():
            final.clear()
            final.update(self.expect({'action': 'result', 'request_id': rid}, 200))
            return final.get('state') in ('ready', 'failed')
        wait_for(done, 'verification', 90)
        if m9:
            new = [line for line in self.admits()[lines:] if line.endswith(' request=' + rid)]
            want = 'k9-broker: admit action=verify account=%s model=%s origin=%s catalog=%s request=%s' % (
                account, final.get('model') or 'unknown', final.get('model_origin'), self.catalog_rev(account), rid)
            self.m9('prijaté verify: jeden riadok admit, výsledok s model a model_origin',
                    new == [want] and 'model' in final and 'model_origin' in final, ucet=account, riadky=len(new))
        return status, final

    def run_work(self, account, prompt, model='', m9=True):
        """work on the account's binding: (answer, model the provider got or None, origin of the admit line)."""
        self.seq += 1
        prompt = '%s #%d %s' % (prompt, self.seq, self.marker)
        self.prompts.append(prompt)
        target = self.scope(account)
        lines = len(self.admits())
        answer = self.work(target['connection_id'], target['generation'], prompt, model)
        call = next((entry for entry in self.provider.seen() if entry[2] == sha(prompt)), None)
        served = call[1] if call else None
        new = [line for line in self.admits()[lines:] if ' action=work account=%s ' % account in line]
        match = ADMIT.match(new[0]) if new else None
        origin = match.group(4) if match else None
        if m9:
            if 'text' in answer:
                ok = (len(new) == 1 and match is not None
                      and match.group(3) == ('unknown' if served == 'default' else served)
                      and match.group(5) == self.catalog_rev(account)
                      and answer == {'text': 'ok:' + sha(prompt)[:16]})
            else:
                ok = not new and call is None
            self.m9('work: jeden riadok admit pri prijatí, žiadny pri odmietnutí', ok, ucet=account)
        return answer, served, origin

    def ready(self, account):
        row = self.row(account)
        if row['state'] != 'ready':
            status, final = self.verify(account, row['generation'])
            assert status == 200 and final['state'] == 'ready', (status, final)

    def console_call(self, body):
        """k9_console.handle as the route calls it, without the owner's actor (no owner session)."""
        result = subprocess.run(['runuser', '-u', 'nexus-console', '--', qa.PYTHON, '-IB', '-c', CONSOLE_CALL,
                                 str(QA.tree)], input=json.dumps(body), capture_output=True, text=True, timeout=60)
        QA.answers.append((result.stdout + result.stderr).encode())
        return json.loads(result.stdout) if result.returncode == 0 else ['rc', result.returncode]

    # ---- K1: list L1 (qa-a default, qa-b, qa-c) ------------------------------------------------------------
    def k1_accounts(self):
        """B has the same name as A and no model change touches it; D and R are unpinned with the confirmed default;
        A is stored last; each account holds a K9 place of its own (unit 0095)."""
        self.acc['B'] = self.make('deepseek', 'Účet A')
        for name in ('D', 'R', 'A'):
            self.acc[name] = self.make('deepseek', 'Účet ' + name)
        for name, account in sorted(self.acc.items()):
            row = self.sql("SELECT CONCAT_WS(' ', binding_state, is_current, is_active) FROM k9_work_scope "
                           "WHERE account_id='%s'" % account)
            print('INFO účet %s %s väzba %s' % (name, account, row.replace('\n', ' | ') or '-'), flush=True)
        view = self.status(self.acc['A'])
        record('K1', 'účty zoznamu L1 uložené tvarom sprievodcu R6 (store s expected_model), overené; A drží miesto',
               view['state'] == 'ready' and view.get('target') == self.scope(self.acc['A'])
               and view['confirmed_model'] == 'qa-a' and view['confirmed_origin'] == 'owner'
               and view['effective_model'] == {'id': 'qa-a', 'origin': 'default', 'listed': True}, ucty=self.acc)

    def c5_c1_m1(self):
        a, b = self.acc['A'], self.acc['B']
        target = self.select(a)
        row0, b_row, others0 = self.row(a), self.row(b), self.others(a)
        before = self.counts()
        s1, p1 = self.preview(target)
        s2, p2 = self.preview(target, 'qa-b')
        d = self.delta(before)
        ok = ((s1, s2) == (200, 200) and set(p1) == PREVIEW_KEYS and set(p2) == PREVIEW_KEYS
              and set(p1['record']) - {'reason'} == RECORD_KEYS and p1['target'] == target and p1['revision'] == 1
              and p1['models'] == L1 and p1['selectable'] == ['qa-a', 'qa-b', 'qa-c'] and p1['model_change'] is True
              and p1['changes'] == [] and p2['changes'] == [{'field': 'model', 'from': None, 'to': 'qa-b'}]
              and d == ZERO and self.row(a) == row0)
        record('C5', 'len preview: 0 zápisov, 0 volaní poskytovateľa, účet bez zmeny', ok, http=[s1, s2], rozdiel=d,
               revizia=p1.get('revision'), vyber=p1.get('selectable'))
        before = self.counts()
        body = self.apply_body(target, 1, 'qa-b')
        status, answer = self.call(body)
        d = self.delta(before)
        row1, change = self.row(a), self.change_row(body['request_id'])
        ok = (status == 200 and set(answer) == APPLY_KEYS and answer['request_id'] == body['request_id']
              and answer['target'] == target and answer['revision'] == 2
              and answer['changes'] == [{'field': 'model', 'from': None, 'to': 'qa-b'}]
              and set(answer['record']) - {'reason'} == RECORD_KEYS and d == dict(ZERO, zmeny=1)
              and row1['model'] == 'qa-b' and row1['revision'] == 2 and row1['confirmed_model'] == 'qa-b'
              and row1['confirmed_origin'] == 'owner' and row1['confirmed_source'] == self.source()
              and all(row1[name] == row0[name] for name in ('generation', 'kv_version', 'ref', 'state'))
              and change == {'actor': OWNER_ACTOR, 'agent_id': target['agent_id'],
                             'connection_id': target['connection_id'], 'connection_generation': target['generation'],
                             'account_id': a, 'account_generation': row0['generation'], 'from_model': None,
                             'to_model': 'qa-b', 'from_revision': 1, 'to_revision': 2}
              and self.stored_change(body['request_id']) == answer and 'replay' not in answer
              and self.row(b) == b_row
              and self.others(a) == others0)
        s3, p3 = self.preview(target)
        ok3 = (s3 == 200 and p3['revision'] == 2 and p3['record']['model'] == 'qa-b'
               and p3['selectable'] == ['qa-a', 'qa-c']
               and p3['record']['effective_model'] == {'id': 'qa-b', 'origin': 'pinned', 'listed': True})
        record('C1', 'apply: 1 riadok auditu, zmenený len model, revízia a potvrdený model (owner, zdroj katalógu); '
               'generácia, secret_ref a kv_version bez zmeny; iné účty bez zmeny; nové preview = nový model',
               ok and ok3, http=status, rozdiel=d, revizia=answer.get('revision'), zmena=change)
        # M-1: the answer is lost after the commit; the retry with the same request_id
        body = self.apply_body(self.scope(a), 2, 'qa-c')
        before = self.counts()
        self.lost(body)
        wait_for(lambda: self.change_row(body['request_id']) is not None, 'committed apply', 30)
        s1, retry = self.call(body)
        s2, mismatch = self.call(dict(body, model='qa-a'))
        s3, result = self.call({'action': 'result', 'request_id': body['request_id']})
        stored = self.stored_change(body['request_id'])
        d = self.delta(before)
        record('M-1', 'odpoveď zahodená po commite: opakovanie s rovnakým request_id vráti uloženú potvrdenku s '
               '"replay": true (D1.6), spolu 1 zápis; iný obsah 409 request_mismatch; result = tá istá potvrdenka',
               s1 == 200 and retry == dict(stored, replay=True) and 'replay' not in stored and stored['revision'] == 3
               and (s2, mismatch) == (409, {'error': 'request_mismatch'})
               and (s3, result) == (200, dict(stored, replay=True))
               and d == dict(ZERO, zmeny=1) and self.row(a)['model'] == 'qa-c', http=[s1, s2, s3], rozdiel=d)

    def c2(self):
        a, b = self.acc['A'], self.acc['B']
        target = self.select(a)
        _, x = self.preview(target)
        _, y = self.preview(target, port=CONSOLE_PORT_B)
        revision, (first, second) = x['revision'], x['selectable'][:2]
        b_row = self.row(b)
        before = self.counts()
        sy, ay = self.call(self.apply_body(target, revision, second), CONSOLE_PORT_B)
        sx, ax = self.call(self.apply_body(target, revision, first))
        d = self.delta(before)
        record('C2', 'Y prejde, X dostane 409 stale_revision s modelom od Y; ďalšie zápisy 0; B (rovnaké meno) bez zmeny',
               x == y and sy == 200 and sx == 409 and set(ax) == STALE_REVISION_KEYS
               and ax['error'] == 'stale_revision' and ax['record']['model'] == second
               and ax['revision'] == revision + 1 and ax['models'] == L1
               and ax['selectable'] == [m for m in ('qa-a', 'qa-b', 'qa-c') if m != second]
               and d == dict(ZERO, zmeny=1) and self.row(b) == b_row and self.row(a)['model'] == second,
               http=[sy, sx], chyba=ax.get('error'), rozdiel=d)

    def c3(self):
        a, b = self.acc['A'], self.acc['B']
        t = self.make('deepseek', 'Účet T')
        target = self.select(t)
        _, x = self.preview(target)
        a_row, b_row = self.row(a), self.row(b)
        sr, _ = self.remove(t)
        before = self.counts()
        sx, ax = self.call(self.apply_body(target, x['revision'], 'qa-b'))
        d = self.delta(before)
        record('C3', 'remove pred apply X: 409 stale_target, 0 zápisov; A aj B bez zmeny',
               sr == 200 and (sx, ax) == (409, {'error': 'stale_target'}) and d == ZERO and self.row(a) == a_row
               and self.row(b) == b_row, http=[sr, sx], chyba=ax.get('error'), rozdiel=d)
        # Unit 0095: removing T releases T's own K9 place only; A keeps its place, so its scope stays current and
        # active (the INFO line shows both states).
        flags = self.sql("SELECT CONCAT_WS(' ', is_current, is_active) FROM k9_work_scope WHERE account_id='%s' "
                         "AND binding_state='active'" % a)
        self.acc['T2'] = self.make('deepseek', 'Účet T2')
        print('INFO C3: väzba A po odstránení aktuálneho účtu T (is_current is_active) %s, po novom pripojení T2 %s'
              % (flags, self.sql("SELECT CONCAT_WS(' ', is_current, is_active) FROM k9_work_scope WHERE "
                                 "account_id='%s' AND binding_state='active'" % a)), flush=True)
        target = self.select(a)
        _, x = self.preview(target)
        sr, _ = self.call(self.rotate_body(a, a_row['generation'], expected_model=x['record']['effective_model']['id']))
        replaced = self.row(a)
        before = self.counts()
        sx, ax = self.call(self.apply_body(target, x['revision'], x['selectable'][0]))
        d = self.delta(before)
        now = self.scope(a)
        record('C3', 'rotate A pred apply X: 409 stale_target, 0 zápisov; nahradený A aj B bez zmeny',
               sr == 200 and (sx, ax) == (409, {'error': 'stale_target'}) and d == ZERO and self.row(a) == replaced
               and replaced['generation'] == a_row['generation'] + 1 and now is not None
               and now['connection_id'] != target['connection_id'] and self.row(b) == b_row,
               http=[sr, sx], chyba=ax.get('error'), rozdiel=d)

    def c4(self):
        a, b = self.acc['A'], self.acc['B']
        target = self.select(a)
        b_row, wins, bad = self.row(b), {'X': 0, 'Y': 0}, []
        before = self.counts()
        for i in range(20):
            _, p = self.preview(target)
            revision, models = p['revision'], dict(zip(('X', 'Y'), p['selectable'][:2]))
            barrier, out = threading.Barrier(2), {}

            def go(name, port):
                barrier.wait(10)
                out[name] = self.call(self.apply_body(target, revision, models[name]), port)
            threads = [threading.Thread(target=go, args=('X', CONSOLE_PORT)),
                       threading.Thread(target=go, args=('Y', CONSOLE_PORT_B))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(60)
            winners = [name for name in out if out[name][0] == 200]
            losers = [name for name in out if out[name][0] == 409 and out[name][1].get('error') == 'stale_revision']
            final = self.row(a)['model']
            if len(winners) != 1 or len(losers) != 1 or final != models[winners[0]] \
                    or out[losers[0]][1]['record']['model'] != final:
                bad.append({'opakovanie': i, 'kody': sorted('%s %s' % (s, ans.get('error', '')) for s, ans in out.values())})
            else:
                wins[winners[0]] += 1
        d = self.delta(before)
        record('C4', 'dve súbežné apply z rovnakej revízie s rôznymi modelmi (bariéra, 20 opakovaní): vždy 1 úspech a '
               '1 stale_revision; prečítanie = víťaz; B bez zmeny', not bad and d == dict(ZERO, zmeny=20)
               and self.row(b) == b_row, vyhry=wins, chyby=bad[:3], rozdiel=d)

    def m2ab(self):
        a = self.acc['A']
        target = self.select(a)
        _, p = self.preview(target)
        generation, model = self.row(a)['generation'], p['selectable'][0]
        before = self.counts()
        self.arm('apply-locked')
        body = self.apply_body(target, p['revision'], model)
        ta, box_a = self.background(lambda: self.call(body))
        self.reached('apply-locked')
        tr, box_r = self.background(
            lambda: self.call(self.rotate_body(a, generation, expected_model=model)))
        time.sleep(1.0)
        waited = 'at' not in box_r
        self.release('apply-locked')
        ta.join(60)
        tr.join(60)
        change, d = self.change_row(body['request_id']), self.delta(before)
        sa, sr = box_a.get('value', (None,))[0], box_r.get('value', (None,))[0]
        record('M-2b', 'najprv apply (pauza po zámku riadku), potom odvolanie (rotate): 1 zápis pod pôvodnou '
               'generáciou, odvolanie prebehne až potom', waited and sa == 200 and sr == 200 and change is not None
               and change['account_generation'] == generation and box_a['at'] <= box_r['at'] and d['zmeny'] == 1
               and d['trezor'] == 1 and self.row(a)['generation'] == generation + 1, http=[sa, sr], rozdiel=d,
               chyby=[box_a.get('error'), box_r.get('error')])
        target = self.select(a)
        _, p = self.preview(target)
        generation, chosen = self.row(a)['generation'], p['record']['effective_model']['id']
        before = self.counts()
        self.arm('rotate-locked')
        tr, box_r = self.background(
            lambda: self.call(self.rotate_body(a, generation, expected_model=chosen)))
        self.reached('rotate-locked')
        body = self.apply_body(target, p['revision'], p['selectable'][0])
        ta, box_a = self.background(lambda: self.call(body))
        time.sleep(1.0)
        waiting = 'at' not in box_a and self.change_row(body['request_id']) is None
        released = time.monotonic()
        self.release('rotate-locked')
        tr.join(60)
        ta.join(60)
        d = self.delta(before)
        sr = box_r.get('value', (None,))[0]
        sa, aa = box_a.get('value', (None, {}))
        record('M-2a', 'najprv odvolanie (rotate pozastavený po zámku riadku), potom apply: apply čaká a po commite '
               'rotate vráti 409 stale_target, 0 zápisov', waiting and sr == 200
               and (sa, aa) == (409, {'error': 'stale_target'}) and box_a.get('at', 0) > released and d['zmeny'] == 0
               and d['trezor'] == 1, http=[sr, sa], rozdiel=d)

    def paused_apply(self, account, point, change):
        target = self.scope(account)
        _, p = self.preview(target)
        body = self.apply_body(target, p['revision'], p['selectable'][0])
        before = self.counts()
        self.arm(point)
        thread, box = self.background(lambda: self.call(body))
        self.reached(point)
        change()
        self.release(point)
        thread.join(60)
        status, answer = box.get('value', (None, {}))
        return {'http': status, 'chyba': answer.get('error'), 'zmeny': self.delta(before)['zmeny']}

    def m2c(self):
        a = self.acc['A']
        target = self.select(a)
        agent = target['agent_id']
        # Another readiness connection of the agent of A's K9 place (an earlier generation): the selection moves away.
        other = self.sql("SELECT connection_id FROM readiness_connection WHERE agent_id=%d AND connection_id<>'%s' "
                         "ORDER BY generation DESC LIMIT 1" % (agent, target['connection_id']))
        assert other, 'no other readiness connection of the agent'

        def away():
            self.sql("START TRANSACTION; DELETE FROM readiness_selected WHERE agent_id=%d; INSERT INTO "
                     "readiness_selected(agent_id, connection_id) VALUES (%d, '%s'); COMMIT" % (agent, agent, other))

        def deactivate():
            self.sql('UPDATE agent SET is_active=0 WHERE id=%d' % agent)

        def back():
            self.sql('UPDATE agent SET is_active=1 WHERE id=%d' % agent)
            self.select(a)
        for name, change in (('zmena readiness_selected', away), ('deaktivácia agenta', deactivate)):
            for point, writes in (('apply-locked', 0), ('apply-checked', 1), ('apply-committed', 1)):
                outcome = self.paused_apply(a, point, change)
                back()
                if writes:
                    record('M-2c', '%s potvrdená počas pauzy apply (%s): 1 zápis, výsledok ako poradie „apply, potom '
                           'zmena“' % (name, point), outcome['http'] == 200 and outcome['zmeny'] == 1, **outcome)
                else:
                    record('M-2c', '%s potvrdená pred snímkou apply (%s): 409 stale_target, 0 zápisov' % (name, point),
                           (outcome['http'], outcome['chyba']) == (409, 'stale_target') and outcome['zmeny'] == 0,
                           **outcome)
        bad, tally = [], {}
        for i in range(20):
            target = self.select(a)
            _, p = self.preview(target)
            body = self.apply_body(target, p['revision'], p['selectable'][0])
            before, out, barrier = self.counts(), {}, threading.Barrier(2)
            change = away if i % 2 == 0 else deactivate

            def go():
                barrier.wait(10)
                out['apply'] = self.call(body)

            def flip():
                barrier.wait(10)
                change()
            threads = [threading.Thread(target=go), threading.Thread(target=flip)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(90)
            back()
            status, answer = out.get('apply', (None, {}))
            writes = self.delta(before)['zmeny']
            label = '%s %s' % (status, answer.get('error', ''))
            tally[label] = tally.get(label, 0) + 1
            if not ((status == 200 and writes == 1)
                    or ((status, answer.get('error')) == (409, 'stale_target') and writes == 0)):
                bad.append({'opakovanie': i, 'http': status, 'chyba': answer.get('error'), 'zapisy': writes})
        record('M-2c', 'súbeh zmeny pripravenosti a apply bez páuz (20 opakovaní): bez uviaznutia, apply buď 1 zápis, '
               'alebo stale_target s 0 zápismi', not bad, vysledky=tally, chyby=bad[:3])

    def m2d_same(self):
        a, d_acc = self.acc['A'], self.acc['D']
        target = self.select(a)
        _, p = self.preview(target)
        body = self.apply_body(target, p['revision'], p['selectable'][0])
        before = self.counts()
        self.arm('apply-locked')
        t1, b1 = self.background(lambda: self.call(body))
        self.reached('apply-locked')
        t2, b2 = self.background(lambda: self.call(body))
        time.sleep(0.5)
        self.release('apply-locked')
        t1.join(60)
        t2.join(60)
        d = self.delta(before)
        v1, v2 = b1.get('value', (None, {})), b2.get('value', (None, {}))
        plain = [{k: v for k, v in value[1].items() if k != 'replay'} for value in (v1, v2)]
        replays = sorted(value[1].get('replay') is True for value in (v1, v2))
        record('M-2d', 'dvojklik na tom istom účte: 1 zápis, obe odpovede rovnaké okrem "replay": true druhej (D1.6)',
               v1[0] == v2[0] == 200 and plain[0] == plain[1] and replays == [False, True] and d['zmeny'] == 1,
               http=[v1[0], v2[0]], replay=replays, rozdiel=d)
        before = self.counts()
        status, answer = self.call(self.apply_body(self.scope(d_acc), self.row(d_acc)['revision'], 'qa-b',
                                                   body['request_id']))
        record('M-2d', 'rovnaký request_id na inom účte po commite: 409 request_mismatch, 0 zápisov',
               (status, answer) == (409, {'error': 'request_mismatch'}) and self.delta(before) == ZERO, http=status)

    def m3(self):
        a, b = self.acc['A'], self.acc['B']
        target = self.select(a)
        _, p = self.preview(target)
        revision, current, choices = p['revision'], p['record']['model'], p['selectable']
        others0, b_row = self.others(a), self.row(b)
        before, checks = self.counts(), []
        plain = {'action': 'model_preview', 'agent_id': target['agent_id'], 'connection_id': target['connection_id'],
                 'generation': target['generation']}

        def expect(name, body, status, error, keys=frozenset({'error'})):
            got, answer = self.call(body)
            checks.append((name, got, answer.get('error'),
                           got == status and answer.get('error') == error and set(answer) == set(keys)))
        expect('preview s iným poľom', dict(plain, foo=1), 400, 'invalid_request')
        expect('apply s iným poľom', dict(self.apply_body(target, revision, choices[0]), foo=1), 400, 'invalid_request')
        expect('apply bez expected_revision', {k: v for k, v in self.apply_body(target, revision, choices[0]).items()
                                                if k != 'expected_revision'}, 400, 'invalid_request')
        expect('preview s actor v tele', dict(plain, actor=OWNER_ACTOR), 400, 'invalid_request')
        expect('preview model mimo zoznamu', dict(plain, model='qa-zz'), 400, 'model_unsupported')
        expect('apply model mimo zoznamu', self.apply_body(target, revision, 'qa-zz'), 400, 'model_unsupported')
        expect('preview rovnaký model', dict(plain, model=current), 400, 'no_change')
        expect('apply rovnaký model', self.apply_body(target, revision, current), 400, 'no_change')
        expect('preview iná generácia spojenia', dict(plain, generation=target['generation'] + 1000), 409,
               'stale_target')
        expect('apply iný agent', dict(self.apply_body(target, revision, choices[0]), agent_id=target['agent_id'] + 1000),
               409, 'stale_target')
        expect('apply stará revízia', self.apply_body(target, revision - 1, choices[0]), 409, 'stale_revision',
               STALE_REVISION_KEYS)
        rid = str(uuid.uuid4())
        first = self.call(self.apply_body(target, revision, choices[0], rid))
        expect('apply s request_id iného obsahu', self.apply_body(target, revision, choices[1], rid), 409,
               'request_mismatch')
        d = self.delta(before)
        record('M-3', 'každý kód cez konzolu so svojím HTTP kódom (nie unavailable ani vault_unavailable), odpovede len '
               's poliami bodu 8; bez rotácie a zápisu do trezoru; iné účty bez zmeny',
               all(ok for *_, ok in checks) and first[0] == 200 and set(first[1]) == APPLY_KEYS
               and d == dict(ZERO, zmeny=1) and self.row(b) == b_row and self.others(a) == others0,
               kontroly=[list(c[:3]) for c in checks], rozdiel=d)

    def m4_hold(self):
        a = self.acc['A']
        self.ready(a)
        target = self.select(a)
        old = self.row(a)['model']
        self.provider.hold.clear()
        self.provider.holding.clear()
        thread, box = self.background(lambda: self.run_work(a, 'QA-HOLD M-4 prvá úloha', m9=False))
        wait_for(self.provider.holding.is_set, 'held provider call', 30)
        _, p = self.preview(target)
        new = p['selectable'][0]
        status, _ = self.call(self.apply_body(target, p['revision'], new))
        second, model2, origin2 = self.run_work(a, 'M-4 druhá úloha')
        self.provider.hold.set()
        thread.join(90)
        first, model1, origin1 = box.get('value', ({}, None, None))
        record('M-4', 'pracovník pozastavený počas work, potom apply, potom pokračovanie: bežiace volanie so starým '
               'modelom, ďalšie s novým', status == 200 and 'text' in first and 'text' in second and model1 == old
               and model2 == new and origin1 == origin2 == 'pinned', stary=old, novy=new, prve=model1, druhe=model2,
               http=status, kluce=[sorted(first), sorted(second)], chyby=[first.get('error'), second.get('error')],
               povod=[origin1, origin2], vlakno=box.get('error'))

    def m4_rules(self):
        a, d_acc = self.acc['A'], self.acc['D']
        checks = []
        for account, origin in ((a, 'pinned'), (d_acc, 'default')):
            self.ready(account)
            self.select(account)
            generation = self.row(account)['generation']
            chosen = self.status(account)['effective_model']['id']
            other = next(m for m in ('qa-a', 'qa-b', 'qa-c') if m != chosen)
            before = self.counts()
            s, ans = self.verify(account, generation, model=other)
            checks.append(('%s: verify s iným modelom → 409 conflict' % origin, (s, ans) == (409, {'error': 'conflict'})))
            ans, _, _ = self.run_work(account, 'M-4 %s iný model' % origin, model=other)
            checks.append(('%s: work s iným modelom → conflict' % origin, ans == {'error': 'conflict'}))
            checks.append(('%s: 0 volaní pracovníka a 0 zápisov' % origin, self.delta(before) == ZERO))
            for model in ('', chosen):
                s, final = self.verify(account, generation, model=model)
                checks.append(('%s: verify %r prejde s E' % (origin, model), s == 200 and final['state'] == 'ready'
                               and final['model'] == chosen and final['model_origin'] == origin))
                ans, served, got = self.run_work(account, 'M-4 %s %r' % (origin, model), model=model)
                checks.append(('%s: work %r prejde s E' % (origin, model), 'text' in ans and served == chosen
                               and got == origin))
        generation = self.row(a)['generation']
        chosen = self.row(a)['model']
        other = next(m for m in ('qa-a', 'qa-b', 'qa-c') if m != chosen)
        before = self.counts()
        s1, a1 = self.store_raw('deepseek', 'M-4 konflikt', model='qa-b', expected='qa-c')
        s2, a2 = self.call(self.rotate_body(a, generation, expected_model=other))
        s3, a3 = self.verify(a, generation, expected_model=other)
        conflict = (409, {'error': 'conflict'})
        checks.append(('pripnutý: store s model, rotate a verify s iným expected_model → 409 conflict',
                       (s1, a1) == conflict and (s2, a2) == conflict and (s3, a3) == conflict))
        checks.append(('0 zápisov do trezoru, 0 riadkov k9_account, k9_request a k9_consent, 0 volaní',
                       self.delta(before) == ZERO))
        record('M-4', 'pôvod pinned a default: iný model volajúceho vo verify aj work → 409 conflict a 0 volaní, prázdny '
               'alebo rovnaký prejde; pripnutý účet s iným expected_model → conflict bez zápisu',
               all(ok for _, ok in checks), zlyhane=[name for name, ok in checks if not ok])

    def m12(self):
        a = self.acc['A']
        checks = []
        row = self.row(a)
        s, final = self.verify(a, row['generation'], model='', expected_model=row['model'])
        checks.append(('pripnutý: verify s model "" a expected_model = m → prijaté, sonda dostane m, potvrdenie bez '
                       'zmeny', s == 200 and final['state'] == 'ready' and self.provider.seen()[-1][1] == row['model']
                       and self.row(a)['confirmed_model'] == row['confirmed_model']))
        loose = self.make('deepseek', 'M-12 nepripnutý', expected=None, verify=False)
        unconfirmed = self.row(loose)['confirmed_model'] is None
        s, final = self.verify(loose, 1, model='', expected_model='qa-a')
        after = self.row(loose)
        checks.append(('nepripnutý s confirmed NULL: verify s model "" a expected_model = E → prijaté, confirmed = E',
                       unconfirmed and s == 200 and final['state'] == 'ready' and after['confirmed_model'] == 'qa-a'
                       and after['confirmed_origin'] == 'owner'))
        s, answer = self.store_raw('deepseek', 'M-12 nový', model='qa-c', expected='qa-c')
        fresh = self.row(answer['account_id']) if s == 200 else {}
        checks.append(('nový účet: store s model a rovnakým expected_model → confirmed = model, pôvod owner',
                       s == 200 and fresh.get('confirmed_model') == 'qa-c' and fresh.get('confirmed_origin') == 'owner'))
        other = next(m for m in ('qa-a', 'qa-b', 'qa-c') if m != row['model'])
        before = self.counts()
        s, answer = self.verify(a, row['generation'], model=other)
        checks.append(('tvar sprievodcu R5 (verify s modelom z poľa) pri pripnutom účte a inom modeli → 409 conflict, '
                       '0 volaní', (s, answer) == (409, {'error': 'conflict'}) and self.delta(before) == ZERO))
        record('M-12', 'strana servera, tvary požiadaviek sprievodcu R6 a R5', all(ok for _, ok in checks),
               zlyhane=[name for name, ok in checks if not ok])

    def m13(self):
        """D1 v2 (contract K3 v4 D1.1, D1.3 and D1.5): the target in list and status, different generations, a
        rotation, no target, a removal of the authorisation between preview and apply, a removed account."""
        a, b = self.acc['A'], self.acc['B']
        answers, checks = [], []

        def listed():
            answer = self.expect({'action': 'list'}, 200)
            answers.append(answer)
            return {entry['account_id']: entry for entry in answer['accounts']}

        def status(account):
            view = self.status(account)
            answers.append(view)
            return view

        def call(body):
            got = self.call(body)
            answers.append(got[1])
            return got

        def preview(target):
            got = self.preview(target)
            answers.append(got[1])
            return got

        target = self.select(a)
        view, entries = status(a), listed()
        checks.append(('zhoda: target v list a status = (agent_id, connection_id, generation) readiness_connection',
                       target is not None and view.get('target') == target and entries[a].get('target') == target
                       and all('target' in entry for entry in entries.values())))
        checks.append(('rôzne generácie: horné generation = generácia účtu, target.generation = generácia spojenia',
                       target is not None and view['generation'] == self.row(a)['generation']
                       and view['generation'] != target['generation']))
        old, generation = target, view['generation']
        s_rot, _ = call(self.rotate_body(a, generation, expected_model=view['effective_model']['id']))
        new = self.scope(a)
        view2, entries = status(a), listed()
        s_old, a_old = preview(old)
        s_new, p_new = preview(view2['target']) if view2.get('target') else (None, {})
        before = self.counts()
        s_app, a_app = call(self.apply_body(old, p_new.get('revision', 1), (p_new.get('selectable') or ['qa-a'])[0]))
        checks.append(('rotácia aktuálnej väzby: horné generation +1, nové spojenie a target; starý cieľ 409 '
                       'stale_target v preview aj apply, cieľ z nového list prejde',
                       s_rot == 200 and view2['generation'] == generation + 1 and new is not None
                       and new['connection_id'] != old['connection_id'] and new['generation'] != old['generation']
                       and view2.get('target') == new and entries[a].get('target') == new
                       and (s_old, a_old) == (409, {'error': 'stale_target'}) and s_new == 200
                       and (s_app, a_app) == (409, {'error': 'stale_target'}) and self.delta(before)['zmeny'] == 0))
        # Unit 0095: B rotates in a K9 place of its own, so its new generation is bound and is the target at once (V2
        # point 1.2); an account without a target is measured below (two active bindings of one account).
        s_b, _ = call(self.rotate_body(b, self.row(b)['generation'],
                                       expected_model=self.status(b)['effective_model']['id']))
        vb, entries = status(b), listed()
        new_b = self.scope(b)
        checks.append(('rotácia účtu v jeho vlastnom mieste K9: nová väzba je hneď cieľ v status aj list',
                       s_b == 200 and new_b is not None and vb.get('target') == new_b
                       and vb.get('connection_id') == new_b['connection_id'] and entries[b].get('target') == new_b))
        self.ready(a)
        # Unit 0095: a binding row written into an account's history stays there and blocks the next rebind of its K9
        # place (k9_slot_selection_changed), so the two bindings are measured on an account of their own.
        dual = self.make('deepseek', 'M-13 dve väzby')
        current = self.select(dual)
        free = self.sql("SELECT rc.connection_id FROM readiness_connection rc LEFT JOIN k9_connection k "
                        "ON k.connection_id=rc.connection_id WHERE k.connection_id IS NULL "
                        "ORDER BY rc.generation DESC LIMIT 1")
        inserted = False
        if free:
            try:
                self.sql("INSERT INTO k9_connection(connection_id,account_id,account_generation,state,bound_at) "
                         "VALUES ('%s','%s',%d,'active',UTC_TIMESTAMP(3))" % (free, dual, self.row(dual)['generation']))
                inserted = True
            except Exception as exc:
                record('M-13', 'dve aktívne väzby jedného účtu: väzbu sa nepodarilo vložiť, nemerané', False,
                       critical=False, chyba=type(exc).__name__, detail=mask(str(exc))[:200])
        else:
            record('M-13', 'dve aktívne väzby jedného účtu: žiadne voľné spojenie pripravenosti, nemerané', False,
                   critical=False)
        if inserted:
            try:
                view3 = status(dual)
                listing = self.expect({'action': 'list'}, 200)
                answers.append(listing)
                mine = [entry for entry in listing['accounts'] if entry['account_id'] == dual]
                s3, a3 = preview(current)
            finally:
                self.sql("UPDATE k9_connection SET state='superseded', ended_at=UTC_TIMESTAMP(3) "
                         "WHERE connection_id='%s'" % free)
            checks.append(('dve aktívne väzby jedného účtu: v list raz, bez connection_id, target null; cieľ 409 '
                           'stale_target', len(mine) == 1 and mine[0].get('target') is None
                           and 'connection_id' not in mine[0] and view3.get('target') is None
                           and 'connection_id' not in view3 and (s3, a3) == (409, {'error': 'stale_target'})))
        record('M-13', 'skrytá väzba xai: sada nemá metódu xai_vault_api (OVERLAY groq, deepseek); pokrývajú ju '
               'jednotkové skúšky K3D1Listing a K3ModelApply.test_a_replay_is_a_historical_receipt', False,
               critical=False)
        agent = self.select(a)['agent_id']

        def away(target):
            other = self.sql("SELECT connection_id FROM readiness_connection WHERE agent_id=%d AND connection_id<>'%s' "
                             "ORDER BY generation DESC LIMIT 1" % (agent, target['connection_id']))
            self.sql("START TRANSACTION; DELETE FROM readiness_selected WHERE agent_id=%d; INSERT INTO "
                     "readiness_selected(agent_id, connection_id) VALUES (%d, '%s'); COMMIT" % (agent, agent, other))

        def deactivate(target):
            self.sql('UPDATE agent SET is_active=0 WHERE id=%d' % agent)

        def replace(target):
            call(self.rotate_body(a, self.row(a)['generation'], expected_model=self.status(a)['effective_model']['id']))

        for name, change in (('zmena readiness_selected', away), ('deaktivácia agenta', deactivate),
                             ('nahradenie väzby (rotate)', replace)):
            target = self.select(a)
            s_p, p = preview(target)
            row0, before = self.row(a), self.counts()
            change(target)
            s_w, a_w = call(self.apply_body(target, p['revision'], p['selectable'][0]))
            row1 = self.row(a)
            self.sql('UPDATE agent SET is_active=1 WHERE id=%d' % agent)
            checks.append(('odobratie medzi náhľadom a zápisom (%s): preview prešiel, apply 409 stale_target, 0 riadkov '
                           'k9_model_change, model a model_revision bez zmeny' % name,
                           s_p == 200 and (s_w, a_w) == (409, {'error': 'stale_target'})
                           and self.delta(before)['zmeny'] == 0
                           and (row1['model'], row1['revision']) == (row0['model'], row0['revision'])))
        self.ready(a)
        temp = self.make('deepseek', 'M-13 odstránený', verify=False)
        s_rm, _ = call({'action': 'remove', 'account_id': temp, 'confirm': True, 'request_id': str(uuid.uuid4()),
                        'expected_generation': self.row(temp)['generation']})
        checks.append(('po remove účet v list nie je', s_rm == 200 and temp not in listed()))
        self.select(a)
        shown = json.dumps(answers, ensure_ascii=False, default=str)
        checks.append(('v odpovediach 0 výskytov fiktívneho kľúča, secret_ref a kv_version',
                       not any(value in shown for value in QA.canaries.values())
                       and all(word not in shown for word in ('secret_ref', 'kv_version', 'bao:'))))
        record('M-13', 'D1 v2: cieľ v list a status (zhoda, rôzne generácie, rotácia, bez cieľa, dve väzby), odobratie '
               'oprávnenia medzi náhľadom a zápisom, odstránený účet', all(ok for _, ok in checks),
               zlyhane=[name for name, ok in checks if not ok], ciel=target, odpovedi=len(answers))

    def interrupted(self, account, body):
        """rotate stopped after its vault write and before its commit: the broker ends, then a new broker starts."""
        self.arm('rotate-written')
        # The owner's own console: a repeat of the request_id from the other actor (CONSOLE_PORT_B) is conflict.
        thread, _ = self.background(lambda: self.call(body))
        self.reached('rotate-written')
        self.services['broker'].stop()
        self.release('rotate-written')
        thread.join(60)
        self.broker(self.credential)
        return self.sql("SELECT CONCAT(state, '/', IFNULL(reason, '-')) FROM k9_account WHERE account_id='%s'"
                        % account)

    def pruned(self, account):
        versions = self.versions('deepseek', account)
        current = max(versions)
        return self.row(account)['kv_version'] == current and all(versions[n] for n in versions if n < current)

    def m14(self):
        """D1.8 M-14: rotate stopped between the vault and SQL; the same request again, and a model change between."""
        account = self.make('deepseek', 'M-14')
        self.select(account)
        answers = []
        chosen = self.status(account)['effective_model']['id']
        row0 = self.row(account)
        body = self.rotate_body(account, row0['generation'], expected_model=chosen)
        before = self.counts()
        held = self.interrupted(account, body)
        s1, a1 = self.call(body)
        s2, a2 = self.call(body)
        answers += [a1, a2]
        row1, d = self.row(account), self.delta(before)
        phase = self.sql("SELECT phase FROM k9_request WHERE request_id='%s'" % body['request_id'])
        record('M-14', 'opakovanie tej istej požiadavky po prerušení: 200, generácia +1, spolu 1 zápis do trezoru, '
               'model bez zmeny a potvrdenie owner, požiadavka uzavretá, ďalšie opakovanie tá istá odpoveď, staršie '
               'verzie orezané', s1 == 200 and a1.get('generation') == row0['generation'] + 1
               and row1['generation'] == row0['generation'] + 1 and d['trezor'] == 1
               and (row1['model'], row1['revision']) == (row0['model'], row0['revision'])
               and (row1['confirmed_model'], row1['confirmed_origin']) == (chosen, 'owner')
               and phase == 'done' and (s2, a2) == (s1, a1) and self.pruned(account),
               po_prerusení=held, http=[s1, s2], rozdiel=d, faza=phase)
        target = self.select(account)
        _, p = self.preview(target)
        chosen = p['record']['effective_model']['id']
        other = next(model for model in p['selectable'] if model != chosen)
        row0 = self.row(account)
        body = self.rotate_body(account, row0['generation'], expected_model=chosen)
        before = self.counts()
        held = self.interrupted(account, body)
        s_a, a_a = self.call(self.apply_body(self.scope(account), p['revision'], other))
        middle = self.counts()
        s1, a1 = self.call(body)
        s2, a2 = self.call(body)
        answers += [a_a, a1, a2]
        d_middle = self.delta(middle)
        after = self.sql("SELECT CONCAT(state, '/', IFNULL(reason, '-')) FROM k9_account WHERE account_id='%s'"
                         % account)
        phase = self.sql("SELECT phase FROM k9_request WHERE request_id='%s'" % body['request_id'])
        seen = len(self.refusals())
        s3, a3 = self.call(self.rotate_body(account, row0['generation'], expected_model=other))
        answers.append(a3)
        row3, d = self.row(account), self.delta(before)
        record('M-14', 'zmena modelu medzi prerušením a opakovaním: opakovanie s pôvodným expected_model 409 conflict, '
               '0 ďalších zápisov do trezoru, požiadavka uzavretá, účet ostane failed/vault_unavailable; nová rotate s '
               'expected_model = X: 1 zápis, generácia +1, staršie verzie orezané',
               held == 'failed/vault_unavailable' and s_a == 200 and (s1, a1) == (409, {'error': 'conflict'})
               and (s2, a2) == (s1, a1) and d_middle['trezor'] == 0 and phase == 'done'
               and after == 'failed/vault_unavailable' and s3 == 200
               and row3['generation'] == row0['generation'] + 1 and row3['model'] == other and d['trezor'] == 2
               and self.pruned(account), po_prerusení=held, po_opakovani=after, http=[s_a, s1, s2, s3], rozdiel=d)
        # V2 point 1.2 (unit 0095): the new rotation binds generation +1 in the account's K9 place, although the retry
        # refused above closed a request with the consent for that same generation.
        record('M-14', 'nová rotate po opakovaní odmietnutom v druhej transakcii viaže generáciu +1 v mieste K9 '
               '(0095 bind)', s3 == 200 and self.scope(account) is not None, odmietnutia_vazby=self.refusals()[seen:])
        shown = json.dumps(answers, ensure_ascii=False, default=str)
        record('M-14', 'v odpovediach 0 výskytov fiktívneho kľúča, secret_ref a kv_version (žurnál a audit: kontrola '
               'únik na konci)', not any(value in shown for value in QA.canaries.values())
               and all(word not in shown for word in ('secret_ref', 'kv_version', 'bao:')))

    def m11(self):
        r = self.acc['R']
        target = self.select(r)
        generation = self.row(r)['generation']
        _, p = self.preview(target)
        first = p['record']['effective_model']['id']
        chosen = next(m for m in p['selectable'] if m != first)
        before = self.counts()
        sa, _ = self.call(self.apply_body(target, p['revision'], chosen))
        middle = self.counts()
        s1, a1 = self.call(self.rotate_body(r, generation, expected_model=first))
        d1 = self.delta(middle)
        s2, _ = self.call(self.rotate_body(r, generation, expected_model=chosen))
        row, d = self.row(r), self.delta(before)
        record('M-11', 'poradie 1, apply pred rotate: apply zapíše X; rotate s pôvodným E → 409 conflict, 0 zápisov do '
               'trezoru a 0 riadkov k9_request a k9_consent; rotate s expected_model = X prejde, 1 zápis do trezoru, '
               'confirmed_model = X', sa == 200 and (s1, a1) == (409, {'error': 'conflict'}) and d1 == ZERO
               and s2 == 200 and row['confirmed_model'] == chosen and row['model'] == chosen
               and row['generation'] == generation + 1 and d['zmeny'] == 1 and d['trezor'] == 1,
               http=[sa, s1, s2], rozdiel=d)
        for point in ('rotate-between', 'rotate-locked'):
            target = self.select(r)
            _, p = self.preview(target)
            row0, chosen = self.row(r), p['record']['effective_model']['id']
            before = self.counts()
            self.arm(point)
            tr, box_r = self.background(
                lambda: self.call(self.rotate_body(r, row0['generation'], expected_model=chosen)))
            self.reached(point)
            body = self.apply_body(target, p['revision'], p['selectable'][0])
            ta, box_a = self.background(lambda: self.call(body))
            time.sleep(1.5)
            waiting = 'at' not in box_a and self.change_row(body['request_id']) is None
            released = time.monotonic()
            self.release(point)
            tr.join(60)
            ta.join(60)
            d, row = self.delta(before), self.row(r)
            sr = box_r.get('value', (None,))[0]
            sa, aa = box_a.get('value', (None, {}))
            record('M-11', 'poradie 2, rotate pred apply (pauza %s): apply sa nezapíše pred commitom rotate a potom '
                   'vráti stale_target, 0 riadkov k9_model_change; rotate 1 zápis do trezoru, confirmed_model = E pred '
                   'rotáciou' % point, waiting and sr == 200 and (sa, aa) == (409, {'error': 'stale_target'})
                   and box_a.get('at', 0) > released and d['zmeny'] == 0 and d['trezor'] == 1
                   and row['confirmed_model'] == row0['confirmed_model'] and row['generation'] == row0['generation'] + 1,
                   http=[sr, sa], rozdiel=d)
        target = self.select(r)
        _, p = self.preview(target)
        row0, chosen = self.row(r), p['record']['effective_model']['id']
        before = self.counts()
        self.arm('rotate-between')
        tr, box_r = self.background(
            lambda: self.call(self.rotate_body(r, row0['generation'], expected_model=chosen)))
        self.reached('rotate-between')
        body = self.apply_body(target, p['revision'], p['selectable'][0])
        began = time.monotonic()
        sa, aa = self.call(body)
        took = time.monotonic() - began
        self.release('rotate-between')
        tr.join(60)
        s2, a2 = self.call(body)
        d = self.delta(before)
        record('M-11', 'pauza dlhšia ako 30 s: apply vráti busy najneskôr do 31 s, 0 zápisov; opakovanie s tým istým '
               'request_id po rotate → stale_target', (sa, aa) == (409, {'error': 'busy'}) and 29.0 <= took <= 31.0
               and box_r.get('value', (None,))[0] == 200 and (s2, a2) == (409, {'error': 'stale_target'})
               and d['zmeny'] == 0, trvanie_s=round(took, 2), http=[sa, s2], rozdiel=d)
        row0, chosen = self.row(r), self.status(r)['effective_model']['id']
        other = next(m for m in ('qa-a', 'qa-b', 'qa-c') if m != chosen)
        before = self.counts()
        self.arm('rotate-between')
        body = self.rotate_body(r, row0['generation'], expected_model=chosen)
        tr, box_r = self.background(lambda: self.call(body))
        self.reached('rotate-between')
        self.sql("UPDATE k9_account SET model='%s', model_revision=model_revision+1 WHERE account_id='%s'" % (other, r))
        self.release('rotate-between')
        tr.join(60)
        first = box_r.get('value', (None, {}))
        again = self.call(body)
        phase = self.sql("SELECT phase FROM k9_request WHERE request_id='%s'" % body['request_id'])
        d = self.delta(before)
        record('M-11', 'zápis mimo fence počas prvej pauzy: druhá transakcia rotate vráti conflict (pripnutý účet), '
               '0 zápisov do trezoru, požiadavka uzavretá a jej opakovanie vráti tú istú odpoveď',
               first == (409, {'error': 'conflict'}) and again == first and phase == 'done' and d['trezor'] == 0,
               http=[first[0], again[0]], faza=phase, rozdiel=d)
        target = self.select(r)
        row0 = self.row(r)
        seen = len(self.refusals())
        self.arm('rotate-locked')
        tr, box_r = self.background(lambda: self.call(
            self.rotate_body(r, row0['generation'], expected_model=self.status(r)['effective_model']['id'])))
        self.reached('rotate-locked')
        locked = self.local('root', "SET SESSION innodb_lock_wait_timeout=3; START TRANSACTION; SELECT account_id "
                                    "FROM k9_account WHERE account_id='%s' FOR UPDATE; ROLLBACK" % r, False)
        self.release('rotate-locked')
        tr.join(60)
        record('M-11', 'počas druhej pauzy čaká SELECT … FOR UPDATE z druhého spojenia až na commit rotate '
               '(innodb_lock_wait_timeout=3 → 1205)', locked.returncode != 0 and '1205' in (locked.stderr or '')
               and box_r.get('value', (None,))[0] == 200, rc=locked.returncode)
        # V2 point 1.2 (unit 0095): this rotation binds generation +1 in R's K9 place, although the rotation refused in
        # its second transaction above (the write out of the fence) closed a request with the consent for that same
        # generation.
        bound = self.scope(r)
        record('M-11', 'rotate po rotate odmietnutom v druhej transakcii viaže generáciu +1 v mieste K9 (0095 bind)',
               box_r.get('value', (None,))[0] == 200 and bound is not None, odmietnutia_vazby=self.refusals()[seen:])
        if bound is None:
            # Only so that the rest of the phase is measured: a rotation to a generation that no refused request
            # claimed binds the place again. The finding above stays recorded.
            status_r, _ = self.call(self.rotate_body(r, self.row(r)['generation'],
                                                     expected_model=self.status(r)['effective_model']['id']))
            assert status_r == 200 and self.scope(r) is not None, 'the next rotation did not bind the K9 place of R'
        bad, tally = [], {'rotate': 0, 'apply': 0}
        for i in range(20):
            target = self.select(r)
            _, p = self.preview(target)
            row0, chosen = self.row(r), p['record']['effective_model']['id']
            bodies = {'apply': (self.apply_body(target, p['revision'], p['selectable'][0]), CONSOLE_PORT),
                      'rotate': (self.rotate_body(r, row0['generation'], expected_model=chosen), CONSOLE_PORT)}
            before, out, barrier = self.counts(), {}, threading.Barrier(2)

            def go(name):
                barrier.wait(10)
                out[name] = self.call(*bodies[name])
            threads = [threading.Thread(target=go, args=(name,)) for name in bodies]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(90)
            d, row, view = self.delta(before), self.row(r), self.status(r)
            sa, sr = out.get('apply', (None,))[0], out.get('rotate', (None,))[0]
            if not ((sa == 200) != (sr == 200) and d['trezor'] == (1 if sr == 200 else 0)
                    and d['zmeny'] == (1 if sa == 200 else 0)
                    and view['effective_model']['id'] == row['confirmed_model'] and view['model_stale'] is False):
                bad.append({'opakovanie': i, 'apply': [sa, out.get('apply', (None, {}))[1].get('error')],
                            'rotate': [sr, out.get('rotate', (None, {}))[1].get('error')], 'rozdiel': d})
            else:
                tally['rotate' if sr == 200 else 'apply'] += 1
        record('M-11', 'bez páuz, 20 opakovaní s bariérou: vždy uspeje práve jedna operácia; finálne confirmed_model = '
               'finálne E a model_stale false; zápis do trezoru práve pri úspechu rotate, riadok k9_model_change práve '
               'pri úspechu apply', not bad, vitazi=tally, chyby=bad[:3])

    # ---- M-6: model lists ------------------------------------------------------------------------------------
    def m6_null_default(self):
        d_acc = self.acc['D']
        self.ready(d_acc)
        target = self.select(d_acc)
        _, p = self.preview(target)
        record('M-6', 'tvar: preview vráti presne položky k9-methods.json v poradí súboru, len s kľúčmi id, label, '
               'default (nanajvýš raz), source a read_at', p['models'] == L1
               and all(set(entry) <= {'id', 'label', 'default', 'source', 'read_at'} for entry in p['models']))
        s, final = self.verify(d_acc, self.row(d_acc)['generation'])
        probe = self.provider.seen()[-1][1]
        answer, served, origin = self.run_work(d_acc, 'M-6 null default')
        record('M-6', 'null → default: verify aj work pošlú adaptéru id položky default', s == 200
               and final['model'] == 'qa-a' and final['model_origin'] == 'default' and probe == 'qa-a'
               and 'text' in answer and served == 'qa-a' and origin == 'default')
        before = self.counts()
        s1, a1 = self.call(self.apply_body(target, p['revision'], 'QA qa-b'))
        record('M-6', 'apply s hodnotou label namiesto id: 400 model_unsupported, 0 zápisov',
               (s1, a1) == (400, {'error': 'model_unsupported'}) and self.delta(before) == ZERO)
        s2, a2 = self.call(self.apply_body(target, p['revision'], 'qa-a'))
        _, p2 = self.preview(target)
        record('M-6', 'null a dve a viac položiek: výber položky default zapíše jej id (1 zápis, revízia +1, ďalší '
               'preview ukazuje pripnuté id)', s2 == 200 and a2['revision'] == p['revision'] + 1
               and p2['record']['model'] == 'qa-a' and p2['record']['effective_model']['origin'] == 'pinned'
               and self.row(d_acc)['model'] == 'qa-a')

    def m6_broken(self):
        self.catalogue(L1)
        throwaway = [self.make('deepseek', 'Dočasný %d' % i) for i in range(1, 13)]
        main = self.make('deepseek', 'Hlavný M')
        target = self.select(main)
        for i, (rule, models) in enumerate(broken_lists()):
            self.catalogue(models)
            generation = self.row(main)['generation']
            before = self.counts()
            sp, p = self.preview(target)
            v1 = self.verify(main, generation, model='')
            v2 = self.verify(main, generation, model='qa-a')
            w1 = self.run_work(main, 'M-6 porušený %d prázdny' % i)[0]
            w2 = self.run_work(main, 'M-6 porušený %d model' % i, model='qa-a')[0]
            stored = self.store_raw('deepseek', 'M-6 porušený %d' % i, expected=None)
            rotated = self.call(self.rotate_body(main, generation))
            applied = self.call(self.apply_body(target, p.get('revision', 1), 'qa-a'))
            d = self.delta(before)
            removed = self.remove(throwaway[i])
            record('M-6', 'porušený zoznam (%s): verify a work s prázdnym aj vyplneným model, store, rotate aj '
                   'model_apply → unsupported_method, 0 volaní a 0 zápisov; preview catalog invalid; remove funguje'
                   % rule, sp == 200 and p['record']['catalog']['state'] == 'invalid' and p['model_change'] is False
                   and v1 == UNSUPPORTED and v2 == UNSUPPORTED and w1 == {'error': 'unsupported_method'}
                   and w2 == {'error': 'unsupported_method'} and stored == UNSUPPORTED and rotated == UNSUPPORTED
                   and applied == UNSUPPORTED and d == ZERO and removed[0] == 200, rozdiel=d,
                   http=[sp, v1[0], v2[0], stored[0], rotated[0], applied[0], removed[0]])
        self.catalogue(L1)

    def m6_no_list(self):
        self.catalogue(None)
        self.acc['Z'] = self.make('deepseek', 'M-7 Z bez zoznamu')
        pinned = self.make('deepseek', 'M-6 F pripnutý', model='qa-free')
        loose = self.make('deepseek', 'M-6 N0')
        checks = []
        s, a = self.store_raw('deepseek', 'M-6 zlý tvar', model='qa free', expected=None)
        checks.append(('store so zlým tvarom modelu → 400 invalid_request', (s, a) == (400, {'error': 'invalid_request'})))
        s, _ = self.call(self.rotate_body(pinned, 1, model='qa-free2', expected_model='qa-free2'))
        checks.append(('rotate s modelom prejde kontrolou tvaru', s == 200 and self.row(pinned)['model'] == 'qa-free2'))
        s, a = self.call(self.rotate_body(pinned, 2, model='qa free2'))
        checks.append(('rotate so zlým tvarom → 400 invalid_request', (s, a) == (400, {'error': 'invalid_request'})))
        target = self.select(loose)
        s, final = self.verify(loose, 1, model='qa-caller')
        caller_verify = (s == 200 and final['model'] == 'qa-caller' and final['model_origin'] == 'caller'
                         and self.provider.seen()[-1][1] == 'qa-caller')
        checks.append(('verify účtu null s modelom volajúceho: adaptér dostane model, pôvod caller', caller_verify))
        s, a = self.verify(loose, 1, model='qa caller')
        checks.append(('verify so zlým tvarom → 400 invalid_request', (s, a) == (400, {'error': 'invalid_request'})))
        answer, served, origin = self.run_work(loose, 'M-6 bez zoznamu volajúci', model='qa-caller2')
        caller_work = 'text' in answer and served == 'qa-caller2' and origin == 'caller'
        checks.append(('work účtu null s modelom volajúceho: pôvod caller', caller_work))
        answer, _, _ = self.run_work(loose, 'M-6 bez zoznamu zlý tvar', model='qa caller2')
        checks.append(('work so zlým tvarom → invalid_request', answer == {'error': 'invalid_request'}))
        _, p = self.preview(target)
        checks.append(('preview: model_change false, bez položiek', p['model_change'] is False and p['models'] == []
                       and p['selectable'] == [] and p['record']['catalog'] == {'state': 'missing', 'revision': None}))
        before = self.counts()
        s, a = self.call(self.apply_body(target, p['revision'], 'qa-x'))
        checks.append(('apply → 400 model_unsupported, 0 zápisov',
                       (s, a) == (400, {'error': 'model_unsupported'}) and self.delta(before) == ZERO))
        record('M-6', 'metóda bez zoznamu (samostatný test): pole model v store, rotate, verify a work len kontrolou '
               'tvaru, model_change false, apply → model_unsupported', all(ok for _, ok in checks),
               zlyhane=[name for name, ok in checks if not ok])
        record('M-4', 'účet null pri metóde bez zoznamu a model od volajúceho → adaptér dostane tento model (pôvod '
               'caller)', caller_verify and caller_work)

    def m7(self):
        z = self.acc['Z']
        self.catalogue(L1)
        checks = []
        view = self.status(z)
        checks.append(('Z (confirmed "") po prvom zozname s default: model_stale true', view['model_stale'] is True
                       and view['effective_model'] == {'id': 'qa-a', 'origin': 'default', 'listed': True}))
        self.select(z)
        before = self.counts()
        answer, _, _ = self.run_work(z, 'M-7 Z')
        s, a = self.verify(z, self.row(z)['generation'])
        checks.append(('Z: work aj verify → 409 stale_model (verify s record), 0 volaní', answer == {'error': 'stale_model'}
                       and s == 409 and a.get('error') == 'stale_model' and set(a) == {'error', 'record'}
                       and self.delta(before) == ZERO))
        unpinned = self.make('deepseek', 'M-7 U')
        pinned = self.make('deepseek', 'M-7 P', model='qa-c')
        loose = self.make('deepseek', 'M-7 N', expected=None, verify=False)
        self.catalogue(L1_D2)
        vu, vp, vn = self.status(unpinned), self.status(pinned), self.status(loose)
        checks.append(('U: model_stale true, účinný d2', vu['model_stale'] is True
                       and vu['effective_model']['id'] == 'qa-b' and vu['confirmed_model'] == 'qa-a'))
        checks.append(('P pripnutý: bez zmeny, model_stale false', vp['model_stale'] is False
                       and vp['effective_model'] == {'id': 'qa-c', 'origin': 'pinned', 'listed': True}))
        checks.append(('N s confirmed NULL: model_unconfirmed true', vn['model_unconfirmed'] is True))
        self.select(unpinned)
        generation = self.row(unpinned)['generation']
        before = self.counts()
        answer, _, _ = self.run_work(unpinned, 'M-7 U pred potvrdením')
        s1, a1 = self.verify(unpinned, generation)
        s2, a2 = self.verify(unpinned, generation, expected_model='qa-a')
        checks.append(('U: work, verify bez expected_model aj s expected_model = d1 → 409 stale_model, 0 volaní',
                       answer == {'error': 'stale_model'} and (s1, a1.get('error')) == (409, 'stale_model')
                       and (s2, a2.get('error')) == (409, 'stale_model') and self.delta(before) == ZERO))
        s3, final = self.verify(unpinned, generation, expected_model='qa-b')
        checks.append(('U: verify s expected_model = d2 → prijaté, confirmed d2, adaptér dostane d2', s3 == 200
                       and final['state'] == 'ready' and final['model'] == 'qa-b'
                       and self.row(unpinned)['confirmed_model'] == 'qa-b' and self.provider.seen()[-1][1] == 'qa-b'))
        answer, served, origin = self.run_work(unpinned, 'M-7 U po potvrdení')
        checks.append(('U: work potom prejde s d2', 'text' in answer and served == 'qa-b' and origin == 'default'))
        self.select(pinned)
        answer, served, origin = self.run_work(pinned, 'M-7 P')
        checks.append(('P: work prejde', 'text' in answer and served == 'qa-c' and origin == 'pinned'))
        s4, a4 = self.verify(loose, 1)
        checks.append(('N: verify → 409 model_unconfirmed s record', s4 == 409 and a4.get('error') == 'model_unconfirmed'
                       and set(a4) == {'error', 'record'}))
        before = self.counts()
        s5, a5 = self.store_raw('deepseek', 'M-7 store stale', expected='qa-a')
        s6, a6 = self.store_raw('deepseek', 'M-7 store conflict', model='qa-c', expected='qa-a')
        checks.append(('store bez model s expected_model ≠ E → 409 stale_model; s model a iným expected_model → 409 '
                       'conflict; 0 zápisov do trezoru a 0 riadkov', (s5, a5.get('error')) == (409, 'stale_model')
                       and (s6, a6) == (409, {'error': 'conflict'}) and self.delta(before) == ZERO))
        record('M-7', 'zmena katalógu d1 → d2 a prvý zoznam s default', all(ok for _, ok in checks),
               zlyhane=[name for name, ok in checks if not ok])
        self.catalogue(L1)

    def m8(self):
        checks = []
        self.catalogue([item('qa-m')])
        pinned = self.make('deepseek', 'M-8 P', model='qa-m')
        loose = self.make('deepseek', 'M-8 N')
        target = self.select(pinned)
        _, p = self.preview(target)
        before = self.counts()
        same = self.call(self.apply_body(target, p['revision'], 'qa-m'))
        outside = self.call(self.apply_body(target, p['revision'], 'qa-zz'))
        checks.append(('pripnutý m, zoznam [m]: model_change false, apply(m) → no_change, mimo zoznamu → '
                       'model_unsupported', p['model_change'] is False and p['selectable'] == []
                       and same == (400, {'error': 'no_change'}) and outside == (400, {'error': 'model_unsupported'})
                       and self.delta(before) == ZERO))
        target = self.select(loose)
        _, p = self.preview(target)
        before = self.counts()
        status, _ = self.call(self.apply_body(target, p['revision'], 'qa-m'))
        checks.append(('null, jedna položka bez default: apply → 1 zápis', p['model_change'] is True
                       and p['selectable'] == ['qa-m'] and status == 200 and self.delta(before)['zmeny'] == 1))
        self.catalogue([item('qa-a1')])
        target = self.select(pinned)
        _, p = self.preview(target)
        before = self.counts()
        status, _ = self.call(self.apply_body(target, p['revision'], 'qa-a1'))
        checks.append(('pripnutý vyradený m, zoznam [a]: model_change true, selectable [a], apply(a) → 1 zápis',
                       p['model_change'] is True and p['selectable'] == ['qa-a1'] and status == 200
                       and self.delta(before)['zmeny'] == 1))
        self.catalogue([item('qa-d1', True)])
        default = self.make('deepseek', 'M-8 N2')
        target = self.select(default)
        _, p = self.preview(target)
        before = self.counts()
        same = self.call(self.apply_body(target, p['revision'], 'qa-d1'))
        checks.append(('null, jedna položka s default: model_change false, apply → no_change', p['model_change'] is False
                       and same == (400, {'error': 'no_change'}) and self.delta(before) == ZERO))
        record('M-8', 'každý riadok tabuľky selectable náhľadom aj priamym apply (null a dve položky → apply(default) '
               'pripne: meranie M-6)', all(ok for _, ok in checks), zlyhane=[name for name, ok in checks if not ok])
        self.catalogue(L1)

    def m4_no_default(self):
        self.catalogue(NO_DEFAULT)
        loose = self.make('deepseek', 'M-4 Nx')
        self.select(loose)
        before = self.counts()
        s1, a1 = self.verify(loose, 1, model='qa-x')
        w1, _, _ = self.run_work(loose, 'M-4 bez default volajúci', model='qa-x')
        record('M-4', 'účet null so zoznamom bez default a model od volajúceho → 409 conflict, 0 volaní',
               (s1, a1) == (409, {'error': 'conflict'}) and w1 == {'error': 'conflict'} and self.delta(before) == ZERO)
        s2, final = self.verify(loose, 1, model='')
        probe = self.provider.seen()[-1][1]
        answer, served, origin = self.run_work(loose, 'M-4 bez default prázdny')
        view = self.status(loose)
        record('M-9', 'pôvod adapter: v žurnáli model=unknown, effective_model.id = null; adaptér dostane prázdny model',
               s2 == 200 and final['model'] is None and final['model_origin'] == 'adapter' and probe == 'default'
               and 'text' in answer and served == 'default' and origin == 'adapter'
               and view['effective_model'] == {'id': None, 'origin': 'adapter', 'listed': None})
        self.catalogue(L1)

    def m5(self):
        target = self.scope(self.acc['A'])
        plain = {'action': 'model_preview', 'agent_id': target['agent_id'], 'connection_id': target['connection_id'],
                 'generation': target['generation']}
        answers = [self.console_call(plain), self.console_call(self.apply_body(target, 1, 'qa-a'))]
        record('M-5', 'vrstva konzoly bez relácie vlastníka (bez actor): preview a apply → 403 {}',
               answers == [[403, {}], [403, {}]], odpovede=answers)
        text = (qa.SOURCE / 'nexus.py').read_text(encoding='utf-8')
        start = text.find('if self.path == "/api-key-account":')
        block = text[start:] if start >= 0 else ''
        guard = block.find('if not access or not store or not self.permitted():return self.respond(403,b"{}")')
        handle = block.find('k9_console.handle(')
        record('M-5', 'trasa /api-key-account v nexus.py (statická kontrola stromu): stráž relácie vlastníka vráti '
               '403 {} pred k9_console.handle pre každé telo vrátane result', start >= 0 and 0 <= guard < handle,
               critical=False)
        record('M-5', 'dynamické meranie trasy nexus.py bez relácie vlastníka (preview, apply, result) v tejto sade '
               'neprebehlo', False, critical=False,
               poznamka='otvorené: beh nexus.py s owner socketom (vzor test_design_catalog) alebo scenár v '
                        'test-manager-bootstrap.sh')

    def m10(self):
        self.catalogue(L1)
        pinned = self.make('deepseek', 'M-10 pripnutý', model='qa-b')
        loose = [self.make('deepseek', 'M-10 nepripnutý %d' % i, expected=None, verify=False) for i in (1, 2)]
        accounts = [pinned] + loose
        before = {account: self.row(account) for account in accounts}
        # The runner and its units from the source foundation, as test_agent_readiness installed the schema.
        manifest = json.loads((qa.SOURCE / 'schema-migrations.json').read_text(encoding='utf-8'))
        unit = next(entry for entry in manifest['units'] if entry['file'] == 'k9-model-change.sql')
        self.unit_id = unit['id']
        text = (qa.SOURCE / 'k9-model-change.sql').read_text(encoding='utf-8')
        r5_source = re.search(r"confirmed_source\s*=\s*'([0-9a-f]{64})'", text).group(1)
        binding = (qa.SOURCE / 'k9-api-key-binding.sql').read_text(encoding='utf-8')
        start = binding.rindex('CREATE OR REPLACE SQL SECURITY DEFINER VIEW k9_work_scope AS')
        view_r5 = binding[start:binding.index(';', start)]
        # Schema and data of release 5: the broker stops, the unit's columns, table, view column, data classes and
        # register row go away; the unpinned accounts are verified as release 5 left them (state ready).
        self.services.pop('broker').stop()
        self.sql("ALTER TABLE k9_account DROP COLUMN confirmed_source, DROP COLUMN confirmed_origin, DROP COLUMN "
                 "confirmed_model, DROP COLUMN model_revision; DROP TABLE k9_model_change; " + view_r5 +
                 "; DELETE FROM data_class WHERE unit_id='%s'; DELETE FROM schema_migration WHERE unit_id='%s'; "
                 "UPDATE k9_account SET state='ready', reason=NULL, verified_at=UTC_TIMESTAMP(3) "
                 "WHERE account_id IN ('%s', '%s')" % (unit['id'], unit['id'], loose[0], loose[1]))
        release = hashlib.sha256((qa.SOURCE / 'SHA256SUMS').read_bytes()).hexdigest()
        run = subprocess.run([qa.PYTHON, '-I', '-B', str(qa.SOURCE / 'nexus_migrate.py'), 'apply', '--socket',
                              self.sock, '--release', release, '--client', '/usr/bin/mariadb'], env=self.env,
                             capture_output=True, text=True, timeout=600)
        after = {account: self.row(account) for account in accounts}
        state = self.sql("SELECT state FROM schema_migration WHERE unit_id='%s'" % unit['id'])
        record('M-10', 'migrácia pripojená na koniec poradia nad schémou a údajmi R5 (nexus_migrate apply)',
               run.returncode == 0 and re.search(r'applied 1 units: %s$' % unit['id'], run.stdout.strip()) is not None
               and state == 'applied', rc=run.returncode, jednotka=unit['id'], register=state,
               vystup=mask((run.stdout + run.stderr)[-300:]))
        record('M-10', 'pripnutý: confirmed_model = m, pôvod migrated, confirmed_source = sha256 k9-methods.json '
               'vydania 5; model, revízia, generácia a stav bez zmeny', after[pinned]['confirmed_model'] == 'qa-b'
               and after[pinned]['confirmed_origin'] == 'migrated' and after[pinned]['confirmed_source'] == r5_source
               and r5_source == SHA5 and all(after[pinned][name] == before[pinned][name]
                                             for name in ('model', 'revision', 'generation')),
               zdroj=after[pinned]['confirmed_source'])
        record('M-10', 'nepripnutý (neznámy model R5): confirmed_model, confirmed_origin a confirmed_source ostanú '
               'NULL aj pri metóde, ktorej R6 pridá default', all(
                   after[account]['confirmed_model'] is None and after[account]['confirmed_origin'] is None
                   and after[account]['confirmed_source'] is None and after[account]['model'] is None
                   and after[account]['revision'] == 1 for account in loose))
        fingerprint = self.k3_fingerprint()
        update = text[text.index('UPDATE k9_account SET confirmed_model'):]
        changed = self.sql(update[:update.index(';')] + '; SELECT ROW_COUNT()')
        again = self.local('root', text, False)
        record('M-10', 'opakovaná migrácia: 0 zmenených riadkov (ROW_COUNT a odtlačok po celom opakovanom behu)',
               changed == '0' and again.returncode == 0 and self.k3_fingerprint() == fingerprint, row_count=changed)
        self.catalogue(L1)
        checks = []
        self.select(pinned)
        s, final = self.verify(pinned, after[pinned]['generation'])
        checks.append(('pripnutý: verify bez expected_model prejde s m', s == 200 and final.get('model') == 'qa-b'
                       and final.get('model_origin') == 'pinned'))
        answer, served, _ = self.run_work(pinned, 'M-10 pripnutý')
        checks.append(('pripnutý: work prejde s m', 'text' in answer and served == 'qa-b'))
        first, second = loose
        self.select(first)
        view = self.status(first)
        checks.append(('nepripnutý: status model_unconfirmed true', view['model_unconfirmed'] is True
                       and view['confirmed_model'] is None))
        counts = self.counts()
        s1, a1 = self.verify(first, 1)
        w1, _, _ = self.run_work(first, 'M-10 nepripnutý pred potvrdením')
        checks.append(('nepripnutý: verify bez expected_model aj work → 409 model_unconfirmed (s record), 0 zápisov, '
                       '0 volaní, 0 admit', s1 == 409 and a1.get('error') == 'model_unconfirmed'
                       and set(a1) == {'error', 'record'} and w1 == {'error': 'model_unconfirmed'}
                       and self.delta(counts) == ZERO))
        s2, final = self.verify(first, 1, expected_model='qa-a')
        row = self.row(first)
        checks.append(('nepripnutý: verify s expected_model = E → prijaté, confirmed = E, pôvod owner', s2 == 200
                       and final.get('state') == 'ready' and row['confirmed_model'] == 'qa-a'
                       and row['confirmed_origin'] == 'owner'))
        answer, served, origin = self.run_work(first, 'M-10 nepripnutý po potvrdení')
        checks.append(('nepripnutý: work potom prejde', 'text' in answer and served == 'qa-a' and origin == 'default'))
        target = self.select(second)
        _, p = self.preview(target)
        counts = self.counts()
        s3, _ = self.call(self.apply_body(target, p['revision'], 'qa-c'))
        writes = self.delta(counts)['zmeny']
        answer, served, _ = self.run_work(second, 'M-10 kópia po apply')
        checks.append(('samostatná kópia: model_apply → 1 zápis, potom work prejde', s3 == 200 and writes == 1
                       and 'text' in answer and served == 'qa-c'))
        record('M-10', 'správanie účtov z R5 po migrácii', all(ok for _, ok in checks),
               zlyhane=[name for name, ok in checks if not ok])

    def m2d_two_accounts(self):
        """The same request_id on two accounts at once needs two current targets: the K9 places of a DeepSeek and a
        Groq account (unit 0095; no manager slot is involved any more)."""
        try:
            groq = self.make('groq', 'M-2d G')
        except Exception as exc:
            record('M-2d', 'rovnaký request_id na dvoch účtoch súbežne: druhé miesto (groq) sa nedalo pripraviť', False,
                   critical=False, chyba=type(exc).__name__, detail=mask(str(exc))[:200])
            return
        a = self.acc['A']
        target_a = self.select(a)
        target_g = self.scope(groq)
        current = self.sql("SELECT CONCAT(is_current, is_active) FROM k9_work_scope WHERE account_id='%s' "
                           "AND binding_state='active'" % groq) if target_g else ''
        if current != '11':
            record('M-2d', 'rovnaký request_id na dvoch účtoch súbežne: väzba groq nie je aktuálna, nemerané', False,
                   critical=False, stav=current)
            return
        _, pa = self.preview(target_a)
        _, pg = self.preview(target_g)
        rid = str(uuid.uuid4())
        bodies = (self.apply_body(target_a, pa['revision'], pa['selectable'][0], rid),
                  self.apply_body(target_g, pg['revision'], pg['selectable'][0], rid))
        rows = (self.row(a), self.row(groq))
        before = self.counts()
        self.arm('apply-checked')
        t1, b1 = self.background(lambda: self.call(bodies[0]))
        self.reached('apply-checked')
        t2, b2 = self.background(lambda: self.call(bodies[1], CONSOLE_PORT_B))
        time.sleep(1.0)
        self.release('apply-checked')
        t1.join(60)
        t2.join(60)
        answers = [b1.get('value', (None, {})), b2.get('value', (None, {}))]
        d = self.delta(before)
        unchanged = [self.row(a) == rows[0], self.row(groq) == rows[1]]
        record('M-2d', 'rovnaký request_id na dvoch účtoch súbežne: 1 zápis, druhý request_mismatch',
               sorted(status for status, _ in answers) == [200, 409]
               and [answer.get('error') for _, answer in answers].count('request_mismatch') == 1
               and d['zmeny'] == 1 and unchanged.count(True) == 1
               and self.sql("SELECT COUNT(*) FROM k9_model_change WHERE request_id='%s'" % rid) == '1',
               http=[status for status, _ in answers], rozdiel=d)

    # ---- run -----------------------------------------------------------------------------------------------
    def finish(self):
        record('M-9', 'pri každom prijatom verify a work práve jeden riadok admit so správnym model, origin a catalog, '
               'pri odmietnutí žiadny; výsledok verify má model a model_origin',
               self.m9_total > 0 and not self.m9_bad, kontroly=self.m9_total, chyby=self.m9_bad[:5])
        log = (QA.logs / 'broker.log').read_text(encoding='utf-8', errors='replace')
        found = sum(1 for value in QA.canaries.values() if value in log) + sum(
            1 for prompt in self.prompts if prompt in log or ('ok:' + sha(prompt)[:16]) in log)
        record('M-9', 'v žurnáli brokera 0 výskytov fiktívneho kľúča, promptu a odpovede napodobeného poskytovateľa',
               found == 0, vyskyty=found, prompty=len(self.prompts))
        contents = [self.marker.encode()] + [('ok:' + sha(prompt)[:16]).encode() for prompt in self.prompts]
        p4 = ('podmienka P4: prompty a odpovede prác nie sú v žurnáloch služieb, vo výpise MariaDB, v audite OpenBao '
              'ani v súboroch kontajnera')
        try:
            found = self.leaks(contents)
            record('únik', 'žiadny kľúč ani token v argv procesov, odpovediach, výpise MariaDB, audite OpenBao, logoch a '
                   'súboroch kontajnera', True)
            record('obsah', p4, bool(self.prompts) and not found, prompty=len(self.prompts), miesta=found[:10])
        except Exception as exc:
            record('únik', 'žiadny kľúč ani token v argv procesov, odpovediach, výpise MariaDB, audite OpenBao, logoch '
                   'a súboroch kontajnera', False, chyba=type(exc).__name__, detail=mask(str(exc))[:300])
            record('obsah', p4 + ' (nemerané: hľadanie kľúča zlyhalo)', False)

    def run(self):
        self.setup_db()
        self.catalogue(L1, restart=False)
        self.services_up()
        for phase in (self.k1_accounts, self.c5_c1_m1, self.c2, self.c3, self.c4, self.m2ab, self.m2c,
                      self.m2d_same, self.m3, self.m4_hold, self.m4_rules, self.m12, self.m13, self.m14,
                      self.m11,
                      self.m6_null_default, self.m6_broken, self.m6_no_list, self.m7, self.m8, self.m4_no_default,
                      self.m5, self.m10, self.m2d_two_accounts):
            print('INFO fáza %s %s' % (phase.__name__, utc()), flush=True)
            try:
                phase()
            except Exception as exc:
                record(phase.__name__, 'fáza skončila výnimkou', False, chyba=type(exc).__name__,
                       detail=mask(str(exc))[:300])
                traceback.print_exc()
                self.release_all()
                if phase == self.k1_accounts:
                    break
        self.finish()

    def shutdown(self):
        self.release_all()
        super().shutdown()


def model_main(argv):
    assert os.geteuid() == 0 and os.environ.get('NEXUS_K9_QA') == '1' and len(argv) == 1, \
        'run only through tools/test-k9-model-change.sh <OpenBao 2.7.3 binary>'
    binary = argv[0]
    os.umask(0o022)
    began = time.monotonic()
    print('INFO K9 model change start %s' % utc(), flush=True)
    QA.root = Path(tempfile.mkdtemp(prefix='k9-model-'))
    QA.root.chmod(0o755)
    QA.logs = QA.root / 'logs'
    QA.logs.mkdir(mode=0o700)
    QA.qa = QA.root / 'k9_integration_qa.py'
    shutil.copyfile(qa.__file__, QA.qa)
    QA.qa.chmod(0o644)
    wrapper = QA.root / 'k9_broker_qa.py'
    wrapper.write_text(WRAPPER, encoding='utf-8')
    wrapper.chmod(0o644)
    pauses = QA.root / 'pauses'
    pauses.mkdir()
    user = pwd.getpwnam('nexus-k9')
    os.chown(pauses, user.pw_uid, user.pw_gid)
    pauses.chmod(0o755)
    QA.canaries = {'start': 'sk-k9qa-start-%s' % secrets.token_hex(20)}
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
    provider.RequestHandlerClass = HoldHandler
    provider.hold, provider.holding = threading.Event(), threading.Event()
    provider.hold.set()
    threading.Thread(target=provider.serve_forever, daemon=True).start()
    os.environ['NEXUS_QA_SWITCH_SHARED'] = '1'
    os.environ['NEXUS_QA_REGISTERED'] = '1'
    import test_agent_readiness
    done = []

    def check(local, sock, env, first_thread_id, other_connection):
        scenario = Measure(vault, wire, bao, root_token, key, provider, local, sock, env, sampler)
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
        model_main(argv)


if __name__ == '__main__':
    main(sys.argv[1:])
