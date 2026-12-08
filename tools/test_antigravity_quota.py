# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
from datetime import datetime, timezone, timedelta
from dataclasses import replace
import sys
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"foundation"))
import antigravity_personal as ag
from antigravity_quota import QuotaRead, project, stamp

def uid():return str(uuid4())

class Host:
    def __init__(self):self.connected={};self.receipts={};self.reads=0
    def personal_state(self,b,p,m):
        assert (p,m)==(ag.PROVIDER,ag.PERSONAL)
        return self.connected.get(b,"not_visible")
    def private_quota_buckets(self,b):
        self.reads+=1;return self.receipts[b]

class QuotaTests(unittest.TestCase):
    def setUp(self):
        self.h=Host()
        self.a=ag.Binding(uid(),"fixture",uid(),uid());self.b=replace(self.a,connection=uid(),generation=uid())
        self.h.connected={self.a:"active",self.b:"active"}
        self.now=datetime.now(timezone.utc)
        self.start=stamp(self.now-timedelta(seconds=2));self.end=stamp(self.now+timedelta(minutes=3));self.rst=stamp(self.now+timedelta(days=2))
    def ev(self,b,items):
        return QuotaRead(b,uid(),self.start,self.end,items)
    def row(self,b,ev):
        return project(self.h,b,ev,now=self.now)["services"][0]["windows"][0]
    def test_fraction_percent_and_count(self):
        for item,val,unit in (({"remaining_fraction":0.9378,"reset_time":self.rst},93.78,"percent"),
                              ({"remaining_amount":0,"reset_in_seconds":90},0,"count")):
            ev=self.ev(self.a,{"gemini-weekly":item});r=self.row(self.a,ev)
            self.assertEqual((r["quantity"],r["value"],r["unit"]),("remaining",val,unit))
            self.assertEqual(r["scope"],{"kind":"connection","connection_id":self.a.connection,"evidence_ref":ev.evidence_ref})
            self.assertIn("resets_at",r);self.assertNotIn("total",r)
    def test_two_accounts_disconnect_and_foreign_receipt(self):
        for seat,num in ((self.a,.81),(self.b,.12)):
            self.h.receipts[seat]=self.ev(seat,{"gemini-weekly":{"remaining_fraction":num}})
        get=lambda b:ag.limits(self.h,b)["services"][0]["windows"][0]
        self.assertEqual(get(self.a)["value"],81);b=get(self.b);self.assertEqual(b["value"],12)
        self.h.connected[self.a]="disconnected"
        self.assertEqual(get(self.a)["reason"],"not_connected");self.assertEqual(b,get(self.b))
        self.h.receipts[self.b]=self.h.receipts[self.a]
        self.assertEqual(get(self.b)["reason"],"ambiguous_profile");self.assertNotIn("value",get(self.b))
    def test_no_invented_expiry_or_pool(self):
        ev=self.ev(self.a,{"gemini-weekly":{"remaining_fraction":0}})
        r=self.row(self.a,ev);self.assertEqual(r["value"],0);self.assertNotIn("resets_at",r)
        self.assertEqual(r["scope"]["kind"],"connection")
        r=self.row(self.a,replace(ev,measured_at=stamp(self.now+timedelta(minutes=1))));self.assertNotIn("value",r)
        r=self.row(self.a,replace(ev,valid_until=stamp(self.now)));self.assertEqual(r["status"],"stale")
        r=self.row(self.a,self.ev(self.a,{"gemini-weekly":{"remaining_fraction":.8,"reset_time":stamp(self.now-timedelta(seconds=1))}}));self.assertEqual(r["status"],"stale")
    def test_unknown_fields_do_not_escape(self):
        ev=self.ev(self.a,{"private@example.invalid":{"remaining_fraction":.3}})
        self.assertNotIn("private@",str(project(self.h,self.a,ev,now=self.now)))
        self.assertNotIn("value",self.row(self.a,ev))
        for item in ({"remaining_fraction":1.01},{"remaining_amount":True},{"remaining_fraction":.2,"disabled":True},
                     {"remaining_amount":7,"remaining_fraction":.3},{"remaining_amount":3.5},{"remaining_amount":3,"reset_time":"yesterday"}):
            self.assertNotIn("value",self.row(self.a,self.ev(self.a,{"gemini-weekly":item})))
    def test_isolation_changes_during_read(self):
        ev=self.ev(self.a,{"gemini-weekly":{"remaining_fraction":1}})
        def change(b):
            self.h.connected[b]="disconnected";return ev
        self.h.private_quota_buckets=change
        self.assertEqual(ag.limits(self.h,self.a),{"version":1,"services":[]})

if __name__=="__main__":unittest.main()
