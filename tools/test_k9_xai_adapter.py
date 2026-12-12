# SPDX-License-Identifier: AGPL-3.0-only
"""The xAI adapter with the real local K9 worker and an offline HTTP fixture."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
ADAPTER = ROOT / "foundation/k9-adapter-xai_vault_api.py"
SPEC = importlib.util.spec_from_file_location("xai_adapter", ADAPTER)
xai = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(xai)

A, B = (str(UUID(int=n)) for n in (1, 2))
CA, CB = (str(UUID(int=n)) for n in (3, 4))
KEYS = {A: "xai-fixture_A_123456789", B: "xai-fixture_B_123456789"}
MODELS = {A: "grok-test-a", B: "grok-test-b"}
PROBE = "Reply with the single word OK."


class RunTests(unittest.TestCase):
    def expect_refused(self, code, *args):
        with self.assertRaisesRegex(xai.Refused, "^" + code + "$"):
            xai.run(*args)

    def test_explicit_model_request_and_key_binding(self):
        def blocked(*_):
            self.fail("provider must not be called")
        self.expect_refused("model_unavailable", "work", "", KEYS[A],
                            {"prompt": "Synthetic", "connection_id": CA, "model": ""}, blocked)
        self.expect_refused("provider_failed", "work", MODELS[A], KEYS[A],
                            {"prompt": "Synthetic", "connection_id": CA, "model": MODELS[B]}, blocked)
        self.expect_refused("provider_failed", "work", MODELS[A], KEYS[A],
                            {"prompt": KEYS[A], "connection_id": CA, "model": MODELS[A]}, blocked)
        self.expect_refused("provider_failed", "probe", MODELS[A], KEYS[A],
                            {"prompt": PROBE, "connection_id": CA, "model": MODELS[A]}, blocked)
        self.expect_refused("provider_rejected_key", "work", MODELS[A], "wrong-key",
                            {"prompt": "Synthetic", "connection_id": CA, "model": MODELS[A]}, blocked)

    def test_disabled_key_and_wrong_model_return_no_text(self):
        req = {"prompt": PROBE, "connection_id": "", "model": MODELS[A]}
        calls = []
        def blocked(method, path, key):
            calls.append((method, path))
            return {"api_key_blocked": False, "api_key_disabled": True, "team_blocked": False}
        self.expect_refused("provider_rejected_key", "probe", MODELS[A], KEYS[A], req, blocked)
        self.assertEqual(calls, [("GET", xai.KEY_INFO)])

        def wrong_model(method, path, key, payload=None):
            if method == "GET":
                return {"object": "model", "owned_by": "xai", "id": MODELS[A],
                        "input_modalities": ["text"], "output_modalities": ["text"]}
            return {"id": "synthetic", "object": "chat.completion", "model": MODELS[B], "choices": [{"finish_reason": "stop",
                    "message": {"role": "assistant", "content": "synthetic"}}]}
        self.expect_refused("provider_invalid_output", "work", MODELS[A], KEYS[A],
                            {"prompt": "Synthetic", "connection_id": CA, "model": MODELS[A]}, wrong_model)

    def test_probe_requires_independent_chat_and_model_grants(self):
        model = MODELS[A]
        req = {"prompt": PROBE, "connection_id": "", "model": model}
        chat, endpoint_any = "api-key:endpoint:chat", "api-key:endpoint:*"
        selected, model_any = "api-key:model:" + model, "api-key:model:*"
        cases = [
            (None, False), ([], False), (["***"], False), (["api-key:*"], False),
            (["api-key:endpoint:models", selected], False), ([chat], False),
            ([chat, "api-key:model:" + MODELS[B]], False),
            ([chat, "api-key:model:grok-*"], False), ([chat, selected, None], False),
            ([chat, selected], True), ([endpoint_any, selected], True),
            ([chat, model_any], True), ([endpoint_any, model_any], True),
        ]
        for acl, allowed in cases:
            with self.subTest(acl=acl):
                calls = []
                def send(method, path, key):
                    calls.append((method, path))
                    self.assertEqual(key, KEYS[A])
                    if path == xai.KEY_INFO:
                        info = dict(api_key_id="fixture", api_key_blocked=False,
                                    api_key_disabled=False, team_blocked=False)
                        if acl is not None:
                            info["acls"] = acl
                        return info
                    return dict(id=model, object="model", owned_by="xai",
                                input_modalities=["text"], output_modalities=["text"])
                if allowed:
                    self.assertEqual(xai.run("probe", model, KEYS[A], req, send), "")
                    self.assertEqual(calls, [("GET", xai.KEY_INFO), ("GET", xai.LANGUAGE_MODEL + model)])
                else:
                    self.expect_refused("provider_failed", "probe", model, KEYS[A], req, send)
                    self.assertEqual(calls, [("GET", xai.KEY_INFO)])

    def test_work_accepts_only_complete_unrefused_chat(self):
        model = MODELS[A]
        req = {"prompt": "Synthetic", "connection_id": CA, "model": model}
        message = {"role": "assistant", "content": "synthetic", "refusal": None}
        choice = {"finish_reason": "stop", "message": message}
        good = {"id": "synthetic", "object": "chat.completion", "model": model, "choices": [choice]}
        cases = [
            ({"object": None}, "missing object"), ({"object": "chat.completion.chunk"}, "chunk"),
            ({"id": ""}, "missing completion id"), ({"error": {}}, "conflicting error"),
            ({"choices": [dict(choice, message=dict(message, refusal="declined"))]}, "refusal"),
            ({"choices": [dict(choice, message=dict(message, content=None))]}, "missing text"),
            ({"choices": [dict(choice, finish_reason="length")]}, "incomplete"),
            ({"choices": [choice, choice]}, "ambiguous"),
        ]
        for extra, label in [({}, "complete"), *cases]:
            with self.subTest(label=label):
                def send(method, path, key, payload=None):
                    if method == "POST":
                        return good | extra
                    return dict(id=model, object="model", owned_by="xai",
                                input_modalities=["text"], output_modalities=["text"])
                if extra:
                    self.expect_refused("provider_invalid_output", "work", model, KEYS[A], req, send)
                else:
                    self.assertEqual(xai.run("work", model, KEYS[A], req, send), "synthetic")

    def test_request_file_is_private_regular_worker_file(self):
        with tempfile.TemporaryDirectory() as work, patch.object(xai, "WORKDIR", Path(work)):
            target = Path(work) / "request-fixture"
            target.write_text("{}")
            target.chmod(0o644)
            with self.assertRaisesRegex(xai.Refused, "provider_failed"):
                xai.read_request(target)
            target.chmod(0o600)
            self.assertEqual(xai.read_request(target), {})
            symlink = Path(work) / "request-link"
            symlink.symlink_to(target)
            with self.assertRaises(OSError):
                xai.read_request(symlink)


# Install a subprocess-local HTTPS test double before importing the adapter. A provider URL
# can never reach the network. The fixture records only HTTP verbs, paths and opaque A/B labels.
WRAPPER = '''#!/usr/bin/python3 -I
import http.client
import json
import os
from pathlib import Path
import runpy
import sys
fixtures = {fixtures!r}
calls = Path({calls!r})
class Peer:
    def __init__(self, host, timeout):
        assert host == "api.x.ai"
    def request(self, method, path, body=None, headers=None):
        label, model, cid = fixtures[headers["Authorization"]]
        local = json.loads(Path(os.environ["NEXUS_K9_REQUEST_FILE"]).read_bytes())
        assert local["connection_id"] in ("", cid)
        with calls.open("a") as out:
            print(json.dumps([label, method, path]), file=out)
        self.status = 200
        if method == "GET":
            assert body is None
            if path == "/v1/api-key":
                obj = dict(api_key_blocked=False, api_key_disabled=False, team_blocked=False,
                           api_key_id=label, acls=["api-key:endpoint:chat", "api-key:model:" + model])
            elif path == "/v1/language-models/" + model:
                obj = dict(object="model", id=model, owned_by="xai", input_modalities=["text"],
                           output_modalities=["text"])
            else:
                self.status, obj = 404, {{}}
        else:
            assert method == "POST" and path == "/v1/chat/completions"
            assert local["connection_id"] == cid
            payload = json.loads(body)
            assert payload["model"] == model and payload["messages"] == [dict(role="user",content="work-" + label)]
            obj = dict(id="synthetic", object="chat.completion", model=model, choices=[dict(finish_reason="stop",
                message=dict(role="assistant",content="response-" + label))])
        self.body = json.dumps(obj).encode()
    def getresponse(self):
        return self
    def read(self, size):
        return self.body[:size]
    def close(self):
        pass
http.client.HTTPSConnection = Peer
app = runpy.run_path({source!r})
app["read_request"].__globals__["WORKDIR"] = Path({work!r})
sys.exit(app["main"]())
'''


class WorkerTests(unittest.TestCase):
    def test_two_accounts_both_orders_without_network(self):
        import sys
        sys.path.insert(0, str(ROOT / "foundation"))
        from k9_runtime import Worker
        with tempfile.TemporaryDirectory() as space:
            base = Path(space)
            adapters = base / "adapters"
            adapters.mkdir(mode=0o700)
            calls = base / "calls"
            work = base / "work-grok"
            work.mkdir(mode=0o700)
            launcher = adapters / "xai_vault_api"
            fixtures = {"Bearer " + KEYS[A]: ("A", MODELS[A], CA),
                        "Bearer " + KEYS[B]: ("B", MODELS[B], CB)}
            launcher.write_text(WRAPPER.format(fixtures=fixtures, calls=str(calls), source=str(ADAPTER), work=str(work)))
            launcher.chmod(0o700)
            worker = Worker("grok", adapters=adapters, trusted_uid=os.getuid(), broker_uid=os.getuid(), run=base)
            expected = []
            seq = {A: ("A", CA), B: ("B", CB)}
            self.assertEqual(worker.run(A, "xai_vault_api", "probe", "", PROBE, "", KEYS[A]),
                             {"error": "model_unavailable"})
            for order in ((A,B), (B,A)):
                for account in order:
                    label, cid = seq[account]
                    model, key = MODELS[account], KEYS[account]
                    self.assertEqual(worker.run(account,"xai_vault_api","probe",model,PROBE,"",key), {"text": ""})
                    self.assertEqual(worker.run(account,"xai_vault_api","work",model,"work-"+label,cid,key),
                                     {"text": "response-" + label})
                    expected += [[label,"GET","/v1/api-key"], [label,"GET","/v1/language-models/"+model],
                                 [label,"GET","/v1/language-models/"+model], [label,"POST","/v1/chat/completions"]]
            self.assertEqual(worker.run(A,"xai_vault_api","work",MODELS[B],"work-A",CA,KEYS[A]),
                             {"error": "model_unavailable"})
            expected.append(["A", "GET", "/v1/language-models/"+MODELS[B]])
            self.assertEqual([json.loads(l) for l in calls.read_text().splitlines()], expected)
            self.assertEqual(list(work.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
