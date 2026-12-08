# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Called only from test-local-vault.sh --k9-product in its private tmpfs fixture."""
import contextlib
import importlib.util
import io
import json
import sys
from unittest.mock import patch
import os
from pathlib import Path
import subprocess


def verify(src,scratch,vault,owner,cluster):
    def load(name):
        spec = importlib.util.spec_from_file_location(name.replace('-','_'),src/(name+'.py'))
        obj=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(obj)
        return obj
    # Guard the real installation. Only the test's new cluster and private test key can be used.
    assert Path('/run/k9-product-disposable').read_text()=='isolated\n'
    assert vault.SOCKET == Path('/tmp/qa/instance/api.sock') and scratch==Path('/tmp/qa')
    assert subprocess.check_output(['stat','-f','-c','%T','/tmp','/run']).split()==[b'tmpfs']*2
    assert not Path('/var/lib/systemd/credential.secret').exists()
    admin, product = load('k9-admin'),load('k9-product')
    admin.PRODUCT_CREDENTIAL=scratch/'owner'/'credentials'/'test.cred'
    public=io.StringIO()
    # Invoke the actual CLI with fixture-only owner input in memory. Assert its entire public reply.
    with io.TextIOWrapper(io.BytesIO(json.dumps({'token':owner}).encode())) as input_stream:
        with patch.object(sys,'stdin',input_stream),contextlib.redirect_stdout(public):
            assert admin.main(['provision','--first','--period','1h'])==0
    assert json.loads(public.getvalue())=={'stored':True,'cluster_id':cluster}
    denied=subprocess.run(['setpriv','--reuid=60973','--regid=65534','--clear-groups','--bounding-set=-all',
        '/usr/bin/python3','-IB',str(src/'k9-admin.py'),'provision','--first'],input=b'',capture_output=True)
    assert denied.returncode and not denied.stdout and b'K9 administration requires root' in denied.stderr
    d=scratch/'unit'
    d.mkdir(mode=0o700)
    # Emulate systemd's credential directory only for the fresh synthetic token of this fixture.
    # No production token or host encryption key exists in these mounts.
    secret=d/product.wire.CREDENTIAL
    subprocess.run(['/usr/bin/systemd-creds','decrypt','--name='+product.wire.CREDENTIAL,
                    str(admin.PRODUCT_CREDENTIAL),str(secret)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    uid=product.wire.uid_of(product.wire.BROKER)
    secret.chmod(0o400);os.chown(secret,uid,65534)
    d.chmod(0o500);os.chown(d,uid,65534)
    subprocess.run(['/tmp/setfacl','-m','u:%d:rw'%uid,str(vault.SOCKET)],check=True,stdout=subprocess.DEVNULL)
    pid=os.fork()
    if pid==0:
        try:
            os.setgroups([]);os.setgid(65534);os.setuid(uid)
            os.environ['CREDENTIALS_DIRECTORY']=str(d)
            try:product.check_broker('ffffffff-ffff-4fff-8fff-ffffffffffff')
            except product.Refused:pass
            else:os._exit(10)
            product.check_broker(cluster)
        except Exception as exc:
            os.write(2,('local broker QA failed: '+type(exc).__name__+'\n').encode())
            os._exit(11)
        os._exit(0)
    _,status=os.waitpid(pid,0)
    assert os.waitstatus_to_exitcode(status)==0
    print('PASS K9 real local OpenBao and systemd-creds, unprivileged broker UID, wrong cluster refused, no token in public result.',flush=True)
