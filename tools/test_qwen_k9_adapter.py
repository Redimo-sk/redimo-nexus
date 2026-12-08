# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Offline adapter contract checks. The test process never creates a network socket."""
import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import secrets
import unittest
from unittest.mock import patch

ADAPTER = Path(__file__).resolve().parents[1] / 'foundation/k9-adapter-qwen_vault_api.py'
fn = runpy.run_path(str(ADAPTER))
MODEL = 'qwen-plus'


class Contract(unittest.TestCase):
    def setUp(self):
        self.key = 'sk-ws-' + secrets.token_hex(16)

    def simulate(self, status, raw, action='work', error=None):
        output = io.StringIO()
        with patch.dict(os.environ, {'OPENAI_API_KEY': self.key}), patch.dict(
                fn['main'].__globals__, {'request': lambda a, m: 'QA'}), patch.object(
                fn['http'].client, 'HTTPSConnection') as connect, contextlib.redirect_stdout(output):
            transport = connect.return_value
            response = transport.getresponse.return_value
            response.status, response.read.return_value = status, raw
            rc = fn['main']([action, MODEL])
            connect.assert_called_once_with(fn['HOST'], timeout=40 if action == 'probe' else 240)
            transport.request.assert_called_once()
            args, kw = transport.request.call_args
            self.assertEqual(args, ('POST', fn['ROUTE']))
            self.assertTrue(kw['headers']['Authorization'] == 'Bearer ' + self.key)
            self.assertEqual(json.loads(kw['body']), {'model': MODEL, 'stream': False,
                                                     'messages': [{'role': 'user', 'content': 'QA'}]})
            transport.close.assert_called_once()
            if status != 200:
                response.read.assert_not_called()
        self.assertNotIn(self.key, output.getvalue())
        self.assertEqual(len(output.getvalue().splitlines()), 1)
        self.assertEqual(rc, int(error is not None))
        return json.loads(output.getvalue())

    def test_errors_are_safe_and_no_request_is_retried(self):
        for status, code in ((302, 'provider_failed'), (401, 'provider_rejected_key'), (403, 'provider_rejected_key'),
                             (404, 'model_unavailable'), (429, 'provider_unreachable'), (503, 'provider_unreachable'),
                             (504, 'provider_timeout')):
            with self.subTest(status=status):
                self.assertEqual(self.simulate(status, self.key.encode(), error=code), {'error': code})

    def test_completion_and_probe(self):
        def answer(text, model=MODEL, reason='stop', **extra):
            return json.dumps({'model': model, 'choices': [{'finish_reason': reason, 'message': {
                'role': 'assistant', 'content': text, **extra}}]}).encode()
        self.assertEqual(self.simulate(200, answer('Ahoj')), {'text': 'Ahoj'})
        self.assertEqual(self.simulate(200, answer('OK'), 'probe'), {'text': 'OK'})
        for action, raw in [('probe', answer('other')), ('work', answer(self.key)), ('work', answer('')),
                            ('work', answer('text', reason='length')), ('work', answer('ok', model='qwen-other')),
                            ('work', answer('x', tool_calls=[{}])), ('work', b'{}'), ('work', b'['),
                            ('work', b'x' * (fn['LIMIT'] + 1))]:
            self.assertEqual(self.simulate(200, raw, action, error=True), {'error': 'provider_invalid_output'})

    def test_unusable_key_or_missing_model_never_calls_transport(self):
        for key, model, why in ((self.key, '', 'model_unavailable'), ('', MODEL, 'provider_rejected_key'),
                                ('sk-' + secrets.token_hex(16) + ' x', MODEL, 'provider_rejected_key')):
            with patch.dict(os.environ, {'OPENAI_API_KEY': key}), patch.object(fn['http'].client, 'HTTPSConnection') as c:
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.assertNotEqual(fn['main'](['work', model]), 0)
                c.assert_not_called()
                self.assertEqual(json.loads(out.getvalue()), {'error': why})

    def test_the_kind_of_key_is_left_to_the_provider(self):
        # K9 judges no account and no kind of authorization (K9 brief, 8. 12. 2026): a key of any kind in the key
        # format reaches QwenCloud unchanged, which alone accepts it or answers 401/403 (provider_rejected_key in
        # test_errors_are_safe_and_no_request_is_retried).
        ok = json.dumps({'model': MODEL, 'choices': [{'finish_reason': 'stop', 'message': {
            'role': 'assistant', 'content': 'Ahoj'}}]}).encode()
        for prefix in ('sk-sp-', 'sk-ws-', 'sk-'):
            with self.subTest(prefix=prefix):
                self.key = prefix + secrets.token_hex(16)
                self.assertEqual(self.simulate(200, ok), {'text': 'Ahoj'})


if __name__ == '__main__':
    unittest.main()
