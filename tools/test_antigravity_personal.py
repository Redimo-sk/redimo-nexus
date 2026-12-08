# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Contract tests with a disposable instance store. All account identities and receipts are synthetic."""
from dataclasses import replace
from pathlib import Path
import json
import sqlite3
import sys
import unittest
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import antigravity_personal as ag

def uid():
    return str(uuid4())

class Host:
    def __init__(self):
        self.db = sqlite3.connect(":memory:")
        self.db.execute("create table seats(instance text,owner text,id text,gen text,state text,account text,attempt text,primary key(instance,owner,id))")
        self.proofs = {}
        self.history = {}
        self.reads = []
        self.after_read = None
        self.read_result = (0, True)
        self.wrong = None

    def seat(self,b):
        return self.db.execute("select state,account,attempt from seats where instance=? and owner=? and id=? and gen=?", (b.instance,b.owner,b.connection,b.generation)).fetchone()

    def open_private_login(self,b,provider,method,argv):
        assert (provider,method,argv)==(ag.PROVIDER,ag.PERSONAL,ag.LOGIN)
        a=uid()
        with self.db:
            self.db.execute("insert into seats values (?,?,?,?,?,?,?)",(b.instance,b.owner,b.connection,b.generation,"pending",None,a))
        return a

    def private_receipt(self,b,a):
        return self.proofs.get((b,a))

    def activate_once(self,r):
        b=r.binding
        if self.proofs.get((b,r.attempt))!=r:
            return False
        with self.db:
            return self.db.execute("update seats set state='active',account=?,attempt=null where instance=? and owner=? and id=? and gen=? and attempt=? and state='pending'",
                 (r.account_ref,b.instance,b.owner,b.connection,b.generation,r.attempt)).rowcount==1

    def disconnect_one(self,b,provider,method):
        assert (provider,method)==(ag.PROVIDER,ag.PERSONAL)
        with self.db:
            return self.db.execute("update seats set state='disconnected',attempt=null where instance=? and owner=? and id=? and gen=? and state in ('pending','active')",
                 (b.instance,b.owner,b.connection,b.generation)).rowcount==1

    def personal_state(self,b,provider,method):
        assert (provider,method)==(ag.PROVIDER,ag.PERSONAL)
        row=self.seat(b); return row[0] if row else "not_visible"

    def private_usage_status(self,b,argv):
        assert argv==ag.USAGE
        self.reads.append(b)
        if self.after_read:
            self.after_read()
        return (self.wrong or b,*self.read_result)

class TwoSeats(unittest.TestCase):
    def setUp(self):
        self.h=Host()
        self.addCleanup(self.h.db.close)
        self.a=ag.Binding(uid(),"local-owner",uid(),uid());self.b=replace(self.a,connection=uid(),generation=uid())
        self.aa=ag.start(self.h,self.a);self.ab=ag.start(self.h,self.b)
    def proof(self,b,a):
        r=ag.Receipt(b,a,uid(),ag.PERSONAL,0,True,True)
        self.h.proofs[b,a]=r
        return r
    def test_scoped_disconnect(self):
        A=self.proof(self.a,self.aa);B=self.proof(self.b,self.ab)
        self.assertNotEqual(A.account_ref,B.account_ref)
        for r in (A,B):
            self.assertTrue(ag.complete(self.h,r.binding,r.attempt))
            self.assertFalse(ag.complete(self.h,r.binding,r.attempt))
        self.h.history={A.binding:("turn-a",),B.binding:("turn-b",)}
        before=(self.h.seat(self.b),self.h.history[self.b])
        self.assertTrue(ag.disconnect(self.h,self.a));self.assertFalse(ag.disconnect(self.h,self.a))
        self.assertEqual(self.h.seat(self.a)[0],"disconnected")
        self.assertEqual(before,(self.h.seat(self.b),self.h.history[self.b]))
        self.assertEqual(self.h.seat(self.b)[0:2],("active",B.account_ref))
        ag.limits(self.h,self.a);ag.limits(self.h,self.b)
        self.assertEqual(self.h.reads,[self.b])
    def test_no_client_attestation(self):
        self.assertFalse(ag.complete(self.h,self.a,self.aa))
        r=self.proof(self.a,self.aa)
        for bad in (replace(r,binding=self.b),replace(r,method="gemini-api-key"),replace(r,attempt=self.ab),
                    replace(r,user_selected=False),replace(r,provider_verified=False),replace(r,terminal_exit=1),
                    replace(r,account_ref="display-name"),replace(r,terminal_exit=False)):
            self.h.proofs[self.a,self.aa]=bad
            self.assertFalse(ag.complete(self.h,self.a,self.aa))
        self.assertEqual(self.h.seat(self.a)[0],"pending")
    def test_late_receipt_and_foreign_view(self):
        self.proof(self.a,self.aa)
        self.assertFalse(ag.disconnect(self.h,replace(self.a,owner="someone-else")))
        self.assertTrue(ag.disconnect(self.h,self.a))
        self.assertFalse(ag.complete(self.h,self.a,self.aa))
        for changed in (replace(self.a,owner="other"),replace(self.a,instance=uid()),replace(self.a,generation=uid())):
            self.assertEqual(ag.limits(self.h,changed),{"version":1,"services":[]})
    def test_unavailable_unknown_and_stale(self):
        r=self.proof(self.b,self.ab);self.assertTrue(ag.complete(self.h,self.b,r.attempt))
        def win(binding):
            row=ag.limits(self.h,binding)["services"][0]
            self.assertEqual(row["connection_id"],binding.connection)
            self.assertEqual((row["provider_id"],row["service_id"],row["access_mode"]),("antigravity","cli","subscription"))
            result=row["windows"][0]
            self.assertFalse({"value","total","resets_at"} & result.keys())
            return result["status"],result["reason"]
        self.assertEqual(win(self.a),("unknown","ambiguous_profile"))
        self.h.read_result=(1,False);self.assertEqual(win(self.b),("unavailable","source_unavailable"))
        self.h.read_result=(0,True);self.assertEqual(win(self.b),("unknown","not_reported"))
        self.h.wrong=self.a;self.assertEqual(win(self.b),("unknown","ambiguous_profile"))
        self.h.after_read=lambda:ag.disconnect(self.h,self.b)
        self.assertEqual(ag.limits(self.h,self.b),{"version":1,"services":[]})
        self.assertEqual(win(self.b),("unavailable","not_connected"))
    def test_never_uses_user_command_or_surrogate_account(self):
        self.assertEqual(ag.LOGIN[:3],(ag.BIN,"acp","--login"))
        self.assertEqual(ag.ACP[:3],(ag.BIN,"acp","--stdio"))
        self.assertEqual(ag.USAGE,(ag.BIN,"usage","--json"))
        with self.assertRaises(ValueError):replace(self.a,connection="../profile")
        with self.assertRaises(ValueError):replace(self.a,generation="00000000-0000-0000-0000-000000000000")

if __name__=="__main__":
    unittest.main()
