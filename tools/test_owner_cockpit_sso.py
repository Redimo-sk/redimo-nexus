# SPDX-License-Identifier: AGPL-3.0-only
"""Isolated broker contract. No installed account, DB, PAM configuration or provider access."""
from email.message import Message
import json
from pathlib import Path
import secrets
import socket
import sys
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"foundation"))
import owner_password as broker
from wsproto import WSConnection, ConnectionType
from wsproto.events import AcceptConnection, Request, TextMessage


class BrokerCheck(unittest.TestCase):
    def setUp(self):
        self.name = b"fixture-owner"
        self.uid = 23001
        self.secret = bytearray(secrets.token_bytes(16).hex(),"ascii")
        self.handle = secrets.token_urlsafe(34)
        self.headers = Message()
        self.headers["Set-Cookie"] = broker.COOKIE+"="+self.handle+"; HttpOnly; Path=/"

    def test_one_authentication_or_preflight_fallback(self):
        for case in ("valid", "legacy", "bad_password", "mfa", "other_body_user", "no_cookie",
                     "ambiguous_cookie", "wrong_identity", "revoked_cookie", "policy_changed", "account_denied",
                     "lost_response"):
            with self.subTest(case=case):
                basic = []
                checked_cookie = []
                headers = self.headers.copy() if hasattr(self.headers,"copy") else Message()
                if not headers.get_all("Set-Cookie") and case != "no_cookie":
                    headers["Set-Cookie"] = self.headers["Set-Cookie"]
                if case=="ambiguous_cookie":
                    headers["Set-Cookie"]=self.headers["Set-Cookie"]
                def get(data,deadline):
                    if not data:
                        return 401,Message(),b"{}"
                    if "Cookie" in data:
                        checked_cookie.append(data["Cookie"]==broker.COOKIE+"="+self.handle)
                        return (401 if case=="revoked_cookie" else 200),Message(),b"{}"
                    basic.append("Authorization" in data)
                    if case=="lost_response":
                        raise ConnectionResetError
                    if case in ("bad_password","mfa"):
                        return 401,Message(),b"{}"
                    return 200,headers,b'{"user":"other"}' if case=="other_body_user" else b'{}'
                with patch.object(broker,"load_policy_check") as loader, patch.object(broker,"call_pam",return_value=True) as pam, \
                     patch.object(broker,"account_allowed",return_value=case!="account_denied") as account, \
                     patch.object(broker,"local_get",side_effect=get), \
                     patch.object(broker,"cockpit_identity",return_value=case!="wrong_identity"):
                    loader.return_value.side_effect=[None if case=="legacy" else ("invocation",),
                                                    ("different" if case=="policy_changed" else "invocation",)]
                    if case in ("legacy","valid","bad_password","mfa","account_denied"):
                        ok, handle = broker.cockpit_or_pam(self.name,self.uid,self.secret)
                        self.assertEqual(ok,case in ("legacy","valid"))
                        self.assertTrue(handle==self.handle if case=="valid" else handle is None)
                    else:
                        with self.assertRaises(OSError):
                            broker.cockpit_or_pam(self.name,self.uid,self.secret)
                    self.assertEqual(len(basic),0 if case=="legacy" else 1)
                    self.assertEqual(pam.call_count,int(case=="legacy"))
                    self.assertEqual(account.call_count,int(case in ("valid","account_denied")))

    def test_private_identity_readback(self):
        for who, uid in ((self.name.decode(),self.uid),("someone-else",self.uid),(self.name.decode(),self.uid+1)):
            with self.subTest(who=who,uid=uid):
                client,server=socket.socketpair()
                errors=[]
                def fixture():
                    wire=WSConnection(ConnectionType.SERVER)
                    def emit(event):
                        server.sendall(wire.send(event))
                    def packet(channel,msg):
                        emit(TextMessage(data=channel+"\n"+json.dumps(msg)))
                    try:
                        with server:
                            server.settimeout(4)
                            while data:=server.recv(8192):
                                wire.receive_data(data)
                                for e in wire.events():
                                    if isinstance(e,Request):
                                        self.assertEqual(e.target,"/cockpit+nexus/socket")
                                        self.assertEqual(e.subprotocols,["cockpit1"])
                                        self.assertTrue(dict(e.extra_headers)[b"cookie"]==(broker.COOKIE+"="+self.handle).encode())
                                        self.assertNotIn(b"authorization",dict(e.extra_headers))
                                        emit(AcceptConnection(subprotocol="cockpit1"))
                                        packet("",{"command":"init","version":1})
                                    elif isinstance(e,TextMessage):
                                        channel,raw=e.data.split("\n",1)
                                        cmd=json.loads(raw)
                                        if cmd.get("command")=="open":
                                            self.assertEqual(cmd,{"command":"open","channel":"identity","payload":"dbus-json3","bus":"internal","host":"localhost"})
                                        if "call" in cmd:
                                            self.assertEqual(cmd["call"],["/user","org.freedesktop.DBus.Properties","GetAll",["cockpit.User"]])
                                            self.assertEqual(channel,"identity")
                                            packet(channel,{"id":"1","reply":[[{"Name":{"t":"s","v":who},"Id":{"t":"i","v":uid}}]]})
                                        if cmd.get("command")=="close":
                                            return
                    except BaseException as e:
                        errors.append(e)
                thread=threading.Thread(target=fixture)
                thread.start()
                with patch.object(broker,"local_cockpit",return_value=client):
                    result=broker.cockpit_identity(self.handle,self.name,self.uid,time.monotonic()+3)
                thread.join(5)
                self.assertFalse(thread.is_alive())
                if errors:
                    raise errors[0]
                self.assertEqual(result,who==self.name.decode() and uid==self.uid)

if __name__=="__main__":
    unittest.main()

