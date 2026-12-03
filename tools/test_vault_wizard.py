# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Real loopback HTTP through the normal owner handler, with synthetic DB and SSH identity."""
import contextlib
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import io
import json
from pathlib import Path
import queue
import secrets
import sys
import threading
import unittest
from unittest.mock import patch, Mock

src=Path(__file__).resolve().parents[1]/'foundation'
sys.path.insert(0,str(src))
import nexus
import onboarding
import vault_health


class TestHTTP(unittest.TestCase):
    def exercise(self,owner_socket):
        active=True
        accepted=False
        key=secrets.token_urlsafe(32)
        started=queue.Queue()
        class Server(ThreadingHTTPServer):
            def serve_forever(self):
                started.put(self)
                super().serve_forever(.01)
        class Access:
            def __init__(self,*_):pass
            def valid(self,token):return token==key
            def uid(self,token):return 1001 if self.valid(token) else None
            def close(self):pass
        class Store:
            def __init__(self,*_):pass
            def schema_state(self):return {"state":"ok","reasons":[]}
            def schema_status(self):return {"state":"ok","reasons":[]}
            @contextlib.contextmanager
            def cursor(self):
                cur=Mock()
                cur.fetchone.return_value={'id':1} if active else None
                yield cur

        def get(server, route, token=None, method='GET'):
            c=HTTPConnection('127.0.0.1',server.server_port,timeout=3)
            c.request(method,route,headers={'X-Nexus-Key':token} if token else {})
            r=c.getresponse()
            body=r.read()
            c.close()
            return r.status,body
        args=['nexus','--no-browser','--mariadb-socket','fixture']
        if owner_socket:args+=['--owner-socket','fixture']
        out=io.StringIO()
        with patch.object(nexus.risk_consent,'unix_actor',return_value='unix:1001:fixture'), patch.object(
                nexus.risk_consent.Consent,'snapshot',side_effect=lambda actor:{'accepted':accepted}), patch.object(nexus,'ThreadingHTTPServer',Server), patch.object(nexus,'HTTPServer',Server),patch.object(nexus,'OwnerAccess',Access),patch.object(nexus,'OwnerStore',Store),patch.object(onboarding,'Onboarding',Mock()),patch.object(sys,'argv',args),contextlib.redirect_stdout(out),patch.object(vault_health,'snapshot',return_value={'state':'ready'}) as health:
            t=threading.Thread(target=nexus.main,daemon=True);t.start()
            srv=started.get(timeout=5)
            try:
                self.assertEqual(get(srv,'/vault/status')[0],403)
                self.assertEqual(get(srv,'/state')[0],403)
                if owner_socket:
                    status,body=get(srv,'/vault/status',key)
                    self.assertEqual((status,json.loads(body)),(403,{'error':'risk_consent_required'}))
                    health.assert_not_called()
                    accepted=True
                    for state in sorted(vault_health.STATES):
                        health.return_value={'state':state}
                        status,body=get(srv,'/vault/status',key)
                        self.assertEqual(status,200)
                        self.assertEqual(json.loads(body),{'state':state})
                    self.assertNotEqual(get(srv,'/vault/status',key,'POST')[0],200)
                    active=False
                    self.assertEqual(get(srv,'/vault/status',key)[0],403)
                else:
                    legacy=out.getvalue().split('/#')[-1].strip()
                    self.assertTrue(legacy)
                    self.assertEqual(get(srv,'/vault/status',legacy)[0],403)
                    health.assert_not_called()
            finally:
                srv.shutdown();t.join(3)

    def test_owner(self):self.exercise(True)
    def test_fallback(self):self.exercise(False)


if __name__=='__main__':unittest.main()
