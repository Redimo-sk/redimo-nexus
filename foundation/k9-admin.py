#!/usr/bin/python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 administration. Root only, one operation, JSON on stdin, one JSON line on stdout (style of vault-admin.py).

  provision (--first | --expect-cluster-id ID) [--period 168h] [--store-credential PATH]
      stdin {"token": <OpenBao administrator token>}. First checks the vault: unsealed and, with --expect-cluster-id,
      exactly that cluster_id, checked against the owner's recovery record; --first only while no broker token exists (the first provision of an installation).
      Then configures the narrow broker credential in this installation, replacing earlier broker tokens. It
      stores only the encrypted local systemd credential at the fixed product path. No token is returned
      to stdout. The public result identifies the cluster. Rotation is not a reversible configuration switch.
      When only the sync of the credential directory after the replacement fails, stdout says
      {"stored":true,"durable":false,"cluster_id":ID} and the exit status is not 0: the new credential is in place,
      and another provision would revoke its token.
  grant-socket
      ACL rw on the OpenBao socket for nexus-k9 and every nxv-<provider> account that exists (ExecStartPre), then a
      wait for the active vault, all within 60 s; fails only when the socket does not appear. stdout
      {"granted":[...],"vault":"active"|"sealed"|"standby"|"unavailable","waited_s":S}.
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
import tempfile
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import k9_protocol as wire
import k9_vault
import local_vault as vault

SETFACL = '/usr/bin/setfacl'
SYSTEMD_CREDS = '/usr/bin/systemd-creds'
PRODUCT_CREDENTIAL = Path('/etc/redimo-nexus/credentials') / (wire.CREDENTIAL+'.cred')
PERIOD = re.compile(r'[1-9][0-9]{0,5}[smh]')
# grant-socket in all, below the 90 s TimeoutStartSec of the broker unit (incident 4.1, architect 8. 12. 2026).
WAIT_SECONDS = 60


def grant_socket(budget=WAIT_SECONDS):
    """ExecStartPre of the broker (incident 4.1, architect 8. 12. 2026), within budget seconds in all: waits for the
    OpenBao socket, which appears a moment after the vault unit has started (also after a restart through PartOf),
    grants it to the broker and every nxv-<provider> account, then waits until OpenBao answers as the active node
    (k9_vault.health). A vault still sealed, not initialized or a standby when the budget ends is no failure: the
    broker starts and answers vault_locked or vault_unavailable until housekeeping finds the vault ready. Only a
    socket that does not appear fails the start. Returns {'granted', 'vault' (the last health word), 'waited_s'}."""
    start = time.monotonic()
    end = start + budget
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
    while True:
        left = end - time.monotonic()
        word, _ = k9_vault.health(timeout=max(0.5, min(5.0, left)))
        if word == 'active' or time.monotonic() + 0.5 > end:
            break
        time.sleep(0.5)
    return {'granted': granted, 'vault': word, 'waited_s': round(time.monotonic() - start, 1)}


class EncryptionUnavailable(Exception):
    """systemd-creds cannot encrypt to the product credential; nothing was asked of the vault."""


class CredentialNotStored(Exception):
    """The vault made the new broker token and revoked the earlier ones, but the encrypted credential did not reach
    its path, which keeps what it had. args: (cluster_id, name of the failure)."""


class CredentialNotDurable(Exception):
    """The new encrypted credential is at its path, but the sync of its directory after the replacement failed, so
    the replacement may not survive a crash of the host (R7 of 1ff6e37, finding N1). args: (cluster_id, name of the
    failure)."""


def synced(path):
    """fsync a file or a directory (the durability of put() in k9-product.py)."""
    fd = os.open(path, os.O_RDONLY | (os.O_DIRECTORY if Path(path).is_dir() else 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def provision(admin, period, store, expect_cluster):
    # Validate the local destination before asking the vault to issue or revoke anything.
    target = PRODUCT_CREDENTIAL
    if store is not None and Path(store) != target:
        raise ValueError('unsupported credential location')
    if (target.parent.parent.is_symlink() or target.parent.is_symlink() or target.is_symlink()
            or target.exists() and not target.is_file()):
        raise ValueError('invalid product credential path')
    target.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    if (target.parent.stat().st_uid != 0 or target.parent.stat().st_mode & 0o077
            or target.parent.parent.stat().st_uid != 0 or target.parent.parent.stat().st_mode & 0o022):
        raise ValueError('invalid product credential directory')
    if target.exists() and (target.stat().st_uid != 0 or target.stat().st_mode & 0o077):
        raise ValueError('invalid product credential file')
    # A stage that cannot be removed after the credential was stored does not turn the result into a failure.
    with tempfile.TemporaryDirectory(dir=target.parent,prefix='.k9-',ignore_cleanup_errors=True) as stage:
        pending = Path(stage) / 'sealed'
        def encrypt(payload):
            subprocess.run([SYSTEMD_CREDS,'encrypt','--with-key=auto','--name='+wire.CREDENTIAL,'-',str(pending)],
                           input=payload,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=30)
        # Verify the host can encrypt to this destination before a separately authorised rotation.
        try:
            encrypt(b'K9 product credential format check')
        except Exception as exc:
            raise EncryptionUnavailable(type(exc).__name__) from None
        pending.unlink()
        report = {}
        doc = k9_vault.provision(admin, wire.methods(), period, expect_cluster, report)
        # From here the vault holds only the new broker token (R7 of b8b6d80, finding N2). The evidence line (no
        # secret) comes first, but it is best effort: a stderr that cannot be written never stops the storing, and a
        # closed stderr (None) is skipped, so nothing goes to stdout instead (R7 of 1ff6e37, finding N1).
        if sys.stderr is not None:
            try:
                print('k9-admin: provision cluster_id=%(cluster_id)s revoked=%(revoked)d broker_tokens=%(broker_tokens)d'
                      % report, file=sys.stderr, flush=True)
            except Exception:
                pass
        # Until os.replace the path keeps what it had: a failure here means that the new credential is not stored.
        try:
            encrypt(json.dumps(doc).encode('ascii'))
            os.chmod(pending,0o600)
            synced(pending)
            os.replace(pending,target)
        except Exception as exc:
            raise CredentialNotStored(doc['cluster_id'], type(exc).__name__) from None
        # After os.replace the path holds the new credential: a failed sync of its directory leaves only the
        # durability open, and another provision would revoke the token that is stored now.
        try:
            synced(target.parent)
        except Exception as exc:
            raise CredentialNotDurable(doc['cluster_id'], type(exc).__name__) from None
    return {'stored': True, 'cluster_id': doc['cluster_id']}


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
    except EncryptionUnavailable as exc:
        sys.exit('K9 provision stopped: systemd-creds cannot encrypt to the product credential (%s); nothing was '
                 'issued or revoked.' % exc)
    except CredentialNotStored as exc:
        sys.exit('K9 provision made a new broker token and revoked the earlier ones, but the encrypted credential '
                 'was not stored (%s); the credential file was not replaced. Fix the cause, then run k9-admin.py '
                 'provision --expect-cluster-id %s.' % (exc.args[1], exc.args[0]))
    except CredentialNotDurable as exc:
        # The new credential is at its path, stdout says so; only its durability is open.
        try:
            print(json.dumps({'stored': True, 'durable': False, 'cluster_id': exc.args[0]}, separators=(',', ':')),
                  flush=True)
        except Exception:
            pass
        # R7 of 845edb7, finding N1: a credential the service cannot open is first a matter of the storage and of how
        # systemd hands it to the service; only a confirmed loss or a token the vault no longer accepts needs a new one.
        sys.exit('K9 provision stored the new encrypted credential, but the sync of its directory failed (%s), so it '
                 'may not survive a crash of the host. Do not provision again, which would revoke the stored token: '
                 'check the disk, run sync, then run install-k9.sh. If the broker then cannot load the credential, '
                 'first check that the file is in place and that systemd hands it to the service (journalctl -u '
                 'redimo-nexus-k9.service); run k9-admin.py provision --expect-cluster-id %s only when the credential '
                 'is confirmed lost or this vault confirms that its token is no longer valid.' % (exc.args[1], exc.args[0]))
    except k9_vault.ProvisionStopped as exc:
        sys.exit('K9 provision stopped: %s; no credential was issued.' % exc)
    except Exception:
        sys.exit('K9 operation failed. Check root authorization, seal state and the administrator token.')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
