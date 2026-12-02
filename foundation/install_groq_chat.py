# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Install the pinned first-party Groq MCP server and its private Linux runtime."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from urllib.parse import urlsplit
from urllib.request import urlopen
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import groq_chat as chat

# SONAMEs are taken from the locked Ubuntu amd64 archives, as regular files.
LIBRARIES = {
    'libportaudio2': ('libportaudio.so.2.0.0', 'libportaudio.so.2'),
    'libasound2t64': ('libasound.so.2.0.0', 'libasound.so.2'),
    'libjack-jackd2-0': ('libjack.so.0.1.0', 'libjack.so.0'),
    'libopus0': ('libopus.so.0.9.0', 'libopus.so.0'),
    'libsamplerate0': ('libsamplerate.so.0.2.2', 'libsamplerate.so.0'),
    'libdb5.3t64': ('libdb-5.3.so', 'libdb-5.3.so'),
}


def unpack_deb(data, package, root):
    original, name = LIBRARIES[package]
    with tempfile.NamedTemporaryFile() as deb:
        deb.write(data)
        deb.flush()
        result = subprocess.run(['/usr/bin/dpkg-deb', '--fsys-tarfile', deb.name],
                                capture_output=True, check=True, timeout=30)
    with tarfile.open(fileobj=io.BytesIO(result.stdout)) as archive:
        for member, target in (
            ('./usr/lib/x86_64-linux-gnu/' + original, root/'lib'/name),
            ('./usr/share/doc/' + package + '/copyright', root/'licenses'/package),
        ):
            item = archive.getmember(member)
            if not item.isfile():
                raise ValueError('unexpected Debian payload')
            target.write_bytes(archive.extractfile(item).read())
    if package == 'libportaudio2':
        os.link(root/'lib'/name, root/'lib'/'libportaudio.so')


def unpack_zip(data, name, root):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for entry in archive.infolist():
            if entry.is_dir():
                continue
            path = Path(entry.filename)
            if path.is_absolute() or '..' in path.parts or stat.S_ISLNK(entry.external_attr >> 16):
                raise ValueError('unsafe archive member')
            if name == 'source.zip':
                if path.parts[0] != 'groq-mcp-server-' + chat.REVISION:
                    raise ValueError('unexpected source prefix')
                path = Path(*path.parts[1:])
                if path.as_posix() not in ('server.py','LICENSE') and not (
                        path.parts[0] == 'src' and path.suffix == '.py'):
                    continue
                target = root/'app'/path
            else:
                target = root/'python'/path
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(entry) as source, target.open('xb') as dest:
                shutil.copyfileobj(source, dest)


def build(root, cache):
    lock = json.loads(chat.LOCK.read_bytes())
    for directory in ('app','python','lib','licenses'):
        (root/directory).mkdir()
    for record in lock['artifacts']:
        name = record['name']
        if cache is None:
            url = urlsplit(record['url'])
            if url.scheme != 'https' or url.hostname not in (
                    'codeload.github.com','files.pythonhosted.org','archive.ubuntu.com'):
                raise ValueError('unknown distribution host')
            source = urlopen(record['url'], timeout=60)
        else:
            source = (cache/name).open('rb')
        with source:
            data = source.read(record['size'] + 1)
        if len(data) != record['size'] or hashlib.sha256(data).hexdigest() != record['sha256']:
            raise ValueError('Groq artifact integrity check failed')
        if name.endswith('.deb'):
            unpack_deb(data, name.split('_')[0], root)
        else:
            unpack_zip(data, name, root)
    # Stop the vendor dotenv loader at the immutable application directory.
    (root/'app'/'.env').touch()
    # The upstream eagerly initializes PortAudio even for text. Only virtual null PCMs.
    (root/'app'/'asound.conf').write_text('pcm.null { type null hint { show on description "Null" } }\n'
                                     'pcm.!default { type null hint { show on description "Default" } }\n')
    # wheels are installed as data; the interpreter imports them without running .pth files.


def install(cache):
    if os.getuid() or platform.machine() != 'x86_64' or sys.version_info[:2] != (3,12):
        raise ValueError('requires root and Ubuntu x86-64 Python 3.12')
    if not chat.host_prerequisites():
        raise ValueError('Ubuntu 24.04 with binutils is required')
    os.umask(0o022)
    root = chat.ROOT
    for parent in reversed(root.parents):
        parent.mkdir(exist_ok=True)
        if not chat.protected(parent, directory=True):
            raise ValueError('unsafe installation directory')
    if os.path.lexists(root):
        if not chat.available() or not chat.verify(root):
            raise ValueError('existing Groq installation failed verification')
        return
    with tempfile.TemporaryDirectory(dir=root.parent, prefix='.staging-') as tmp:
        staged = Path(tmp)/'release'
        staged.mkdir()
        build(staged, cache)
        if not chat.verify(staged):
            raise ValueError('Groq release verification failed')
        try:
            staged.rename(root)
        except OSError:
            if not chat.available() or not chat.verify(root):
                raise


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--wheelhouse', type=Path)
    install(parser.parse_args().wheelhouse)
