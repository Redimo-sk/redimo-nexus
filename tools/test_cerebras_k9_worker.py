# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Exercise the published K9 worker with scoped fixture leases and the real pinned SDK."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import pwd
import secrets
import ssl
import sys
import threading
import uuid
from unittest.mock import patch

sys.path.insert(0, "/opt/redimo-nexus/current")
import k9_runtime as runtime

METHOD = "cerebras_vault_api"


def ident():
    return str(uuid.uuid4())


def exercise(tls_dir, root):
    owner = pwd.getpwnam("nobody")
    run = root / "run"
    workdir = run / "work-cerebras"
    workdir.mkdir(parents=True, mode=0o700)
    os.chown(workdir, owner.pw_uid, owner.pw_gid)
    accounts = {label: ident() for label in "AB"}
    connections = {label: ident() for label in "AB"}
    keys = {label: secrets.token_hex(24) for label in "AB"}
    models = {label: "model-" + label for label in "AB"}
    labels = {key: label for label, key in keys.items()}
    active = set(accounts.values())
    tickets, lock = {}, threading.Lock()
    observations = []
    waiting = {label: threading.Event() for label in "AB"}
    release = threading.Event()

    class Endpoint(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            observations.append(("unexpected_get", self.path))
            self.send_error(404)

        def do_POST(self):
            if self.path != "/v1/chat/completions":
                observations.append(("unexpected_post", self.path))
                self.send_error(404)
                return
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            label = labels.get(self.headers.get("Authorization", "").removeprefix("Bearer "))
            model = data["model"]
            prompt = data["messages"][0]["content"]
            observations.append((label, model, prompt, data["max_completion_tokens"]))
            if not label or prompt == "fixture-reject":
                self.send_error(401)
                return
            if model != models[label]:
                self.send_error(404)
                return
            if prompt == "pending":
                waiting[label].set()
                if not release.wait(25):
                    self.send_error(503)
                    return
            reply = ("OK" if prompt == runtime.PROBE_PROMPT else label + "/" + model)
            if prompt == "fixture-invalid-output":
                reply = keys[label]
            encoded = json.dumps({
                "id": "test", "object": "chat.completion", "created": 1, "model": model,
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant", "content": reply}}],
            }).encode()
            try:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)
            except OSError:
                pass  # The intentionally stopped A worker cannot receive its old request.

    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(tls_dir / "leaf.crt", tls_dir / "leaf.key")
    with ThreadingHTTPServer(("127.0.0.1", 443), Endpoint) as server, ExitStack() as stack:
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        os.setgroups([]); os.setgid(owner.pw_gid); os.setuid(owner.pw_uid)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        stack.callback(server.shutdown)
        worker = runtime.Worker("cerebras", broker_uid=os.getuid(), run=run, adapters=root / "adapters")

        # The real Worker.handle and Worker.stop are untouched. Only the broker/lease
        # transport and vault key lookup are fixture implementations. No live vault.
        def rpc(_socket, request, **kwargs):
            with lock:
                ticket = request["ticket"]
                label = tickets.get(ticket)
                if request["action"] == "consume":
                    tickets.pop(ticket, None)
                    return {}
                if not label or accounts[label] not in active:
                    return {"error": "not_found"}
                return {"ref": "bao:qa:nxv-cerebras:cerebras:" + METHOD + ":" + accounts[label]}

        def read(ref):
            return keys[next(label for label in accounts if ref.endswith(":" + accounts[label]))]

        stack.enter_context(patch.object(runtime.wire, "rpc", rpc))
        stack.enter_context(patch.object(runtime.local_vault, "read_lease", read))

        def call(label, prompt, action="work", model=None):
            ticket = ident()
            with lock:
                tickets[ticket] = label
            return worker.handle(os.getuid(), {
                "action": action, "account_id": accounts[label], "ticket": ticket,
                "connection_id": connections[label], "prompt": prompt,
                "model": models[label] if model is None else model})

        for label in "AB":
            assert call(label, None, "probe") == {"text": "OK"}
        with ThreadPoolExecutor(2) as pool:
            jobs = {label: pool.submit(call, label, "common") for label in "AB"}
            for label, job in jobs.items():
                assert job.result(30) == {"text": label + "/" + models[label]}
            jobs = {label: pool.submit(call, label, "pending") for label in "AB"}
            try:
                assert all(waiting[label].wait(20) for label in "AB")
                with lock:
                    active.remove(accounts["A"])
                assert worker.handle(os.getuid(), {"action": "stop", "account_id": accounts["A"]}) == {"stopped": True}
                assert "error" in jobs["A"].result(5)
                assert not jobs["B"].done()
            finally:
                release.set()
            assert jobs["B"].result(10) == {"text": "B/model-B"}
        before = len(observations)
        assert call("A", "after") == {"error": "not_found"}
        assert call("B", "after") == {"text": "B/model-B"}
        assert observations[before:] == [("B", "model-B", "after", 2048)]
        assert call("B", "fixture-reject") == {"error": "provider_rejected_key"}
        assert call("B", "wrong-model", model="model-A") == {"error": "model_unavailable"}
        assert call("B", "fixture-invalid-output") == {"error": "provider_invalid_output"}
        before = len(observations)
        assert call("B", "no-model", model="") == {"error": "model_unavailable"}
        assert len(observations) == before == 10 and not list(workdir.iterdir()) and not worker.groups
        assert {(r[0], r[1]) for r in observations if len(r) == 4 and r[2] == "common"} == {
            ("A", "model-A"), ("B", "model-B")}
        assert all(len(r) == 4 and r[3] == (64 if r[2] == runtime.PROBE_PROMPT else 2048)
                   for r in observations)
    print("PASS K9 worker + real SDK; 2 probes, 2 addressed replies, A stopped in flight, "
          "B independent and callable, revoked A denied, safe errors; 10 loopback POSTs")


if __name__ == "__main__":
    exercise(Path(sys.argv[1]), Path(sys.argv[2]))
