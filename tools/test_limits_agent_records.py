# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Synthetic paired-owner tests. Neither credentials nor MariaDB are required."""
from datetime import datetime, timedelta
from pathlib import Path
import json
import sys
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'foundation'))
with patch.dict(sys.modules, {name: Mock() for name in ('maria_owner', 'grok_limits', 'terminal_access')}):
    import owner_overview as overview


class AgentRecords(unittest.TestCase):
    def setUp(self):
        fx = json.loads((ROOT / 'docs/limits/provider-limits-v3.example.json').read_bytes())
        self.service = next(s for s in fx['services'] if s['provider_id'] == 'claude')
        self.service['context'].pop('registration_account', None)
        stamp = datetime(2030, 1, 15, 10)
        self.row = dict(thread_id=1, seat_id=1, provider_key='claude', agent_key='example',
                        access_method='demo', display_name='Example', generation=3,
                        connection_id=self.service['connection_id'], access_mode='subscription',
                        authenticated=1, api_allowed=0, identity_ok=1, fresh_seconds=120,
                        bound_at=stamp, measured_at=stamp, received_at=stamp+timedelta(seconds=5),
                        now_utc=stamp+timedelta(seconds=35))

    def test_scope_and_expiry(self):
        records = overview._agent_records([self.row], [self.service])
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]['valid_until'], '2030-01-15T10:02:00.000Z')
        self.assertEqual(records[0]['agent_label'], 'Example')
        self.assertNotIn('seat_id', records[0])
        for key, value in dict(identity_ok=0, authenticated=0, agent_key='invalid key',
                               display_name='private@example.test', generation=2, fresh_seconds=35,
                               access_mode='api', received_at=None, connection_id='other',
                               provider_key='other', bound_at=self.row['now_utc'],
                               measured_at=self.row['now_utc']).items():
            with self.subTest(key=key):
                self.assertEqual(overview._agent_records([{**self.row, key: value}], [self.service]), [])
        self.service['connection_state'] = 'disconnected'
        self.assertFalse(overview._agent_records([self.row], [self.service]))

    def test_linked_calendar_only_for_the_same_subscription(self):
        row = dict(self.row, calendar_id=9, manual_event=5, plan_name="Studio", price_amount=33,
                   currency="EUR", cadence="monthly", renews_at=datetime(2030, 2, 12).date())
        def schedule(**changes):
            return overview._agent_records([{**row, **changes}], [self.service])[0].get('calendar')
        self.assertEqual(schedule(), dict(amount=33, currency="EUR", period="P1M", renews_at="2030-02-12"))
        self.assertIsNone(schedule(plan_name="Different"))
        self.assertIsNone(schedule(renews_at=datetime(2030, 2, 15).date()))
        self.assertIsNone(schedule(manual_event=None, status_checked_at=None, evidence_level="unverified"))
        self.assertNotIn("amount", schedule(price_amount=None))
        self.assertEqual(schedule(price_amount=0)["amount"], 0)
        self.assertNotIn("calendar", overview._agent_records([row, row], [self.service])[0])

    def test_api_requires_permission(self):
        self.row['access_mode'] = self.service['access_mode'] = 'api'
        self.assertFalse(overview._agent_records([self.row], [self.service]))
        self.row['api_allowed'] = 1
        self.assertEqual(len(overview._agent_records([self.row], [self.service])), 1)

    def test_final_scope_rechecked(self):
        cursor = Mock()
        cursor.fetchall.return_value = [self.row]
        initial = overview._scope(cursor, 1)
        cursor.execute.assert_called_once()
        self.assertEqual(cursor.execute.call_args.args[1], (1,))
        with patch.object(overview, 'require_active_owner', return_value=1), \
                patch.object(overview, '_claude_services', return_value=[self.service]):
            for changes, expected in (({}, 1), ({'generation': 5}, 0), ({'seat_id': 2}, 0),
                                      ({'agent_key': 'other'}, 0), ({'authenticated': 0}, 0)):
                with self.subTest(changes=changes):
                    cursor.fetchall.return_value = [{**self.row, **changes}]
                    rows = []
                    result = overview._provider_limits(cursor, 1, initial, 1, None, rows)
                    self.assertEqual(len(overview._agent_records(rows, result['services'])), expected)


if __name__ == '__main__':
    unittest.main()
