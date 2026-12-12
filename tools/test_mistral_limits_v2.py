# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Provider projection tests using synthetic accounts. Optional schema and example options."""
import asyncio, json, os, sys, unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"foundation"))
from mistral_limits import Binding, Capture, SharedPool, collect, read_billing, read_vibe


def uid(n): return str(UUID(int=n))
class Case(unittest.TestCase):
    def setUp(self):
        self.a, self.b = (Binding(uid(i),1,"mistral_vault_api", "Studio") for i in (1,2))
        self.pool = SharedPool(uid(3),uid(4),(self.a,self.b))
        self.time = datetime(2030,3,1,tzinfo=timezone.utc)
        self.until = self.time+timedelta(minutes=1)
        self.data={"billing/subscription":{"plan_name":"TEAM","payg_enabled":False,"vibe_payg_enabled":True},
                   "billing/budget":{"api_budget":{"initial_budget":"0","currency":"EUR","usage_percentage":0,
                            "reset_at":"2030-04-01T00:00:00Z"},"vibe_budget":{"initial_budget":100,"currency":"USD"}}}
        self.calls=[]
    def receipts(self, binding=None, responses=None, current=None, paths=None):
        binding=binding or self.a
        responses=self.data if responses is None else responses
        async def get(path, *, follow_redirects):
            self.assertIs(follow_redirects,False)
            self.calls.append(path)
            r=responses.get(path,403)
            if isinstance(r,Exception): raise r
            return SimpleNamespace(status_code=r if isinstance(r,int) else 200,json=lambda **_:r)
        return asyncio.run(read_billing(binding, client=SimpleNamespace(get=get), client_binding=current or (lambda:binding),
                     permitted=responses.keys() if paths is None else paths,pool_id=self.pool.pool,evidence_ref=uid(5),
                     clock=lambda:self.time,valid_until=self.until))
    def out(self,samples, *, active=None, pool=True, now=None, version=2, all_members=False):
        target=active or self.a
        view={b.connection:(b,True,self.pool if pool else None) for b in (target,*self.pool.members)}
        snap=collect(list(view) if all_members else [target.connection],authorized=view.get,
                     read_existing=lambda binding:samples if binding==target else (),version=version,
                     clock=lambda:now or self.time)
        schema_env=f"MISTRAL_LIMITS_SCHEMA_V{version}"
        if os.getenv(schema_env):
            import jsonschema
            schema=json.loads(Path(os.environ[schema_env]).read_bytes())
            jsonschema.Draft202012Validator(schema,format_checker=jsonschema.Draft202012Validator.FORMAT_CHECKER).validate(snap)
        return snap
    def test_explicit_zero_in_currency_reset_only_false_payg(self):
        row=self.out(self.receipts())["services"][0]
        self.assertEqual(self.calls,["billing/subscription","billing/budget"])
        self.assertEqual(row["windows"][0]["status"],"reset_only")
        c=row["context"];self.assertEqual(c["plan"],{"name":"Team"})
        facts={v["id"]:v for v in c["facts"]}
        self.assertEqual((facts["organization-initial-budget"]["value"],facts["organization-initial-budget"]["unit"]),(0,"EUR"))
        self.assertIs(facts["organization-payg"]["value"],False); self.assertNotIn("resets",c)
    def test_missing_currency_or_initial_or_field_no_inferred_zero(self):
        sub={"plan_name":"TEAM"}
        for detail in ({"initial_budget":0},{"currency":"EUR"},{"initial_budget":0,"currency":None},
                       {"initial_budget":"0.123456789012345678901","currency":"EUR"}):
            samples=self.receipts(responses={"billing/subscription":sub,"billing/budget":{"api_budget":detail}})
            row=self.out(samples)["services"][0]; self.assertEqual([f["id"] for f in row["context"]["facts"]],["nexus.billing.status"])
            self.assertNotIn("value",row["windows"][0])
    def test_denial_partial_and_rebinding(self):
        samples=self.receipts(responses={"billing/budget":403,"billing/subscription":{"plan_name":"FREE"}})
        self.assertEqual(self.out(samples)["services"][0]["context"]["plan"]["name"],"Free")
        self.assertEqual(self.receipts(responses={"billing/subscription":401}),())
        calls=iter([self.a,self.b])
        self.assertEqual(self.receipts(current=lambda:next(calls)),())
        row=self.out(samples,active=self.b)["services"][0];self.assertNotIn("context",row)
        self.assertNotIn("value",row["windows"][0])
        limited=self.receipts(paths={"billing/budget"},responses={"billing/budget":OSError()})
        self.assertEqual(limited,())
    def test_pool_and_freshness(self):
        samples=self.receipts()
        row=self.out(samples,pool=False)["services"][0]
        self.assertNotIn("organization-initial-budget",json.dumps(row))
        self.assertNotIn("value",row["windows"][0])
        expired=self.out(samples,now=self.until)["services"][0];self.assertNotIn("context",expired)
        self.assertEqual(expired["windows"][0]["status"],"stale")
        row=self.out((samples[0],replace(samples[1],evidence_ref=uid(9))))["services"][0]
        self.assertNotIn("context",row)
    def test_vibe_separate_organizations_and_api_service(self):
        self.a,self.b=Binding(uid(1),1,"mistral_account", "Vibe"),Binding(uid(2),1,"mistral_api", "Vibe")
        self.pool=SharedPool(uid(3),uid(4),(self.a,self.b))
        self.data["billing/budget"]["vibe_budget"].update(usage_percentage=0,payg_enabled=True)
        row=self.out(self.receipts())["services"][0]
        w=row["windows"][0];self.assertEqual((w["quantity"],w["unit"],w["value"]),("used","percent",0))
        self.assertNotIn("resets_at",w);self.assertEqual(row["context"]["facts"][0]["unit"],"USD")
        self.data["billing/budget"]["vibe_budget"]["payg_enabled"]=False
        self.assertNotIn("organization-payg",json.dumps(self.out(self.receipts())))
    def test_vibe_no_identity_or_default_false(self):
        self.a,self.b=Binding(uid(1),1,"mistral_account", "Vibe"),Binding(uid(2),1,"mistral_api", "Vibe")
        self.pool=SharedPool(uid(3),uid(4),(self.a,self.b))
        async def read(): return SimpleNamespace(status="ready",plan=SimpleNamespace(kind="chat",name="TEAM",title="Team"),
                   budget=SimpleNamespace(usage_percentage=12.5,reset_at=None,payg_enabled=False),api_key="test-unexportable")
        cap=asyncio.run(read_vibe(self.a,account_resource=SimpleNamespace(read=read),client_binding=lambda:self.a,
                 pool_id=self.pool.pool,evidence_ref=uid(5),clock=lambda:self.time,valid_until=self.until))
        snap=self.out(cap); row=snap["services"][0]
        self.assertEqual(row["context"]["plan"]["name"],"Team");self.assertNotIn("facts",row["context"])
        self.assertEqual(row["windows"][0]["value"],12.5)
        self.assertNotIn("test-unexportable",str(cap)+json.dumps(snap))
    def test_plan_fresh_budget_expired_and_reverse_order(self):
        plan,budget=self.receipts()
        for samples in ((plan,replace(budget,valid_until=self.time)),(replace(budget,valid_until=self.time),plan)):
            row=self.out(samples)["services"][0]
            self.assertEqual(row["context"]["plan"]["name"],"Team");self.assertNotIn("value",row["windows"][0])
        row=self.out((budget,replace(plan,valid_until=self.time)))["services"][0]
        self.assertEqual(row["windows"][0]["status"],"reset_only");self.assertNotIn("plan",row["context"])

    def test_enterprise_boolean_is_independent_from_chat_plan(self):
        for flag in (False, True, None, "false"):
            cap=self.receipts(responses={"billing/subscription":{"plan_name":"TEAM", "enterprise":flag}})
            row=self.out(cap)["services"][0]
            self.assertEqual(row["context"]["plan"],{"name":"Team"})
            if isinstance(flag,bool):
                self.assertIs(row["context"]["facts"][0]["value"],flag)
            else:
                self.assertEqual([f["id"] for f in row["context"]["facts"]],["nexus.billing.status"])

    def test_v3_organization_single_member_capacity_and_no_personal_usage(self):
        self.pool=replace(self.pool,members=(self.a,))
        cap=self.receipts()
        v2=self.out(cap)["services"][0]; self.assertNotIn("organization-initial-budget",str(v2))
        v3=self.out(cap,version=3)["services"][0]
        reset,capacity=v3["windows"]
        self.assertEqual((reset["status"],capacity["status"],capacity["value"],capacity["unit"]),
                         ("reset_only","capacity",0,"EUR"))
        self.assertEqual(capacity["scope"]["kind"],"organization")
        self.assertEqual(capacity["scope"]["members"],[self.a.member()])
        self.assertNotIn("resets",v3["context"])
        self.assertNotIn("value",reset)
        self.pool=replace(self.pool,members=())
        self.assertNotIn("capacity",str(self.out(cap,version=3)))
        self.pool=replace(self.pool,members=(self.a,))
        self.data["billing/budget"]["api_budget"].update(initial_budget=40,usage_percentage=123)
        windows=self.out(self.receipts(),version=3)["services"][0]["windows"]
        self.assertNotIn("measured",[w["status"] for w in windows])

    def overage(self):
        self.a=Binding(uid(31),1,"mistral_account", "Vibe")
        self.pool=SharedPool(uid(32),uid(33),(self.a,))
        return Capture(self.a,self.pool.pool,"vibe_account_read",self.time,self.until,
                       {"account":{"status":"ready","budget":{"usage_percentage":123.25}}},uid(34))

    def test_vibe_v3_overage_singular_scope_and_no_fabricated_resets(self):
        sample=self.overage()
        row=self.out(sample,version=3)["services"][0]
        self.assertEqual(row["windows"][0]["value"],123.25)
        self.assertEqual(row["windows"][0]["scope"]["kind"],"organization")
        self.assertNotIn("context",row)
        self.assertNotIn("resets_at",row["windows"][0])
        self.assertNotIn("value",self.out(sample)["services"][0]["windows"][0])

if __name__=="__main__":
    if len(sys.argv)==3 and sys.argv[1] in ("--example","--example-v3","--example-overage-v3"):
        t=Case();t.setUp();version=3 if sys.argv[1].endswith("v3") else 2
        if version==3:
            t.pool=replace(t.pool,members=(t.a,))
        cap=t.overage() if sys.argv[1]=="--example-overage-v3" else t.receipts()
        snap=t.out(cap,version=version,all_members=True)
        Path(sys.argv[2]).write_text(json.dumps(snap,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    else: unittest.main()
