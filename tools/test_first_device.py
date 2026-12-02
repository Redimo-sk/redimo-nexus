# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""tools/test-manager-bootstrap.sh device. Disposable, network-isolated Ubuntu/MariaDB only."""
from concurrent.futures import ThreadPoolExecutor
import base64
import hashlib
import http.client
import json
import multiprocessing
import os
from pathlib import Path
import pwd
import runpy
import socket
import ssl
import subprocess
import sys
import tempfile
import time

from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import ec,utils
import pymysql
from first_device import b64
from test_browser_owner import serve


def check(db,folder):
    uid=pwd.getpwnam("nobody").pw_uid
    gid=pwd.getpwnam("nobody").pw_gid
    path=folder/"owner.sock"
    os.chown(folder,uid,gid)
    subprocess.run(["openssl","req","-x509","-newkey","ec","-pkeyopt","ec_paramgen_curve:prime256v1",
                    "-nodes","-keyout",str(folder/"key"),"-out",str(folder/"cert"),"-days","1",
                    "-subj","/CN=localhost","-addext","subjectAltName=IP:127.0.0.1"],
                   check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    os.chown(folder/"key",uid,gid)
    context=ssl.create_default_context(cafile=str(folder/"cert"))
    with socket.socket() as a,socket.socket() as b:
        a.bind(("127.0.0.1",0));b.bind(("127.0.0.1",0))
        port,https=a.getsockname()[1],b.getsockname()[1]
    def server():
        os.setgroups([]); os.setgid(gid); os.setuid(uid)
        serve(db,path,port,https,folder,multiprocessing.Value("b",False),-1)
    proc=multiprocessing.Process(target=server)
    proc.start()
    approve=runpy.run_path(str(Path(__file__).resolve().parents[1]/"foundation/approve-first-device.py"))["approve"]
    def api(route,body=None,token="",expected=200,secure=True):
        client=(http.client.HTTPSConnection("127.0.0.1",https,context=context,timeout=5) if secure
                else http.client.HTTPConnection("127.0.0.1",port,timeout=5))
        try:
            client.request("GET" if body is None else "POST",route,None if body is None else json.dumps(body),
                           {"Content-Type":"application/json","X-Nexus-Key":token})
            res=client.getresponse();data=json.loads(res.read())
            assert res.status==expected,(route,res.status,expected)
            return data
        finally:
            client.close()
    def register(key,expected=200):
        der=key.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
        value=api("/browser/device/request",{"public_key":b64(der)},expected=expected)
        if expected==200: assert hashlib.sha256(der).hexdigest()==value["fingerprint"]
        return value
    def signature(key,challenge):
        data=base64.urlsafe_b64decode(challenge+"=")
        a,b=utils.decode_dss_signature(key.sign(data,ec.ECDSA(hashes.SHA256())))
        return b64(a.to_bytes(32,"big")+b.to_bytes(32,"big"))
    root=pymysql.connect(user="root",unix_socket=db,database="nexus",autocommit=True)
    try:
        for i in range(100):
            try:
                api("/browser/status");break
            except ConnectionRefusedError:
                time.sleep(.05)
        else: raise RuntimeError("no test server")
        first,other=ec.generate_private_key(ec.SECP256R1()),ec.generate_private_key(ec.SECP256R1())
        foreign,chosen=register(other),register(first)
        rid=chosen["request_id"];request={"request_id":rid}
        poll="/browser/device/claim"
        api(poll,request,expected=403,secure=False)
        assert api(poll,request,expected=202)=={"state":"pending"}
        try: approve(rid,foreign["fingerprint"],path,db,uid)
        except ValueError: pass
        else: raise AssertionError("incorrect fingerprint was approved")
        approve(rid,chosen["fingerprint"],path,db,uid)
        approve(rid,chosen["fingerprint"],path,db,uid)
        try: approve(foreign["request_id"],foreign["fingerprint"],path,db,uid)
        except ValueError: pass
        else: raise AssertionError("replaced selected device")
        # Expired approval, old installations, and an intervening personal
        # decision all fail closed. Only the disposable DB is rewound below.
        with root.cursor() as cur:
            cur.execute("UPDATE browser_first_approval SET expires_at=UTC_TIMESTAMP(6)-INTERVAL 1 SECOND")
            assert api(poll,request,expected=202)=={"state":"pending"}
            cur.execute("UPDATE browser_first_approval SET expires_at=UTC_TIMESTAMP(6)+INTERVAL 1 MINUTE")
            cur.execute("UPDATE browser_first_install SET created_at=UTC_TIMESTAMP(6)-INTERVAL 2 DAY")
            api(poll,request,expected=403)
            cur.execute("UPDATE browser_first_install SET created_at=UTC_TIMESTAMP(6)")
            cur.execute("SELECT principal FROM risk_console_binding")
            actor=cur.fetchone()[0]
            text="synthetic risk terms"
            cur.execute("CALL risk_owner_decide(%s,%s,%s,0,0)",(actor,hashlib.sha256(text.encode()).hexdigest(),text))
            api(poll,request,expected=403)
            cur.execute("DELETE FROM risk_owner_decision")
        assert api(poll,request)=={"state":"approved"}
        assert api(poll,{"request_id":foreign["request_id"]},expected=202)=={"state":"pending"}
        api(poll,dict(request,signature=signature(other,chosen["challenge"])),expected=403)
        proof=dict(request,signature=signature(first,chosen["challenge"]))
        with ThreadPoolExecutor(max_workers=2) as pool:
            def attempt():
                try: return api(poll,proof)["session"]
                except AssertionError as exc:
                    assert exc.args[0]==(poll,410,200)
                    return None
            tokens=list(pool.map(lambda _:attempt(), range(2)))
        assert len([s for s in tokens if s])==1
        token=next(s for s in tokens if s)
        api(poll,proof,expected=410)
        register(other,expected=403)
        api("/setup",token=token,expected=403)
        terms=api("/consent",token=token)
        assert not terms["accepted"] and terms["sequence"]==0
        with root.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM browser_first_approval WHERE consumed_at IS NOT NULL")
            assert cur.fetchone()==(1,)
            cur.execute("SELECT COUNT(*) FROM risk_owner_decision")
            assert cur.fetchone()==(0,)
        api("/consent",{"version":terms["version"],"sequence":terms["sequence"],"decision":"accept"},token)
        api("/setup",token=token)
        # Simulate an existing release that had no bootstrap seed. Grants stay shut.
        with root.cursor() as cur:
            cur.execute("DELETE FROM browser_first_install")
        register(first,expected=403)
        print("PASS HTTPS+P256, root-peer and DB approval of chosen fingerprint, 2 tabs, replay, independent consent, no historical seed")
    finally:
        root.close();proc.terminate();proc.join(6)


if __name__=="__main__":
    with tempfile.TemporaryDirectory(dir="/dev/shm") as folder:
        check(sys.argv[1],Path(folder))
    from test_personal_device import run
    run(sys.argv[1])
