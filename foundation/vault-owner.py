#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run on the owner's own PC. SSH transport must already have a pinned host identity."""
import argparse
import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import uuid


class OwnerSSHError(RuntimeError):
    def __init__(self,reason):
        self.reason=reason
        super().__init__('Owner SSH connection failed: '+reason)


def gpg_program():
    if os.name!='nt':
        return shutil.which('gpg')
    for variable in ('ProgramFiles','ProgramFiles(x86)'):
        if os.environ.get(variable):
            for directory in ('GnuPG','Gpg4win'):
                path=Path(os.environ[variable])/directory/'bin'/'gpg.exe'
                if path.is_file():
                    return str(path)
    return shutil.which('gpg.exe')


def ssh_program():
    if os.name!='nt':
        return shutil.which('ssh')
    for folder in ('Sysnative','System32'):
        exe=Path(os.environ['SystemRoot'])/folder/'OpenSSH'/'ssh.exe'
        if exe.is_file():
            return str(exe)
    return None


def gpg(home, args, data=None, interactive=False):
    program=gpg_program()
    if not program:
        raise RuntimeError('Install GnuPG (Gpg4win on Windows) first.')
    result=subprocess.run([program,'--no-options','--homedir',str(home),*args],input=data,
                          stdout=subprocess.PIPE, stderr=None if interactive else subprocess.DEVNULL,
                          check=True)
    return result.stdout


def remote(target, action, payload):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.@:-]{0,160}',target):
        raise ValueError('Use a pinned SSH host alias.')
    command='sudo -n /usr/bin/python3 -IB /opt/redimo-nexus/current/vault-admin.py '+action
    ssh=ssh_program()
    if not ssh:
        raise OwnerSSHError('network')
    result=subprocess.run([ssh,'-T','-o','StrictHostKeyChecking=yes','-o','ForwardAgent=no',
                           '-o','BatchMode=yes','-o','ConnectTimeout=8','-o','ServerAliveInterval=10',
                           '-o','ServerAliveCountMax=2',target,command],input=json.dumps(payload).encode(),
                          stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60)
    if result.returncode:
        reason=result.stderr.lower()
        if b'host key verification' in reason or b'host identification has changed' in reason:
            raise OwnerSSHError('host_key')
        if b'permission denied' in reason:
            raise OwnerSSHError('identity')
        if result.returncode==255:
            raise OwnerSSHError('network')
        raise OwnerSSHError('server')
    return json.loads(result.stdout)


def create(home):
    home.mkdir(mode=0o700,parents=False,exist_ok=False)
    if os.name=='nt':
        # Restrict the newly created GnuPG directory before it contains any key material.
        import csv
        native=Path(os.environ['SystemRoot'])/'System32'
        who=subprocess.check_output([str(native/'whoami.exe'),'/user','/fo','csv','/nh'])
        sid=next(csv.reader([who.decode('mbcs').strip()]))[-1]
        if not re.fullmatch(r'S-1-[0-9-]+',sid):
            raise ValueError('Windows owner SID unavailable.')
        subprocess.run([str(native/'icacls.exe'),str(home),'/inheritance:r','/grant:r',
                        '*'+sid+':(OI)(CI)F','*S-1-5-18:(OI)(CI)F'],capture_output=True,check=True)
    gpg(home,['--quick-generate-key','Nexus recovery '+str(uuid.uuid4()),'rsa3072','cert','0'],interactive=True)
    fp=fingerprint(home)
    gpg(home,['--quick-add-key',fp,'rsa3072','encr','0'],interactive=True)


def fingerprint(home):
    rows=gpg(home,['--batch','--with-colons','--list-secret-keys']).decode().splitlines()
    if sum(r.startswith('sec:') for r in rows)!=1:
        raise ValueError('Expected exactly one owner recovery identity.')
    return next(r.split(':')[9] for r in rows if r.startswith('fpr:'))


def enroll(home, target):
    fp=fingerprint(home)
    key=base64.b64encode(gpg(home,['--batch','--export',fp])).decode()
    env=remote(target,'enroll',{'fingerprint':fp,'public_key':key})
    if env.get('fingerprint')!=fp:
        raise ValueError('Recovery recipient mismatch.')
    save_envelope(home,env)
    print('Owner-encrypted recovery envelope saved. Back up the private recovery key and envelope offline.')


def save_envelope(home, envelope):
    dest = home / 'nexus-envelope.json'
    if not dest.exists():
        # Write and sync the complete ciphertext before publishing its final name.
        # Both mechanisms refuse to overwrite a concurrently published recovery kit.
        pending = tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=home, prefix='.nexus-envelope-', delete=False)
        stage = Path(pending.name)
        try:
            with pending as out:
                json.dump(envelope, out)
                out.flush()
                os.fsync(out.fileno())
            try:
                if os.name == 'nt':
                    os.rename(stage, dest)
                else:
                    os.link(stage, dest)
            except FileExistsError:
                pass
        finally:
            stage.unlink(missing_ok=True)
    if json.loads(dest.read_bytes()) != envelope:
        raise ValueError('Existing recovery kit belongs to a different initialization.')
    if os.name != 'nt':
        fd = os.open(home, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)



def unlock(home,target,configure=False,operation=None,payload=None):
    env=json.loads((home/'nexus-envelope.json').read_bytes())
    if env['fingerprint']!=fingerprint(home):
        raise ValueError('Recovery identity mismatch.')
    def clear(name):
        return gpg(home,['--quiet','--decrypt'],base64.b64decode(env[name],validate=True),True).decode().strip()
    state=remote(target,'status',{})
    if not state['initialized']:
        raise ValueError('Vault has not been initialized.')
    # Bind this recovery kit to the actual encrypted receipt before sending ANY decrypted value.
    fp=env['fingerprint']
    pub=base64.b64encode(gpg(home,['--batch','--export',fp])).decode()
    if remote(target,'enroll',{'fingerprint':fp,'public_key':pub})!=env:
        raise ValueError('Unexpected recovery receipt.')
    if state['sealed']:
        state=remote(target,'unseal',{'key':clear('unseal')})
    if configure:
        remote(target,'provision',{'token':clear('root')})
    if operation:
        return remote(target,operation,dict(payload or {},token=clear('root')))
    print('Vault unlocked. Installation ID:',state['cluster_id'])


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['start','new-key','enroll','unlock','configure','tls-request','tls-grant','tls-revoke'])
    parser.add_argument('--key-dir',required=True,type=Path)
    parser.add_argument('--ssh-host')
    identity=parser.add_mutually_exclusive_group()
    identity.add_argument('--names',nargs=2,metavar=('NEXUS','TERMINAL'))
    identity.add_argument('--service-ip',metavar='IP',help='Use the configured console IP on both HTTPS ports')
    parser.add_argument('--csr-out',type=Path)
    parser.add_argument('--fingerprint',help='Approved leaf certificate SHA-256, lowercase hex.')
    args=parser.parse_args()
    os.umask(0o077)
    try:
        if args.action=='new-key':
            create(args.key_dir)
        else:
            if not args.ssh_host:
                parser.error('--ssh-host is required')
            if args.action=='start':
                if not args.key_dir.exists():
                    create(args.key_dir)
                enroll(args.key_dir,args.ssh_host)
                unlock(args.key_dir,args.ssh_host,configure=True)
            elif args.action=='tls-request':
                names=[args.service_ip] if args.service_ip else args.names
                if not names or not args.csr_out:
                    parser.error('tls-request requires either --names or --service-ip, and --csr-out')
                result=unlock(args.key_dir,args.ssh_host,operation=args.action,payload={'names':names})
                with args.csr_out.open('x',encoding='ascii') as out:
                    out.write(result['csr'])
                print('Public CSR saved. Server key reference:',result['ref'])
            elif args.action=='tls-grant':
                if not args.fingerprint or not re.fullmatch('[0-9a-f]{64}',args.fingerprint):
                    parser.error('tls-grant requires the approved certificate fingerprint')
                grant=unlock(args.key_dir,args.ssh_host,operation=args.action,payload={'fingerprint':args.fingerprint})
                print('TLS reader grant lifetime (seconds):',grant['ttl'])
            elif args.action=='tls-revoke':
                unlock(args.key_dir,args.ssh_host,operation=args.action)
                print('Server TLS reader grant revoked.')
            elif args.action=='configure':
                unlock(args.key_dir,args.ssh_host,configure=True)
            else:
                {'enroll':enroll,'unlock':unlock}[args.action](args.key_dir,args.ssh_host)
    except (OSError,ValueError,RuntimeError,subprocess.CalledProcessError):
        sys.exit('Owner operation failed. Check GnuPG, the pinned SSH host, sudo and the recovery kit.')
