#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Tests of foundation/bridge_link.py without network and without a database."""
import json
import os
import stat
import sys
import tempfile
import textwrap
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "foundation"))
import bridge_link as bl  # noqa: E402

SESSION = "11111111-2222-4333-8444-555555555555"
OTHER_SESSION = "11111111-2222-4333-8444-666666666666"
CONN = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"

# A stand-in for addressed_message_bridge.py: same framing (JSON-RPC 2.0, one line), same tool
# results (content text + structuredContent, isError with {"error","retry"}), bridge_peer on stderr.
FAKE_SERVER = textwrap.dedent(r'''
    import json, os, sys
    session = os.environ["NEXUS_LEASE_SESSION"]
    conn = sys.argv[sys.argv.index("--connection-id") + 1]
    items = [(1, "101", "prvá správa"), (2, "102", "druhá správa")]
    offered, acked, replies = set(), set(), {}
    sys.stderr.write("bridge_peer 4242 9f0e8d7c-0000-4000-8000-000000000001\n"); sys.stderr.flush()
    def out(m):
        sys.stdout.write(json.dumps(m, ensure_ascii=False) + "\n"); sys.stdout.flush()
    def tool(name, a):
        if a.get("connection_id") != conn or a.get("session_id", session) != session:
            return {"error": "bridge_unavailable", "retry": False}, True
        if name == "bridge_read":
            c = a["after_id"]; pos = 0
            if c != "0":
                p, _, n = c.partition(":")
                if p != session: return {"error": "bridge_cursor_invalid", "retry": False}, True
                pos = int(n)
            for position, mid, text in items:
                if position > pos:
                    offered.add(mid)
                    return {"message": {"message_id": mid, "text": text}, "after_id": "%s:%d" % (session, position)}, False
            return {"message": None, "after_id": c}, False
        mid = a["message_id"]
        if name == "bridge_ack":
            if mid not in offered: return {"error": "bridge_unavailable", "retry": False}, True
            acked.add(mid); return {"message_id": mid, "state": "received"}, False
        if name == "bridge_reply":
            if mid not in acked: return {"error": "bridge_unavailable", "retry": False}, True
            if mid in replies and replies[mid] != a["text"]: return {"error": "bridge_reply_conflict", "retry": False}, True
            replies.setdefault(mid, a["text"]); return {"message_id": mid, "state": "answered"}, False
    for line in sys.stdin:
        m = json.loads(line)
        if "id" not in m: continue
        if m["method"] == "initialize":
            out({"jsonrpc": "2.0", "id": m["id"], "result": {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}}})
        elif m["method"] == "tools/call":
            body, err = tool(m["params"]["name"], m["params"]["arguments"])
            r = {"content": [{"type": "text", "text": json.dumps(body, ensure_ascii=False)}]}
            if err: r["isError"] = True
            else: r["structuredContent"] = body
            out({"jsonrpc": "2.0", "id": m["id"], "result": r})
        else:
            out({"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32601, "message": "Method not found"}})
''')


class Recorder:
    def __init__(self):
        self.events = []

    def __call__(self, event, **fields):
        self.events.append((event, fields))


def answers(texts):
    def run(text):
        return texts[text]
    return run


class MemoryLinkTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = os.path.join(self.tmp.name, "providers", "grok", "1")
        self.bridge = bl.MemoryBridge(SESSION, CONN)
        self.bridge.deliver(101, "otázka A")
        self.bridge.deliver(102, "otázka B")

    def tearDown(self):
        self.tmp.cleanup()

    def link(self, run, log=None):
        return bl.Link(self.bridge, bl.CursorStore(self.state, SESSION), run, log)

    def test_two_messages_two_matching_replies(self):
        link = self.link(answers({"otázka A": "odpoveď A", "otázka B": "odpoveď B"}))
        self.assertEqual(link.step(), "answered")
        self.assertEqual(link.step(), "answered")
        self.assertEqual(link.step(), "idle")
        self.assertEqual(self.bridge.replies, {"101": "odpoveď A", "102": "odpoveď B"})

    def test_restart_does_not_duplicate(self):
        calls = []

        def run(text):
            calls.append(text)
            return "ok " + text
        self.link(run).step()
        self.assertEqual(self.link(run).step(), "answered")     # new process, same state directory
        self.assertEqual(self.link(run).step(), "idle")
        self.assertEqual(calls, ["otázka A", "otázka B"])

    def test_failed_reply_is_retried_with_the_same_text(self):
        n = [0]

        def run(text):
            n[0] += 1
            return "pokus %d" % n[0]                              # a provider is not deterministic
        self.bridge.fail_next["reply"] = "bridge_unavailable"
        with self.assertRaises(bl.BridgeError):
            self.link(run).step()
        self.assertEqual(self.link(run).step(), "answered")      # same cursor -> same message
        self.assertEqual(self.bridge.replies["101"], "pokus 1")
        self.assertEqual(n[0], 1)

    def test_conflict_never_overwrites_and_moves_on(self):
        self.bridge.offered.add("101")
        self.bridge.acked["101"] = 0
        self.bridge.replies["101"] = "staršia odpoveď"
        rec = Recorder()
        self.assertEqual(self.link(lambda t: "nová", rec).step(), "already_answered")
        self.assertEqual(self.bridge.replies["101"], "staršia odpoveď")
        self.assertIn(("reply_conflict", {"message_id": "101"}), rec.events)
        self.assertEqual(self.link(lambda t: "nová").step(), "answered")   # cursor moved to 102

    def test_provider_failure_answers_with_code_and_continues(self):
        def run(text):
            if text == "otázka A":
                raise bl.ProviderFailure("exit_1")
            return "ok"
        link = self.link(run)
        self.assertEqual(link.step(), "answered")
        self.assertEqual(link.step(), "answered")
        self.assertEqual(self.bridge.replies["101"], "exit_1")
        self.assertEqual(self.bridge.replies["102"], "ok")

    def test_log_never_carries_text(self):
        rec = Recorder()
        self.link(answers({"otázka A": "tajná odpoveď A"}), rec).step()
        dump = json.dumps(rec.events, ensure_ascii=False)
        self.assertNotIn("otázka A", dump)
        self.assertNotIn("tajná odpoveď", dump)
        self.assertIn('"length"', dump)

    def test_state_is_private_and_session_bound(self):
        self.link(answers({"otázka A": "a"})).step()
        self.assertEqual(stat.S_IMODE(os.stat(self.state).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.state, "state.json")).st_mode), 0o600)
        self.assertEqual(bl.CursorStore(self.state, OTHER_SESSION).after_id, "0")

    def test_long_answer_fits_the_bridge_limit(self):
        self.link(lambda t: "x" * 20000).step()
        r = self.bridge.replies["101"]
        self.assertEqual(len(r), bl.REPLY_MAX)
        expected_suffix = "\n[\u2026]"
        self.assertEqual(r, "x" * (bl.REPLY_MAX - len(expected_suffix)) + expected_suffix)

    def test_ack_before_reply_and_read_before_ack(self):
        with self.assertRaises(bl.BridgeError):
            self.bridge.ack("102")
        self.bridge.read("0")
        with self.assertRaises(bl.BridgeError):
            self.bridge.reply("101", "bez potvrdenia")

    def test_serve_stops(self):
        stop = threading.Event()
        link = self.link(lambda t: "ok")
        t = threading.Thread(target=link.serve, args=(stop, 0.01, 0.02))
        t.start()
        for _ in range(200):
            if len(self.bridge.replies) == 2:
                break
            threading.Event().wait(0.01)
        stop.set()
        t.join(2)
        self.assertFalse(t.is_alive())
        self.assertEqual(len(self.bridge.replies), 2)


class StdioBridgeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.server = os.path.join(self.tmp.name, "fake_bridge.py")
        with open(self.server, "w", encoding="utf-8") as f:
            f.write(FAKE_SERVER)
        env = {"PATH": "/usr/bin:/bin", "NEXUS_LEASE_SESSION": SESSION}
        self.bridge = bl.BridgeStdio([sys.executable, "-I", self.server, "--connection-id", CONN],
                                     env, SESSION, CONN, timeout=10)

    def tearDown(self):
        self.bridge.close()
        self.tmp.cleanup()

    def test_peer_line_is_read(self):
        self.assertEqual(self.bridge.peer["db_connection"], "4242")

    def test_full_cycle_over_stdio(self):
        link = bl.Link(self.bridge, bl.CursorStore(os.path.join(self.tmp.name, "st"), SESSION),
                       lambda t: "odpoveď na " + t)
        self.assertEqual(link.step(), "answered")
        self.assertEqual(link.step(), "answered")
        self.assertEqual(link.step(), "idle")

    def test_tool_error_is_raised_with_code(self):
        with self.assertRaises(bl.BridgeError) as ctx:
            self.bridge.ack("101")
        self.assertEqual(ctx.exception.code, "bridge_unavailable")
        with self.assertRaises(bl.BridgeError) as ctx:
            self.bridge.read(OTHER_SESSION + ":1")
        self.assertEqual(ctx.exception.code, "bridge_cursor_invalid")

    def test_conflict_over_stdio(self):
        self.bridge.read("0")
        self.bridge.ack("101")
        self.bridge.reply("101", "prvá")
        self.bridge.reply("101", "prvá")                    # equal retry is fine
        with self.assertRaises(bl.BridgeError) as ctx:
            self.bridge.reply("101", "iná")
        self.assertEqual(ctx.exception.code, "bridge_reply_conflict")

    def test_missing_peer_line_fails_closed(self):
        bad = os.path.join(self.tmp.name, "bad.py")
        with open(bad, "w") as f:
            f.write("import sys\nsys.stderr.write('nieco ine\\n')\n")
        with self.assertRaises(bl.BridgeError) as ctx:
            bl.BridgeStdio([sys.executable, "-I", bad], {"PATH": "/usr/bin:/bin"}, SESSION, CONN, timeout=5)
        self.assertEqual(ctx.exception.code, "bridge_peer_missing")

    def test_silent_bridge_times_out(self):
        quiet = os.path.join(self.tmp.name, "quiet.py")
        with open(quiet, "w") as f:
            f.write("import sys, time\nsys.stderr.write('bridge_peer 7 9f0e8d7c-0000-4000-8000-000000000002\\n')\n"
                    "sys.stderr.flush()\ntime.sleep(30)\n")
        no_peer = os.path.join(self.tmp.name, "no_peer.py")
        with open(no_peer, "w") as f:
            f.write("import time\ntime.sleep(30)\n")
        start = time.monotonic()
        with self.assertRaises(bl.BridgeError) as ctx:
            bl.BridgeStdio([sys.executable, "-I", no_peer], {"PATH": "/usr/bin:/bin"}, SESSION, CONN, timeout=1)
        self.assertEqual(ctx.exception.code, "bridge_peer_missing")
        with self.assertRaises(bl.BridgeError) as ctx:
            bl.BridgeStdio([sys.executable, "-I", quiet], {"PATH": "/usr/bin:/bin"}, SESSION, CONN, timeout=1)
        self.assertEqual(ctx.exception.code, "bridge_timeout")
        self.assertLess(time.monotonic() - start, 15)


if __name__ == "__main__":
    unittest.main(verbosity=2)
