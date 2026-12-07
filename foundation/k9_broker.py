# SPDX-License-Identifier: AGPL-3.0-only
"""Durable K9 account lifecycle. Only the broker can submit a key to KV."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import pwd
import re
import threading
import uuid

import k9_protocol as wire
import local_vault
from k9_vault import Vault


def uid(name):
    account = pwd.getpwnam(name)
    wire.require(account.pw_uid > 0)
    return account.pw_uid


def new_id():
    return str(uuid.uuid4())


class Database:
    def __init__(self, path='/run/mysqld/mysqld.sock'):
        self.path = path

    @contextmanager
    def transaction(self):
        import pymysql
        conn = pymysql.connect(unix_socket=self.path, user=wire.BROKER, database='nexus',
                               charset='utf8mb4', cursorclass=pymysql.cursors.DictCursor,
                               connect_timeout=3, read_timeout=8, write_timeout=8)
        try:
            with conn.cursor() as cur:
                cur.execute("SET ROLE nexus_k9")
                cur.execute("SET @nexus_origin='k9'")
                yield cur
            conn.commit()
        finally:
            conn.close()


def one(cur, sql, *params):
    cur.execute(sql, params)
    return cur.fetchone()


def account(cur, aid):
    row = one(cur, "SELECT * FROM k9_owner_accounts WHERE account_id=%s", aid)
    wire.require(row)
    return row


class Broker:
    def __init__(self, db, vault):
        self.db = db
        self.vault = vault
        # The broker has a single systemd instance. Stripes bound the lock registry.
        self.locks = [threading.RLock() for _ in range(64)]
        self.registration = threading.Lock()
        self.workers = {uid(wire.principal(spec['provider'])): wire.principal(spec['provider'])
                        for spec in wire.methods().values()}

    def fence(self, aid):
        return self.locks[uuid.UUID(aid).int % len(self.locks)]

    def approved(self, cur, row, cluster):
        approved = one(cur, "SELECT * FROM k9_approved_binding WHERE account_id=%s", row['account_id'])
        wire.require(approved and approved['connection_id'] == row['connection_id']
                     and approved['generation'] == row['generation'])
        wire.method_for(row['provider'], row['method'])
        wire.require(row['worker'] == wire.principal(row['provider']))
        ref = local_vault.reference(cluster, row['worker'], row['provider'], row['method'], row['account_id'])
        wire.require(approved['secret_ref'] == ref)
        return ref

    def request(self, rid, operation, provider, method, data, cluster, credential):
        with self.registration, self.db.transaction() as cur:
            prior = one(cur, "SELECT * FROM k9_request WHERE request_id=%s", rid)
            if prior:
                row = account(cur, prior['account_id'])
                wire.require((operation, provider, method) == (prior['operation'], row['provider'], row['method'])
                             and (operation == 'connect' or data.get('account_id') == row['account_id'])
                             and (operation != 'connect' or prior['connection_id'] == data.get('connection_id'))
                             and (operation != 'rotate' or prior['expected_version'] == data.get('version')), 'conflict')
                return prior['account_id']
            if operation == 'connect':
                aid, target = new_id(), data.get('connection_id')
                if target is None:
                    # Legacy first-manager action. An explicit selected connection also
                    # works for ordinary agents and additional accounts of this provider.
                    wire.require(not one(cur, """SELECT 1 FROM k9_approved_binding
                        WHERE provider=%s AND state<>'revoked' LIMIT 1""", provider), 'conflict')
                    target = new_id()
                    result = one(cur, "CALL readiness_personal_transition(%s,%s,%s,%s)",
                                 provider, data['mode'], method, target)
                    wire.require(result and result['bound'] == 1)
                scope = one(cur, "SELECT * FROM k9_selected_scope WHERE connection_id=%s", target)
                wire.require(scope and scope['provider'] == provider and scope['access_method'] == method
                             and scope['access_mode'] == data['mode'])
                worker = wire.principal(provider)
                ref = local_vault.reference(cluster, worker, provider, method, aid)
                label = data.get('label', 'Account ' + aid[:8])
                wire.require(isinstance(label, str) and 1 <= len(label) <= 100 and label.isprintable()
                             and credential not in label)
                cur.execute("CALL k9_approve(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                            (target, aid, scope['instance_uuid'], provider, method, worker, ref, label, rid))
                expected = 0
            else:
                aid = wire.identifier(data.get('account_id'))
                row = account(cur, aid)
                wire.require((row['provider'], row['method']) == (provider, method))
                expected = row['kv_version']
                current = one(cur, "SELECT phase FROM k9_request WHERE request_id=%s", row['request_id'])
                wire.require(operation != 'rotate' or (current and current['phase'] == 'done'), 'conflict')
                wire.require(operation != 'rotate' or (row['state'] in ('stored', 'active')
                             and expected > 0 and expected == data.get('version')), 'conflict')
            cur.execute("""INSERT INTO k9_request(request_id,account_id,operation,connection_id,expected_version)
                           VALUES (%s,%s,%s,%s,%s)""", (rid, aid, operation, data.get('connection_id'), expected))
            return aid

    def release(self, cur, row, ref):
        reader = one(cur, """SELECT *,expires_at>UTC_TIMESTAMP(3) AS live
                            FROM k9_reader WHERE account_id=%s""", row['account_id'])
        result = wire.rpc('lease-files', {'action': 'delete', 'ref': ref})
        wire.require('error' not in result, 'unavailable')
        if reader:
            if reader['live']:
                self.vault.revoke(reader['accessor'])
            cur.execute("DELETE FROM k9_reader WHERE account_id=%s", (row['account_id'],))

    def saved(self, row, version, result):
        return {'ready': result == 'ready', 'login_state': result, 'account_id': row['account_id'],
                'label': row['label'], 'version': version}

    def worker(self, row, action, **data):
        return wire.rpc(row['worker'], {'action': action, 'connection_id': row['connection_id'],
                                       'generation': row['generation'], 'method': row['method'], **data})

    def remove(self, aid, rid, cluster):
        with self.fence(aid):
            with self.db.transaction() as cur:
                row = account(cur, aid)
                request = one(cur, "SELECT * FROM k9_request WHERE request_id=%s", rid)
                if request['phase'] == 'done':
                    return self.saved(row, request['version'], 'revoked')
                cur.execute("UPDATE k9_account_binding SET state='revoked',request_id=%s WHERE account_id=%s", (rid, aid))
                cur.execute("CALL k9_revoke_identity(%s)", (aid,))
        # Fence admission before signalling the worker. Its start/stop lock
        # orders cancellation with any process that obtained a prior lease.
        result = self.worker(row, 'stop')
        wire.require(result.get('stopped') is True, 'unavailable')
        ref = local_vault.reference(cluster, row['worker'], row['provider'], row['method'], aid)
        with self.fence(aid), self.db.transaction() as cur:
            self.release(cur, row, ref)
            self.vault.destroy(ref)
            cur.execute("UPDATE k9_request SET phase='done',result='revoked',version=%s WHERE request_id=%s",
                        (row['kv_version'], rid))
        return self.saved(row, row['kv_version'], 'revoked')

    def store_and_probe(self, aid, rid, cluster, credential, model):
        with self.fence(aid):
            with self.db.transaction() as cur:
                row = account(cur, aid)
                request = one(cur, "SELECT * FROM k9_request WHERE request_id=%s", rid)
                if request['phase'] == 'done':
                    return self.saved(row, request['version'], request['result'])
                if request['phase'] == 'probing':
                    return self.saved(row, row['kv_version'], 'probe_unknown')
                wire.require(row['state'] != 'revoked')
                expected = request['expected_version']
                ref = self.approved(cur, row, cluster)
                if request['operation'] == 'rotate':
                    wire.require(row['kv_version'] == expected and (row['state'] in ('stored', 'active')
                                 or (row['state'] == 'rotating' and row['request_id'] == rid)), 'conflict')
                    cur.execute("UPDATE k9_account_binding SET state='rotating',request_id=%s WHERE account_id=%s", (rid, aid))
        if request['operation'] == 'rotate':
            wire.require(self.worker(row, 'stop').get('stopped') is True, 'unavailable')
        # Intent and rotation fence are durable before OpenBao receives the value.
        with self.fence(aid), self.db.transaction() as cur:
            row = account(cur, aid)
            current = one(cur, "SELECT phase FROM k9_request WHERE request_id=%s", rid)
            wire.require(row['state'] != 'revoked' and row['request_id'] == rid)
            if current['phase'] != 'pending':
                return self.saved(row, row['kv_version'], 'probe_unknown')
            self.approved(cur, row, cluster)
            if request['operation'] == 'rotate':
                self.release(cur, row, ref)
            metadata = self.vault.metadata(ref)
            version = metadata['current_version']
            if version == expected:
                version = self.vault.store(ref, credential, expected)
            else:
                # A crash after the CAS write can recover from metadata. The
                # durable pending request owns this exact predecessor CAS.
                wire.require(version == expected + 1 and not metadata['versions'][str(version)]['destroyed']
                             and not metadata['versions'][str(version)]['deletion_time'], 'conflict')
            if request['operation'] == 'rotate':
                cur.execute("CALL k9_roll_generation(%s,%s)", (aid, new_id()))
            cur.execute("UPDATE k9_account_binding SET state='stored',kv_version=%s WHERE account_id=%s", (version, aid))
            cur.execute("UPDATE k9_request SET phase='probing',version=%s WHERE request_id=%s", (version, rid))
            row = account(cur, aid)
        del credential
        answer = self.worker(row, 'probe', request_id=rid, model=model).get('state')
        result = {'ready': 'ready', 'rejected': 'rejected'}.get(answer, 'probe_unknown')
        with self.fence(aid), self.db.transaction() as cur:
            row = account(cur, aid)
            if row['request_id'] == rid and row['state'] == 'stored' and result == 'ready':
                self.approved(cur, row, cluster)
                cur.execute("UPDATE k9_account_binding SET state='active' WHERE account_id=%s", (aid,))
            elif row['request_id'] != rid or row['state'] != 'stored':
                result = 'probe_unknown'
            cur.execute("UPDATE k9_request SET phase='done',result=%s WHERE request_id=%s", (result, rid))
        return self.saved(row, version, answer if answer in ('vault_locked', 'adapter_unavailable') else result)

    def console(self, _, data):
        operation, provider, method = data.get('action'), data.get('provider'), data.get('method')
        if operation == 'list' and method is None:
            wire.principal(provider)
        else:
            wire.method_for(provider, method)
        if operation in ('list', 'status'):
            with self.db.transaction() as cur:
                cur.execute("""SELECT b.account_id,b.label,b.state,b.updated_at,b.kv_version,
                    (a.account_id IS NOT NULL) AS selected FROM k9_owner_accounts b
                    LEFT JOIN k9_approved_binding a ON a.account_id=b.account_id
                    WHERE b.provider=%s AND (%s IS NULL OR b.method=%s) ORDER BY b.created_at DESC""", (provider, method, method))
                rows = cur.fetchall()
            if operation == 'list':
                return {'accounts': [{'account_id': r['account_id'], 'label': r['label'], 'state': r['state'],
                                      'updated_at': r['updated_at'].isoformat()} for r in rows]}
            row = next((r for r in rows if r['state'] != 'revoked'
                        and (not data.get('account_id') or r['account_id'] == data['account_id'])), None)
            if not row:
                return {'ready': False, 'login_state': 'unavailable'}
            self.vault.cluster()
            state = 'ready' if row['selected'] and row['state'] == 'active' else 'stored'
            return self.saved(row, row['kv_version'], state)
        wire.require(operation in ('connect', 'rotate', 'remove'))
        rid = wire.identifier(data.get('request_id'))
        if 'connection_id' in data:
            wire.identifier(data['connection_id'])
            wire.require(operation == 'connect')
        credential = data.pop('credential', None)
        model = data.get('model')
        if operation != 'remove':
            wire.require(data.get('api_consent') is True and isinstance(credential, str)
                         and 1 <= len(credential.encode()) <= 131072 and '\0' not in credential)
            wire.require(isinstance(model, str) and re.fullmatch(r'[A-Za-z0-9._:/-]{1,120}', model)
                         and credential not in model)
        if operation == 'rotate':
            wire.require(type(data.get('version')) is int and data['version'] > 0)
        cluster = self.vault.cluster()
        aid = self.request(rid, operation, provider, method, data, cluster, credential)
        if operation == 'remove':
            return self.remove(aid, rid, cluster)
        return self.store_and_probe(aid, rid, cluster, credential, model)

    def reader(self, peer, data):
        action, cid, generation = data.get('action'), wire.identifier(data.get('connection_id')), data.get('generation')
        wire.require(type(generation) is int and generation > 0 and action in ('lease', 'consume'))
        with self.db.transaction() as cur:
            binding = one(cur, "SELECT account_id,worker FROM k9_owner_accounts WHERE connection_id=%s", cid)
        wire.require(binding and self.workers[peer] == binding['worker'])
        aid = binding['account_id']
        with self.fence(aid):
            cluster = self.vault.cluster()
            with self.db.transaction() as cur:
                row = account(cur, aid)
                wire.require((cid, generation) == (row['connection_id'], row['generation']))
                ref = self.approved(cur, row, cluster)
                if action == 'consume':
                    reader = one(cur, "SELECT lease_id FROM k9_reader WHERE account_id=%s", aid)
                    wire.require(reader and reader['lease_id'] == data.get('lease_id'))
                    self.release(cur, row, ref)
                    return {'released': True}
                if row['state'] == 'stored' and row['request_id'] == data.get('probe'):
                    probe = one(cur, """SELECT phase FROM k9_request WHERE request_id=%s
                        AND account_id=%s""", row['request_id'], aid)
                    wire.require(probe and probe['phase'] == 'probing')
                else:
                    wire.require(row['state'] == 'active' and 'probe' not in data)
                metadata = self.vault.metadata(ref)
                version = metadata['versions'].get(str(row['kv_version']))
                wire.require(metadata['current_version'] == row['kv_version'] and version
                             and not version['destroyed'] and not version['deletion_time'])
                self.release(cur, row, ref)
            auth = self.vault.issue(ref)
            lease_id = new_id()
            try:
                with self.db.transaction() as cur:
                    cur.execute("""INSERT INTO k9_reader(account_id,lease_id,accessor,expires_at)
                                   VALUES (%s,%s,%s,UTC_TIMESTAMP(3)+INTERVAL %s SECOND)""",
                                (aid, lease_id, auth['accessor'], auth['lease_duration']))
            except Exception:
                self.vault.revoke(auth['accessor'])
                raise
            response = wire.rpc('lease-files', {'action': 'put', 'ref': ref, 'token': auth['client_token']})
            wire.require(response.get('written') is True, 'unavailable')
            return {'ref': ref, 'lease_id': lease_id, 'method': row['method']}


def main():
    directory = Path(os.environ['CREDENTIALS_DIRECTORY'])
    vault = Vault(**json.loads((directory / 'k9.token').read_text(encoding='ascii')))
    broker = Broker(Database(), vault)
    console_uid = uid(wire.CONSOLE)
    sockets = wire.activated()
    readers = wire.Server(sockets['readers'], broker.reader, broker.workers.__contains__)
    threading.Thread(target=readers.serve_forever, daemon=True).start()
    threading.Thread(target=vault.renew, daemon=True).start()
    wire.Server(sockets['console'], broker.console, lambda peer: peer == console_uid).serve_forever()


if __name__ == '__main__':
    main()
