# SPDX-License-Identifier: AGPL-3.0-only
"""Minimal privileged lease-file publisher. It receives OpenBao tokens only."""
import os
import pwd
import re
import stat
import tempfile

import k9_protocol as wire
import local_vault


def manage(_, data):
    ref = data.get('ref')
    prefix, cluster, worker, provider, method, account = ref.split(':')
    wire.require(prefix == 'bao' and local_vault.reference(cluster, worker, provider, method, account) == ref)
    wire.require(worker == wire.principal(provider))
    wire.method_for(provider, method)
    metadata = wire.LEASES.lstat()
    wire.require(stat.S_ISDIR(metadata.st_mode) and metadata.st_uid == 0 and not metadata.st_mode & 0o022)
    path = wire.LEASES / local_vault.lease_name(ref)
    if data['action'] == 'delete':
        path.unlink(missing_ok=True)
        return {'deleted': True}
    token = data.get('token')
    wire.require(data['action'] == 'put' and isinstance(token, str) and re.fullmatch(r'[A-Za-z0-9._-]{1,4096}', token))
    entry = pwd.getpwnam(worker)
    wire.require(entry.pw_uid > 0 and entry.pw_shell == '/usr/sbin/nologin')
    with tempfile.NamedTemporaryFile(dir=wire.LEASES) as pending:
        pending.write(token.encode('ascii'))
        pending.flush()
        os.fchown(pending.fileno(), entry.pw_uid, entry.pw_gid)
        # Keep the temporary name root-only and publish atomically.
        os.link(pending.name, path)
    return {'written': True}


if __name__ == '__main__':
    from k9_broker import uid
    broker = uid(wire.BROKER)
    wire.Server(wire.activated()['files'], manage, lambda peer: peer == broker).serve_forever()
