# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Minimal root helper: publishes or deletes one lease file exactly as local_vault.read_lease expects it.

Accepts only the broker UID. It receives a one-use OpenBao reader token, never a provider key."""
import os
from pathlib import Path
import pwd
import re
import stat
import sys

# The units run python3 -I, which keeps the script directory off sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import k9_protocol as wire
import local_vault

TOKEN = re.compile(r'[A-Za-z0-9._-]{1,4096}')


def lease_path(ref, table=None):
    fields = ref.split(':') if isinstance(ref, str) else []
    wire.require(len(fields) == 6 and fields[0] == 'bao', 'unavailable')
    _, cluster, worker, provider, method, account = fields
    wire.require(local_vault.reference(cluster, worker, provider, method, account) == ref, 'unavailable')
    wire.require(worker == wire.principal(provider), 'unavailable')
    wire.method_for(provider, method, table)
    meta = wire.LEASES.lstat()
    wire.require(stat.S_ISDIR(meta.st_mode) and meta.st_uid == 0 and not meta.st_mode & 0o022, 'unavailable')
    return wire.LEASES / local_vault.lease_name(ref), worker


def manage(_, data, table=None):
    path, worker = lease_path(data.get('ref'), table)
    if data.get('action') == 'delete':
        path.unlink(missing_ok=True)
        # deleted is an answer about the directory, not about the call: the broker releases a lease only on it.
        wire.require(not os.path.lexists(path), 'unavailable')
        return {'deleted': True}
    token = data.get('token')
    wire.require(data.get('action') == 'put' and isinstance(token, str) and TOKEN.fullmatch(token), 'unavailable')
    entry = pwd.getpwnam(worker)
    wire.require(entry.pw_uid > 0 and entry.pw_shell == '/usr/sbin/nologin', 'unavailable')
    pending = path.with_name('.' + path.name + '.' + os.urandom(8).hex())
    fd = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        os.write(fd, token.encode('ascii'))
        os.fchown(fd, entry.pw_uid, entry.pw_gid)
        os.fchmod(fd, 0o600)
        os.fsync(fd)
        os.close(fd)
        fd = None
        os.replace(pending, path)
    finally:
        if fd is not None:
            os.close(fd)
        try:
            os.unlink(pending)
        except FileNotFoundError:
            pass
    return {'written': True}


def main():
    broker = wire.uid_of(wire.BROKER)
    # The unit's RuntimeDirectory creates it 0711: workers only traverse it to open their own 0600 file.
    try:
        wire.LEASES.mkdir(mode=0o711)
    except FileExistsError:
        pass
    meta = wire.LEASES.lstat()
    if stat.S_ISDIR(meta.st_mode) and meta.st_uid == 0:
        os.chmod(wire.LEASES, 0o711)
    sockets = wire.activated(('files',))
    wire.Server(sockets['files'], manage, lambda uid: uid == broker).serve_forever()


if __name__ == '__main__':
    main()
