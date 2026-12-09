# SPDX-License-Identifier: AGPL-3.0-only
"""Run with NEXUS_LIMITS_SCHEMA pointing to the published provider-limits-v1.schema.json."""
from datetime import datetime, timedelta
from decimal import Decimal
import json
import os
from pathlib import Path
import sys
import unittest
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'foundation'))
from grok_limits import read_service

A, B = (str(UUID(int=n)) for n in (1, 2))
T = datetime(2030, 1, 15, 9)


def record(cid, used):
    return dict(connection_id=cid, access_mode='subscription', access_method='grok_device',
                measured_at=T, bound_at=T-timedelta(days=1), window_at=T, now_utc=T,
                identity_ok=1, authenticated=1, evidence='official_app', bound_evidence=1,
                source='device_app', window_absent=0, error_code=None, remaining_amount=None,
                used_pct=used, resets_at=T+timedelta(days=3), fresh_seconds=120)


class Cursor:
    def __init__(self, dataset):
        self.dataset = dataset

    def execute(self, query, params):
        assert query.lstrip().startswith('SELECT ') and 'owner_readiness_scope' in query
        self.selection = params

    def fetchall(self):
        return self.dataset.get(self.selection, [])


class Limits(unittest.TestCase):
    def setUp(self):
        self.a, self.b = record(A, Decimal('0.0')), record(B, Decimal('74.6'))
        self.db = Cursor({(7, A): [self.a], (7, B): [self.b]})

    def read(self, cid, **changes):
        target = self.a if cid == A else self.b
        target.update(changes)
        return read_service(self.db, 7, cid)

    def test_connections_independent_both_orders(self):
        for order in ((A,B), (B,A)):
            services = [self.read(cid) for cid in order]
            self.assertEqual([s['connection_id'] for s in services], list(order))
            for s in services:
                w = s['windows'][0]
                self.assertEqual(w['value'], 0 if s['connection_id'] == A else 74.6)
                self.assertEqual(w['scope']['connection_id'], s['connection_id'])
                self.assertEqual(w['scope']['kind'], 'connection')
                self.assertEqual(w['quantity'], 'used')
                self.assertEqual(w['unit'], 'percent')
                self.assertEqual(w['valid_until'], '2030-01-15T09:02:00.000Z')
                self.assertEqual(w['resets_at'], '2030-01-18T09:00:00.000Z')
                self.assertNotIn('total', w)
        del self.db.dataset[7, A]
        self.assertIsNone(self.read(A))
        self.assertEqual(self.read(B)['windows'][0]['value'], 74.6)
        self.assertIsNone(read_service(self.db, 8, B))

    def test_api_never_uses_subscription_measurement(self):
        # Even with a valid-looking numeric subscription row for the API connection.
        api = self.read(B, access_mode='api', access_method='xai_vault_api')
        self.assertEqual((api['connection_id'],api['access_mode'],api['service_id']),(B,'api','api'))
        w = api['windows'][0]
        self.assertEqual((w['status'], w['reason']), ('unknown', 'not_reported'))
        self.assertNotIn('value', w)
        self.assertEqual(self.read(A)['windows'][0]['value'], 0)
        self.assertIsNone(self.read(B, access_method='xai_api'))

    def test_unavailable_stale_ambiguous_never_keep_value(self):
        for fields, reason in [
                ({'bound_evidence':0},'ambiguous_profile'), ({'identity_ok':0},'ambiguous_profile'),
                ({'authenticated':0},'not_connected'), ({'window_at':None},'source_unavailable'),
                ({'now_utc':T+timedelta(seconds=120)},'expired'),
                ({'now_utc':T+timedelta(seconds=2),'resets_at':T+timedelta(seconds=2)},'expired'),
                ({'measured_at':T+timedelta(seconds=1)},'expired'),
                ({'now_utc':T-timedelta(seconds=1)},'source_unavailable'),
                ({'used_pct':Decimal('NaN')},'source_unavailable'), ({'used_pct':101},'source_unavailable'),
                ({'remaining_amount':0},'source_unavailable'), ({'error_code':'bad'},'source_unavailable')]:
            with self.subTest(fields=fields):
                self.a.update(record(A, 100))
                self.assertEqual(self.read(A)['windows'][0]['value'], 100)
                w = self.read(A, **fields)['windows'][0]
                self.assertEqual(w['reason'], reason)
                self.assertNotIn('value', w)
        self.db.dataset[7,A]=[self.a, self.a]
        self.assertEqual(self.read(A)['windows'][0]['reason'],'ambiguous_profile')
        self.db.dataset[7,A]=[self.b]
        self.assertIsNone(self.read(A))
        with self.assertRaises(ValueError):
            read_service(self.db,7,'other-profile')

    @unittest.skipUnless(os.environ.get('NEXUS_LIMITS_SCHEMA'), 'published v1 schema not supplied')
    def test_public_schema(self):
        from jsonschema import Draft202012Validator, FormatChecker
        schema = json.loads(Path(os.environ['NEXUS_LIMITS_SCHEMA']).read_bytes())
        validator = Draft202012Validator(schema, format_checker=FormatChecker())
        for fields in ({}, {'identity_ok':0}, {'now_utc':T+timedelta(seconds=120)},
                       {'access_mode':'api','access_method':'xai_vault_api'}, {'authenticated':0}):
            self.b.update(record(B, Decimal('65.8')))
            validator.validate(dict(version=1, services=[self.read(A),self.read(B, **fields)]))


if __name__ == '__main__':
    unittest.main()
