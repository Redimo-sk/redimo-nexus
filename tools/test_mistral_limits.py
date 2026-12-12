# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run with MISTRAL_LIMITS_SCHEMA pointing to the published v1 schema for schema QA."""
import json, os, sys, unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
from mistral_limits import Binding, Capture, SharedPool, collect

def ident(): return str(uuid4())
class Limits(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2030, 3, 10, 14, tzinfo=timezone.utc)
        self.a, self.b = (Binding(ident(), 1, "mistral_account", "Vibe") for _ in range(2))
        self.pool = SharedPool(ident(), ident(), (self.a, self.b))
        self.view = {b.connection:(b, True, self.pool) for b in self.pool.members}
        self.cap = Capture(self.a, self.pool.pool, "vibe_account_read", self.now,
                           self.now+timedelta(minutes=1), {"account":{"status":"ready","budget":{"usage_percentage":23.25,
                           "reset_at":"2030-04-01T04:30:00+02:00"},"api_key":{"preview":"private-sentinel"}}})

    def read(self, fn=None, ids=None):
        out = collect(list(self.view) if ids is None else ids, authorized=self.view.get,
                      read_existing=fn, clock=lambda:self.now)
        text = json.dumps(out)
        self.assertNotIn("private-sentinel",text)
        if os.getenv("MISTRAL_LIMITS_SCHEMA"):
            import jsonschema
            with open(os.environ["MISTRAL_LIMITS_SCHEMA"], encoding="utf-8-sig") as f: schema=json.load(f)
            jsonschema.Draft202012Validator(schema,format_checker=jsonschema.Draft202012Validator.FORMAT_CHECKER).validate(out)
        return [s["windows"][0] for s in out["services"]]

    def test_receipt_not_reused_for_second_login(self):
        a,b=self.read(lambda _:self.cap)
        self.assertEqual((a["value"],a["resets_at"],a["scope"]["kind"]), (23.25,"2030-04-01T02:30:00.000Z","shared"))
        self.assertEqual(b["reason"],"ambiguous_profile");self.assertNotIn("value",b)

    def test_shared_pool_not_inferred(self):
        for pool in (None, replace(self.pool,pool=ident()), replace(self.pool,members=(self.a,)),
                     replace(self.pool,members=(self.a,self.a))):
            self.view[self.a.connection]=(self.a,True,pool)
            self.assertNotIn("value",self.read(lambda _:self.cap)[0])

    def test_changed_generation_and_hidden_members(self):
        old=self.cap
        def switch(_):
            self.view[self.a.connection]=(replace(self.a,generation=2), True, self.pool)
            return old
        self.assertNotIn("value",self.read(switch)[0])
        self.view[self.a.connection]=(self.a,True,self.pool)
        del self.view[self.b.connection]
        self.assertNotIn("value",self.read(lambda _:old)[0])

    def test_disconnect_and_remove_while_reading(self):
        self.view[self.a.connection]=(self.a,False,self.pool)
        self.assertEqual(self.read(lambda _:self.fail("read disconnected"),[self.a.connection])[0]["reason"],"not_connected")
        self.view[self.a.connection]=(self.a,True,self.pool)
        def remove(_):
            del self.view[self.a.connection]
            return self.cap
        self.assertEqual(self.read(remove,[self.a.connection]),[])

    def test_service_separation(self):
        c,d=Binding(ident(),1,"mistral_agents_api", "Studio"),Binding(ident(),1,"mistral_vault_api", "Studio")
        pool=SharedPool(ident(),ident(),(c,d)); self.view={v.connection:(v,True,pool) for v in (c,d)}
        raw={"vibe_budget":{"usage_percentage":70,"initial_budget":331},"api_budget":{"usage_percentage":0,"initial_budget":128}}
        a,b=self.read(lambda v:replace(self.cap,binding=v,pool=pool.pool,source="billing_budget",payload=raw))
        self.assertEqual((a["value"],b["value"]), (0,0));self.assertNotIn("resets_at",a)
        a,b=self.read(lambda v:replace(self.cap,binding=v,pool=pool.pool))
        self.assertNotIn("value",a);self.assertNotIn("value",b)

    def test_failure_empty_range_expiry(self):
        def denied(_): raise PermissionError()
        self.assertEqual(self.read(denied)[0]["reason"],"source_unavailable")
        for value in (True,101,-1,"NaN",None,float("inf")):
            cap=replace(self.cap,payload={"account":{"status":"ready","budget":{"usage_percentage":value}}})
            self.assertNotIn("value",self.read(lambda _:cap)[0])
        self.assertEqual(self.read(lambda _:replace(self.cap,measured_at=self.now-timedelta(minutes=2),
                         valid_until=self.now))[0]["status"],"stale")
        self.assertNotIn("value",self.read(lambda _:replace(self.cap,payload={"account":{"status":"ready"}}))[0])
        self.assertNotIn("value",self.read(lambda _:replace(self.cap,payload={"account":{"status":"ready","budget":{
                        "usage_percentage":80,"reset_at":"2030-05-01"}}}))[0])
        self.assertEqual(self.read(lambda _:replace(self.cap,payload={"account":{"status":"ready","budget":{
                         "usage_percentage":80,"reset_at":self.now.isoformat()}}}))[0]["status"],"stale")

    def test_no_hidden_accounts_or_duplicate_rows(self):
        self.assertEqual(self.read(ids=[ident()]),[])
        with self.assertRaises(ValueError): self.read(ids=[self.a.connection]*2)
        with self.assertRaises(ValueError): Binding("personal-label",1,"mistral_account", "Vibe")
        for method in ("mistral_account","mistral_api","mistral_agents_api","mistral_vault_api"):
            b=Binding(ident(),1,method,"Studio");self.view={b.connection:(b,True,None)}
            self.assertEqual(self.read()[0]["reason"],"source_unavailable")

if __name__=="__main__": unittest.main()
