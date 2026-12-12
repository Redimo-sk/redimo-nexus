# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""The approved Cerebras SDK integration uses the official distribution and a fixed HTTPS origin."""
import functools
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import threading

ROOT = Path('/opt/redimo-nexus/providers/cerebras-sdk-2.0.0')
LOCK = Path(__file__).with_name('cerebras-sdk-lock.json')
ENDPOINT = 'https://api.cerebras.ai'
PROBE = 'Reply only with the word OK.'
_guard = threading.RLock()
_account = None


@functools.lru_cache(maxsize=1024)
def _hash(path, device, inode, ctime, size):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def verify(root):
    digest = hashlib.sha256()
    for path in sorted(root.rglob('*'),key=lambda p:p.relative_to(root).as_posix()):
        st = path.lstat()
        if st.st_uid or st.st_mode & 0o022 or stat.S_ISLNK(st.st_mode):
            return False
        if stat.S_ISDIR(st.st_mode):
            continue
        if not stat.S_ISREG(st.st_mode):
            return False
        sha = _hash(path,st.st_dev,st.st_ino,st.st_ctime_ns,st.st_size)
        digest.update((path.relative_to(root).as_posix()+'\0'+sha+'\n').encode())
    return digest.hexdigest()==json.loads(LOCK.read_bytes())['tree_sha256']


def available():
    try:
        for directory in (ROOT,*ROOT.parents):
            st=directory.lstat()
            if not stat.S_ISDIR(st.st_mode) or st.st_uid or st.st_mode & 0o022:
                return False
        return verify(ROOT)
    except OSError:
        return False



def installation_ready():
    """Check that the pinned SDK imports in the worker's isolated Python mode."""
    if not available():
        return False
    check = (
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "from cerebras.cloud.sdk import Cerebras, DefaultHttpxClient"
    )
    try:
        result = subprocess.run(
            [sys.executable, "-IBS", "-c", check, str(ROOT)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}, timeout=10, check=False,
        )
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _worker():
    sys.path.insert(0,str(ROOT))
    from cerebras.cloud.sdk import Cerebras, DefaultHttpxClient
    data=json.load(sys.stdin)
    # No inherited proxies, redirect, automatic retry or alternative provider.
    with Cerebras(api_key=data['key'],base_url=ENDPOINT,timeout=65.0,max_retries=0,
                 http_client=DefaultHttpxClient(trust_env=False,follow_redirects=False)) as client:
        response=client.chat.completions.create(model=data['model'],max_completion_tokens=data['limit'],
                    stream=False,messages=[{'role':'user','content':data['prompt']}])
    choice=response.choices[0]
    result=choice.message.content
    if (choice.finish_reason!='stop' or getattr(choice.message,'tool_calls',None)
            or not isinstance(result,str) or not 1<=len(result.strip())<=12000):
        raise ValueError('incomplete_cerebras_reply')
    sys.stdout.write(result.strip())


def _request(key, model, prompt, limit):
    if not available():
        raise RuntimeError('cerebras_sdk_unavailable')
    payload=json.dumps(dict(key=key,model=model,prompt=prompt,limit=limit)).encode()
    try:
        run=subprocess.run(['/usr/bin/python3','-IBS',str(Path(__file__).resolve()),'--sdk-request'],
                input=payload,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=75,
                cwd='/',env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'},check=True)
        return run.stdout.decode('utf-8')
    except (OSError,ValueError,subprocess.SubprocessError):
        raise RuntimeError('cerebras_sdk_call_failed') from None


def connect(key, model):
    global _account
    if not isinstance(key,str) or not re.fullmatch(r'[!-~]{12,512}',key):
        raise ValueError('invalid_cerebras_key')
    if not isinstance(model,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9/._-]{0,119}',model):
        raise ValueError('invalid_cerebras_model')
    with _guard:
        _account=None
        if _request(key,model,PROBE,64).upper().strip(' .')!='OK':
            raise RuntimeError('cerebras_probe_failed')
        _account=(key,model)


def ready():
    return _account is not None and available()


def disconnect():
    global _account
    with _guard:
        _account=None


def plan(prompt):
    from onboarding import BRIEF
    from manager_bootstrap import is_public_brief
    if prompt!=BRIEF and not is_public_brief(prompt):
        raise ValueError('unsupported_cerebras_task')
    with _guard:
        if _account is None:
            raise RuntimeError('cerebras_account_unavailable')
        return _request(*_account,prompt,2048)


if __name__=='__main__' and sys.argv[1:]==['--sdk-request']:
    try:
        _worker()
    except Exception:
        sys.exit(1)
