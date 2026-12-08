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
    if Path('/run/k9-product-disposable').is_file():
        import k9_product_vault_qa
        k9_product_vault_qa.verify(src,scratch,vault,root,cluster)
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
    # Real CSR/CA, native Ubuntu privilege boundary, and OpenBao's server-side policy.
    import hashlib, ssl
    import vault_tls
    from datetime import datetime,timedelta,timezone
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes,serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    names=['nexus.example.invalid','10.20.30.40']  # check-public: allow private-ip (synthetic isolated address)
    request=lambda:admin.dispatch('tls-request',{'token':root,'names':names})
    issued=request()
    ref=issued['ref']
    csr=x509.load_pem_x509_csr(issued['csr'].encode())
    assert csr.is_signature_valid and x509.load_pem_x509_csr(request()['csr'].encode()).public_key().public_numbers()==csr.public_key().public_numbers()
    now=datetime.now(timezone.utc)
    ca=ec.generate_private_key(ec.SECP256R1())
    def certify(public,request_csr=csr):
        return (x509.CertificateBuilder().subject_name(request_csr.subject).issuer_name(x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME,'Fixture CA')]))
                .public_key(public).serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=1))
                .not_valid_after(now+timedelta(days=1)).add_extension(request_csr.extensions.get_extension_for_class(x509.SubjectAlternativeName).value,True)
                .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]),False)
                .sign(ca,hashes.SHA256()).public_bytes(serialization.Encoding.PEM))
    directory=scratch/'tls'
    directory.mkdir(mode=0o755)
    directory.chmod(0o755)
    vault_tls.lan.CONFIG=directory/'lan.json'
    def configure(cert):
        chain='lan-'+hashlib.sha256(cert).hexdigest()+'.pem'
        public=directory/chain;public.write_bytes(cert);public.chmod(0o644)
        cfg=dict(mode='vault',hostname=names[0],terminal_host=names[1],address=names[1],clients=names[1]+'/32',chain=chain,key_ref=ref)
        vault_tls.lan.CONFIG.write_text(json.dumps(cfg));vault_tls.lan.CONFIG.chmod(0o644)
        return cfg,vault_tls.lan.fingerprint(cert)
    def grant(pin):
        return admin.dispatch('tls-grant',{'token':root,'fingerprint':pin})
    ip_config=dict(mode='temporary',address=names[1],clients=names[1]+'/32')
    vault_tls.lan.CONFIG.write_text(json.dumps(ip_config))
    vault_tls.lan.CONFIG.chmod(0o644)
    split_request=admin.dispatch('tls-request',{'token':root,'names':[names[1]]})
    split_csr=x509.load_pem_x509_csr(split_request['csr'].encode('ascii'))
    assert split_csr.is_signature_valid and split_request['ref']==ref
    assert list(split_csr.extensions.get_extension_for_class(x509.SubjectAlternativeName).value)==[vault_tls.san_type(names[1])]
    split_cert=certify(split_csr.public_key(),split_csr)
    file='lan-'+hashlib.sha256(split_cert).hexdigest()+'.pem'
    (directory/file).write_bytes(split_cert)
    (directory/file).chmod(0o644)
    ip_config.update(mode='vault',terminal_on_own_port=True,chain=file,key_ref=ref)
    vault_tls.lan.CONFIG.write_text(json.dumps(ip_config))
    assert grant(vault_tls.lan.fingerprint(split_cert))['ref']==ref
    # Trust is scoped to this temporary client context. Both private HTTPS listeners
    # run under the actual synthetic console UID and read their key through OpenBao.
    issuer=x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME,'Fixture CA')])
    authority=(x509.CertificateBuilder().subject_name(issuer).issuer_name(issuer).public_key(ca.public_key())
               .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=1))
               .not_valid_after(now+timedelta(days=1)).add_extension(x509.BasicConstraints(ca=True,path_length=0),True)
               .sign(ca,hashes.SHA256()))
    capath=directory/'test-ca.pem'
    capath.write_bytes(authority.public_bytes(serialization.Encoding.PEM))
    capath.chmod(0o644)
    exec_checked(['ip','address','add',names[1]+'/32','dev','lo'])
    both_ports="""import hashlib,http.client,json,pathlib,ssl,sys,tempfile
from http.server import BaseHTTPRequestHandler
sys.path.insert(0,sys.argv[1]);import local_vault as vault,lan_tls as lan
vault.SOCKET=pathlib.Path(sys.argv[2]);lan.CONFIG=pathlib.Path(sys.argv[3])
ip=json.loads(lan.CONFIG.read_bytes())['address']
class App(BaseHTTPRequestHandler):
 def do_GET(self):
  self.send_response(200);self.end_headers()
 def terminal_request(self,console,terminal):
  assert console!=terminal;self.send_response(204);self.end_headers()
 def log_message(self,*args): pass
with tempfile.TemporaryDirectory() as runtime:
 lan.RUN=pathlib.Path(runtime)
 for _ in range(2):
  with lan.listener(App,enabled=True):
   for port,expected in [(lan.PORT,200),(lan.TERMINAL_PORT,204)]:
    ctx=ssl.create_default_context(cafile=sys.argv[4])
    conn=http.client.HTTPSConnection(ip,port,context=ctx,timeout=4)
    try:
     conn.connect();assert hashlib.sha256(conn.sock.getpeercert(binary_form=True)).hexdigest()==sys.argv[5]
     conn.request('GET','/');assert conn.getresponse().status==expected
    finally: conn.close()
"""
    exec_checked(['setpriv','--reuid=987','--regid=65534','--clear-groups','--bounding-set=-all',
                  '/usr/bin/python3','-IB','-c',both_ports,str(src),str(vault.SOCKET),
                  str(vault_tls.lan.CONFIG),str(capath),vault_tls.lan.fingerprint(split_cert)])
    admin.dispatch('tls-revoke',{'token':root})
    print('PASS owner CSR for one configured IP and scoped reader grant for the same IP on two ports')
    _,bad=configure(certify(ca.public_key()))
    try: grant(bad)
    except ValueError: pass
    else: raise AssertionError('foreign key accepted')
    cfg,pin=configure(certify(csr.public_key()))
    try: grant('0'*64)
    except ValueError: pass
    else: raise AssertionError('wrong pin accepted')
    for extra in ({'uid':60972},{'ref':a}):
        try: admin.dispatch('tls-grant',{'token':root,'fingerprint':pin,**extra})
        except ValueError: pass
        else: raise AssertionError('consumer or reference override accepted')
    tls_grant=grant(pin)
    tls_file=lease.parent/vault.lease_name(ref)
    assert tls_grant['ref']==ref and 0<tls_grant['ttl']<=900 and tls_file.stat().st_uid==987
    secret=tls_file.read_text()
    denied(lambda:vault.read(a,secret),403)
    denied(lambda:vault.store(ref,'denied',secret,1),403)
    denied(lambda:vault.call('LIST','nexus/metadata/',token=secret),403)
    as_console="""import json,pathlib,ssl,sys,tempfile
sys.path.insert(0,sys.argv[1]);import local_vault as v,lan_tls as lan
v.SOCKET=pathlib.Path(sys.argv[2]);lan.CONFIG=pathlib.Path(sys.argv[3])
with tempfile.TemporaryDirectory() as root:
 lan.RUN=pathlib.Path(root)
 with lan.credentials(json.loads(lan.CONFIG.read_bytes())) as (cert,key,pin):
  assert pin==sys.argv[4]
  ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(cert,key)
"""
    exec_checked(['setpriv','--reuid=987','--regid=65534','--clear-groups','--bounding-set=-all',
                  '/usr/bin/python3','-IB','-c',as_console,str(src),str(vault.SOCKET),str(vault_tls.lan.CONFIG),pin])
    assert subprocess.run(['setpriv','--reuid=60972','--regid=65534','--clear-groups','test','-r',str(tls_file)]).returncode
    grant(pin)
    denied(lambda:vault.read(ref,secret),403)
    secret=tls_file.read_text()
    admin.dispatch('tls-revoke',{'token':root})
    denied(lambda:vault.read(ref,secret),403)
    assert not tls_file.exists()
    print('PASS personal TLS CSR, SAN, wrong key and pin rejected, real console SSLContext, isolated exact-path read, no list/write, rotation and revocation')
    assert Path(vault.AUDIT).is_file() and a_value.encode() not in Path(vault.AUDIT).read_bytes()
    snapshot('save',root)
    assert a_value.encode() not in (scratch/'restore.snap').read_bytes()

with server('one'):
    assert vault.call('GET','sys/seal-status')['sealed'] and vault_health.measure()=='sealed'
    owner.unlock(scratch/'owner1','local-fixture')
    wait_for(lambda:vault.call('GET','sys/leader')['is_self'])
    persisted=json.loads(vault_tls.lan.CONFIG.read_bytes())
    assert persisted==cfg and not tls_file.exists()
    assert vault_tls.approved_reader(root,pin)==(ref,987)
    grant(pin)
    exec_checked(['setpriv','--reuid=987','--regid=65534','--clear-groups','--bounding-set=-all',
                  '/usr/bin/python3','-IB','-c',as_console,str(src),str(vault.SOCKET),str(vault_tls.lan.CONFIG),pin])
    admin.dispatch('tls-revoke',{'token':root})
    print('PASS same TLS configuration, key and certificate after actual sealed OpenBao restart and personal regrant')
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
