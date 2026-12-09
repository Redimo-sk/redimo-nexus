# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run only in test-official-kimi.sh's network/mount namespace; fixture keys are synthetic."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import uuid
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import bridge_link
import kimi_acp as acp
import kimi_native as native
from provider_application import Connection, ProviderFailure
from provider_bridge import ProviderLink


class Receiver(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        srv = self.server
        try:
            token = self.headers["Authorization"].removeprefix("Bearer ")
            if token not in srv.routes:
                srv.denied += 1
                self.send_error(401)
                return
            account, path, model = srv.routes[token]
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert self.path == path and body["model"] == model and not body.get("tools")
            texts = []
            for item in body["messages"]:
                if item["role"] == "user":
                    value = item["content"]
                    if isinstance(value, str):
                        texts.append(value)
                    else:
                        texts.extend(b["text"] for b in value if b.get("type") == "text")
            with srv.lock:
                matches = [t for t in texts if (account, t) in srv.expected]
                assert len(matches) == 1, "exact text or destination mismatch"
                text = matches[0]
                reply = srv.expected.pop((account, text))
                srv.calls.append((account, text))
            if srv.barrier is not None:
                srv.barrier.wait(timeout=12)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for delta, reason in [({"role": "assistant", "content": reply[:4]}, None),
                                  ({"content": reply[4:]}, None), ({}, "stop")]:
                packet = {"id": "test", "object": "chat.completion.chunk", "created": 1,
                          "model": model, "choices": [{"index": 0, "delta": delta, "finish_reason": reason}]}
                self.wfile.write(("data: " + json.dumps(packet) + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")
        except Exception as exc:
            with srv.lock:
                srv.failures.append(type(exc).__name__)
            self.send_error(422)


@contextmanager
def fixture(base):
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ca, key = base / "fixture.crt", base / "fixture.key"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=fixture", "-addext", "subjectAltName=DNS:api.moonshot.ai,DNS:api.kimi.ai",
                    "-keyout", key, "-out", ca], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    tls.load_cert_chain(ca, key)
    with ThreadingHTTPServer(("127.0.0.1", 443), Receiver) as srv:
        srv.socket = tls.wrap_socket(srv.socket, server_side=True)
        srv.routes, srv.expected, srv.calls, srv.failures = {}, {}, [], []
        srv.barrier, srv.lock, srv.denied = None, threading.Lock(), 0
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        original = native._environment
        homes = set()

        def env(home):
            assert home.is_relative_to(base) and (home.stat().st_mode & 0o777) == 0o700
            with srv.lock:
                assert home not in homes
                homes.add(home)
            return {**original(home), "NODE_EXTRA_CA_CERTS": str(ca), "SSL_CERT_FILE": str(ca)}

        try:
            with mock.patch.object(native, "_environment", env):
                yield srv
        finally:
            srv.shutdown()
            thread.join(3)


def reject(call, code):
    try:
        call()
    except ProviderFailure as err:
        assert str(err) == code, str(err)
    else:
        raise AssertionError("request should have failed")


def main():
    assert os.geteuid() != 0 and native.available()
    assert {name for _, name in socket.if_nameindex()} == {"lo"}
    mode = "moonshot_api"
    with tempfile.TemporaryDirectory(dir="/dev/shm") as memory, tempfile.TemporaryDirectory() as owner:
        base = Path(memory)
        runtime = base / "runtime"
        runtime.mkdir(mode=0o700)
        with fixture(base) as srv:
            profiles, apps, bridges, links, grants = [], [], [], [], {}
            for i, method in enumerate([mode, mode, mode], 1):
                c = Connection(str(uuid.uuid4()), "kimi", method, i, "L0+")
                sel = acp.Selection(c, 1, "kimi-k2.5" if method == mode else "kimi-for-coding")
                grant = acp.KeyGrant(sel, "sk-" + secrets.token_urlsafe(24))
                grants[sel] = grant
                srv.routes[grant.key] = (i, "/v1/chat/completions" if method == mode else
                                         "/coding/v1/chat/completions", sel.model)
                app = acp.KimiAcpApplication(sel, Path(owner), resolve=grants.get,
                                             is_current=lambda s: s in grants, runtime_root=runtime)
                bridge = bridge_link.MemoryBridge(str(uuid.uuid4()), c.id)
                profiles.append(app.profile)
                apps.append(app)
                bridges.append(bridge)
                links.append(ProviderLink(bridge, app))
            assert len(set(profiles)) == 3
            # The membership key route is closed (endpoint unverified): no application can be built for it.
            closed = acp.Selection(Connection(str(uuid.uuid4()), "kimi", "kimi_membership_key", 9, "L0+"), 1,
                                   "kimi-for-coding")
            try:
                acp.KimiAcpApplication(closed, Path(owner), resolve=grants.get, is_current=lambda s: True,
                                       runtime_root=runtime)
            except ValueError as exc:
                assert str(exc) == "invalid_provider_connection", exc
            else:
                raise AssertionError("kimi_membership_key accepted by the ACP adapter")
            # One jointly addressed text, two distinct replies, plus a unique second message to B.
            group = 'Spoločná otázka „žltý kôň“ 🐴\nSecond line: "--flag" | $HOME.'
            for i in [0, 1]:
                bridges[i].deliver(17, group)
                srv.expected[i + 1, group] = "odpoveď-" + str(i + 1)
            srv.barrier = threading.Barrier(2)
            with ThreadPoolExecutor(2) as pool:
                tasks = [pool.submit(link.run_once, 1) for link in links[:2]]
                assert [t.result(timeout=100) for t in tasks] == [1, 1]
            srv.barrier = None
            assert sorted(srv.calls) == [(1, group), (2, group)]
            assert [b.replies.get("17") for b in bridges[:2]] == ["odpoveď-1", "odpoveď-2"]
            # Even a same-provider, same-method grant for B must be refused for A.
            with mock.patch.object(apps[0], "resolve", return_value=grants[apps[1].selection]):
                reject(lambda: apps[0].reply("ignored"), "provider_key_unavailable")
            old = apps[0].selection
            expired = acp.KeyGrant(acp.Selection(old.connection, old.generation + 1, old.model), grants[old].key)
            with mock.patch.object(apps[0], "resolve", return_value=expired):
                reject(lambda: apps[0].reply("ignored"), "provider_key_unavailable")
            del grants[apps[0].selection]
            reject(lambda: apps[0].reply("ignored"), "provider_connection_changed")
            # A change between process startup and submission must not reach the fixture.
            with mock.patch.object(apps[1], "is_current", side_effect=[True, False]):
                reject(lambda: apps[1].reply("ignored"), "provider_connection_changed")
            reject(lambda: apps[1].reply("/login"), "provider_invalid_input")
            assert len(srv.calls) == 2
            follow = "Iba druhý účet.\nA teraz ešte jeden riadok."
            srv.expected[2, follow] = "iba-druhý"
            bridges[1].deliver(18, follow)
            assert links[1].run_once(1) == 1 and bridges[1].replies["18"] == "iba-druhý"
            assert "18" not in bridges[0].replies
            member = 'Členská kvóta.'
            srv.expected[3, member] = "členstvo"
            bridges[2].deliver(19, member)
            assert links[2].run_once(1) == 1 and bridges[2].replies["19"] == "členstvo"
            assert srv.calls[-2:] == [(2, follow), (3, member)]
            # A provider-side rejection must not become an assistant reply or switch method.
            del srv.routes[grants[apps[2].selection].key]
            try:
                with apps[2].locked_profile():
                    apps[2].reply("Odpojená členská trasa.")
            except ProviderFailure:
                pass
            else:
                raise AssertionError("provider denial returned as a reply")
            assert srv.denied == 1 and len(srv.calls) == 4
            assert not srv.expected and not srv.failures
            assert not list(runtime.iterdir())
            print("PASS Kimi ACP 2.8.1: 4 exact messages/4 bound replies; concurrent same-method "
                  "accounts, closed membership route refused, zero tools, HTTP 401, stale/wrong grants and commands "
                  "refused, no fallback after disconnect, temporary homes removed.")


if __name__ == "__main__":
    main()
