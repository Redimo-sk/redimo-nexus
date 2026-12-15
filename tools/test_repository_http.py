# SPDX-License-Identifier: AGPL-3.0-only
"""HTTP integration for the project route, real Git, scoped catalog fixture and provenance."""
import base64
import contextlib
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'foundation'))
import project_repository as route
import release_source


class Store:
    active = True

    @contextlib.contextmanager
    def cursor(self):
        yield self

    def execute(self, query, args=()):
        self.args = args
        assert 'owner_console_threads' in query or "owner_console_organization WHERE kind='project'" in query

    def fetchone(self):
        return {'id':9} if self.active else None

    def fetchall(self):
        if self.args and self.args != ('7',):
            return []
        return [{'id':'7','label':'Project','thread_id':n} for n in (9,10)]


class RouteTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = self.root = Path(tmp.name)
        self.store = store = Store()
        (root/'SHA256SUMS').write_bytes(b'test\n')
        (root/'VERSION').write_text('1')
        class Handler(BaseHTTPRequestHandler):
            def do_GET(handler):
                route.handle(handler, 'GET', store, root, root)
            def do_POST(handler):
                route.handle(handler, 'POST', store, root, root)
            def respond(handler,status,payload):
                handler.send_response(status)
                handler.send_header('Content-Length', str(len(payload)))
                handler.end_headers()
                handler.wfile.write(payload)
            def log_message(handler,*args):
                pass
        self.server = ThreadingHTTPServer(('127.0.0.1',0),Handler)
        loop = threading.Thread(target=self.server.serve_forever,daemon=True)
        loop.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, suffix='', payload=None):
        conn = HTTPConnection(*self.server.server_address,timeout=10)
        try:
            conn.request('POST' if payload is not None else 'GET','/project-repository'+suffix,
                         None if payload is None else json.dumps(payload), {'Content-Type':'application/json'})
            response = conn.getresponse()
            return response.status,json.loads(response.read())
        finally:
            conn.close()

    def test_owner_catalog_denials_and_persistent_commit(self):
        status, catalog = self.request()
        self.assertEqual((status,catalog['projects']), (200,[{'id':7,'name':'Project','threads':[9,10]}]))
        self.assertEqual(self.request('?project=7&project=7')[0],400)
        self.assertEqual(self.request(payload={'project':8,'action':'init','revision':'uninitialized'})[0],404)
        self.assertFalse((self.root/'8').exists())
        status,r = self.request('?project=7')
        self.assertFalse(r['github']['connected'])
        revision=r['git']['revision']
        for action,args in [('init',{}),('add_file',{'path':'readme.md','content_base64':base64.b64encode(b'v1').decode()}),
                            ('stage',{'path':'readme.md'}),('commit',{'message':'First release'})]:
            status,r = self.request(payload={'project':7,'action':action,'revision':revision,**args})
            self.assertEqual(status,200,r)
            previous,revision=revision,r['git']['revision']
        self.assertEqual(self.request(payload={'project':7,'action':'commit','message':'Retry','revision':previous})[0],409)
        persisted=self.request('?project=7')[1]['git']
        self.assertEqual([x['subject'] for x in persisted['commits']],['First release'])
        self.store.active=False
        self.assertEqual(self.request('?project=7')[0],403)

    def test_provenance_matches_installed_bytes(self):
        digest=hashlib.sha256((self.root/'SHA256SUMS').read_bytes()).hexdigest()
        proof=self.root/'proof.json'
        proof.write_text(json.dumps({'manifest':digest,'commit':'a'*40}))
        release_source.install(self.root,proof,self.root)
        self.assertEqual(route.release_info(self.root,self.root)['commit'],'a'*40)
        (self.root/'SHA256SUMS').write_bytes(b'other\n')
        self.assertNotIn('commit',route.release_info(self.root,self.root))
        with self.assertRaises(ValueError):
            release_source.install(self.root,proof,self.root)

    def test_provenance_repository_gives_history_only_when_verified(self):
        # A3: the history link comes from the installation's verified provenance, never a fixed address.
        digest=hashlib.sha256((self.root/'SHA256SUMS').read_bytes()).hexdigest()
        proof=self.root/'proof.json'
        for bad in ['http://github.com/a/b','https://github.com/a/b/','https://github.com/a/b.git','https://github.com/a/..',
                    'https://example.org/a/b','https://u@github.com/a/b','https://github.com/a/b?x=1','https://github.com/a',
                    'https://github.com/-a/b',7,None]:
            proof.write_text(json.dumps({'manifest':digest,'commit':'b'*40,'repository':bad}))
            with self.assertRaises(ValueError,msg=repr(bad)):
                release_source.install(self.root,proof,self.root)
        proof.write_text(json.dumps({'manifest':digest,'commit':'b'*40,'repository':'https://github.com/owner-1/nexus.fork'}))
        release_source.install(self.root,proof,self.root)
        info=route.release_info(self.root,self.root)
        self.assertEqual(info['history_url'],'https://github.com/owner-1/nexus.fork/commits')
        self.assertEqual(info['github_url'],'https://github.com/owner-1/nexus.fork/commit/'+'b'*40)
        (self.root/(digest+'.json')).unlink()
        proof.write_text(json.dumps({'manifest':digest,'commit':'b'*40}))
        release_source.install(self.root,proof,self.root)
        info=route.release_info(self.root,self.root)
        self.assertNotIn('history_url',info)
        self.assertNotIn('github_url',info)

    def test_damaged_github_binding_preserves_local_commit_history_and_project_scope(self):
        status, data = self.request(payload={'project':7, 'action':'init', 'revision':'uninitialized'})
        self.assertEqual(status, 200)
        binding = self.root / '7' / '.git' / 'nexus-github.json'
        original = b'{"repository":"fixture/invalid","state":"unexpected fixture detail"'
        binding.write_bytes(original)
        status, data = self.request('?project=7')
        self.assertEqual(status, 200, data)
        state = data['github']
        self.assertEqual((state['state'], state['error']), ('unavailable', 'github_binding_unavailable'))
        self.assertIsNone(state['connected'])
        self.assertIsNone(state['repository'])
        self.assertEqual(state['capabilities'], dict.fromkeys(('fetch', 'pull', 'push', 'list_pr', 'draft_pr'), False))
        self.assertIsNone(state['pull_requests_error'])
        self.assertNotIn('fixture', json.dumps(state))
        for action,args in [('add_file',{'path':'readme.md','content_base64':'b2s='}),
                            ('stage',{'path':'readme.md'}),('commit',{'message':'Local work'})]:
            status, data = self.request(payload={'project':7,'action':action,'revision':data['git']['revision'],**args})
            self.assertEqual(status, 200, data)
        head = data['git']['head']
        status, data = self.request('?project=7')
        self.assertEqual((status, data['git']['head'], data['git']['commits'][0]['subject']), (200, head, 'Local work'))
        self.assertEqual(data['github'], state)
        self.assertEqual(self.request(payload={'project':7,'action':'github_disconnect','expected_repository':None}),
                         (409, {'error':'github_binding_unavailable'}))
        self.assertEqual(binding.read_bytes(), original)
        self.assertEqual(self.request('?project=8'), (404, {'error':'repository_project_unavailable'}))
        self.store.active=False
        self.assertEqual(self.request('?project=7'), (403, {'error':'personal_owner_required'}))

    def test_unavailable_binding_read_does_not_hide_unmanaged_repo(self):
        self.assertEqual(self.request(payload={'project':7,'action':'init','revision':'uninitialized'})[0], 200)
        with patch.object(route.project_github, '_load', side_effect=PermissionError("fixture detail")) as remote:
            status, data = self.request('?project=7')
            self.assertEqual((status, data['github']['error']), (200, 'github_binding_unavailable'))
            self.assertTrue(data['git']['initialized'])
            self.assertNotIn('fixture detail', json.dumps(data))
            remote.reset_mock()
            (self.root / '7' / '.git' / 'nexus-managed').unlink()
            self.assertEqual(self.request('?project=7'), (409, {'error':'unmanaged_repository'}))
            remote.assert_not_called()


if __name__=='__main__':
    unittest.main()
