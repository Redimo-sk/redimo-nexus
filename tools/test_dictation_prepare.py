# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
"""Drive the real owner HTTP + fixed broker with no network in the test namespace."""
import hashlib
import http.client
import json
import os
from pathlib import Path
import pwd
import socket
import subprocess
import sys
import tempfile
import threading
import time

RELEASE = Path('/opt/redimo-nexus/current').resolve()
sys.path.insert(0,str(RELEASE))
import provider_prepare


def owner(db, wav):
    def req(path, key='', body=None, mime='application/json'):
        client=http.client.HTTPConnection('127.0.0.1',port,timeout=100)
        payload=json.dumps(body).encode() if body is not None and not isinstance(body,bytes) else body
        client.request('GET' if body is None else 'POST',path,payload,{'X-Nexus-Key':key,'Content-Type':mime})
        res=client.getresponse();data=json.loads(res.read());client.close()
        return res.status,data
    with tempfile.TemporaryDirectory() as work:
        pair=Path(work)/'owner.sock'
        with socket.socket() as reserve:
            reserve.bind(('127.0.0.1',0));port=reserve.getsockname()[1]
        service=subprocess.Popen([sys.executable,'-B',str(RELEASE/'nexus.py'),'--no-browser','--port',str(port),
                                  '--owner-socket',str(pair),'--mariadb-socket',db])
        try:
            for _ in range(100):
                if pair.is_socket():break
                time.sleep(.1)
            with socket.socket(socket.AF_UNIX) as s:
                s.connect(str(pair));s.sendall(b'SESSION\n');ticket=s.makefile('rb').readline().decode().strip()
            key=req('/pair',ticket,b'')[1]['session']
            path='/transcribe/prepare'
            assert req(path,body={'confirmed':True})[0]==req(path,key,{'confirmed':True})[0]==403
            terms=req('/consent',key)[1]
            assert req('/consent',key,dict(version=terms['version'],sequence=terms['sequence'],decision='accept'))[0]==200
            assert req('/transcribe/status',key)[1]['preparation']=='available'
            for bad in ({},{'confirmed':False},{'confirmed':1},{'confirmed':True,'command':'unused'}):
                assert req(path,key,bad)[0]==400
            assert req('/transcribe',key,b'','audio/wav')[0]==503
            before=req('/state',key)[1]['message']
            assert req(path,key,{'confirmed':True})[0]==202
            deadline=time.monotonic()+120
            while time.monotonic()<deadline:
                status=req('/transcribe/status',key)[1]
                if status['preparation']=='failed':break
                time.sleep(.25)
            assert status['state']=='absent' and status['preparation']=='failed',status
            print('RESTORE FIXTURE',flush=True)
            assert sys.stdin.readline().strip()=='RESTORED'
            first=req(path,key,{'confirmed':True})
            assert first==(202,{'preparation':'pending'}),first
            assert req(path,key,{'confirmed':True})[0]==202
            deadline=time.monotonic()+360
            while time.monotonic()<deadline:
                status=req('/transcribe/status',key)[1]
                if status['available']:break
                assert status['preparation'] not in ('failed','unavailable'),status
                time.sleep(1)
            assert status['available'],status
            data=Path(wav).read_bytes()
            assert hashlib.sha256(data).hexdigest()=='4a2de6a9e1539d33388a9ccda36db1cbbe68330e1a87649501d9c47ed562a478'
            code,reply=req('/transcribe',key,data,'audio/wav')
            expected='Dobrý deň. Pripravíme nový projekt. Najprv skontrolujeme počet zariadení.'
            assert code==200 and reply=={'text':expected,'language':'sk'},code
            assert req('/state',key)[1]['message']==before
            print('PASS owner consent, fixed broker, duplicate click, checked model and synthetic Slovak WAV (9 words), unchanged conversation.')
        finally:
            service.terminate();service.wait(10)


def supervise():
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(str(provider_prepare.SOCKET))
        os.chown(provider_prepare.SOCKET,pwd.getpwnam('nexus-console').pw_uid,-1)
        os.chmod(provider_prepare.SOCKET,0o600);sock.listen()
        def accept():
            while True:
                conn,_=sock.accept()
                # Worker PID must be unique per connection, as for systemd Accept=yes.
                proc=subprocess.Popen(['setpriv','--no-new-privs',sys.executable,'-IB',str(RELEASE/'provider_prepare.py')],stdin=conn)
                conn.close();threading.Thread(target=proc.wait,daemon=True).start()
        threading.Thread(target=accept,daemon=True).start()
        # Withhold a prerequisite only in the private namespace to exercise a real
        # installer failure followed by another explicit owner approval.
        model=Path('/var/cache/redimo-nexus/dictation/model')
        model.rename(model.with_name('hold-model'))
        proc=subprocess.Popen(['runuser','-u','nobody','--',sys.executable,'-B',__file__,'--owner',*sys.argv[1:]],
                              stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
        for line in proc.stdout:
            if line.strip()=='RESTORE FIXTURE':
                model.with_name('hold-model').rename(model)
                proc.stdin.write('RESTORED\n');proc.stdin.flush()
            else:
                print(line,end='')
        assert proc.wait()==0


if __name__=='__main__':
    if sys.argv[1]=='--owner':owner(*sys.argv[2:])
    else:supervise()
