# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Offline Gemini tests. The HTTP boundary is replaced in every call."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import Mock, patch
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "foundation"))
import gemini_limits
import k9_console
import k9_runtime

api = runpy.run_path(str(ROOT / "foundation/k9-adapter-gemini_vault_api.py"))
A, B, C, D = [str(UUID(int=n)) for n in range(1,5)]


def row(aid, cid, **kw):
    return dict({"provider":"gemini","access_method":"gemini_vault_api","generation":1,
                 "account_id":aid,"connection_id":cid,"state":"ready","label":"PRIVATE"}, **kw)


class Gemini(unittest.TestCase):
    def test_scoped_single_response_tokens(self):
        def observe(pair):
            cid, value = pair
            model = "gemini-test"
            req = {"connection_id":cid, "prompt":"synthetic", "model":model}
            response = {"candidates":[{"finishReason":"STOP","content":{"parts":[{"text":"ok"}]}}],
                        "usageMetadata":{"totalTokenCount":value, "cachedContentTokenCount":0,
                                         "thoughtsTokenCount":True, "promptTokenCount":-1,
                                         "toolUsePromptTokenCount":2147483648, "extra":"private"}}
            send = Mock(return_value=response)
            answer, use = api["run_with_usage"]("work",model,"synthetic-key",req,send)
            self.assertEqual(send.call_count,1)
            self.assertEqual(answer,"ok")
            return use
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(observe, [(C, 0), (D, 13)]))
        for use, cid, value in zip(results,[C,D],[0,13]):
            self.assertEqual(use,{"connection_id":cid,"requested_model":"gemini-test","scope":"single_response",
                                  "unit":"tokens","counts":{"totalTokenCount":value,"cachedContentTokenCount":0}})

    def test_usage_absent_without_measurement(self):
        m = "gemini-test"
        r = {"connection_id":C, "prompt":"synthetic","model":m}
        good = {"candidates":[{"finishReason":"STOP","content":{"parts":[{"text":"ok"}]}}]}
        for metadata in [None, [], {}, {"totalTokenCount":"0"}, {"totalTokenCount":1.5}]:
            send = Mock(return_value={**good,"usageMetadata":metadata})
            self.assertEqual(api["run_with_usage"]("work",m,"synthetic-key",r,send),("ok",None))
        probe = Mock(return_value={"name":"models/"+m,"supportedGenerationMethods":["generateContent"],
                                  "usageMetadata":{"totalTokenCount":7}})
        self.assertEqual(api["run_with_usage"]("probe",m,"synthetic-key",{"model":m,"connection_id":""},probe),("",None))

    def test_scoped_list_protocol(self):
        rows = [row(A,C), row(B,D)]
        def rpc(*args, **kwargs):
            self.assertEqual(args[1], {"action":"list","provider":"gemini"})
            return {"accounts":rows}
        with patch.object(k9_console.wire,"uid_of",return_value=42), patch.object(k9_console.wire,"rpc",rpc):
            def view():
                code, payload = k9_console.handle({"action":"list","provider":"gemini"})
                self.assertEqual(code,200)
                return payload["provider_limits"]
            snap = view()
            self.assertEqual([s["connection_id"] for s in snap["services"]],[C,D])
            self.assertNotIn("PRIVATE",json.dumps(snap))
            for s in snap["services"]:
                self.assertEqual(s["windows"],[{"window_id":"service","status":"unavailable","label":"Kvóta projektu Google","reason":"not_reported"}])
            rows.pop(0)
            self.assertEqual([s["connection_id"] for s in view()["services"]],[D])

    def test_no_invented_scopes_or_subscription(self):
        collect = gemini_limits.from_owner_list
        for rows in ([row(A,C),row(B,C)], [row(A,C),row(A,D)], [row(A,C,generation=True)],
                     [row(A,C,access_method="gemini_google_account")], [row(A,C,state="removed")],
                     [row(A,"")], [row(A,C,provider="another")], None):
            self.assertEqual(collect(rows),{"version":1,"services":[]})
        for state, expected in [("vault_locked","source_unavailable"),("key_saved","not_connected")]:
            self.assertEqual(collect([row(A,C,state=state)])["services"][0]["windows"][0]["reason"],expected)

    def test_explicit_scope_only_and_error(self):
        with patch.object(k9_console.wire,"uid_of",return_value=42), patch.object(k9_console.wire,"rpc",return_value={"accounts":[]}):
            self.assertNotIn("provider_limits",k9_console.handle({"action":"list"})[1])
        with patch.object(k9_console.wire,"uid_of",return_value=42), patch.object(k9_console.wire,"rpc",return_value={"error":"vault_locked"}):
            self.assertEqual(k9_console.handle({"action":"list","provider":"gemini"}),(423,{"error":"vault_locked"}))

    def test_probe_never_transmits_prompt(self):
        for model in ("","gemini-demo"):
            request={"connection_id":"","model":model,"prompt":"PRIVATE"}
            def transport(method,path,key,body):
                self.assertEqual((method,body,key),("GET",None,"fixture-A"))
                self.assertEqual(path,"/v1beta/models/"+model if model else "/v1beta/models?pageSize=1")
                return {"name":"models/"+model,"supportedGenerationMethods":["generateContent"]} if model else {"models":[{"name":"models/gemini-demo"}]}
            self.assertEqual(api["run"]("probe",model,"fixture-A",request,transport),"")
        with self.assertRaises(api["Failure"]):
            api["run"]("probe","gemini-demo","fixture-A",{"connection_id":"","model":"gemini-demo"},lambda *_:{"name":"models/wrong"})

    def test_two_connections_choose_their_model_and_key(self):
        def task(cid):
            tag = "a" if cid==C else "b"
            model = "gemini-demo-"+tag
            def transport(method,path,key,body):
                self.assertEqual((method,path,key),("POST","/v1beta/models/"+model+":generateContent","fixture-"+tag))
                self.assertEqual(json.loads(body)["contents"][0]["parts"], [{"text":"offline-"+tag}])
                return {"candidates":[{"finishReason":"STOP","content":{"parts":[{"thought":True,"text":"hidden"},{"text":tag}]}}]}
            return api["run"]("work",model,"fixture-"+tag,{"connection_id":cid,"model":model,"prompt":"offline-"+tag},transport)
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(list(pool.map(task,[C,D])),["a","b"])
        for model in ("","gemini-a/b","models/gemini-other","gemini-a?target=b"):
            with self.assertRaises(api["Failure"]):
                api["run"]("work",model,"fixture-A",{"connection_id":C,"model":model,"prompt":"offline"},lambda *_:self.fail("unexpected I/O"))

    def test_output_is_scoped(self):
        model = "gemini-demo"
        for reason, text in [("MAX_TOKENS","partial"),("SAFETY","filtered"),("STOP","echo fixture-A")]:
            with self.assertRaises(api["Failure"]):
                api["run"]("work",model,"fixture-A",{"connection_id":C,"model":model,"prompt":"offline"},
                    lambda *_:{"candidates":[{"finishReason":reason,"content":{"parts":[{"text":text}]}}]})
        self.assertEqual(k9_runtime.parse_output(b'{"text": ""}\n',0,"fixture-A","probe"), {"text":""})
        self.assertEqual(k9_runtime.parse_output(b'{"error":"model_unavailable"}\n',1,"fixture-A","work"), {"error":"model_unavailable"})

    def test_https_origin_and_redirect_refusal(self):
        response = Mock(status=302)
        conn = Mock()
        conn.getresponse.return_value = response
        with patch("http.client.HTTPSConnection",return_value=conn) as open_tls:
            with self.assertRaisesRegex(api["Failure"],"provider_failed"):
                api["exchange"]("GET","/v1beta/models?pageSize=1","fixture-A",None)
            open_tls.assert_called_once_with("generativelanguage.googleapis.com",timeout=40)
            args, kw = conn.request.call_args
            self.assertEqual(args,("GET","/v1beta/models?pageSize=1"))
            self.assertIsNone(kw["body"])
            self.assertEqual(kw["headers"]["x-goog-api-key"],"fixture-A")
            conn.close.assert_called_once()
            response.read.assert_not_called()

    def test_catalogue(self):
        catalog=json.loads((ROOT/"foundation/provider-access.json").read_text())["providers"]["gemini"]
        m={m["id"]:m for m in catalog["methods"]}
        self.assertEqual((m["gemini_vault_api"]["flow"],m["gemini_vault_api"]["billing"]),("vault_worker_api","api"))
        self.assertIsNone(m["gemini_google_account"]["nexus_mode"])
        self.assertIn("18. júna 2026",m["gemini_google_account"]["guide_sk"])
        self.assertIn("licenc",m["gemini_google_account"]["guide_sk"])
        self.assertIn("projekt",m["gemini_vault_api"]["guide_sk"])
        self.assertIn("GEMINI_API_KEY",(ROOT/"foundation/k9-methods.json").read_text())
        self.assertIn("for adapter in k9-adapter-*",(ROOT/"foundation/install-k9.sh").read_text())

if __name__=="__main__":
    unittest.main()
