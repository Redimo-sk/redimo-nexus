# SPDX-License-Identifier: AGPL-3.0-only
"""Component fixture inside tools/test-xai-k9-isolated.sh. No hosted xAI client is started."""
import contextlib
import json
import os
from pathlib import Path
import pwd
import socket
import subprocess
import sys
import threading
from types import SimpleNamespace

import k9_integration_qa as qa
import k9_lease_files as files
import k9_protocol as wire
import k9_vault
import local_vault

def read_own(ref, expected):
    # The mock provider checks only the digest under the worker's actual OS identity.
    # Neither the one-use reader nor the synthetic credential leaves the child.
    uid=pwd.getpwnam('nxv-grok')
    script = """import hashlib,json,sys
sys.path.insert(0,sys.argv[1])
import local_vault
ref,want=json.load(sys.stdin)
assert hashlib.sha256(local_vault.read_lease(ref).encode()).hexdigest()==want
"""
    subprocess.run([sys.executable,'-IB','-c',script,str(qa.SOURCE)],
                   input=json.dumps([ref,expected]).encode(),user=uid.pw_uid,group=uid.pw_gid,
                   extra_groups=[],check=True,stdout=subprocess.DEVNULL)

@contextlib.contextmanager
def real_k9(binary,scratch):
    assert (Path('/run')/'.xai-k9-disposable').read_text()=='xai-k9-qa\n'
    assert all(subprocess.check_output(['stat','-f','-c','%T',p]).strip()==b'tmpfs'
               for p in ('/run','/tmp','/var/lib'))
    assert {name for _,name in socket.if_nameindex()}=={'lo'}
    assert (scratch/'.xai-lifecycle-disposable').is_file()
    assert 'OpenBao v2.7.3' in subprocess.check_output([binary,'version'],text=True)
    qa.QA.tree=qa.SOURCE
    qa.QA.logs=scratch/'bao-logs'; qa.QA.logs.mkdir(mode=0o700)
    qa.VAULT_DATA.mkdir(mode=0o700)
    wire.RUN.mkdir(mode=0o755)
    wire.LEASES.mkdir(mode=0o711)
    bao=qa.OpenBao(str(binary),local_vault)
    try:
        bao.start()
        init=local_vault.call('PUT','sys/init',{'secret_shares':1,'secret_threshold':1})
        bao.unseal(init['keys_base64'][0])
        local_vault.provision(init['root_token'])
        doc=k9_vault.provision(init['root_token'],wire.methods(),period='1h')
        del init
        vault=k9_vault.Vault(doc['token'],doc['cluster_id'])
        del doc
        worker=pwd.getpwnam('nxv-grok')
        os.chown(local_vault.SOCKET,0,worker.pw_gid)
        local_vault.SOCKET.chmod(0o660)
        wire.LEASES.chmod(0o711)
        with qa.listener(wire.RUN/'lease-files.sock','root','root',0o600) as listener:
            server=wire.Server(listener,files.manage,lambda uid:uid==os.geteuid())
            t=threading.Thread(target=server.serve_forever,daemon=True); t.start()
            try:
                yield SimpleNamespace(vault=vault,worker=worker.pw_uid,read_own=read_own,
                                      lease_path=lambda ref:wire.LEASES/local_vault.lease_name(ref))
            finally:
                server.shutdown(); t.join(5)
                assert not t.is_alive()
        print('PASS OpenBao 2.7.3, K9 broker and lease-files, worker UID, socket-only MariaDB, no xAI calls')
    finally:
        bao.stop()
