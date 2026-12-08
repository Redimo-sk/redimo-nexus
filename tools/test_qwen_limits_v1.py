# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run with the published provider-limits-v1.schema.json as argv[1]. Requires jsonschema for QA only."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from uuid import uuid4

import jsonschema
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'foundation'))
import qwen_limits as q

SCHEMA = None


def account(state='ready'):
    return {'state': state, 'access_method': 'qwen_vault_api', 'provider': 'qwen', 'generation': 1,
            'account_id': str(uuid4()), 'connection_id': str(uuid4()), 'label': 'not for export'}


class Contract(unittest.TestCase):
    def validate(self, data):
        jsonschema.Draft202012Validator(SCHEMA, format_checker=jsonschema.Draft202012Validator.FORMAT_CHECKER).validate(data)
        return data

    def test_disconnect_and_invalidated_identity(self):
        a,b = account(),account()
        def snap(rows):
            return self.validate(q.from_k9_accounts({'accounts': rows}))['services']
        with patch('socket.socket',side_effect=AssertionError('network')):
            before = snap([a,b])
            self.assertEqual(len(before),2)
            self.assertNotEqual(before[0]['connection_id'],before[1]['connection_id'])
            self.assertEqual(snap([dict(a,state='removed'),b]),[before[1]])
            self.assertEqual(snap([b]),[before[1]])
            self.assertEqual(snap([]),[])
            b2 = dict(b,generation=2,connection_id=str(uuid4()))
            self.assertNotEqual(snap([b2])[0]['connection_id'],before[1]['connection_id'])
            for row in before:
                self.assertEqual(row['windows'],[{'window_id':'service','label':'Kvóta','status':'unknown','reason':'not_reported'}])
                for bare in (a['account_id'],b['account_id'],'not for export'):
                    self.assertNotIn(bare,json.dumps(row))
            # Login, rate limiting, supplied usage and an unverified reset do not prove a remaining quota.
            self.assertEqual(snap([dict(b,verified_at='unused',usage={'total_tokens':105},status=429,
                                        quota={'reset_at':1999999999})]),[before[1]])

    def test_methods_and_reasons(self):
        cid=str(uuid4())
        catalogue=json.loads((Path(__file__).resolve().parents[1]/'foundation/provider-access.json').read_text(encoding='utf-8'))
        methods=catalogue['providers']['qwen']['methods']
        self.assertEqual(set(q.SERVICES),{m['id'] for m in methods})
        for method in methods:
            for src,status,why in [('ready','unknown','not_reported'),('ambiguous','unknown','ambiguous_profile'),
                                   ('disconnected','unavailable','not_connected'),
                                   ('source_unavailable','unavailable','source_unavailable')]:
                s=q.service(cid,method['id'],state=src)
                self.validate({'version':1,'services':[s]})
                self.assertEqual((s['access_mode'],s['windows'][0]['status'],s['windows'][0]['reason']),
                                 (method['billing'],status,why))
                self.assertNotIn('scope',s['windows'][0])
                self.assertNotIn('value',s['windows'][0])

    def test_duplicate_or_unbound_connections(self):
        a=account()
        for bad in ([a,a], [a,dict(a,account_id=str(uuid4()))], [dict(a,connection_id='not-a-local-uuid')],
                    [dict(a,provider='other')], [dict(a,generation=True)]):
            with self.assertRaises(ValueError):
                q.from_k9_accounts({'accounts':bad})
        self.assertEqual(q.from_k9_accounts({'accounts':[dict(a,connection_id=None)]}),{'version':1,'services':[]})
        with self.assertRaises(ValueError):
            q.from_k9_accounts({'error':'vault_unavailable'})


if __name__ == '__main__':
    SCHEMA=json.loads(Path(sys.argv.pop(1)).read_text(encoding='utf-8-sig'))
    unittest.main()
