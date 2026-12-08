#!/usr/bin/python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 administration. Root only, one operation, JSON on stdin, one JSON line on stdout (style of vault-admin.py).

  provision (--first | --expect-cluster-id ID) [--period 168h] [--store-credential PATH]
      stdin {"token": <OpenBao administrator token>}. First checks the vault: unsealed and, with --expect-cluster-id,
      exactly that cluster_id, kept outside the vault and MariaDB being restored (the credential in the .230 vault,
      the owner's record); --first only while no broker token exists (the first provision of an installation).
      Then idempotently writes the K9 policies and one reader role per catalogue method (flow vault_worker_api),
      creates a new periodic orphan broker token, revokes every earlier broker token (every token is looked up, a
      failed lookup stops) and checks that the new one is the only broker token left; stderr gets the evidence line
      "k9-admin: provision cluster_id=ID revoked=N broker_tokens=1". A provision that stops exits 1 with
      "K9 provision stopped: <reason>; no credential was issued." (Codex, posudok 24.6 v2). Prints the credential
      k9-broker-token
      {"token","accessor","cluster_id"} for the ecosystem installation (an Infra step stores it in the .230 vault
      and delivers it into /run after a restart). With --store-credential PATH (product) it encrypts it with
      systemd-creds (TPM2 if present, else the host key) and prints {"stored":true,"accessor":...} instead.
  grant-socket
      ACL rw on the OpenBao socket for nexus-k9 and every nxv-<provider> account that exists (ExecStartPre).
  after-restore [--mariadb-socket /run/mysqld/mysqld.sock]
      Step of the restore procedure (Infra) after MariaDB and OpenBao came back together from an older copy, run
      before the vault is unsealed. Nothing in either store tells that keys rotated or removed after the copy are
      back, so every account that is not removed waits as failed/vault_unavailable until its owner verifies it or
      enters the key again; the broker reconciles the rest when the vault becomes ready. No stdin; prints only
      counts {"held":N,"accounts":M,"vault":"sealed"|"unsealed"|"unavailable"}."""
import argparse
import json
import os
from pathlib import Path
import re
import resource
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import k9_protocol as wire
import k9_vault
import local_vault as vault

SETFACL = '/usr/bin/setfacl'
SYSTEMD_CREDS = '/usr/bin/systemd-creds'
PERIOD = re.compile(r'[1-9][0-9]{0,5}[smh]')


def grant_socket():
    # After a vault restart (PartOf) the socket appears a moment after the unit has started.
    end = time.monotonic() + 30
    while not vault.SOCKET.is_socket():
        if time.monotonic() > end:
            raise RuntimeError('vault socket missing')
        time.sleep(0.2)
    granted = []
    for name in [wire.BROKER] + sorted({wire.principal(s['provider']) for s in wire.methods().values()}):
        try:
            uid = wire.uid_of(name)
        except wire.Refused:
            continue
        subprocess.run([SETFACL, '-m', 'u:%d:rw' % uid, str(vault.SOCKET)], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        granted.append(name)
    return {'granted': granted}


def provision(admin, period, store, expect_cluster):
    report = {}
    doc = k9_vault.provision(admin, wire.methods(), period, expect_cluster, report)
    print('k9-admin: provision cluster_id=%(cluster_id)s revoked=%(revoked)d broker_tokens=%(broker_tokens)d'
          % report, file=sys.stderr, flush=True)
    if store is None:
        return doc
    target = Path(store)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    pending = target.with_name(target.name + '.new')
    try:
        subprocess.run([SYSTEMD_CREDS, 'encrypt', '--with-key=auto', '--name=' + wire.CREDENTIAL, '-', str(pending)],
                       input=json.dumps(doc).encode('ascii'), check=True, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=30)
        os.chmod(pending, 0o600)
        os.replace(pending, target)
    finally:
        pending.unlink(missing_ok=True)
    return {'stored': True, 'accessor': doc['accessor']}


def after_restore(socket_path):
    """Hold every account that is not removed (failed/vault_unavailable) after a joint restore of an older copy;
    root through the MariaDB socket (unix_socket authentication), no value is read. Returns counts only."""
    import pymysql
    conn = pymysql.connect(unix_socket=socket_path, user='root', database='nexus', charset='utf8mb4',
                           connect_timeout=5, read_timeout=60, write_timeout=60, autocommit=False)
    try:
        with conn.cursor() as cur:
            cur.execute("""UPDATE k9_account SET state='failed',reason='vault_unavailable',
                           state_changed_at=UTC_TIMESTAMP(3)
                           WHERE state IN ('key_saved','ready','failed','verifying')""")
            held = cur.rowcount
            cur.execute("SELECT COUNT(*) FROM k9_account WHERE state NOT IN ('removed','storing')")
            accounts = int(cur.fetchone()[0])
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
    try:
        sealed = vault.call('GET', 'sys/seal-status', timeout=5).get('sealed')
        state = 'sealed' if sealed is True else 'unsealed' if sealed is False else 'unavailable'
    except Exception:
        state = 'unavailable'
    return {'held': held, 'accounts': accounts, 'vault': state}


def main(argv):
    parser = argparse.ArgumentParser(prog='k9-admin.py')
    parser.add_argument('operation', choices=('provision', 'grant-socket', 'after-restore'))
    parser.add_argument('--period', default=k9_vault.PERIOD)
    parser.add_argument('--store-credential')
    parser.add_argument('--mariadb-socket', default='/run/mysqld/mysqld.sock')
    parser.add_argument('--first', action='store_true')
    parser.add_argument('--expect-cluster-id')
    args = parser.parse_args(argv)
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if os.geteuid() != 0 or not PERIOD.fullmatch(args.period):
        sys.exit('K9 administration requires root and a valid period.')
    if args.operation == 'provision' and (args.first == (args.expect_cluster_id is not None) or not (
            args.first or wire.UUID.fullmatch(args.expect_cluster_id))):
        sys.exit('K9 provision needs either --first or --expect-cluster-id with the cluster_id kept outside the vault.')
    try:
        if args.operation == 'grant-socket':
            result = grant_socket()
        elif args.operation == 'after-restore':
            result = after_restore(args.mariadb_socket)
        else:
            raw = sys.stdin.buffer.read(200001)
            if len(raw) > 200000:
                raise ValueError('input too large')
            admin = json.loads(raw)['token']
            if not isinstance(admin, str) or not admin:
                raise ValueError('administrator token required')
            result = provision(admin, args.period, args.store_credential, args.expect_cluster_id)
        print(json.dumps(result, separators=(',', ':')))
    except k9_vault.ProvisionStopped as exc:
        sys.exit('K9 provision stopped: %s; no credential was issued.' % exc)
    except Exception:
        sys.exit('K9 operation failed. Check root authorization, seal state and the administrator token.')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
