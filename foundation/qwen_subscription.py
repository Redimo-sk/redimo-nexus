# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Qwen Plus/Pro through the official CLI's authenticated loopback subscription daemon."""
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import select
import stat
import subprocess
import tempfile
import threading
import time
from urllib.parse import parse_qs, urlsplit

import qwen_native as app

ProviderError = app.ProviderError
_lock = threading.RLock()
_account = None
_state = 'idle'


class Account:
    def __init__(self):
        self.temp = tempfile.TemporaryDirectory(prefix='qwen-sub-',dir=app._runtime())
        self.home = Path(self.temp.name)
        self.token = secrets.token_urlsafe(32)
        self.process = None
        self.port = None
        self.flow = None
        self.model = None
        self.timer = None
        self.checked = 0

    def start(self):
        work = self.home/'empty'
        work.mkdir(mode=0o700)
        env = app._environment(self.home,self.home)
        env['QWEN_SERVER_TOKEN']=self.token
        command=[str(app.ROOT/'node/bin/node'),str(app.ROOT/'lib/cli-entry.js'),'serve',
                 '--require-auth','--hostname','127.0.0.1','--port','0','--workspace',str(work)]
        self.process=subprocess.Popen(command,env=env,cwd=work,stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,stderr=subprocess.STDOUT,start_new_session=True,umask=0o077)
        banner=bytearray()
        until=time.monotonic()+12
        while len(banner)<65536 and self.process.poll() is None:
            remaining=until-time.monotonic()
            if remaining<=0 or not select.select([self.process.stdout],[],[],remaining)[0]:
                break
            block=os.read(self.process.stdout.fileno(),4096)
            if not block:break
            banner.extend(block)
            match=re.search(rb'(?:^|\n)qwen serve listening on http://127\.0\.0\.1:(\d{1,5}) ',banner)
            if match:
                self.port=int(match.group(1))
                # Drain the remaining diagnostic stream, including errors, without storing it.
                threading.Thread(target=self.drain,args=(self.process.stdout,),daemon=True).start()
                return
        raise ProviderError('Prihlasovacia služba Qwen Code sa nespustila.')

    @staticmethod
    def drain(stream):
        try:
            while stream.read(8192):
                pass
        except (OSError,ValueError):
            pass

    def call(self,method,path,timeout=8):
        if self.process is None or self.process.poll() is not None:
            raise ProviderError('Prihlasovacia služba Qwen Code sa zastavila.')
        conn=http.client.HTTPConnection('127.0.0.1',self.port,timeout=timeout)
        try:
            conn.request(method,path,headers={'Authorization':'Bearer '+self.token})
            reply=conn.getresponse();raw=reply.read(65537)
            if reply.status not in (200,201,204) or len(raw)>65536:
                raise ProviderError('Qwen Code nepotvrdil požiadavku na prihlásenie.')
            return json.loads(raw) if raw else {}
        finally:
            conn.close()

    def protected(self):
        try:
            f=(self.home/'.qwen'/'subscription_credentials.json').lstat()
            return stat.S_ISREG(f.st_mode) and f.st_uid==os.getuid() and stat.S_IMODE(f.st_mode)==0o600
        except OSError:
            return False

    def close(self):
        if self.timer:self.timer.cancel()
        app._cancel_subscription_turn()
        if self.process:
            app._stop(self.process)
            self.process.wait(timeout=5)
            self.process.stdout.close()
        self.token=''
        self.temp.cleanup()


def _clear(state):
    global _account,_state
    current,_account=_account,None
    _state=state
    if current:current.close()


def _expire(current):
    with _lock:
        if _account is current and _state=='pending':
            _clear('expired')


def _challenge(url):
    parsed=urlsplit(url)
    params=parse_qs(parsed.query)
    codes=params.get('user_code',[])
    if (parsed.scheme!='https' or parsed.netloc!='chat.qwen.ai' or parsed.path!='/authorize'
            or parsed.fragment or len(codes)!=1 or not re.fullmatch(r'[A-Za-z0-9_-]{3,64}',codes[0])
            or params.get('client')!=['cli']):
        raise ProviderError('Qwen Code vrátil neplatný autorizačný odkaz.')
    return {'url':url,'code':codes[0]}


def begin():
    global _account,_state
    with _lock:
        if _state=='ready':
            raise ProviderError('Najprv odpoj existujúce predplatné Qwen.')
        _clear('idle')
        try:
            account=Account()
            _account=account
            account.start()
            flow=account.call('POST','/auth/subscription/flows?paywallScene=cli')
            identifier=flow.get('id')
            if not isinstance(identifier,str) or not re.fullmatch(r'[0-9a-f-]{36}',identifier):
                raise ValueError()
            account.flow='/auth/subscription/flows/'+identifier
            until=time.monotonic()+15
            while time.monotonic()<until:
                view=account.call('GET',account.flow)
                if view.get('status')=='error':break
                if view.get('authorizationUrl'):
                    challenge=_challenge(view['authorizationUrl'])
                    _state='pending'
                    account.timer=threading.Timer(900,_expire,args=(account,));account.timer.daemon=True;account.timer.start()
                    return challenge
                time.sleep(.2)
            raise ProviderError('Qwen Code neposkytol odkaz na prihlásenie.')
        except (ProviderError,OSError,ValueError,TypeError,subprocess.SubprocessError,http.client.HTTPException):
            _clear('failed')
            raise ProviderError('Prihlásenie Qwen sa nepodarilo začať. Skontroluj pripojenie a skús znova.') from None


def status():
    global _state
    with _lock:
        account=_account
        if account and (account.process.poll() is not None or not app.available()):
            _clear('failed')
        elif account and _state=='ready' and not account.protected():
            _clear('failed')
        elif account and _state=='pending' and time.monotonic()-account.checked>=1:
            account.checked=time.monotonic()
            try:
                view=account.call('GET',account.flow)
                if view.get('status')=='ready':
                    member=view.get('userInfo',{}).get('member_type','').lower()
                    if member not in ('plus','pro') or not account.protected():
                        raise ValueError()
                    model=account.call('POST','/auth/subscription/model').get('modelId')
                    if not isinstance(model,str) or not re.fullmatch(r'qwen[a-z0-9._-]{1,100}',model):
                        raise ValueError()
                    account.model=model
                    account.timer.cancel();_state='ready'
                elif view.get('status')=='error':
                    _clear('expired' if view.get('errorCode')=='expired_token' else 'failed')
                elif view.get('status')!='waiting':
                    raise ValueError()
            except (OSError,http.client.HTTPException):
                pass  # The same official pending grant can be checked again.
            except (ProviderError,ValueError,TypeError,AttributeError):
                _clear('failed')
        return {'ready':_state=='ready','login_state':_state}


def ready():
    return status()['ready']


def disconnect():
    with _lock:
        failed=False
        try:
            if _account and _account.protected():
                _account.call('POST','/auth/subscription/revoke',timeout=6)
        except (ProviderError,OSError,ValueError,http.client.HTTPException):
            failed=True
        finally:
            _clear('idle')
        if failed:
            raise ProviderError('Miestna relácia Qwen bola ukončená. Odvolanie u poskytovateľa sa nepodarilo potvrdiť.')


def plan(prompt):
    from onboarding import BRIEF
    from manager_bootstrap import is_public_brief
    if prompt!=BRIEF and not is_public_brief(prompt):
        raise ProviderError('Qwen Code prijíma iba schválené prvé zadanie migrácie.')
    with _lock:
        if not ready():
            raise ProviderError('Pripoj predplatné Qwen Plus alebo Pro.')
        home,model=_account.home,_account.model
        with app._lock:
            epoch=app._sub_epoch
    return app._run(None,model,prompt,epoch,subscription_home=home)
