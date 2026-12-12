"""Synthetic bindings; the same connector and organization can use both key types."""
import unittest
from dataclasses import replace
import test_mistral_limits_v2 as fixtures

class KeyTypes(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.Case()
        self.f.setUp()
        self.f.data["billing/budget"] = {
            "api_budget": {"initial_budget": 80, "currency": "EUR", "usage_percentage": 20},
            "vibe_budget": {"initial_budget": 250, "currency": "EUR", "usage_percentage": 48}}
    def snap(self, key_type, method="mistral_api"):
        f = self.f
        f.a = replace(f.a, method=method, key_type=key_type)
        f.pool = replace(f.pool, members=(f.a,))
        captures = f.receipts()
        return f.out(captures, version=3)["services"][0]

    def test_same_client_and_org_distinct_allowances(self):
        api, vibe = (self.snap(t) for t in ("Studio", "Vibe"))
        for row, name, pct, cap, payg in [(api, "Studio", 20, 80, False), (vibe, "Vibe", 48, 250, True)]:
            self.assertIn(name, row["service_label"])
            self.assertEqual([w["value"] for w in row["windows"]], [pct, cap])
            self.assertEqual({f["id"]: f["value"] for f in row["context"]["facts"]}["organization-payg"],payg)
        self.assertNotEqual(api["windows"][0]["scope"]["pool_id"], vibe["windows"][0]["scope"]["pool_id"])

    def test_missing_legacy_and_unrecognized_do_not_read(self):
        for t in (None, "Mistral Code", "unrecognized"):
            row=self.snap(t)
            self.assertEqual(self.f.calls, [])
            self.assertEqual(row["windows"][0]["reason"], "ambiguous_profile")
            self.assertNotIn("context",row)
            fixtures.collect([self.f.a.connection],authorized=lambda _: (self.f.a,True,self.f.pool),
                             read_existing=lambda _: self.fail("unexpected read"),clock=lambda:self.f.time)

    def test_rotated_type_same_connection_cannot_replay(self):
        row=self.snap("Vibe")
        old=self.f.receipts()
        self.f.a=replace(self.f.a,key_type="Studio")
        self.f.pool=replace(self.f.pool,members=(self.f.a,))
        for v in (1,2,3):
            row=self.f.out(old,version=v)["services"][0]
            self.assertNotIn("context",row)
            self.assertFalse(any("value" in w for w in row["windows"]))

    def test_simultaneous_keys_same_workspace_and_disconnect(self):
        f=self.f
        api, vibe=(fixtures.Binding(fixtures.uid(i),1,"mistral_api",kind)
                   for i,kind in ((31,"Studio"),(32,"Vibe")))
        org=fixtures.uid(40)
        pools={b:fixtures.SharedPool(org,fixtures.uid(i),(b,)) for i,b in enumerate((api,vibe),41)}
        selected={b.connection:(b,True,pools[b]) for b in (api,vibe)}
        samples={}
        for b in (api,vibe):
            f.pool=pools[b]
            samples[b]=f.receipts(binding=b)
        def snapshot():
            return fixtures.collect(list(selected),authorized=selected.get,read_existing=samples.get,
                                    clock=lambda:f.time,version=3)
        a,b=snapshot()["services"]
        self.assertEqual([a["windows"][0]["value"], b["windows"][0]["value"]],[20,48])
        self.assertNotEqual(a["windows"][0]["scope"]["pool_id"],b["windows"][0]["scope"]["pool_id"])
        selected[api.connection]=(api,False,pools[api])
        old,current=snapshot()["services"]
        self.assertEqual(old["connection_state"],"disconnected")
        self.assertEqual(current,b)

    def test_mixed_types_not_a_shared_pool(self):
        f=self.f
        f.a=replace(f.a,key_type="Vibe")
        f.pool=replace(f.pool,members=(f.a,f.b))
        row=f.out(f.receipts(),all_members=True,version=3)["services"][0]
        self.assertFalse(any("scope" in w or "value" in w for w in row["windows"]))

if __name__ == "__main__":
    unittest.main()
