# SPDX-License-Identifier: AGPL-3.0-only
"""Isolated QA; no real user, home, credential, browser or provider is needed."""
import json, os, sys, tempfile, time, unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from test_claude_limits_v1 import A,B,NOW,doc,sample,seats,cm
TEXT='''Status  Config  Usage  Stats
Current session
Resets in 2h 17m
Current week (all models)
0% used
Resets Dec 12 at 3pm (Europe/Prague)
Current week (Sonnet only)
Resets 2030-01-15T13:00:00Z
Current week (unrecognized)
93% used
Extra usage
Disabled
USD 0.00 / USD 20.00 spent
Limit resets
0 limit resets available
'''
def project(text=TEXT,cid=A,lease=None,state='ready',age=0,sl=None):
    ref={'binding':seats.usage_binding(lease or doc(A)),'at':NOW-age,'evidence':'b'*32,'rows':seats.usage_panel(text)}
    return seats.quota_service_v2(cid,'Demo',state,doc(cid),sl,ref,NOW)
class Panel(unittest.TestCase):
    def test_scope_and_expiry(self):
        for row in (project(cid=B),project(lease=doc(A)|{'mount_id':7}),project(lease=doc(A)|{'vault_version':4}),
                    project(age=60),project(age=-1),project(state='idle')):
            self.assertNotIn('context',row);self.assertFalse(any('resets_at' in w or 'value' in w for w in row['windows']))
    def test_window_shapes_and_disclosure(self):
        r=project();wins={w['window_id']:w for w in r['windows']}
        self.assertEqual(wins['seven_day']['value'],0)
        self.assertNotIn('resets_at',wins['seven_day'])
        self.assertEqual(wins['seven_day_sonnet']['status'],'reset_only')
        self.assertEqual(wins['seven_day_sonnet']['group_label'],'Sonnet')
        self.assertNotIn('value',wins['seven_day_sonnet'])
        self.assertFalse(any(w.get('value')==93 for w in wins.values()))
        f={x['id']:x for x in r['context']['facts']}
        self.assertEqual(f['five_hour-reset-display']['value'],'in 2h 17m')
        self.assertEqual(f['seven_day-reset-display']['value'],'Dec 12 at 3pm (Europe/Prague)')
        self.assertIs(f['extra-enabled']['value'],False)
        self.assertEqual((f['extra-spent']['value'],f['extra-cap']['value'],f['extra-cap']['unit']),(0,20,'USD'))
        self.assertEqual(r['context']['resets'],{'available':0})
        for schema in ('NEXUS_LIMITS_SCHEMA_V2',):
            if os.environ.get(schema):
                import jsonschema
                jsonschema.Draft202012Validator(json.loads(Path(os.environ[schema]).read_bytes()),format_checker=jsonschema.Draft202012Validator.FORMAT_CHECKER).validate({'version':2,'services':[r]})
    def test_unknown_not_empty_or_zero(self):
        self.assertNotIn('resets',project(TEXT.replace('0 limit resets available',''))['context'])
        for s in ('Next reset in 3h','No cap','No data','Not eligible','available','an account name'):
            self.assertFalse(seats.usage_panel('Settings Usage Stats\nLimit resets\n'+s))
        self.assertFalse(seats.usage_panel('Current session\n90% used'))
        self.assertFalse(seats.usage_panel('Usage Stats\nCurrent session\nOther model\n91% used'))
        self.assertFalse(seats.usage_panel('Usage Stats\nCurrent session\n80% used\nCurrent session\n0% used'))
        for x in ['2030-02-31','3pm (invalid/zone)','tomorrow an account name']:
            self.assertFalse(seats.usage_panel('Usage Stats\nCurrent session\nResets '+x))
    def test_statusline_preserves_reset_only(self):
        receipt=sample();receipt['windows']={'five_hour':{'resets_at':NOW+3}}
        r=seats.quota_service_v2(A,'Demo','ready',doc(A),receipt,None,NOW)
        w=r['windows'][0];self.assertEqual(w['status'],'reset_only');self.assertEqual(w['valid_until'],w['resets_at'])
        self.assertNotIn('value',w);self.assertNotIn('context',r)
        self.assertNotEqual(seats.quota_service(A,'Demo','ready',doc(A),receipt,NOW)['windows'][0]['status'],'reset_only')
        self.assertNotIn('resets_at',seats.quota_service_v2(A,'Demo','ready',doc(A),receipt,None,NOW+3)['windows'][0])
    def test_quota_view_rechecks_binding(self):
        with tempfile.TemporaryDirectory() as d:
            profile=SimpleNamespace(connection=A,root=Path(d),usable=lambda:True)
            with patch.object(cm,'REPORTS',Path(d)),patch.object(cm.claude_native,'installed',return_value=True),patch.object(cm,'disconnected',return_value=False),patch.object(cm,'_sign_in',return_value=('d'*64,None)),patch.object(cm,'_panel_screen',return_value={'manual':{'available':0}}),patch.object(cm,'_usage_write',return_value=0) as writer:
                with patch.object(seats,'lease',side_effect=[doc(A),doc(A)|{'vault_version':9}]):
                    self.assertEqual(cm._quota_view(profile),1);writer.assert_not_called()
                with patch.object(seats,'lease',return_value=doc(A)):
                    self.assertEqual(cm._quota_view(profile),0);self.assertEqual(writer.call_args.args[0],A)
    def test_verified_plan_uses_selected_profile_and_current_binding(self):
        with tempfile.TemporaryDirectory() as d:
            profile = SimpleNamespace(connection=A, root=Path(d), usable=lambda: True)
            with patch.object(cm, 'REPORTS', Path(d)), patch.object(cm.claude_native, 'installed', return_value=True), \
                    patch.object(cm, 'disconnected', return_value=False), patch.object(seats, 'lease', return_value=doc(A)), \
                    patch.object(cm, '_sign_in', side_effect=[('d'*64, 'max'), ('d'*64, 'max')]), \
                    patch.object(cm, '_panel_screen', return_value={}), patch.object(cm.time, 'time', return_value=NOW), \
                    patch.object(cm, '_usage_write', return_value=0) as writer:
                self.assertEqual(cm._quota_view(profile), 0)
                cid, receipt, panel = writer.call_args.args
                self.assertEqual((cid, panel), (A, True))
                self.assertEqual(set(receipt), {'at', 'binding', 'evidence', 'rows', 'subscription_type'})
                project_plan = lambda r, lease=doc(A), now=NOW: seats.quota_service_v2(
                    A, 'Demo', 'ready', lease, None, r, now).get('context', {}).get('plan')
                self.assertEqual(project_plan(receipt), {'name': 'Max'})
                self.assertIsNone(project_plan(receipt, doc(A) | {'vault_version': 9}))
                self.assertIsNone(project_plan(receipt, now=NOW+60))
                self.assertIsNone(project_plan(receipt | {'subscription_type': 'unknown'}))
                self.assertNotIn('context', seats.quota_service_v2(B, 'Other', 'ready', doc(B), None, receipt, NOW))

    def test_tmux_source_only_fixed_argv(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);exe=p/'synthetic-cli';fixture=p/'stateless-screen'
            fixture.write_text(TEXT)
            exe.write_text("#!/usr/bin/python3\nimport sys,time,pathlib\nassert sys.argv[1:]==['--safe-mode','--strict-mcp-config','--tools','','--','/usage']\nprint(pathlib.Path(__file__).with_name('stateless-screen').read_text(),flush=True)\ntime.sleep(12)\n");exe.chmod(0o700)
            profile=SimpleNamespace(work=p,environment=lambda term:{'HOME':d,'PATH':'/usr/bin:/bin','TERM':term,'LANG':'C.UTF-8'})
            with patch.object(cm.claude_native,'BINARY',exe),patch.object(cm.claude_native,'MANAGED',p/'no-policy'):
                self.assertEqual(cm._panel_screen(profile),seats.usage_panel(TEXT))
if __name__=='__main__':unittest.main()
