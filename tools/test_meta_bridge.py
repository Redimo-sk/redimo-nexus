# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
import concurrent.futures
from contextlib import contextmanager, ExitStack
from dataclasses import replace
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'foundation'))
import bridge_link
import meta_bridge as m
from provider_bridge import ProviderLink
from provider_bridge_catalog import PROVIDERS
from provider_application import Connection, ProviderApplication

MODEL = 'muse-spark-1.3'


class Store:
    def __init__(self):
        self.rows = {}

    @contextmanager
    def cursor(self):
        rows = self.rows
        denied_api = getattr(self, "denied_api", set())
        denied_identity = getattr(self, "denied_identity", set())
        class Cursor:
            def execute(self, q, args=None):
                if 'owner_console_threads' in q:
                    self.result = [{'id': 42}]
                else:
                    assert 'owner_readiness_scope' in q and 'identity_ok=1' in q and len(args)==4
                    t, a, provider, cid=args
                    s=rows.get(cid)
                    self.result=([dict(seat_id=s.seat,access_method=s.method,access_mode=s.mode,api_allowed=cid not in denied_api)]
                                 if s and cid not in denied_identity and (s.thread,s.agent,provider)==(t,a,'meta') else [])
            def fetchall(self): return self.result
            def fetchone(self): return self.result[0] if self.result else None
        yield Cursor()


class Routed(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name); self.store=Store(); self.work=[]
        self.stack=ExitStack(); self.addCleanup(self.stack.close)
        def gate(cur,t,a,provider,mode,method,cid):
            s=self.store.rows.get(cid)
            if s and (s.thread,s.agent,s.mode,s.method)==(t,a,mode,method):
                return {'connection_id':cid,'seat_id':s.seat,'dispatchable':True}
        self.stack.enter_context(patch.object(m.agent_readiness,'route_gate',gate))

    def context(self, seat, mode):
        s=m.Selection(str(uuid4()),seat+3,str(uuid4()),42,'agent-'+str(seat),seat,*mode,MODEL)
        self.store.rows[s.connection_id]=s
        b=bridge_link.MemoryBridge(s.session,s.connection_id)
        link=self.open(b,s)
        return s,b,link

    def open(self,b,s):
        x=ProviderLink.for_selection('meta',b,s,self.root,self.store); self.addCleanup(x.close); return x

    def both(self,a,b):
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            futures=[pool.submit(x.run_once) for x in (a,b)]
            self.assertEqual([f.result(10) for f in futures],[1,1])

    def closed(self, link):
        """The code a refused step of this link raises."""
        with self.assertRaises(bridge_link.BridgeError) as caught: link.run_once()
        return caught.exception.code

    def no_intent(self, s):
        """No recorded intent and no unknown outcome for this connection's offers."""
        path=self.root/'meta-bridge'/s.connection_id/'state.json'
        text=path.read_text() if path.exists() else ''
        return 'started' not in text and 'unknown' not in text

    def test_vault_route_closed_before_ack_and_without_k9(self):
        # meta_vault_api goes through the K9 chat route (contract 2001341 point 7). This link refuses a vault target
        # before the ack and before any recorded intent, so an offer never ends as an unknown provider outcome.
        a,ba,la=self.context(11,m.VAULT); b,bb,lb=self.context(22,m.VAULT)
        with patch.object(m.k9_client,'work') as k9:
            for s,bridge,link in ((a,ba,la),(b,bb,lb)):
                bridge.deliver(10,'first')
                for _ in range(2):   # a second step still refuses and records nothing
                    self.assertEqual(self.closed(link),'meta_connection_unavailable')
                self.assertFalse(bridge.acked); self.assertFalse(bridge.replies); self.assertTrue(self.no_intent(s))
        k9.assert_not_called()

    def test_device_device_and_mixed_no_billing_fallback(self):
        a,ba,la=self.context(11,m.DEVICE); b,bb,lb=self.context(22,m.DEVICE); c,bc,lc=self.context(33,m.VAULT)
        self.assertIsNot(la.device,lb.device); self.assertIsNot(la.device._slot,lb.device._slot)
        for link in (la,lb):
            sh=tempfile.TemporaryDirectory(dir='/dev/shm'); link.device._home=sh;link.device._account=True;link.device._state='ready'
        ha=la.device._home.name;hb=lb.device._home.name;self.assertNotEqual(ha,hb)
        barrier=threading.Barrier(2)
        def turn(key,model,prompt,epoch,*,slot,subscription_home):
            self.assertIsNone(key);self.assertIs(slot,{ha:la.device._slot,hb:lb.device._slot}[subscription_home]);
            if prompt=='first':barrier.wait(4)
            return ('A ' if subscription_home==ha else 'B ')+prompt
        with patch.object(m.native,'available',return_value=True), patch('meta_subscription.evidence',return_value=True), \
             patch.object(m.native,'_run',side_effect=turn), patch('meta_subscription.subprocess.run') as cmd, \
             patch.object(m.k9_client,'work') as k9:
            cmd.return_value.returncode=0; ba.deliver(1,'first');bb.deliver(1,'first');self.both(la,lb);k9.assert_not_called()
            self.assertEqual(ba.replies['1'],'A first');self.assertEqual(bb.replies['1'],'B first');la.disconnect()
            self.assertFalse(Path(ha).exists());self.assertTrue(Path(hb).is_dir());bc.deliver(2,'second');bb.deliver(2,'second')
            self.assertEqual(lb.run_once(),1);self.assertEqual(self.closed(lc),'meta_connection_unavailable')
            self.assertFalse(bc.replies);self.assertFalse(bc.acked);self.assertEqual(bb.replies['2'],'B second');k9.assert_not_called()
            with patch('meta_subscription.evidence',return_value=False):
                lb.device._last_check=0;bb.deliver(3,'stale');
                with self.assertRaises(bridge_link.BridgeError): lb.run_once()
            self.assertNotIn('3',bb.acked);k9.assert_not_called();lb.disconnect()

    def test_unknown_selection_and_duplicate_holder_fail_before_any_ack(self):
        s,b,l=self.context(11,m.VAULT)
        with self.assertRaises((BlockingIOError,bridge_link.BridgeError)): self.open(b,s)
        for kw in ({'seat':76},{'agent':'other'},{'thread':43},{'mode':'subscription','method':'meta_device'}):
            with self.assertRaises(bridge_link.BridgeError): self.open(b,replace(s,**kw))
        with self.assertRaises(ValueError):self.open(b,replace(s,session=str(uuid4())))
        for bad in (('api','unknown'),('subscription','meta_vault_api'),('api','meta_device')):
            with self.assertRaises(ValueError):replace(s,mode=bad[0],method=bad[1])
        with self.assertRaises(ValueError):ProviderApplication(PROVIDERS['meta'],Connection(s.connection_id,'meta','api',11,'K1'),self.root)
        with self.assertRaises(bridge_link.BridgeError):l.begin_device()
        self.store.rows.pop(s.connection_id);b.deliver(8,'held')
        with patch.object(m.k9_client,'work') as k9,self.assertRaises(bridge_link.BridgeError):l.run_once()
        self.assertFalse(b.acked);k9.assert_not_called()

    def test_revoked_policy_or_detached_handle_blocks_before_ack(self):
        a,ba,la=self.context(11,m.DIRECT)
        self.store.denied_api={a.connection_id}
        with patch.object(m.native,'_run') as turn, self.assertRaises(bridge_link.BridgeError):
            la.connect_api('fixture-only-123456',api_consent=True)
        turn.assert_not_called()
        self.store.denied_api.clear()
        m.sessions.remove(a.connection_id,m.DIRECT,expected=la.account)
        ba.deliver(1,'pending')
        with self.assertRaises(bridge_link.BridgeError):
            la.run_once()
        with self.assertRaises(bridge_link.BridgeError):
            la.connect_api('fixture-only-123456',api_consent=True)
        self.assertFalse(ba.acked)

    def test_owner_revocation_between_ack_and_work_does_not_redirect(self):
        # A vault target never reaches an ack any more: a revoked one and a live one are both refused before it and
        # no offer moves to another target. Revocation after an ack is handled on the K9 chat route (k9_chat_finish).
        a,ba,la=self.context(11,m.VAULT); b,bb,lb=self.context(22,m.VAULT)
        ba.deliver(1,'approved until ack');bb.deliver(2,'own assignment')
        del self.store.rows[a.connection_id]
        with patch.object(m.k9_client,'work') as work:
            self.assertEqual(self.closed(la),'meta_connection_unavailable')
            self.assertEqual(self.closed(lb),'meta_connection_unavailable')
        self.assertFalse(ba.acked);self.assertFalse(bb.acked);self.assertFalse(ba.replies);self.assertFalse(bb.replies)
        work.assert_not_called()

    def test_stale_wizard_cannot_remove_other_selected_account(self):
        import agent_dispatch
        import onboarding
        from contextlib import nullcontext
        from unittest.mock import Mock
        store=Mock()
        store.cursor.side_effect=lambda:nullcontext(Mock())
        store.provider_lock.side_effect=lambda name:nullcontext()
        wizard=onboarding.Onboarding.__new__(onboarding.Onboarding)
        wizard.store=store
        wizard.dispatch=agent_dispatch.AgentDispatch(store)
        wizard.active=set()
        wizard.lock=threading.RLock()
        a=str(uuid4()); b=str(uuid4())
        wizard.dispatch.sessions['meta']=agent_dispatch.Session(*m.DIRECT,a,True)
        slot={'provider_key':'meta','app_installed':True,'modes':['api'],'access':{'methods':[{'id':'meta_api','flow':'api_key','nexus_mode':'api'}]}}
        row=dict(connection_id=b,access_mode='api',access_method='meta_api')
        with patch.object(onboarding,'catalogue',return_value=[slot]), patch.object(onboarding,'require_active_owner'), patch.object(agent_dispatch,'require_active_owner'), patch.object(agent_dispatch,'selected_local_connections',return_value={'meta':row}), patch.object(agent_dispatch.agent_readiness,'transition') as transition:
            req=dict(provider='meta',action='disconnect',mode='api',access_method='meta_api')
            with self.assertRaises(onboarding.SetupConflict):
                wizard.invoke(dict(req,connection_id=b))
            with self.assertRaises(onboarding.SetupConflict):
                wizard.invoke(dict(req,connection_id=a))
            transition.assert_not_called()
            self.assertNotIn('meta',wizard.dispatch.sessions)
            self.assertEqual(store.provider_lock.call_count,1)

    def test_vault_route_has_no_billing_fallback(self):
        s,b,l=self.context(81,m.VAULT);b.deliver(4,'original')
        with patch.object(m.k9_client,'work') as k9, patch('meta_subscription.SubscriptionSession.plan') as alternative:
            self.assertEqual(self.closed(l),'meta_connection_unavailable')
        k9.assert_not_called();alternative.assert_not_called();self.assertFalse(b.replies);self.assertTrue(self.no_intent(s))

    def test_meta_link_never_calls_k9_work(self):
        self.assertNotIn('k9_client.work(',(ROOT/'foundation'/'meta_bridge.py').read_text())


if __name__=='__main__': unittest.main()
