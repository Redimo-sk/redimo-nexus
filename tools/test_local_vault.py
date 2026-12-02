# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run only with the namespace wrapper; all credentials and Raft snapshots are synthetic."""
import base64
import contextlib
import importlib.util
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import time
import uuid

src=Path(sys.argv[1])
sys.path.insert(0,str(src))
import local_vault as vault
import vault_health
spec=importlib.util.spec_from_file_location('nexus_vault_admin',src/'vault-admin.py')
admin=importlib.util.module_from_spec(spec)
spec.loader.exec_module(admin)
owner_spec=importlib.util.spec_from_file_location('nexus_vault_owner',src/'vault-owner.py')
owner=importlib.util.module_from_spec(owner_spec)
owner_spec.loader.exec_module(owner)
owner.remote=lambda target,action,payload:admin.dispatch(action,payload)
admin.SETFACL=sys.argv[3]
binary=sys.argv[2]
scratch=Path('/tmp/qa')
scratch.mkdir(mode=0o755)
base=scratch/'instance'
base.mkdir(mode=0o711)
vault.SOCKET=base/'api.sock'
os.umask(0o077)


def exec_checked(args, **kw):
    result=subprocess.run(args,stdout=subprocess.PIPE,stderr=subprocess.PIPE,**kw)
    if result.returncode:
        raise RuntimeError('Test command failed: '+Path(args[0]).name+' '+str(result.returncode))
    return result.stdout


def pgp(home):
    home.mkdir(mode=0o700)
    cli=['gpg','--no-options','--batch','--homedir',str(home),'--pinentry-mode','loopback','--passphrase','']
    exec_checked(cli+['--quick-generate-key','Offline simulation','rsa2048','cert','0'])
    fp=next(r.split(':')[9] for r in exec_checked(cli+['--with-colons','--list-keys']).decode().splitlines() if r.startswith('fpr:'))
    exec_checked(cli+['--quick-add-key',fp,'rsa2048','encr','0'])
    return cli, {'fingerprint':fp,'public_key':base64.b64encode(exec_checked(cli+['--export',fp])).decode()}


def wait_for(check):
    for _ in range(120):
        try:
            if check():return
        except (OSError,vault.VaultError):
            pass
        time.sleep(.15)
    raise RuntimeError('OpenBao did not reach expected state')


@contextlib.contextmanager
def server(name):
    storage=base/name
    storage.mkdir(exist_ok=True)
    vault.AUDIT=str(base/'requests.audit')
    config=(src/'redimo-nexus-vault.hcl').read_text().replace('/var/lib/redimo-nexus-vault',str(storage)).replace('/run/redimo-nexus-vault/bao.sock',str(vault.SOCKET))
    cfg=base/'test.hcl';cfg.write_text(config.replace(str(storage/'requests.audit'),vault.AUDIT))
    admin.RECOVERY=storage.parent/(name+'-receipt')
    p=subprocess.Popen([binary,'server','-config='+str(cfg)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        wait_for(lambda: p.poll() is None and vault.call('GET','sys/seal-status'))
        yield
    finally:
        if p.poll() is None:p.terminate()
        try:p.wait(7)
        except subprocess.TimeoutExpired:p.kill();p.wait()


def decrypt(gpg, encrypted):
    return exec_checked(gpg+['--decrypt'],input=base64.b64decode(encrypted)).decode().strip()


def init(gpg, payload):
    assert vault_health.measure()=='awaiting_owner'
    e=admin.enroll(payload)
    assert vault_health.measure()=='sealed'
    assert e==admin.enroll(payload)
    root=decrypt(gpg,e['root'])
    key=decrypt(gpg,e['unseal'])
    result=vault.call('PUT','sys/unseal',{'key':key})
    assert not result['sealed']
    wait_for(lambda: vault.call('GET','sys/leader')['is_self'])
    assert vault_health.measure()=='configure'
    vault.provision(root)
    assert vault_health.measure()=='ready'
    return e, root, key, result['cluster_id']


def denied(fn, status):
    try:fn()
    except vault.VaultError as e:assert e.status==status,(e.status,status)
    else:raise AssertionError('access unexpectedly allowed')


def snapshot(mode,root):
    env={'PATH':'/usr/bin:/bin','BAO_ADDR':'unix://'+str(vault.SOCKET),'BAO_TOKEN':root,'HOME':str(scratch)}
    flags=['-force'] if mode=='restore' else []
    exec_checked([binary,'operator','raft','snapshot',mode,*flags,str(scratch/'restore.snap')],env=env,timeout=35)


gpg1,pub1=pgp(scratch/'owner1')
gpg2,pub2=pgp(scratch/'owner2')
with server('one'):
    assert not vault.call('GET','sys/init')['initialized']
    env,root,key,cluster=init(gpg1,pub1)
    owner.enroll(scratch/'owner1','local-fixture')
    owner.enroll(scratch/'owner1','local-fixture')
    assert subprocess.run(gpg2+['--decrypt'],input=base64.b64decode(env['unseal']),capture_output=True).returncode
    account=str(uuid.uuid4())
    a=vault.reference(cluster,'nxv-alfa','codex','api',account)
    b=vault.reference(cluster,'nxv-beta','claude','api',str(uuid.uuid4()))
    a_value,b_value=secrets.token_urlsafe(27),secrets.token_urlsafe(29)
    assert vault.store(a,a_value,root)==1 and vault.store(b,b_value,root)==1
    denied(lambda:vault.store(a,'stale',root),400)
    result=admin.dispatch('grant-reader',{'uid':60971,'ref':a,'token':root})
    lease=Path(result['lease_file'])
    assert lease.stat().st_uid==60971 and lease.stat().st_mode & 0o777==0o600
    # Test with a real unprivileged process and filesystem permissions.
    worker_code="""import sys,pathlib;s=pathlib.Path(sys.argv[1]);sys.path.insert(0,str(s));import local_vault as v;v.SOCKET=pathlib.Path(sys.argv[2]);secret=pathlib.Path(sys.argv[3]).read_text();assert v.read_lease(sys.argv[4])
try:v.read(sys.argv[5],secret)
except v.VaultError as e:assert e.status==403
else:raise AssertionError()
"""
    exec_checked(['setpriv','--reuid=60971','--regid=65534','--clear-groups','--bounding-set=-all',
                  '/usr/bin/python3','-IB','-c',worker_code,str(src),str(vault.SOCKET),str(lease),a,b])
    assert subprocess.run(['setpriv','--reuid=60972','--regid=65534','--clear-groups','test','-r',str(lease)]).returncode!=0
    denied(lambda:vault.store(a,'denied',lease.read_text(),1),403)
    previous=lease.read_text()
    result=admin.dispatch('grant-reader',{'uid':60971,'ref':a,'token':root})
    denied(lambda:vault.read(a,previous),403)
    expired=lease.read_text()
    admin.dispatch('revoke-reader',{'accessor':result['accessor'],'token':root,'ref':a})
    assert not lease.exists()
    denied(lambda:vault.read(a,expired),403)
    assert Path(vault.AUDIT).is_file() and a_value.encode() not in Path(vault.AUDIT).read_bytes()
    snapshot('save',root)
    assert a_value.encode() not in (scratch/'restore.snap').read_bytes()

with server('one'):
    assert vault.call('GET','sys/seal-status')['sealed'] and vault_health.measure()=='sealed'
    owner.unlock(scratch/'owner1','local-fixture')
    wait_for(lambda:vault.call('GET','sys/leader')['is_self'])
    assert vault.read(a,root)==a_value

with server('two'):
    _,root2,_,cluster2=init(gpg2,pub2)
    assert cluster2!=cluster
    denied(lambda:vault.read(a,root),'sealed or wrong installation')
    denied(lambda:vault.call('GET','sys/mounts',token=root),403)
    snapshot('restore',root2)
    wait_for(lambda:vault.call('GET','sys/seal-status')['sealed'])
    vault.call('PUT','sys/unseal',{'key':key})
    wait_for(lambda:vault.call('GET','sys/leader')['is_self'])
    assert vault.call('GET','sys/seal-status')['cluster_id']==cluster
    assert vault.read(a,root)==a_value and vault.read(b,root)==b_value
print('PASS: new sealed install; owner PGP handoff; foreign owner denial; two isolated installations; separate real Linux UIDs; exact KV ACL; CAS; token revocation; sealed restart; full cross-instance Raft snapshot recovery.')
