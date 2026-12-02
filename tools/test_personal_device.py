# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Disposable database provided by test-manager-bootstrap.sh device."""
import base64
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import multiprocessing
import os
import pwd
from unittest.mock import patch

from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import ec,utils
import pymysql
from browser_owner import BrowserSessions
from first_device import DeviceError,FirstDevice,b64
from maria_owner import OwnerStore


def service(pipe,db,uid,gid):
    os.setgroups([]);os.setgid(gid);os.setuid(uid)
    sessions=BrowserSessions(lambda actual: actual==uid,lambda actual,instance: actual==uid)
    devices=FirstDevice(OwnerStore(db),sessions)
    while True:
        action,payload,tls=pipe.recv()
        if action=="stop": break
        try:
            if action=="code":
                with patch("browser_owner.eligible_terminal",return_value=True):
                    result=sessions.console_action(b"BROWSER_ISSUE\n",os.getpid(),uid)
            elif action in ("uid","logout"):
                result=sessions.uid(payload,revoke=action=="logout")
            elif action=="revoke":
                with patch("browser_owner.eligible_terminal",return_value=True):
                    result=sessions.console_action(b"BROWSER_REVOKE\n",os.getpid(),uid)
            elif action=="expire":
                devices.pending[payload]["expiry"]=0
                result=True
            else:
                result=devices.personal(payload,tls,action=="claim")
            pipe.send((200,result))
        except DeviceError as exc:
            pipe.send((exc.status,None))


def check_transport():
    import lan_tls
    with TemporaryDirectory() as work:
        root=Path(work)
        cfg=root/"config.json"
        digest=hashlib.sha256(b"public test certificate").hexdigest()
        host="owner.example:8443"
        handler=SimpleNamespace(https=lambda:True,headers={"Host":host})
        receipt=root/"public.json"
        receipt.write_text(json.dumps({"url":"https://"+host+"/","sha256":digest}))
        with patch.object(lan_tls,"CONFIG",cfg),patch.object(lan_tls,"RUN",root):
            for mode,name,authority,accepted in (("vault","owner.example",host,True),
                    ("temporary","owner.example",host,False),("vault","owner.example","127.0.0.1:8443",False),
                    ("vault","other.example","other.example:8443",False)):
                cfg.write_text(json.dumps({"mode":mode,"hostname":name}))
                handler.headers["Host"]=authority
                try:
                    assert FirstDevice.direct_certificate(handler)==digest
                except DeviceError:
                    assert not accepted
                else:
                    assert accepted


def run(db):
    check_transport()
    account=pwd.getpwnam("nobody")
    uid,gid=account.pw_uid,account.pw_gid
    proc=pipe=None
    def restart():
        nonlocal proc,pipe
        if proc:
            pipe.send(("stop",None,None));proc.join(6);assert proc.exitcode==0;pipe.close()
        pipe,child=multiprocessing.Pipe()
        proc=multiprocessing.Process(target=service,args=(child,db,uid,gid));proc.start();child.close()
    tls=hashlib.sha256(b"synthetic TLS certificate").hexdigest()
    def call(op,body=None,expect=200,cert=tls):
        pipe.send((op,body,cert))
        assert pipe.poll(7),"missing fixture reply"
        status,value=pipe.recv()
        assert status==expect,(op,status,expect)
        return value
    def new():
        return ec.generate_private_key(ec.SECP256R1())
    def start(op,key,cert=tls):
        public=key.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
        return call("request",{"operation":op,"public_key":b64(public)},cert=cert)
    def signed(op,challenge,key):
        der=key.sign(base64.urlsafe_b64decode(challenge["challenge"]+"="),ec.ECDSA(hashes.SHA256()))
        a,b=utils.decode_dss_signature(der)
        return {"operation":op,"request_id":challenge["request_id"],"signature":b64(a.to_bytes(32,"big")+b.to_bytes(32,"big"))}
    def prove(op,key,cert=tls,expect=200):
        body=signed(op,start(op,key,cert),key)
        if op=="enroll": body["code"]=call("code")
        return call("claim",body,expect,cert)
    admin=pymysql.connect(user="root",unix_socket=db,database="nexus",autocommit=True)
    try:
        restart()
        key,other=new(),new()
        prove("resume",other,expect=403)
        proof=signed("enroll",start("enroll",key),key)
        proof["code"]="A"*26
        call("claim",proof,403)
        first=prove("enroll",key)["session"]
        assert call("uid",first)==uid
        restart()
        assert call("uid",first) is None
        expired=start("resume",key)
        call("expire",expired["request_id"])
        call("claim",signed("resume",expired,key),410)
        challenge=start("resume",key)
        call("claim",signed("resume",challenge,other),403)
        body=signed("resume",start("resume",key),key)
        token=call("claim",body)["session"];call("claim",body,410)
        assert call("uid",token)==uid
        prove("resume",key,cert="f"*64,expect=403)
        with admin.cursor() as cur:
            cur.execute("UPDATE person SET is_active=0 WHERE id=(SELECT owner_id FROM risk_owner_install WHERE singleton=1)")
            assert call("uid",token) is None
            cur.execute("UPDATE person SET is_active=1 WHERE id=(SELECT owner_id FROM risk_owner_install WHERE singleton=1)")
        assert prove("forget",key)=={"forgotten":True}
        assert call("uid",token) is None
        prove("resume",key,expect=403)
        logged=prove("enroll",key)["session"]
        assert call("logout",logged)==uid
        prove("resume",key,expect=403)
        prove("enroll",key)
        prove("enroll",other)
        assert call("revoke")=="OK"
        prove("resume",key,expect=403)
        prove("resume",other,expect=403)
        prove("enroll",key)
        with admin.cursor() as cur:
            cur.execute("UPDATE browser_owner_device SET expires_at=UTC_TIMESTAMP(6)-INTERVAL 1 SECOND")
        prove("resume",key,expect=403)
        print("PASS personal-code enrollment, separate process restart, wrong key/replay/expiry/certificate/owner, single-device revoke")
    finally:
        if proc and proc.is_alive():
            pipe.send(("stop",None,None));proc.join(5)
            if proc.is_alive(): proc.terminate();proc.join(5)
        if pipe: pipe.close()
        admin.close()
