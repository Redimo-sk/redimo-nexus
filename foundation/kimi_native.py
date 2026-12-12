# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Global Kimi Code membership and Moonshot Open Platform through the official CLI."""
import functools
import hashlib
import json
import os
from pathlib import Path
import re
import select
import signal
import stat
import subprocess
import tempfile
import threading
import time
import tomllib
from urllib.parse import urlsplit

BINARY=Path('/opt/redimo-nexus-kimi/kimi')
DEVICE=BINARY.parent/'device_id'
DIGEST='88a9a7788fa4a6d6959b253de118446ec55ce9f106093a318a61bd369d242ad4'
SIZE=194186432
API='https://api.moonshot.ai/v1'
DEVICE_ENDPOINT='https://api.kimi.ai/coding/v1'
MEMBERSHIP_KEY_ERROR='kimi_membership_endpoint_unverified'
RUNTIME=Path('/run/redimo-nexus')
PROFILE='---\nname: nexus\ndescription: Text-only planning\ntools: []\nsubagents: []\n---\nAnswer with text only.\n'
BASE_CONFIG='telemetry = false\nmerge_all_available_skills = false\n[loop_control]\nmax_steps_per_turn = 1\nmax_attempts_per_step = 1\n'
_lock=threading.RLock()
_accounts=dict.fromkeys(('kimi_device','moonshot_api'))
_state=dict.fromkeys(_accounts,'idle')


class ProviderError(RuntimeError):
    pass


@functools.lru_cache(maxsize=2)
def _digest(dev,ino,size,ctime):
    with BINARY.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def _device(device=None):
    device = DEVICE if device is None else Path(device)
    info=device.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid or info.st_mode&0o022 or info.st_size!=36:
        raise ValueError()
    value=device.read_text('ascii')
    if not re.fullmatch(r'[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}',value):
        raise ValueError()
    return value


def available(*, device=None):
    try:
        for directory in reversed(BINARY.parents):
            m=directory.lstat()
            if not stat.S_ISDIR(m.st_mode) or m.st_uid or m.st_mode&0o022:return False
        m=BINARY.lstat()
        return (stat.S_ISREG(m.st_mode) and not m.st_uid and not m.st_mode&0o022
                and m.st_size==SIZE and os.access(BINARY,os.X_OK) and bool(_device() if device is None else _device(device))
                and _digest(m.st_dev,m.st_ino,m.st_size,m.st_ctime_ns)==DIGEST)
    except (OSError,ValueError):
        return False


def _environment(home):
    # No desktop browser, third-party helpers, user profiles or inherited provider credentials.
    return {'HOME':str(home),'KIMI_CODE_HOME':str(home),'TMPDIR':str(home),
            'PATH':'/nonexistent','LANG':'C.UTF-8','TZ':'UTC','NO_COLOR':'1',
            'KIMI_LOOP_MAX_STEPS_PER_TURN':'1','KIMI_LOOP_MAX_ATTEMPTS_PER_STEP':'1'}


def _stop(process):
    if process and process.poll() is None:
        try:os.killpg(process.pid,signal.SIGKILL)
        except ProcessLookupError:pass


class Account:
    def __init__(self, *, runtime_root=None, device=None):
        if not (available() if device is None else available(device=device)):
            raise ProviderError('Overená aplikácia Kimi Code nie je dostupná.')
        runtime=RUNTIME if runtime_root is None else Path(runtime_root)
        if runtime_root is not None and (not runtime.is_absolute() or runtime.resolve(strict=True)!=runtime
                                         or stat.S_IMODE(runtime.lstat().st_mode)!=0o700):
            raise ProviderError('Kimi Code vyžaduje súkromný dočasný priečinok.')
        m=runtime.lstat()
        if not stat.S_ISDIR(m.st_mode) or m.st_uid!=os.getuid() or m.st_mode&0o022:
            raise ProviderError('Skontroluj vlastníka a práva dočasného priestoru Kimi Code.')
        fs_command = (['/usr/bin/findmnt', '-n', '-o', 'FSTYPE', '-T'] if device is None
                      else ['/usr/bin/stat', '-f', '-c', '%T', '--'])
        fs=subprocess.check_output([*fs_command, str(runtime)],
                                   env={'PATH':'/usr/bin:/bin'},timeout=4)
        if fs.strip()!=b'tmpfs':
            raise ProviderError('Kimi Code vyžaduje súkromný dočasný priestor v pamäti.')
        self.tmp=tempfile.TemporaryDirectory(prefix='kimi-',dir=runtime)
        self.home=Path(self.tmp.name)
        self.work=self.home/'work';self.work.mkdir(mode=0o700)
        self.profile=self.home/'plan.md';self.profile.write_text(PROFILE)
        (self.home/'device_id').write_text(_device() if device is None else _device(device))
        (self.home/'config.toml').write_text(BASE_CONFIG)
        self.process=None
        self.timer=None
        self.key=None

    def close(self):
        if self.timer:self.timer.cancel()
        self.key=None
        if self.process:
            _stop(self.process)
            self.process.wait(timeout=5)
        self.tmp.cleanup()

    def membership_verified(self):
        try:
            config=tomllib.loads((self.home/'config.toml').read_text())
            selected=config['models'][config['default_model']]
            provider=config['providers'][selected['provider']]
            oauth=provider['oauth']
            name=oauth['key']
            if (selected['provider']!='managed:kimi-code' or provider['type']!='kimi' or
                provider['base_url']!=DEVICE_ENDPOINT or selected.get('base_url',DEVICE_ENDPOINT)!=DEVICE_ENDPOINT or
                oauth['oauth_host']!='https://auth.kimi.ai' or oauth['storage']!='file' or
                not re.fullmatch(r'oauth/kimi-code-env-[a-f0-9]+',name)):
                return False
            secret=self.home/'credentials'/(name.split('/')[1]+'.json')
            m=secret.lstat()
            return stat.S_ISREG(m.st_mode) and m.st_uid==os.getuid() and stat.S_IMODE(m.st_mode)==0o600
        except (OSError,KeyError,ValueError,TypeError):
            return False


def _clear(mode,state):
    account=_accounts[mode]
    _accounts[mode]=None;_state[mode]=state
    if account:account.close()


def _expire(account):
    with _lock:
        if _accounts['kimi_device'] is account and _state['kimi_device']=='pending':
            status('kimi_device')
            if _state['kimi_device']=='pending':_clear('kimi_device','expired')


def _drain(stream):
    try:
        while stream.read(4096):pass
    finally:
        stream.close()


def begin():
    with _lock:
        if _state['kimi_device']=='ready':
            raise ProviderError('Najprv odpoj existujúce členstvo Kimi Code.')
        _clear('kimi_device','idle')
        try:
            account=Account();_accounts['kimi_device']=account
            process=subprocess.Popen([str(BINARY),'login','--region','global'],cwd=account.work,
                env=_environment(account.home),stdin=subprocess.DEVNULL,stderr=subprocess.PIPE,
                stdout=subprocess.DEVNULL,start_new_session=True,umask=0o077)
            account.process=process
            data=bytearray();until=time.monotonic()+18
            while len(data)<16384:
                remaining=until-time.monotonic()
                if remaining<=0 or not select.select([process.stderr],[],[],remaining)[0]:break
                block=os.read(process.stderr.fileno(),2048)
                if not block:break
                data.extend(block)
                url=re.search(rb'Opening browser for Kimi device login: (https://[^\s]+)\r?\n',data)
                code=re.search(rb'enter code: ([A-Za-z0-9_-]{3,64})\r?\n',data)
                ttl=re.search(rb'Code expires in (\d{1,5})s\.',data)
                if url and code and ttl:
                    target=url.group(1).decode('ascii');parsed=urlsplit(target)
                    if parsed.netloc not in ('www.kimi.ai','kimi.ai','auth.kimi.ai') or parsed.fragment:
                        raise ValueError()
                    _state['kimi_device']='pending'
                    account.timer=threading.Timer(min(900,max(1,int(ttl.group(1)))),_expire,args=(account,))
                    account.timer.daemon=True;account.timer.start()
                    threading.Thread(target=_drain,args=(process.stderr,),daemon=True).start()
                    return {'url':target,'code':code.group(1).decode('ascii')}
            raise ValueError()
        except (OSError,ValueError,subprocess.SubprocessError,ProviderError):
            _clear('kimi_device','failed')
            raise ProviderError('Kimi Code neposkytol platný odkaz na prihlásenie.') from None


def status(mode):
    if mode=='kimi_membership_key':
        return {'ready':False,'login_state':'unavailable','error':MEMBERSHIP_KEY_ERROR}
    if mode not in _accounts:raise ProviderError('Neplatný spôsob pripojenia Kimi.')
    with _lock:
        account=_accounts[mode]
        if account and not available():
            _clear(mode,'failed')
        elif mode=='kimi_device' and account:
            if _state[mode]=='pending' and account.process.poll() is not None:
                if account.process.returncode==0 and account.membership_verified():
                    account.timer.cancel();account.process=None;_state[mode]='ready'
                else:_clear(mode,'failed')
            elif _state[mode]=='ready' and not account.membership_verified():
                _clear(mode,'failed')
        return {'ready':_state[mode]=='ready','login_state':_state[mode]}


def ready(mode):
    return status(mode)['ready']


def disconnect(mode):
    if mode not in _accounts:raise ProviderError('Neplatný spôsob pripojenia Kimi.')
    with _lock:_clear(mode,'idle')
    return {'local_disconnected':True}


def _turn(mode,account,prompt):
    with _lock:
        if _accounts[mode] is not account or account.process is not None or not available():
            raise ProviderError('Kimi Code pracuje alebo bola relácia ukončená.')
        env=_environment(account.home)
        if mode=='moonshot_api':env['NEXUS_KIMI_KEY']=account.key
        process=subprocess.Popen([str(BINARY),'--agent-file',str(account.profile),'--output-format','stream-json','-p',prompt],
            env=env,cwd=account.work,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
            start_new_session=True,umask=0o077)
        account.process=process
    try:
        raw=bytearray();end=time.monotonic()+100
        while len(raw)<=131072:
            remaining=end-time.monotonic()
            if remaining<=0 or not select.select([process.stdout],[],[],remaining)[0]:raise ValueError()
            chunk=os.read(process.stdout.fileno(),8192)
            if not chunk:break
            raw.extend(chunk)
        if len(raw)>131072 or process.wait(timeout=max(.1,end-time.monotonic())):raise ValueError()
        records=[json.loads(line) for line in raw.splitlines() if line.strip()]
        init=records[0]
        if init.get('type')!='system.version' or init.get('version')!='2.8.1':raise ValueError()
        assistant=[evt for evt in records if evt.get('role')=='assistant']
        if len(assistant)!=1 or any(evt.get('role')=='tool' or evt.get('tool_calls') for evt in records):raise ValueError()
        answer=assistant[0]['content']
        if not isinstance(answer,str) or not 1<=len(answer.strip())<=24000:raise ValueError()
        with _lock:
            if _accounts[mode] is not account:raise ValueError()
        return answer.strip()
    except (OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,subprocess.SubprocessError):
        raise ProviderError('Kimi Code neposkytol platnú textovú odpoveď. Over účet, model a limity.') from None
    finally:
        _stop(process);process.wait(timeout=5);process.stdout.close()
        with _lock:
            if account.process is process:account.process=None


def connect(key,model,method):
    if method=='kimi_membership_key':
        raise ProviderError(MEMBERSHIP_KEY_ERROR)
    if method!='moonshot_api':
        raise ProviderError('Neplatný spôsob pripojenia Kimi.')
    if not isinstance(key,str) or not re.fullmatch(r'sk-[a-zA-Z0-9_-]{12,500}',key):
        raise ProviderError('Zadaj platný kľúč pre zvolený účet Kimi.')
    if not isinstance(model,str) or not re.fullmatch(r'(?:kimi-|moonshot-|k[23])[a-zA-Z0-9._-]{0,90}',model):
        raise ProviderError('Zadaj presný identifikátor textového modelu Kimi.')
    with _lock:
        _clear(method,'idle')
        account=Account();_accounts[method]=account
        account.key=key
        (account.home/'config.toml').write_text('default_model="nexus"\n'+BASE_CONFIG+
            '\n[providers.nexus]\ntype="kimi"\nbase_url="'+API+'"\napi_key_env="NEXUS_KIMI_KEY"\n'+
            '[models.nexus]\nprovider="nexus"\nmodel="'+model+'"\nmax_context_size=32768\n')
    try:
        if _turn(method,account,'Reply only with the word OK.').upper().strip(' .')!='OK':
            raise ProviderError('Kimi Code nepotvrdil skúšobné spojenie.')
        with _lock:
            if _accounts[method] is not account:raise ProviderError('Relácia Kimi bola ukončená.')
            _state[method]='ready'
        return {'model':model}
    except Exception:
        with _lock:
            if _accounts[method] is account:_clear(method,'failed')
        raise


def plan(prompt,mode):
    from onboarding import BRIEF
    from manager_bootstrap import is_public_brief
    if prompt!=BRIEF and not is_public_brief(prompt):raise ProviderError('Kimi Code prijíma iba schválené prvé zadanie migrácie.')
    with _lock:
        if not ready(mode):raise ProviderError('Pripoj účet v aplikácii Kimi Code.')
        account=_accounts[mode]
    return _turn(mode,account,prompt)
