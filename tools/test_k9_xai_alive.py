#!/usr/bin/python3 -I
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K9 2001386: the alive action of the xAI adapter (decision A of 2001367, foundation/k9-adapter-xai_vault_api.py).

Synthetic key and a synthetic origin only. Alive sends one GET of the documented model list with no body and no
prompt, answers OK and returns nothing of the list."""
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
ADAPTER = ROOT / 'foundation' / 'k9-adapter-xai_vault_api.py'
KEY = 'xai-syntheticAliveKey0001'
CONNECTION = '0f8e2c1a-6b3d-4e5f-9a7b-1c2d3e4f5a6b'
LIST = b'{"object":"list","data":[{"id":"grok-synthetic","object":"model","owned_by":"xai"}]}'

SPEC = importlib.util.spec_from_file_location('k9_adapter_xai_alive_test', ADAPTER)
xai = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(xai)


def request(**change):
    out = {'model': '', 'prompt': '', 'connection_id': CONNECTION}
    out.update(change)
    return out


class Response:
    def __init__(self, status, body):
        self.status, self.body = status, body

    def read(self, limit=-1):
        return self.body if limit < 0 else self.body[:limit]


class Origin:
    """A synthetic HTTPSConnection: records every request and answers one prepared response."""

    def __init__(self, status=200, body=LIST, error=None):
        self.status, self.body, self.error, self.calls = status, body, error, []

    def __call__(self, host, timeout=None):
        self.calls.append({'host': host, 'timeout': timeout})
        return self

    def request(self, method, path, body=None, headers=None):
        self.calls[-1].update(method=method, path=path, body=body, headers=dict(headers or {}))

    def getresponse(self):
        if self.error is not None:
            raise self.error
        return Response(self.status, self.body)

    def close(self):
        self.calls[-1]['closed'] = True


class XaiAlive(unittest.TestCase):
    def alive(self, origin, key=KEY, model='', doc=None):
        with mock.patch.object(xai.http.client, 'HTTPSConnection', origin):
            return xai.run('alive', model, key, request() if doc is None else doc)

    def refused(self, code, origin, **kwargs):
        with self.assertRaises(xai.Refused) as caught:
            self.alive(origin, **kwargs)
        self.assertEqual(str(caught.exception), code)

    def test_one_get_of_the_model_list_and_only_ok(self):
        origin = Origin()
        self.assertEqual(self.alive(origin), 'OK')
        self.assertEqual(len(origin.calls), 1)
        call = origin.calls[0]
        self.assertEqual((call['host'], call['method'], call['path'], call['body']),
                         ('api.x.ai', 'GET', '/v1/models', None))
        self.assertEqual(call['headers'], {'Authorization': 'Bearer ' + KEY, 'Accept': 'application/json'})
        self.assertLessEqual(call['timeout'], 15)
        self.assertTrue(call.get('closed'))
        self.assertEqual(self.alive(Origin(body=b'{"data":[]}')), 'OK')

    def test_refused_before_any_request(self):
        cases = (('grok-4.7', None, KEY, 'provider_failed'),
                 ('', request(model='grok-4.7'), KEY, 'provider_failed'),
                 ('', request(prompt='Reply with the single word OK.'), KEY, 'provider_failed'),
                 ('', request(connection_id=''), KEY, 'provider_failed'),
                 ('', request(connection_id='not-a-uuid'), KEY, 'provider_failed'),
                 ('', request(connection_id=CONNECTION.upper()), KEY, 'provider_failed'),
                 ('', request(connection_id=7), KEY, 'provider_failed'),
                 ('', dict(request(), extra=1), KEY, 'provider_failed'),
                 ('', 'not a request', KEY, 'provider_failed'),
                 ('', None, 'not-an-xai-key', 'provider_rejected_key'),
                 ('', None, '', 'provider_rejected_key'))
        for model, doc, key, code in cases:
            with self.subTest(model=model, doc=doc, key=key):
                origin = Origin()
                self.refused(code, origin, key=key, model=model, doc=doc)
                self.assertEqual(origin.calls, [])

    def test_answers_of_the_origin(self):
        cases = ((401, b'{}', 'provider_rejected_key'), (403, b'{}', 'provider_failed'),
                 (404, b'{}', 'provider_failed'), (408, b'{}', 'provider_timeout'),
                 (504, b'{}', 'provider_timeout'), (429, b'{}', 'provider_unreachable'),
                 (500, b'{}', 'provider_unreachable'), (302, b'{}', 'provider_failed'),
                 (200, b'not json', 'provider_invalid_output'), (200, b'[]', 'provider_invalid_output'),
                 (200, b'{"object":"list"}', 'provider_invalid_output'),
                 (200, b'{"data":{}}', 'provider_invalid_output'),
                 (200, b'{"error":"synthetic","data":[]}', 'provider_invalid_output'),
                 (200, b'{"data":[' + b'0,' * (xai.MAX_RESPONSE // 2) + b'0]}', 'provider_invalid_output'))
        for status, body, code in cases:
            with self.subTest(status=status, body=body[:40]):
                origin = Origin(status, body)
                self.refused(code, origin)
                self.assertEqual(len(origin.calls), 1)

    def test_network_failures(self):
        for error, code in ((TimeoutError(), 'provider_timeout'), (OSError('synthetic'), 'provider_unreachable'),
                            (xai.http.client.HTTPException('synthetic'), 'provider_unreachable')):
            with self.subTest(error=type(error).__name__):
                origin = Origin(error=error)
                self.refused(code, origin)
                self.assertTrue(origin.calls[0].get('closed'))

    def test_main_prints_exactly_ok_and_drops_the_key(self):
        origin, out = Origin(), io.StringIO()
        env = {'XAI_API_KEY': KEY, 'NEXUS_K9_REQUEST_FILE': str(xai.WORKDIR / 'request-synthetic')}
        with mock.patch.object(xai, 'read_request', return_value=request()), \
                mock.patch.object(sys, 'argv', ['k9-adapter-xai_vault_api', 'alive', '']), \
                mock.patch.dict(os.environ, env), \
                mock.patch.object(xai.http.client, 'HTTPSConnection', origin), \
                mock.patch('sys.stdout', out):
            self.assertEqual(xai.main(), 0)
            self.assertNotIn('XAI_API_KEY', os.environ)
        self.assertEqual(json.loads(out.getvalue()), {'text': 'OK'})
        self.assertNotIn(KEY, out.getvalue())
        self.assertEqual(len(origin.calls), 1)

    def test_probe_and_work_keep_their_rules(self):
        """Alive changes no other action: an empty model is still refused for probe and work before any request."""
        for action in ('probe', 'work'):
            origin = Origin()
            with mock.patch.object(xai.http.client, 'HTTPSConnection', origin):
                with self.assertRaises(xai.Refused) as caught:
                    xai.run(action, '', KEY, request())
            self.assertEqual((str(caught.exception), origin.calls), ('model_unavailable', []))


if __name__ == '__main__':
    unittest.main()
