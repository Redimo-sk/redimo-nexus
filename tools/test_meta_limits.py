# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Test the authorized Meta producer. Set NEXUS_LIMITS_SCHEMA to check the released contract."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import test_meta_bridge as fixture
import meta_subscription as sub

m = fixture.m


class Limits(unittest.TestCase):
    setUp = fixture.Routed.setUp
    context = fixture.Routed.context
    open = fixture.Routed.open

    def snapshot(self, link):
        data = link.limits()
        if path := os.environ.get('NEXUS_LIMITS_SCHEMA'):
            from jsonschema import Draft202012Validator, FormatChecker
            Draft202012Validator(json.loads(Path(path).read_text()), format_checker=FormatChecker()).validate(data)
        return data['services']

    def test_simultaneous_private_profiles_then_disconnect_one(self):
        a, _, la = self.context(11, m.DEVICE)
        b, _, lb = self.context(22, m.DEVICE)
        now = time.time_ns() // 1000000 - 20
        homes = {}
        for link, pair in ((la, (7, 101)), (lb, (79, 0))):
            h = tempfile.TemporaryDirectory(dir='/dev/shm')
            self.addCleanup(h.cleanup)
            link.device._home, link.device._account = h, True
            homes[h.name] = pair
        sync = threading.Barrier(2)
        def allowance(home, env):
            self.assertEqual(env['HOME'], home)
            used, weekly = homes[home]
            if sync: sync.wait(3)
            return dict(asOfMs=now, window=dict(usedPercent=used, resetsAtMs=now+123456),
                        weekly=dict(usedPercent=weekly, resetsAtMs=now+604000007))
        with patch.object(sub, '_allowance_report', side_effect=allowance), patch.object(m.native, 'available', return_value=True), patch.object(m.k9_client, 'work') as k9:
            with ThreadPoolExecutor(2) as pool:
                pairs = list(pool.map(self.snapshot, [la, lb]))
            sync = None
            for (r,), sel in zip(pairs, (a, b)):
                self.assertEqual((r['connection_id'], r['service_id'], r['access_mode']), (sel.connection_id,'muse-code','subscription'))
                self.assertTrue(all(w['scope']['connection_id'] == sel.connection_id for w in r['windows']))
                self.assertEqual(r['windows'][0]['resets_at'], m._utc_ms(now+123456))
                self.assertEqual(r['windows'][0]['valid_until'], m._utc_ms(now+123456))
                self.assertEqual(r['windows'][1]['valid_until'], m._utc_ms(now+300000))
            aw, bw = [r[0]['windows'] for r in pairs]
            self.assertEqual((aw[0]['value'], bw[0]['value'], bw[1]['value']), (7,79,0))
            self.assertEqual(aw[1]['status'], 'exhausted')
            self.assertNotIn('value', aw[1])
            with patch.object(sub.subprocess, 'run') as cli:
                cli.return_value.returncode = 0
                la.disconnect()
                self.assertEqual(self.snapshot(la), [])
                self.assertEqual(self.snapshot(lb)[0]['windows'], bw)
                self.assertEqual(cli.call_count, 1)
                self.assertEqual(cli.call_args.args[0][-1], 'logout')
                self.assertEqual(homes[cli.call_args.kwargs['cwd']], (7,101))
            k9.assert_not_called()

    def test_api_direct_and_vault_distinct_models_no_provider_io(self):
        a, _, la = self.context(11, m.DIRECT)
        b, bb, lb = self.context(22, m.VAULT)
        lb.close()
        b = replace(b, model='muse-spark-1.2')
        self.store.rows[b.connection_id] = b
        lb = self.open(bb,b)
        with patch.object(sub.SubscriptionSession,'read_subscription_allowance') as usage, patch.object(m.k9_client,'work') as k9, patch.object(m.native,'_run') as turn:
            ra, rb = self.snapshot(la)[0], self.snapshot(lb)[0]
            self.assertNotEqual(ra['service_id'], rb['service_id'])
            for r, s in ((ra,a), (rb,b)):
                self.assertEqual(r['service_id'], 'meta-model-api-' + s.model)
                self.assertEqual(r['connection_id'], s.connection_id)
                self.assertEqual(r['windows'], [m._status(label='Meta Model API',status='unknown',reason='not_reported')])
            self.store.denied_api = {a.connection_id}
            self.assertEqual(self.snapshot(la), [])
            self.assertEqual(self.snapshot(lb), [rb])
            for call in (usage,k9,turn): call.assert_not_called()

    def test_failed_or_revoked_measurement_cannot_publish(self):
        s, _, link = self.context(11, m.DEVICE)
        with patch.object(link.device, 'read_subscription_allowance', side_effect=OSError):
            self.assertEqual(self.snapshot(link)[0]['windows'], [m._status()])
        def revoked(**kw):
            del self.store.rows[s.connection_id]
            return {'observed_at_ms':time.time_ns()//1000000,'windows':[]}
        with patch.object(link.device, 'read_subscription_allowance', side_effect=revoked):
            self.assertEqual(self.snapshot(link), [])

    def test_invalid_missing_duplicate_and_freshness_boundaries(self):
        _, _, link = self.context(11, m.DEVICE)
        now = time.time_ns() // 1000000
        def win(at, rows):
            with patch.object(link.device, 'read_subscription_allowance',return_value=dict(observed_at_ms=at,windows=rows)), patch.object(m.time, 'time_ns', return_value=now*1000000):
                return self.snapshot(link)[0]['windows']
        row = dict(window_minutes=300, used_percent=100, resets_at_ms=now+1)
        self.assertEqual([x['status'] for x in win(now,[row])], ['measured','unknown'])
        for at, rs, status in ((now,[],'unknown'),(now,[row,row],'unavailable'),(now-300000,[row],'stale'),
                               (now+1,[row],'unavailable'), (now-5,[dict(row,resets_at_ms=now)],'stale'),
                               (now,[dict(row,used_percent=True)],'unknown')):
            with self.subTest(at=at, rs=rs):
                w=win(at,rs)
                self.assertEqual(w[0]['status'],status)
                self.assertTrue(all('value' not in x for x in w))


if __name__ == '__main__': unittest.main()
