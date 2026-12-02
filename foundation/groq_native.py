# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Integrity of the personal Groq Code CLI distribution. No account or model route."""
import functools
import hashlib
import os
from pathlib import Path
import stat

ROOT=Path('/opt/redimo-nexus-groq/1.0.2')
TREE='591f06d945663186dc17e35acf45cca1f91600ff071223c044dc0e5dd10d6c4a'


@functools.lru_cache(maxsize=16384)
def _digest(path,device,inode,size,ctime):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def verified(root,root_owned):
    try:
        if root_owned:
            for d in (*reversed(root.parents),root):
                st=d.lstat()
                if not stat.S_ISDIR(st.st_mode) or st.st_uid or st.st_mode&0o022:return False
        digest=hashlib.sha256()
        for path in sorted(root.rglob('*')):
            st=path.lstat()
            if root_owned and (st.st_uid or st.st_mode&0o022):return False
            if stat.S_ISDIR(st.st_mode):continue
            if not stat.S_ISREG(st.st_mode):return False
            name=path.relative_to(root).as_posix()
            blob=_digest(path,st.st_dev,st.st_ino,st.st_size,st.st_ctime_ns)
            digest.update((name+'\0'+blob+'\n').encode())
        return digest.hexdigest()==TREE and all(os.access(root/exe,os.X_OK) for exe in ('node','groq'))
    except OSError:
        return False


def installed():
    return verified(ROOT,True)


if __name__=='__main__':
    import sys
    if len(sys.argv)!=3 or sys.argv[1]!='--verify-tree':raise SystemExit(2)
    raise SystemExit(0 if verified(Path(sys.argv[2]),False) else 1)
