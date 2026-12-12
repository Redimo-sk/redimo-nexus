# SPDX-License-Identifier: AGPL-3.0-only
"""Exercise the private API card with synthetic SQL rows and local account lists."""
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import owner_overview as overview
import owner_limit_cards as cards


class CardFixture:
    thread = 71

    def __init__(self):
        self.rows, self.accounts = [], []
        self.dispatch = SimpleNamespace(sessions={}, owner_card_sources={},
                                        owner_meta_link=None, owner_subscription_groups=None)
        self.app = SimpleNamespace(dispatch=self.dispatch, active=set())

    def add(self, provider, method, cid, generation):
        n = len(self.rows) + 1
        stamp = datetime.now(timezone.utc).replace(tzinfo=None)
        self.rows.append(dict(provider_key=provider, access_mode='api', access_method=method,
                              connection_id=cid, generation=generation, seat_id=n,
                              agent_id=n, agent_key='example'+str(n), display_name='Demo',
                              identity_ok=1, api_allowed=1, authenticated=1, calendar_id=None,
                              measured_at=stamp, received_at=stamp, now_utc=stamp,
                              bound_at=stamp-timedelta(minutes=2), fresh_seconds=120))
        self.accounts.append(dict(provider=provider, access_method=method, state='ready',
                                  connection_id=str(UUID(int=20+n)), account_id=str(UUID(int=30+n)),
                                  generation=100+n, label='test',
                                  target=dict(connection_id=cid, generation=generation, agent_id=n)))

    def cursor(self, *, read_committed):
        assert read_committed
        return nullcontext(self)

    def execute(self, query, args):
        assert args == (self.thread,)
        if 'FROM owner_readiness_windows' in query:
            self.data = []
        else:
            assert 'FROM owner_limits_scope' in query
            self.data = deepcopy(self.rows)

    def fetchall(self):
        return self.data

    def read(self, **kw):
        with patch.object(cards, 'require_active_owner', return_value=self.thread):
            return overview.private_vault_snapshot(
                self, 101, self.app, lambda: True,
                list_accounts=lambda: (200, {'accounts': deepcopy(self.accounts)}), **kw)


class QwenPrivate(unittest.TestCase):
    def test_scoped_metadata_without_balance_or_fallback(self):
        cur = CardFixture()
        cids = [str(UUID(int=n)) for n in (1, 2)]
        for idx, cid in enumerate(cids):
            cur.add('qwen', 'qwen_vault_api', cid, 3 + idx)
        def selected():
            result = cur.read()
            self.assertEqual(result['lease']['revision'], cur.read(check_only=True)['revision'])
            rows = result['provider_limits']['services']
            for row in rows:
                self.assertEqual(row['provider_id'], 'qwen')
                self.assertEqual(row['connection_state'], 'connected')
                self.assertTrue(all('value' not in win for win in row['windows']))
            return sorted(row['connection_id'] for row in rows)
        self.assertEqual(selected(), cids)
        cur.accounts[0]['target']['generation'] += 1
        self.assertEqual(selected(), [cids[1]])
        cur.rows[1]['api_allowed'] = 0
        self.assertEqual(selected(), [])
        self.assertEqual(cur.dispatch.owner_card_sources, {})


if __name__ == '__main__':
    unittest.main()
