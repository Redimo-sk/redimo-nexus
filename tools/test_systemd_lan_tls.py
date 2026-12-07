# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run only on a test host, as root inside a private net namespace managed by systemd."""
import contextlib
import hashlib
import http.client
import json
import os
from pathlib import Path
import pwd
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from http.server import BaseHTTPRequestHandler
from datetime import datetime, timedelta, timezone

IP='10.24.19.83'  # check-public: allow private-ip (synthetic isolated address)
PORTS=(8443,8444)
def run(*args,check=True):
    return subprocess.run(args,capture_output=True,text=True,timeout=12,check=check)
def atomic(path,data,mode):
    tmp=path.with_suffix('.next')
    fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,mode)
    with os.fdopen(fd,'wb') as out:
        os.fchmod(fd,mode);out.write(data)
    tmp.replace(path)
def observe(port,ca):
    with contextlib.closing(http.client.HTTPSConnection(IP,port,context=ssl.create_default_context(cafile=str(ca)),timeout=1)) as c:
        c.connect()
        pin=hashlib.sha256(c.sock.getpeercert(binary_form=True)).hexdigest()
        c.request('GET','/browser/status' if port==8443 else '/')
        return c.getresponse().status,pin

if __name__=='__main__' and sys.argv[1:2]==['--worker']:
    root=Path(sys.argv[2])
    sys.path.insert(0,str(root/'src'))
    import lan_tls as lan
    assert os.geteuid()==pwd.getpwnam('nobody').pw_uid
    lan.CONFIG=root/'lan.json'; lan.RUN=root/'worker'
    lan.lan_vpn_peer.POLICY=root/'unused-vpn.json'
    class App(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def do_GET(self): self.send_response(200);self.end_headers()
        def terminal_request(self,console,terminal):
            assert (console,terminal)==('https://'+IP+':8443','https://'+IP+':8444')
            self.send_response(403);self.end_headers()
    with lan.listener(App,enabled=True):
        (lan.RUN/'ready').write_text(str(os.getpid()))
        while True:
            if (lan.RUN/'probe').exists():
                captured=(Path(os.environ['CREDENTIALS_DIRECTORY'])/'nexus-https-chain.pem').read_bytes()
                (lan.RUN/'snapshot').write_text(lan.fingerprint(captured))
                (lan.RUN/'probe').unlink()
            time.sleep(.04)

elif __name__=='__main__':
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes,serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID,ExtendedKeyUsageOID
    import ipaddress
    assert os.geteuid()==0
    assert os.stat('/proc/self/ns/net').st_ino!=os.stat('/proc/1/ns/net').st_ino
    assert run('findmnt','-n','-o','FSTYPE','-T','/run').stdout.strip()=='tmpfs'
    run('ip','link','set','lo','up');run('ip','address','add',IP+'/32','dev','lo')
    repo=Path(__file__).resolve().parents[1]
    ctx_args=['-p','MemoryMax=160M','-p','CPUQuota=100%','-p','TasksMax=32','-p','NoNewPrivileges=yes',
              '-p','User=nobody','-p','ProtectSystem=strict','-p','ProtectHome=yes',
              '-p','NetworkNamespacePath=/proc/'+str(os.getpid())+'/ns/net']
    now=datetime.now(timezone.utc)
    ca,key,other=(ec.generate_private_key(ec.SECP256R1()) for _ in range(3))
    def make_cert(name,issuer,pub,signer,is_ca=False,*,sans=(IP,),eku=ExtendedKeyUsageOID.SERVER_AUTH,expired=False,future=False):
        before=now+timedelta(days=1) if future else now-timedelta(days=2)
        after=now-timedelta(days=1) if expired else now+timedelta(days=2)
        b=(x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,name)]))
           .issuer_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,issuer)])).public_key(pub.public_key())
           .serial_number(x509.random_serial_number()).not_valid_before(before).not_valid_after(after)
           .add_extension(x509.BasicConstraints(ca=is_ca,path_length=None),True))
        if not is_ca:
            b=b.add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(s)) for s in sans]),True)
        if eku: b=b.add_extension(x509.ExtendedKeyUsage([eku]),False)
        return b.sign(signer,hashes.SHA256())
    authority=make_cert('QA CA','QA CA',ca,ca,True,eku=None)
    def leaf(pub=key,**kw): return make_cert('QA TLS','QA CA',pub,ca,**kw)
    A=leaf(); B=leaf(other)
    def pem(c): return c.public_bytes(serialization.Encoding.PEM)
    def pin(c): return c.fingerprint(hashes.SHA256()).hex()
    def priv(k): return k.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption())
    with tempfile.TemporaryDirectory(prefix='nexus-https-qa-',dir='/run') as td:
        r=Path(td); r.chmod(0o755)
        src=r/'src'; src.mkdir(mode=0o755); src.chmod(0o755)
        for f in ('lan_tls.py','lan_vpn_peer.py'):shutil.copyfile(repo/'foundation'/f,src/f); (src/f).chmod(0o644)
        shutil.copyfile(__file__,src/'probe.py');(src/'probe.py').chmod(0o644)
        secrets=r/'delivered'; secrets.mkdir(0o700);work=r/'worker';work.mkdir(0o700)
        os.chown(work,pwd.getpwnam('nobody').pw_uid,65534)
        cap=r/'public-ca.pem';cap.write_bytes(pem(authority))
        unit='nx-https-'+r.name.split('-')[-1]+'.service'
        # Use the exact reviewed IDs and names. Replace only the isolated source directory.
        drop=(repo/'tools'/'35-systemd-tls.conf').read_text()
        directives=[x for x in drop.splitlines() if x.startswith('LoadCredential=')]
        assert directives==['LoadCredential=nexus-https.key:/run/redimo-nexus-tls/server.key','LoadCredential=nexus-https-chain.pem:/run/redimo-nexus-tls/chain.pem']
        assert 'Environment=NEXUS_SYSTEMD_HTTPS=required' in drop.splitlines()
        pairs=['-p','Environment=NEXUS_SYSTEMD_HTTPS=required']+sum((['-p',d.replace('/run/redimo-nexus-tls',str(secrets))] for d in directives),[])
        sys.path.insert(0,str(repo/'foundation')); import lan_tls_setup as setup,lan_tls
        lan_tls.CONFIG=r/'lan.json'
        from types import SimpleNamespace
        def configure(fp):
            setup.configure(SimpleNamespace(address=IP,clients=IP+'/32',hostname=None,terminal_host=None,cert=None,key_ref=None,systemd_tls_leaf_sha256=fp))
        def stage(cert,k):
            atomic(secrets/'server.key',priv(k),0o600);atomic(secrets/'chain.pem',pem(cert)+pem(authority),0o600)
        def start(wait=True):
            (work/'ready').unlink(missing_ok=True)
            result=run('systemd-run','--quiet','--collect','--unit='+unit,'-p','Type=exec',
                '-p','ReadWritePaths='+str(work),*ctx_args,*pairs,'/usr/bin/python3','-IB',str(src/'probe.py'),'--worker',str(r),check=False)
            if not wait:return result
            assert result.returncode==0,result.stderr
            for i in range(100):
                if (work/'ready').exists():return (work/'ready').read_text()
                time.sleep(.04)
            raise AssertionError('test listener did not start')
        def stop():
            run('systemctl','stop',unit,check=False)
            for i in range(70):
                if run('systemctl','show',unit,'-p','LoadState','--value').stdout.strip()=='not-found':break
                time.sleep(.03)
        def closed():
            for port in PORTS:
                try: sock=socket.create_connection((IP,port),.4)
                except ConnectionRefusedError:continue
                sock.close();raise AssertionError('unexpected open port')
        def verify(cert):
            assert [observe(p,cap) for p in PORTS]==[(200,pin(cert)),(403,pin(cert))]
        try:
            configure(pin(A))
            assert start(False).returncode!=0
            closed();stop();print('PASS missing sources prevent systemd start',flush=True)
            stage(A,key);pid=start();verify(A)
            stage(B,other);configure(pin(B));verify(A)
            (work/'probe').touch()
            for attempt in range(60):
                if (work/'snapshot').exists():break
                time.sleep(.04)
            assert (work/'ready').read_text()==pid and (work/'snapshot').read_text()==pin(A)
            stop();start();verify(B);stop()
            print('PASS same in-process identity after staging; selected new leaf on next invocation, both ports',flush=True)
            for case,c,k,fp in [
                ('wrong key',A,other,pin(A)),('wrong pin',A,key,pin(B)),
                ('wrong IP',leaf(sans=('10.24.19.84',)),key,None), # check-public: allow private-ip (synthetic)
                ('additional SAN',leaf(sans=(IP,'10.24.19.84')),key,None), # check-public: allow private-ip (synthetic)
                ('CA used as leaf',authority,ca,None),('client EKU only',leaf(eku=ExtendedKeyUsageOID.CLIENT_AUTH),key,None),
                ('missing EKU',leaf(eku=None),key,None),('expired',leaf(expired=True),key,None),
                ('not yet valid',leaf(future=True),key,None),('self-issued',make_cert('QA self','QA self',key,key),key,None)]:
                stage(c,k); configure(fp or pin(c)); start(); closed(); assert not (work/'public.json').exists(); stop();print('PASS rejected '+case,flush=True)
            for old_mode in ('temporary','vault'):
                atomic(r/'lan.json',json.dumps({'address':IP,'clients':IP+'/32','mode':old_mode}).encode(),0o644)
                start();closed();stop()
            print('PASS explicit systemd requirement rejects stale temporary/vault configuration',flush=True)
            stage(B,other);configure(pin(B));start();verify(B);stop()
            print('PASS corrected delivery presents the existing approved certificate without reissuance',flush=True)
        finally:stop()
