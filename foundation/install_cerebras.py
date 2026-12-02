# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Install the exact upstream wheels for the supported Ubuntu x86-64 interpreter."""
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import stat
import sys
import tempfile
from urllib.parse import urlsplit
from urllib.request import urlopen
import zipfile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import cerebras_sdk as sdk


def install(cache=None):
    if os.getuid()!=0 or sys.version_info[:2]!=(3,12) or platform.machine()!='x86_64':
        raise ValueError('requires Ubuntu x86-64, Python 3.12 and root')
    os.umask(0o022)
    root=sdk.ROOT
    for parent in reversed(root.parents):
        parent.mkdir(mode=0o755,exist_ok=True)
        st=parent.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid or st.st_mode & 0o022:
            raise ValueError('unsafe package location')
    if os.path.lexists(root):
        if not sdk.available():
            raise ValueError('existing SDK differs from approved release')
        return
    lock=json.loads(sdk.LOCK.read_bytes())
    with tempfile.TemporaryDirectory(dir=root.parent,prefix='.cerebras-') as tmp:
        staged=Path(tmp)/'sdk'
        staged.mkdir(mode=0o755)
        for wheel in lock['wheels']:
            if cache is None:
                if urlsplit(wheel['url']).netloc!='files.pythonhosted.org' or not wheel['url'].startswith('https://'):
                    raise ValueError('unexpected upstream')
                with urlopen(wheel['url'],timeout=45) as source:
                    data=source.read(wheel['size']+1)
            else:
                data=(cache/wheel['name']).read_bytes()
            if len(data)!=wheel['size'] or hashlib.sha256(data).hexdigest()!=wheel['sha256']:
                raise ValueError('wheel integrity check failed')
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                for entry in archive.infolist():
                    name=Path(entry.filename)
                    if name.is_absolute() or '..' in name.parts or stat.S_ISLNK(entry.external_attr>>16):
                        raise ValueError('unexpected wheel entry')
                    archive.extract(entry,staged)
        if not sdk.verify(staged):
            raise ValueError('SDK file verification failed')
        try:
            staged.rename(root)
        except OSError:
            if not sdk.available():
                raise


if __name__=='__main__':
    args=sys.argv[1:]
    if args and (len(args)!=2 or args[0]!='--wheelhouse'):
        sys.exit('Usage: install-cerebras.sh [--wheelhouse DIR]')
    install(Path(args[1]) if args else None)
