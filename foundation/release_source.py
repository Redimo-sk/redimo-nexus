# SPDX-License-Identifier: AGPL-3.0-only
"""Check or publish the release manager's verified Git provenance. The proof is not a signature."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile


def bounded(path, installed=False):
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    with os.fdopen(os.open(path, flags), 'rb') as src:
        info = os.fstat(src.fileno())
        if (not stat.S_ISREG(info.st_mode) or not 1 <= info.st_size <= 4096 or
                (installed and (info.st_uid != 0 or info.st_nlink != 1 or info.st_mode & 0o022))):
            raise ValueError('Unsafe release provenance')
        data = src.read(4097)
        if len(data) != info.st_size:
            raise ValueError('Changed release provenance')
        return data


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('Duplicate release provenance field')
    return result


def validate(source, proof, destination):
    digest = hashlib.sha256((source / 'SHA256SUMS').read_bytes()).hexdigest()
    content = json.loads(bounded(proof), object_pairs_hook=unique)
    if (not isinstance(content, dict) or set(content) != {'commit','manifest'}
            or content['manifest'] != digest or not isinstance(content['commit'], str)
            or not re.fullmatch(r'[0-9a-f]{40}', content['commit'])):
        raise ValueError('Release provenance does not match the manifest')
    name = destination / (digest + '.json')
    data = (json.dumps(content, sort_keys=True) + '\n').encode()
    try:
        existing = bounded(name, installed=True)
    except FileNotFoundError:
        return name, data, False
    if existing != data:
        raise ValueError('Conflicting release origin')
    return name, data, True


def install(source, proof, destination):
    name, data, exists = validate(source, proof, destination)
    if exists:
        return
    with tempfile.NamedTemporaryFile(dir=destination, prefix='.provenance-') as staged:
        staged.write(data)
        staged.flush()
        os.fchmod(staged.fileno(),0o644)
        os.fsync(staged.fileno())
        os.link(staged.name, name)  # Atomic no-overwrite publication.


if __name__ == '__main__':
    args = sys.argv[1:]
    check = args[:1] == ['--check']
    if check:
        args = args[1:]
    if len(args) != 2:
        sys.exit('usage: release_source.py [--check] RELEASE VERIFIED_PROVENANCE')
    try:
        source, proof = map(Path,args)
        dest = Path('/etc/redimo-nexus/release-sources')
        if check:
            sys.stdout.buffer.write(validate(source,proof,dest)[1])
        else:
            install(source,proof,dest)
    except (OSError,ValueError) as exc:
        sys.exit(str(exc))
