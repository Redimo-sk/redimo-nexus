#!/usr/bin/python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 administration. Root only, one operation, JSON on stdin, one JSON line on stdout (style of vault-admin.py).

  provision [--period 168h] [--store-credential PATH]
      stdin {"token": <OpenBao administrator token>}; part of the initial vault setup. Idempotently writes the
      K9 policies and one reader role per catalogue method (flow vault_worker_api), creates a new periodic orphan
      broker token and revokes every earlier broker token. Prints the credential k9-broker-token
      {"token","accessor","cluster_id"} for the ecosystem installation (an Infra step stores it in the .230 vault
      and delivers it into /run after a restart). With --store-credential PATH (product) it encrypts it with
      systemd-creds (TPM2 if present, else the host key) and prints {"stored":true,"accessor":...} instead.
  grant-socket
      ACL rw on the OpenBao socket for nexus-k9 and every nxv-<provider> account that exists (ExecStartPre)."""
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


def provision(admin, period, store):
    doc = k9_vault.provision(admin, wire.methods(), period)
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


def main(argv):
    parser = argparse.ArgumentParser(prog='k9-admin.py')
    parser.add_argument('operation', choices=('provision', 'grant-socket'))
    parser.add_argument('--period', default=k9_vault.PERIOD)
    parser.add_argument('--store-credential')
    args = parser.parse_args(argv)
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if os.geteuid() != 0 or not PERIOD.fullmatch(args.period):
        sys.exit('K9 administration requires root and a valid period.')
    try:
        if args.operation == 'grant-socket':
            result = grant_socket()
        else:
            raw = sys.stdin.buffer.read(200001)
            if len(raw) > 200000:
                raise ValueError('input too large')
            admin = json.loads(raw)['token']
            if not isinstance(admin, str) or not admin:
                raise ValueError('administrator token required')
            result = provision(admin, args.period, args.store_credential)
        print(json.dumps(result, separators=(',', ':')))
    except Exception:
        sys.exit('K9 operation failed. Check root authorization, seal state and the administrator token.')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
