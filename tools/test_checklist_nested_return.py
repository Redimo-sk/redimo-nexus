# SPDX-License-Identifier: AGPL-3.0-only
"""Run as root in disposable Ubuntu. Arguments are the four official ZIPs in release order.
The unmodified standard gate creates real slots, locks, reports and journals. Database and service IO
are simulated only here; the infrastructure acceptance uses the real MariaDB restore and systemd.
"""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import types
import sys
import unittest
from unittest.mock import patch

from test_upgrade_owner_sso_offline import g,w,Fixture,old,new  # consumes checklist and SSO ZIP arguments
parent,first=map(Path,sys.argv[1:3])
del sys.argv[1:3]

class Composed(unittest.TestCase):
    def test_stack(self):
        with tempfile.TemporaryDirectory(dir="/root") as root:
            base=Path(root)
            state=base/"state"
            state.mkdir()
            (base/"releases").mkdir()
            (state/"owner").write_text("fixture")
            args=types.SimpleNamespace(base=base,state=state,systemctl=None,port=0,lock=base/"lock",
                health_seconds=0,socket=None,db_unit=None,backups=base/"backups",owner_session=False,
                fenced=False,restore_backup=False)
            node=g.Node(args)
            data,rev=g.read_archive(parent)
            self.assertEqual(rev,w.PARENT)
            node.stage(data,rev)
            (base/"current").symlink_to(base/"releases"/rev)
            (state/"revision").write_text(rev+chr(10))
            node.services=lambda:[g.MAIN]
            node.stop=node.start=node.restart=lambda services:None
            node.health=lambda r,svc:{"served":node.current(),"state":403,"services":svc}
            node.db_state=lambda rev:"ok"
            node.runner=lambda rev,op,*rest:'{"locked":[]}' if op=="fence" else "done"
            bid="20261207T090000Z"
            calls=[]
            contents=["initial"]
            def backup(rev,op,*params):
                calls.append((op,params))
                p=node.backups/bid
                if op=="backup":
                    p.mkdir(parents=True)
                    (p/"backup.json").write_text(json.dumps({"id":bid,"release":params[-1],"quiescent":True}))
                    (p/"files.sha256").write_text("synthetic original proof")
                    (p/"data-fixture.json").write_text(json.dumps(contents))
                    return {"id":bid,"quiescent":True}
                if op=="verify": return {"result":"ok"}
                self.assertEqual((op,params),("restore",("--id",bid,"--server","systemd")))
                contents[:]=json.loads((p/"data-fixture.json").read_text())
                return {"check":{"result":"ok"}}
            node.backup_tool=backup
            def pub(op,target,zip_path=None,restore=False):
                args.mode,args.approve_manifest,args.archive,args.restore_backup=op,target,zip_path,restore
                rep=g.Report(op)
                with patch.object(g,"Node",return_value=node):
                    try:
                        result=g.run(args,rep)
                    except g.Refused as error:
                        rep.step("refused",str(error))
                        with contextlib.redirect_stdout(io.StringIO()):
                            rep.finish("refused",node)
                        raise
                    with contextlib.redirect_stdout(io.StringIO()):
                        rep.finish(result,node)
                self.assertEqual(result,"ok")
            pub("apply",w.OLD,old)
            h=Fixture(node)
            h.active=True
            def operator(op,target,origin=None,restore=False):
                with g.locked(node.lock):
                    return w.workflow(g,node,h,op,target,new,origin,restore)
            origin=operator("capture-checklist",w.OLD).split()[-1]
            with self.assertRaises(RuntimeError): operator("capture-checklist",w.OLD)
            h.active=False
            operator("apply",w.NEW)
            h.active=True
            operator("verify",w.NEW)
            pub("apply",w.FIRST_CONSENT,first)
            pub("rollback",w.NEW)
            h.active=False
            operator("rollback",w.OLD)
            h.active=True
            operator("verify",w.OLD)
            with self.assertRaisesRegex(g.Refused,"not installed by this tool"):
                pub("rollback",w.PARENT,restore=True)
            self.assertEqual(g.last_receipt(node)["new"],w.FIRST_CONSENT)
            calls.clear()
            contents.append("after-0056")
            with self.assertRaises(RuntimeError): operator("plan-checklist-return",w.PARENT,"0"*64)
            ledger=state/"releases.jsonl"
            history=ledger.read_bytes()
            # A backup registered on the previous, pre-boot-fix parent is not this origin.
            metadata=node.backups/bid/"backup.json"
            original_metadata=metadata.read_bytes()
            prior=json.loads(original_metadata)
            prior["release"]='ed26e421374c6bf321b493e495abc18941dc0396446758c2d5ab80fb3c135a82'
            metadata.write_text(json.dumps(prior))
            with self.assertRaises(RuntimeError): operator("plan-checklist-return",w.PARENT,origin)
            self.assertEqual(calls,[])
            metadata.write_bytes(original_metadata)
            # Negative mutations are confined to this disposable fixture.
            for damaged in (history.replace(w.PARENT.encode(),b"0"*64,1),
                            history.replace(w.FIRST_CONSENT.encode(),
                                            b"40fd7a3745d1b65a3a87c4d400c0a4865868e3b0cabe1afd2057400319c9387c",1),
                            history.replace(w.FIRST_CONSENT.encode(),
                                            b"306d6f8e3060e17b9c7d65f010c5a7a0b6763eb397df6f360826efdf1d986d97",1),
                            history+b'{"mode":"apply","result":"ok"}'+bytes([10]),
                            history.replace(b"the running release was not installed by this tool",b"different refusal")):
                ledger.write_bytes(damaged)
                with self.assertRaises(RuntimeError): operator("plan-checklist-return",w.PARENT,origin)
            ledger.write_bytes(history)
            self.assertIn(bid,operator("plan-checklist-return",w.PARENT,origin))
            with self.assertRaises(RuntimeError): operator("rollback-checklist",w.PARENT,origin)
            self.assertEqual(calls,[])
            operator("rollback-checklist",w.PARENT,origin,True)
            self.assertEqual(contents,["initial"])
            self.assertEqual(node.current(),w.PARENT)
            self.assertTrue(ledger.read_bytes().startswith(history))
            self.assertEqual([op for op,_ in calls],["verify","restore"])
            self.assertEqual(json.loads(ledger.read_bytes().splitlines()[-1])["backup_id"],bid)
            with self.assertRaises(RuntimeError): operator("rollback-checklist",w.PARENT,origin,True)

if __name__=="__main__":
    unittest.main()
