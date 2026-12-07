#!/usr/bin/python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Administrative stdin/stdout protocol. Run only through the authenticated owner SSH session."""
import base64
import fcntl
import json
import os
from pathlib import Path
import re
import resource
import subprocess
import sys
import tempfile
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_vault as vault

RECOVERY = Path('/var/lib/redimo-nexus-vault-enrollment')
SETFACL = '/usr/bin/setfacl'


def public_key(data, expected):
    key = base64.b64decode(data, validate=True)
    if len(key)>65536 or not re.fullmatch('[0-9A-F]{40}',expected):
        raise ValueError('invalid owner public key')
    with tempfile.TemporaryDirectory(dir='/run') as home:
        result = subprocess.run(['/usr/bin/gpg','--no-options','--batch','--homedir',home,
                                 '--with-colons','--show-keys'], input=key, capture_output=True,
                                timeout=10, check=True)
    rows = result.stdout.decode().splitlines()
    primary = [r for r in rows if r.startswith(('pub:', 'sec:'))]
    fingerprints = [r.split(':')[9] for r in rows if r.startswith('fpr:')]
    if len(primary)!=1 or not primary[0].startswith('pub:') or fingerprints[:1]!=[expected]:
        raise ValueError('owner fingerprint mismatch')
    return data


def encrypted(value):
    packet = base64.b64decode(value,validate=True)
    if not packet or packet[0] not in (0x84,0x85,0x86,0xc1):
        raise ValueError('missing public-key encrypted recovery response')
    return value


def enroll(payload):
    fp = payload['fingerprint']
    public = public_key(payload['public_key'],fp)
    RECOVERY.mkdir(mode=0o700,exist_ok=True)
    st = RECOVERY.lstat()
    if not RECOVERY.is_dir() or RECOVERY.is_symlink() or st.st_uid or st.st_mode & 0o077:
        raise ValueError('unsafe enrollment directory')
    with (RECOVERY/'enroll.lock').open('ab') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        out = RECOVERY/'owner-envelope.json'
        if vault.call('GET','sys/init')['initialized']:
            if not out.is_file():
                raise ValueError('initialized without an enrollment receipt')
            old = json.loads(out.read_bytes())
            if old['fingerprint']!=fp:
                raise ValueError('different recovery recipient')
            return old
        if out.exists():
            raise ValueError('previous recovery receipt requires investigation')
        result = vault.call('PUT','sys/init',{'secret_shares':1,'secret_threshold':1,
                                              'pgp_keys':[public],'root_token_pgp_key':public})
        envelope = {'fingerprint':fp,'unseal':encrypted(result['keys_base64'][0]),
                    'root':encrypted(result['root_token'])}
        with tempfile.NamedTemporaryFile(dir=RECOVERY,delete=False) as pending:
            pending.write(json.dumps(envelope).encode())
            pending.flush()
            os.fsync(pending.fileno())
        os.replace(pending.name,out)
        directory=os.open(RECOVERY,os.O_RDONLY|os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        return envelope


def ensure_api_socket_acl(uid,*,tls=False):
    import pwd
    if type(uid)!=int or uid<=0:
        raise ValueError('dedicated worker uid required')
    # The dedicated TLS branch is callable only after checking the fixed ref and certificate.
    entry=pwd.getpwuid(uid)
    if tls:
        import vault_tls
        if entry!=vault_tls.console_account():
            raise ValueError('wrong TLS service account')
    elif not re.fullmatch(r'nxv-[a-z][a-z0-9-]{0,24}',entry.pw_name) or entry.pw_shell!='/usr/sbin/nologin':
        raise ValueError('dedicated nxv-* service account with nologin is required')
    subprocess.run([SETFACL,'-m',f'u:{uid}:rw',str(vault.SOCKET)],check=True,
                   stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5)
    return entry.pw_name


def manage_lease(command,payload,*,tls=False):
    import pwd
    if tls:
        import vault_tls
        if payload['ref']!=vault_tls.key_reference():
            raise ValueError('unexpected TLS reference')
    path=vault.location(payload['ref'])
    target=Path('/run/redimo-nexus-vault-leases')
    try:
        target.mkdir(0o711)
    except FileExistsError:
        pass
    else:
        target.chmod(0o711)
    if target.is_symlink() or target.stat().st_uid or target.stat().st_mode & 0o022:
        raise ValueError('unsafe lease directory')
    if subprocess.check_output(['/usr/bin/findmnt','--first-only','-n','-o','FSTYPE','-T',str(target)]).strip()!=b'tmpfs':
        raise ValueError('lease directory requires tmpfs')
    dest=target/vault.lease_name(payload['ref'])
    marker=dest.with_suffix('.grant')
    with (target/'.admin-lock').open('ab') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        prior=json.loads(marker.read_bytes()) if marker.exists() else None
        if command=='revoke-reader':
            if not prior:
                return {'revoked':True}
            if not tls and prior['accessor']!=payload['accessor']:
                raise ValueError('grant revision changed')
        if command=='grant-reader':
            uid=payload['uid']
            if type(uid)!=int or uid<=0 or pwd.getpwuid(uid).pw_name!=path.split('/')[2]:
                raise ValueError('credential reference does not belong to this uid')
            if not tls and not re.fullmatch(r'nxv-[a-z][a-z0-9-]{0,24}',pwd.getpwuid(uid).pw_name):
                raise ValueError('generic grant requires dedicated service account')
            metadata=vault.call('GET',path.replace('nexus/data/','nexus/metadata/',1),token=payload['token'])['data']
            version=metadata['versions'][str(metadata['current_version'])]
            if version['destroyed'] or version['deletion_time']:
                raise ValueError('credential is not active')
        if prior and time.monotonic()<prior['expires']:
            vault.call('POST','auth/token/revoke-accessor',{'accessor':prior['accessor']},payload['token'])
        dest.unlink(missing_ok=True)
        marker.unlink(missing_ok=True)
        if command=='revoke-reader':
            return {'revoked':True}
        ensure_api_socket_acl(uid,tls=tls)
        auth=vault.issue_reader(payload['ref'],payload['token'])
        try:
            # Store the nonsecret revocation handle before exposing the new token to the worker.
            marker.write_text(json.dumps({'accessor':auth['accessor'],'expires':time.monotonic()+auth['lease_duration']}))
            with tempfile.NamedTemporaryFile(dir=target,delete=False) as scratch:
                try:
                    scratch.write(auth['client_token'].encode())
                    scratch.flush()
                    os.fchown(scratch.fileno(),uid,-1)
                    os.replace(scratch.name,dest)
                finally:
                    Path(scratch.name).unlink(missing_ok=True)
            return {'lease_file':str(dest),'ttl':auth['lease_duration'],'accessor':auth['accessor']}
        except Exception:
            vault.call('POST','auth/token/revoke-accessor',{'accessor':auth['accessor']},payload['token'])
            marker.unlink(missing_ok=True)
            dest.unlink(missing_ok=True)
            raise


def dispatch(command,payload):
    if command=='status':
        data = vault.call('GET','sys/seal-status')
        import vault_health
        return {**{k:data.get(k) for k in ('initialized','sealed','cluster_id')},'state':vault_health.measure()}
    if command=='enroll':
        return enroll(payload)
    if command=='unseal':
        data=vault.call('PUT','sys/unseal',{'key':payload['key']})
        if data['sealed']:
            raise ValueError('vault still sealed')
        return {'sealed':False,'cluster_id':data['cluster_id']}
    if command=='k9-socket-acl':
        from k9_vault import grant_socket
        grant_socket()
        return {'configured':True}
    if command=='k9-provision':
        from k9_vault import provision
        if set(payload) != {'token'}:
            raise ValueError('invalid K9 owner operation')
        return provision(payload['token'])
    if command=='provision':
        vault.provision(payload['token'])
        return {'configured':True}
    if command in ('tls-request','tls-grant','tls-revoke'):
        import vault_tls
        fields={'tls-request':{'names','token'},'tls-grant':{'fingerprint','token'},'tls-revoke':{'token'}}
        if set(payload)!=fields[command]:
            raise ValueError('invalid TLS owner operation')
        if command=='tls-request':
            return vault_tls.request_certificate(payload['names'],payload['token'])
        if command=='tls-grant':
            ref,uid=vault_tls.approved_reader(payload['token'],payload['fingerprint'])
            grant=manage_lease('grant-reader',dict(ref=ref,uid=uid,token=payload['token']),tls=True)
            return {'ref':ref,'ttl':grant['ttl']}
        return manage_lease('revoke-reader',dict(ref=vault_tls.key_reference(),token=payload['token']),tls=True)
    if command in ('grant-reader','revoke-reader'):
        return manage_lease(command,payload)
    raise ValueError('unknown operation')


if __name__=='__main__':
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    if os.geteuid()!=0 or len(sys.argv)!=2:
        sys.exit('Owner administration requires root and one operation.')
    try:
        raw=sys.stdin.buffer.read(200001)
        if len(raw)>200000:
            raise ValueError('input too large')
        result=dispatch(sys.argv[1],json.loads(raw or b'{}'))
        if sys.argv[1]=='enroll' and sys.stdout.isatty():
            raise ValueError('use the owner recovery utility')
        print(json.dumps(result))
    except Exception:
        sys.exit('Vault operation failed. Check owner authorization, seal state and recovery receipt.')
