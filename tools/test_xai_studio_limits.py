# SPDX-License-Identifier: AGPL-3.0-only
"""Only data from the currently authorized xAI selections is contributed to Studio."""
from unittest import TestCase
from unittest.mock import patch
from test_grok_limits_v1 import A, B, record
import grok_account
from grok_limits import studio_services

class SelectedCursor:
    def __init__(self, rows): self.rows = rows
    def execute(self, query):
        assert query.lstrip().startswith('SELECT ')
        for term in ('owner_console_threads','owner_readiness_scope','owner_readiness_windows',
                     "thread_key='first'","s.provider_key='grok'",'s.identity_ok=1',
                     'w.thread_id=s.thread_id','BINARY w.connection_id=BINARY s.connection_id'):
            assert term in query
    def fetchall(self): return self.rows

class Studio(TestCase):
    def test_device_zero_and_unmeasured_api_share_no_values(self):
        a,b = record(A,0),record(B,82)
        b.update(access_mode='api',access_method='xai_api',evidence='official_api')
        with patch.object(grok_account,'cached_limit_details',return_value=None), \
             patch('grok_native.connect',side_effect=AssertionError):
            for rows in ([a,b],[b,a]):
                services={s['connection_id']:s for s in studio_services(SelectedCursor(rows))}
                self.assertEqual(services[A]['windows'][0]['value'],0)
                self.assertIn('resets_at',services[A]['windows'][0])
                self.assertEqual(services[B]['windows'][0]['reason'],'not_reported')
                self.assertNotIn('resets_at',services[B]['windows'][0])
                self.assertNotIn('value',services[B]['windows'][0])
                for s in services.values():
                    self.assertNotIn('resets',s)
                    self.assertFalse(any(f['id'].startswith('nexus.billing.') for f in s.get('context',{}).get('facts',[])))

    def test_disconnect_unknown_route_or_ambiguous_binding(self):
        self.assertEqual(studio_services(SelectedCursor([])),[])
        for route in ('grok_browser','grok_cloud'):
            self.assertEqual(studio_services(SelectedCursor([dict(record(A,1),access_method=route)])),[])
        row=record(A,5)
        s,=studio_services(SelectedCursor([row,row]))
        self.assertEqual(s['windows'][0]['reason'],'ambiguous_profile')
        self.assertNotIn('context',s)
        self.assertEqual(studio_services(SelectedCursor([dict(row,connection_id='invalid')])),[])
    def test_database_failure_does_not_replay_a_previous_result(self):
        with patch.object(SelectedCursor,'fetchall',side_effect=RuntimeError('test database unavailable')):
            with self.assertRaises(RuntimeError): studio_services(SelectedCursor([]))
