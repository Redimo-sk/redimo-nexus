# SPDX-License-Identifier: AGPL-3.0-only
"""Synthetic projection tests. Pass the foundation directory of R6d as an argument."""
from collections import Counter
import json
from pathlib import Path
import sys
import types
from unittest.mock import patch

foundation = Path(sys.argv[1]).resolve()
sys.path[:0] = [str(Path(__file__).resolve().parent), str(foundation)]
if sys.platform == 'win32':
    sys.modules.update({name: types.ModuleType(name) for name in ('fcntl', 'pwd', 'grp')})

from meta_holder_card import services
from meta_bridge import _utc_ms
import meta_subscription

cid = '00000000-0000-0000-0000-000000000001'
other = '00000000-0000-0000-0000-000000000002'
at = 1894701600123
sample = {
    'observed_at_ms': at,
    'plan_name': 'Power Usage',
    'windows': [
        {'window_minutes': 300, 'used_percent': 135, 'resets_at_ms': at + 50000},
        {'window_minutes': 10080, 'used_percent': 0, 'resets_at_ms': at + 604799676},
    ],
}
with patch.object(meta_subscription.SubscriptionSession, 'read_subscription_allowance',
                  side_effect=AssertionError('unexpected holder read')):
    row, = services(cid, 31, sample, at + 100, 30)
    assert (row['connection_id'], row['generation'], row['service_id']) == (cid, 31, 'muse-code')
    assert [w['value'] for w in row['windows']] == [135, 0]
    assert [w['resets_at'] for w in row['windows']] == [_utc_ms(at+50000), _utc_ms(at+604799676)]
    assert all(w['scope']['connection_id'] == cid and w['valid_until'] == _utc_ms(at+30000) for w in row['windows'])
    assert row['context']['valid_until'] == _utc_ms(at+30000)
    assert row['context']['plan'] == {'name': 'Power Usage'}
    assert not {'resets', 'registration_account', 'facts'} & row['context'].keys()
    second, = services(other, 32, sample, at + 100, 600)
    assert second['connection_id'] == other and second['generation'] == 32
    assert all(w['scope']['connection_id'] == other for w in second['windows'])
    assert second['context']['valid_until'] == _utc_ms(at+300000)
    assert services(cid, 31, sample, at+30000, 30) == []
    assert services(cid, 31, sample, at-1, 30) == []
    assert services(cid, 31, sample, at+300000, 600) == []
    assert services(cid, 31, None, at, 30) == []
    assert services(cid, 31, dict(sample, windows=sample['windows'][:1]*2), at, 30) == []
    assert services(cid, True, sample, at, 30) == []
    assert services('not-a-uuid', 31, sample, at, 30) == []
    assert Counter(w['scope']['connection_id'] for w in row['windows']) == {cid: 2}

print(json.dumps({'status':'PASS','provider':'meta','synthetic':True,'holder_reads':0,
                  'scenarios':['v3 mapping','two selected generations','short and capped TTL',
                               'future and expired sample','duplicate windows','invalid identity']}))
