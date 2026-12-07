#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Tests of foundation/nexus_most.py (MCP relay + Claude Code hooks) without network and database.

The bridge is the stand-in from test_bridge_link.py (same framing and tool results as
addressed_message_bridge.py); the registrar is a tiny command that accepts only the peer line
the bridge printed.
"""
import json
import os
import queue
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_bridge_link import CONN, FAKE_SERVER, SESSION  # noqa: E402

MOST = os.path.join(HERE, "..", "foundation", "nexus_most.py")
ACCEPT = "import sys; d = sys.stdin.read(); sys.exit(0 if d.startswith('bridge_peer 4242 ') and '%s' in d else 1)"


class Client:
    """The MCP client side (Claude Code): one JSON line per request, answers read by id."""

    def __init__(self, env):
        self.proc = subprocess.Popen([sys.executable, "-I", MOST, "mcp"], env=env, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.lines = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        for line in self.proc.stdout:
            self.lines.put(json.loads(line))

    def call(self, rid, method, params=None):
        self.proc.stdin.write((json.dumps({"jsonrpc": "2.0", "id": rid, "method": method,
                                           "params": params or {}}) + "\n").encode())
        self.proc.stdin.flush()
        answer = self.lines.get(timeout=10)
        assert answer["id"] == rid, answer                       # own polls never reach the client
        return answer

    def tool(self, rid, name, **arguments):
        result = self.call(rid, "tools/call", {"name": name, "arguments": arguments})["result"]
        return result.get("structuredContent") or json.loads(result["content"][0]["text"])

    def close(self):
        self.proc.stdin.close()
        rc = self.proc.wait(timeout=15)
        self.proc.stdout.close()
        self.proc.stderr.close()
        assert self.lines.empty(), list(self.lines.queue)
        return rc


class NexusMostTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        bridge = os.path.join(self.tmp.name, "fake_bridge.py")
        with open(bridge, "w", encoding="utf-8") as f:
            f.write(FAKE_SERVER)
        self.state_dir = os.path.join(self.tmp.name, "state")
        self.profile = os.path.join(self.tmp.name, "profile.json")
        self.write_profile(bridge, ACCEPT % SESSION)
        self.env = {"PATH": "/usr/bin:/bin", "NEXUS_MOST_PROFILE": self.profile, "NEXUS_LEASE_SESSION": SESSION}

    def tearDown(self):
        self.tmp.cleanup()

    def write_profile(self, bridge, registrar):
        command = None if registrar is None else [sys.executable, "-I", "-c", registrar]
        with open(self.profile, "w", encoding="utf-8") as f:
            json.dump({"connection_id": CONN, "bridge_command": [sys.executable, "-I", bridge],
                       "register_command": command,
                       "state_dir": self.state_dir, "poll_seconds": 0.1, "timeout_seconds": 5}, f)

    def hook(self, event, data=None):
        done = subprocess.run([sys.executable, "-I", MOST, "hook", event], env=self.env,
                              input=json.dumps(data or {}).encode(), capture_output=True, timeout=10)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout) if done.stdout.strip() else None

    def state(self):
        path = os.path.join(self.state_dir, "%s.%s.json" % (SESSION, CONN))
        with open(path, encoding="utf-8") as f:
            return json.load(f), path

    def wait_waiting(self, mid):
        for _ in range(100):
            try:
                if mid in self.state()[0]["waiting"]:
                    return
            except (OSError, ValueError):
                pass
            time.sleep(0.05)
        self.fail("message %s never waited" % mid)

    def test_full_cycle_with_hooks(self):
        client = Client(self.env)
        self.assertIn("result", client.call(1, "initialize", {"protocolVersion": "2025-06-18"}))
        self.wait_waiting("101")
        context = self.hook("UserPromptSubmit")["hookSpecificOutput"]
        self.assertEqual(context["hookEventName"], "UserPromptSubmit")
        for needle in ("message_id 101", SESSION, CONN, 'after_id: "0"', "bridge_ack"):
            self.assertIn(needle, context["additionalContext"])
        self.assertEqual(self.hook("Stop")["decision"], "block")
        self.assertIsNone(self.hook("Stop", {"stop_hook_active": True}))   # never a loop

        body = client.tool(2, "bridge_read", connection_id=CONN, after_id="0")
        self.assertEqual(body["message"]["message_id"], "101")
        client.tool(3, "bridge_ack", message_id="101", connection_id=CONN, session_id=SESSION)
        self.assertEqual(self.state()[0]["waiting"]["101"]["stage"], "acked")
        stop = self.hook("Stop")
        self.assertIn("bridge_reply", stop["reason"])
        client.tool(4, "bridge_reply", message_id="101", connection_id=CONN, session_id=SESSION, text="odpoveď")
        self.wait_waiting("102")                                   # cursor moved past 101 by itself
        state, path = self.state()
        self.assertNotIn("101", state["waiting"])
        self.assertEqual(state["waiting"]["102"]["read_after"], SESSION + ":1")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.state_dir).st_mode), 0o700)
        with open(path, encoding="utf-8") as f:
            self.assertNotIn("správa", f.read())                  # ids only, never text
        self.assertEqual(client.close(), 0)
        self.assertEqual(self.state()[0]["bridge"], "closed")

    def test_session_start_without_message_points_to_read(self):
        self.write_profile(os.devnull, ACCEPT % SESSION)
        os.makedirs(self.state_dir, mode=0o700)
        start = self.hook("SessionStart")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("No approved message waits", start)
        self.assertIsNone(self.hook("UserPromptSubmit"))
        self.assertIsNone(self.hook("Stop"))

    def test_registrar_refusal_fails_closed(self):
        bridge = os.path.join(self.tmp.name, "fake_bridge.py")
        self.write_profile(bridge, "import sys; sys.stdin.read(); sys.exit(3)")
        done = subprocess.run([sys.executable, "-I", MOST, "mcp"], env=self.env, input=b"",
                              capture_output=True, timeout=15)
        self.assertEqual(done.returncode, 78)
        self.assertIn(b"bridge_registration_refused", done.stderr)
        self.assertEqual(self.state()[0]["bridge"], "refused")
        start = self.hook("SessionStart")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("bridge_registration_refused", start)
        self.assertIsNone(self.hook("Stop"))

    def assert_unavailable_reported(self):
        for event in ("SessionStart", "UserPromptSubmit"):
            text = self.hook(event)["hookSpecificOutput"]["additionalContext"]
            self.assertIn("bridge_registrar_unavailable", text)
            self.assertIn(SESSION, text)
            self.assertNotIn("bridge_read", text)               # no route around the registrar
        self.assertIsNone(self.hook("Stop"))                     # never holds the client

    def test_missing_registrar_is_reported_not_bypassed(self):
        marker = os.path.join(self.tmp.name, "bridge-started")
        bridge = os.path.join(self.tmp.name, "marker_bridge.py")
        with open(bridge, "w", encoding="utf-8") as f:
            f.write("open(%r, 'w').close()\n" % marker)
        self.write_profile(bridge, None)
        os.makedirs(self.state_dir, mode=0o700)
        self.assert_unavailable_reported()                       # before the MCP server runs
        done = subprocess.run([sys.executable, "-I", MOST, "mcp"], env=self.env, input=b"",
                              capture_output=True, timeout=15)
        self.assertEqual(done.returncode, 78)
        self.assertIn(b"bridge_registrar_unavailable", done.stderr)
        self.assertFalse(os.path.exists(marker))                 # the bridge was not started
        state, path = self.state()
        self.assertEqual(state["bridge"], "unavailable")
        state["waiting"] = {"7": {"stage": "acked"}}             # even a stale wait does not block Stop
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f)
        self.assert_unavailable_reported()

    def test_registrar_tempfail_is_unavailable(self):
        bridge = os.path.join(self.tmp.name, "fake_bridge.py")
        self.write_profile(bridge, "import sys; sys.stdin.read(); sys.exit(75)")
        done = subprocess.run([sys.executable, "-I", MOST, "mcp"], env=self.env, input=b"",
                              capture_output=True, timeout=15)
        self.assertEqual(done.returncode, 78)
        self.assertIn(b"bridge_registrar_unavailable", done.stderr)
        self.assertEqual(self.state()[0]["bridge"], "unavailable")
        self.assert_unavailable_reported()

    def test_identity_comes_from_the_launch(self):
        env = dict(self.env, NEXUS_LEASE_SESSION="not-a-session")
        done = subprocess.run([sys.executable, "-I", MOST, "mcp"], env=env, input=b"", capture_output=True, timeout=10)
        self.assertEqual(done.returncode, 78)
        self.assertIn(b"nexus_most_identity_invalid", done.stderr)
        hook = subprocess.run([sys.executable, "-I", MOST, "hook", "Stop"], env=env, input=b"{}",
                              capture_output=True, timeout=10)
        self.assertEqual((hook.returncode, hook.stdout), (0, b""))  # a broken profile never blocks the client

    def test_claude_code_profile_calls_one_command(self):
        foundation = os.path.join(HERE, "..", "foundation")
        with open(os.path.join(foundation, "nexus-most.claude-settings.json"), encoding="utf-8") as f:
            settings = json.load(f)
        self.assertEqual(settings["mcpServers"]["nexus-bridge"]["command"], "nexus-most")
        self.assertEqual(settings["mcpServers"]["nexus-bridge"]["args"], ["mcp"])
        self.assertEqual(sorted(settings["hooks"]), ["SessionStart", "Stop", "UserPromptSubmit"])
        for event, groups in settings["hooks"].items():
            commands = [h["command"] for g in groups for h in g["hooks"]]
            self.assertEqual(commands, ["nexus-most hook " + event])
        with open(os.path.join(foundation, "nexus-most.profile.example.json"), encoding="utf-8") as f:
            example = json.load(f)
        self.assertEqual(sorted(example), ["bridge_command", "bridge_env", "connection_id", "poll_seconds",
                                           "register_command", "state_dir", "timeout_seconds"])
        self.assertNotIn("--connection-id", example["bridge_command"])     # added from connection_id
        self.assertTrue(os.access(os.path.join(foundation, "nexus-most"), os.X_OK))

    def test_wrapper_works_through_a_symlink(self):
        # The PATH entry may be a symlink; the wrapper must still find nexus_most.py next to itself.
        foundation = os.path.realpath(os.path.join(HERE, "..", "foundation"))
        with tempfile.TemporaryDirectory() as tmp:
            link = os.path.join(tmp, "nexus-most")
            os.symlink(os.path.join(foundation, "nexus-most"), link)
            env = {"PATH": "/usr/bin:/bin", "NEXUS_MOST_PROFILE": os.path.join(tmp, "missing.json")}
            done = subprocess.run([link, "hook", "Stop"], input=b"{}", env=env, capture_output=True, timeout=30)
        # A broken profile never blocks a hook: exit 0, no output, a fixed code on stderr.
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout, b"")
        self.assertNotIn(b"No such file", done.stderr)

    def test_unsafe_state_dir_is_refused(self):
        os.makedirs(self.state_dir, mode=0o755)
        os.chmod(self.state_dir, 0o755)
        done = subprocess.run([sys.executable, "-I", MOST, "hook", "SessionStart"], env=self.env, input=b"{}",
                              capture_output=True, timeout=10)
        self.assertEqual((done.returncode, done.stdout), (0, b""))
        self.assertIn(b"nexus_most_state_dir_unsafe", done.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
