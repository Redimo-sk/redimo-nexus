# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Disposable MariaDB only. Run as the console OS account: python3 test_api_key_secrecy.py DB_SOCKET WORK.

The owner connects Claude and Codex with an API key of their own through the real HTTP
service. Each key is synthetic and generated for this run. The official clients are
replaced at their process boundary, so no provider is called. The service must hand the
key only to the client it starts and keep it out of its own output and every response.
The calling script then searches the database dump and the data directory for the keys
written to WORK/needles.
"""
import json
import multiprocessing
import os
import socket
import sys
import time
import uuid
from contextlib import ExitStack, contextmanager
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
from unittest.mock import patch


def server(db_socket, ticket_socket, port, work, keys):
    log = os.open(work / "service.log", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    os.dup2(log, 1)
    os.dup2(log, 2)
    sys.stdout.reconfigure(line_buffering=True)
    sys.stderr.reconfigure(line_buffering=True)
    # Marker proves that this file captures the service's own output.
    print("secrecy-fixture: service output captured", flush=True)
    import claude_native
    import codex_adapter
    import nexus

    handed = work / "handed"

    def claude_run(key, model, prompt, generation, budget):
        # The process boundary: the key reaches only the official client's environment.
        assert key == keys["claude"] and model == "claude-fixture-1"
        with handed.open("a") as out:
            out.write("claude\n")
        return "OK"

    class Rpc:
        def send(self, method, params, request_id):
            if method == "account/login/start":
                assert params == {"type": "apiKey", "apiKey": keys["codex"]}
                with handed.open("a") as out:
                    out.write("codex\n")
                return {"type": "apiKey"}
            if method == "account/logout":
                return {}
            assert method == "account/read"
            return {"account": {"type": "apiKey"}}

    @contextmanager
    def api_server(root):
        yield Rpc()

    (work / "codex" / "home").mkdir(parents=True)
    sys.argv = ["nexus", "--mariadb-socket", db_socket, "--owner-socket", str(ticket_socket),
                "--port", str(port)]
    with ExitStack() as stack:
        stack.enter_context(patch.object(claude_native, "available", lambda: True))
        stack.enter_context(patch.object(claude_native, "_run", claude_run))
        for name, value in {"available": lambda: True, "ROOT": work / "codex" / "home",
                            "_check_runtime": lambda path: None, "_api_server": api_server,
                            "_auth_file": lambda root: True,
                            "_run_plan": lambda prompt, mode, root, model: "OK"}.items():
            stack.enter_context(patch.object(codex_adapter, name, value))
        nexus.main()


def test(db_socket, work):
    keys = {"claude": "sk-ant-api03-" + uuid.uuid4().hex + uuid.uuid4().hex[:16],
            "codex": "sk-proj-" + uuid.uuid4().hex + uuid.uuid4().hex}
    # The synthetic keys are written only for the calling script's database search.
    (work / "needles").write_text("\n".join(keys.values()) + "\n")
    opener = build_opener(ProxyHandler({}))
    responses = []
    token = ""
    url = ""

    def api(path, body=None, key=None, expected=200):
        data = json.dumps(body).encode() if body is not None else None
        req = Request(url + path, data=data, headers={
            "X-Nexus-Key": token if key is None else key, "Content-Type": "application/json"})
        try:
            with opener.open(req, timeout=10) as res:
                status, raw = res.status, res.read()
        except HTTPError as err:
            status, raw = err.code, err.read()
        responses.append(raw)
        result = json.loads(raw)
        assert status in (expected if isinstance(expected, tuple) else (expected,)), (path, status, expected, result)
        return result

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    ticket_socket = work / "owner.sock"
    proc = multiprocessing.Process(target=server, args=(db_socket, ticket_socket, port, work, keys))
    proc.start()
    try:
        for _ in range(200):
            if ticket_socket.exists():
                break
            assert proc.is_alive()
            time.sleep(.05)
        with socket.socket(socket.AF_UNIX) as channel:
            channel.settimeout(4)
            channel.connect(str(ticket_socket))
            channel.sendall(b"SESSION\n")
            with channel.makefile("r") as stream:
                ticket = stream.readline(100).strip()
        url = f"http://127.0.0.1:{port}"
        token = api("/pair", {}, ticket)["session"]
        notice = api("/consent")
        api("/consent", {"version": notice["version"], "sequence": notice["sequence"], "decision": "accept"})

        for provider, method, model in (("claude", "anthropic_api", "claude-fixture-1"),
                                        ("codex", "openai_api", "gpt-fixture-1")):
            slot = api("/provider", {"provider": provider, "action": "access"})
            assert method in [m["id"] for m in slot["access"]["methods"]] and "api" in slot["modes"]
            request = {"provider": provider, "action": "connect", "mode": "api", "access_method": method,
                       "credential": keys[provider], "model": model}
            # Without the explicit billing consent the key is refused, and the refusal does not echo it.
            api("/provider", dict(request, api_consent=False), expected=400)
            # A malformed variant of the key is refused without being repeated.
            api("/provider", dict(request, api_consent=True, credential=keys[provider] + " é"),
                expected=(400, 502))
            assert api("/provider", dict(request, api_consent=True))["ready"] is True
            status = {"provider": provider, "action": "status", "mode": "api", "access_method": method}
            assert api("/provider", status)["ready"] is True
        for path in ("/setup", "/state", "/onboarding"):
            api(path)
        for provider, method in (("claude", "anthropic_api"), ("codex", "openai_api")):
            assert api("/provider", {"provider": provider, "action": "disconnect", "mode": "api",
                                     "access_method": method})["ready"] is False
        assert sorted((work / "handed").read_text().split()) == ["claude", "codex"]
    finally:
        proc.terminate()
        proc.join(10)

    log = (work / "service.log").read_bytes()
    assert b"secrecy-fixture: service output captured" in log, "the service output was not captured"
    for name, key in keys.items():
        body = key.split("-")[-1].encode()
        for raw in [log, *responses]:
            assert key.encode() not in raw and body not in raw, name
    assert len(responses) >= 15
    print(f"PASS synthetic Claude and Codex API keys reached only the client boundary; "
          f"absent from {len(responses)} API responses and {len(log)} B of service output")


if __name__ == "__main__":
    test(sys.argv[1], Path(sys.argv[2]))
