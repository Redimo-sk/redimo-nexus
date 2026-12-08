#!/usr/bin/python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Migrate only the K9 source configuration in a quiescent installation."""
import argparse
import contextlib
import fcntl
import json
import os
from pathlib import Path
import resource
import stat
import subprocess
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import k9_protocol as wire
import k9_vault
import local_vault as vault

units=Path('/etc/systemd/system')
marker=Path('/etc/redimo-nexus/k9-credential-mode')
conf=units/'redimo-nexus-k9.service.d/credential.conf'
sealed=Path('/etc/redimo-nexus/credentials/k9-broker-token.cred')
source=Path(__file__).resolve().parent
service='redimo-nexus-k9.service'
class Refused(Exception): pass

def require(ok,reason):
    if not ok: raise Refused(reason)

def check_path(path,kind,private=False):
    mode=path.lstat()
    require(kind(mode.st_mode) and mode.st_uid==0 and not mode.st_mode & (0o077 if private else 0o022),'unsafe or missing local path')

def put(path,data):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as file:
        name=file.name
        try:
            file.write(data);file.flush();os.fchmod(file.fileno(),0o644);os.fsync(file.fileno())
        except BaseException:
            os.unlink(name);raise
    try:
        os.replace(name,path)
        directory=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(directory)
        finally:os.close(directory)
    finally:
        Path(name).unlink(missing_ok=True)

def checked(args):
    p=subprocess.run(args,stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL,stdout=subprocess.PIPE,timeout=35)
    require(p.returncode==0,'local admission or service-manager check failed')
    return p.stdout.decode('utf-8')

def quiescent():
    rows=checked(['/usr/bin/systemctl','list-units','--no-legend','--plain','--no-pager',
                  '--state=active,activating,reloading,deactivating,failed','redimo-nexus-k9*'])
    require(not rows.strip(),'stop and drain K9 and its activation sockets in the approved window')

def reload_and_verify(product):
    checked(['/usr/bin/systemctl','daemon-reload'])
    obj=checked(['/usr/bin/busctl','call','org.freedesktop.systemd1','/org/freedesktop/systemd1',
                 'org.freedesktop.systemd1.Manager','LoadUnit','s',service]).strip()
    require(obj.startswith('o "/org/freedesktop/systemd1/unit/') and obj.endswith('"'),'unknown systemd unit')
    held=checked(['/usr/bin/busctl','get-property','org.freedesktop.systemd1',obj[3:-1],
                  'org.freedesktop.systemd1.Service','LoadCredential','LoadCredentialEncrypted']).splitlines()
    expected=(['a(ss) 0',f'a(ss) 1 "{wire.CREDENTIAL}" "{sealed}"'] if product else
              [f'a(ss) 1 "{wire.CREDENTIAL}" "/run/redimo-nexus-k9-cred/k9-broker-token"','a(ss) 0'])
    require(held==expected,'effective K9 credential source differs')

def check_broker(expected):
    require(os.geteuid()==wire.uid_of(wire.BROKER),'probe requires the existing broker identity')
    # systemd loads and decrypts only the proposed local credential into this service.
    doc=json.loads((Path(os.environ['CREDENTIALS_DIRECTORY'])/wire.CREDENTIAL).read_bytes())
    require(doc['cluster_id']==expected and k9_vault.identity(expected)==expected,'local vault identity differs')
    auth=vault.call('POST','auth/token/renew-self',{},doc['token'])['auth']
    require(auth.get('accessor')==doc['accessor'] and isinstance(doc['accessor'],str) and bool(doc['accessor'])
            and auth.get('policies')==[k9_vault.BROKER_POLICY] and not auth.get('identity_policies')
            and auth.get('metadata',{}).get('k9')==k9_vault.BROKER_MARK and auth.get('renewable') is True
            and auth.get('lease_duration',0)>0,'local broker credential was not accepted')

def probe(expected):
    checked(['/usr/bin/systemd-run','--quiet','--wait','--collect','--pipe','-p','User='+wire.BROKER,
             '-p','Group='+wire.BROKER,'-p','PrivateNetwork=yes','-p','NoNewPrivileges=yes',
             '-p','LimitCORE=0','-p','MemorySwapMax=0','-p','RestrictAddressFamilies=AF_UNIX',
             '-p',f'LoadCredentialEncrypted={wire.CREDENTIAL}:{sealed}',
             '/usr/bin/python3','-IB',str(Path(__file__).resolve()),'probe','--expect-cluster-id',expected])

def switch(mark,dest,old,new,preflight,manager):
    require(mark.read_bytes()==b'ecosystem\n' and dest.read_bytes()==old,'a matching historical marker and drop-in are required')
    preflight()
    # Stop before the first write if another maintainer changed the state during the probe.
    require(mark.read_bytes()==b'ecosystem\n' and dest.read_bytes()==old,'configuration changed during admission')
    try:
        put(dest,new)
        manager(True)
        put(mark,b'product\n')
    except BaseException:
        # Restore both exact, known input values. This rollback never restarts a broker.
        put(dest,old);put(mark,b'ecosystem\n')
        manager(False)
        raise

def migrate(expected):
    require(os.geteuid()==0,'migration requires the installation administrator')
    for path in (units,marker.parent,conf.parent):check_path(path,stat.S_ISDIR)
    check_path(sealed.parent,stat.S_ISDIR,True);check_path(sealed,stat.S_ISREG,True)
    check_path(marker,stat.S_ISREG);check_path(conf,stat.S_ISREG)
    profiles=[source/f'redimo-nexus-k9-credential-{name}.conf' for name in ('ecosystem','product')]
    for file in profiles:check_path(file,stat.S_ISREG)
    with contextlib.ExitStack() as stack:
        fd=os.open(units,os.O_RDONLY|os.O_DIRECTORY);stack.callback(os.close,fd)
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        def preflight():
            quiescent();probe(expected);quiescent()
        switch(marker,conf,profiles[0].read_bytes(),profiles[1].read_bytes(),preflight,reload_and_verify)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=['probe','migrate'])
    p.add_argument('--expect-cluster-id',required=True);a=p.parse_args()
    os.umask(0o077);resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    try:
        require(wire.UUID.fullmatch(a.expect_cluster_id),'an independently known cluster ID is required')
        if a.action=='probe':check_broker(a.expect_cluster_id)
        else:migrate(a.expect_cluster_id)
        print('K9: local broker credential accepted.' if a.action=='probe' else 'K9: local source verified, marker committed, no broker started.')
    except Refused as e:sys.exit('K9: '+str(e))
    except Exception:sys.exit('K9: migration or credential check failed; verify the effective configuration before starting K9.')
