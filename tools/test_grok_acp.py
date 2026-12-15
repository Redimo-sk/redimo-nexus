# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Grok over ACP (grok_acp + PROVIDERS["grok"].run_turn) against a synthetic ACP agent."""
from dataclasses import replace
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import bridge_link
import grok_acp
import grok_native
from provider_application import Connection, ProviderApplication, ProviderFailure, ProviderOutcomeUnknown
from provider_bridge import ProviderLink
from provider_bridge_catalog import GROK_ACP_MODEL, PROVIDERS

SESSION = "11111111-2222-4333-8444-555555555555"

AGENT = r'''
import json, os, sys, time
log = open(os.environ["FAKE_LOG"], "a")
mode = os.environ.get("FAKE_MODE", "ok")
def note(kind, value):
    log.write(json.dumps({"k": kind, "v": value}) + "\n"); log.flush()
note("argv", sys.argv[1:])
note("env", {k: os.environ.get(k) for k in ("GROK_SUBAGENTS", "GROK_WEB_FETCH", "GROK_MEMORY",
                                            "GROK_SESSION_SUMMARY_MODEL", "HOME", "GROK_HOME")})
note("pid", os.getpid())
def out(frame):
    line = frame if isinstance(frame, str) else json.dumps(frame)
    sys.stdout.write(line + "\n"); sys.stdout.flush()
def chunk(sid, text):
    out({"jsonrpc": "2.0", "method": "session/update",
         "params": {"sessionId": sid, "update": {"sessionUpdate": "agent_message_chunk",
                                                 "content": {"type": "text", "text": text}}}})
def answer_of(rid):
    while True:
        frame = json.loads(sys.stdin.readline())
        note("in", frame)
        if frame.get("id") == rid and "method" not in frame:
            return frame
for line in sys.stdin:
    frame = json.loads(line)
    note("in", frame)
    method, rid, params = frame.get("method"), frame.get("id"), frame.get("params") or {}
    if method == "initialize":
        if mode == "non_integer_rpc_ids":
            assert rid == 1
            for alias in (True, float(rid), str(rid)):
                out({"jsonrpc": "2.0", "id": alias, "result": {"protocolVersion": 2}})
        out({"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": 2 if mode == "badproto" else 1,
                                                    "agentCapabilities": {"loadSession": True}}})
    elif method == "session/load":
        if "loadfail" in mode:
            out({"jsonrpc": "2.0", "id": rid, "error": {"code": -32002, "message": "no such session"}})
        else:
            chunk(params["sessionId"], "OLD HISTORY")
            out({"jsonrpc": "2.0", "id": rid, "result": {}})
    elif method == "session/new":
        out({"jsonrpc": "2.0", "method": "_x.ai/session/setup", "params": {"phase": "auth"}})
        number = len([l for l in open(os.environ["FAKE_LOG"]) if '"session/new"' in l])
        out({"jsonrpc": "2.0", "id": rid, "result": {"sessionId": "sess-%d" % number}})
    elif method == "session/prompt":
        sid = params["sessionId"]
        if mode == "silent":
            time.sleep(60)
        if mode == "perm":
            out({"jsonrpc": "2.0", "id": 900, "method": "session/request_permission",
                 "params": {"sessionId": sid, "toolCall": {"title": "read", "rawInput": {"path": "/x"}},
                            "options": [{"optionId": "yes", "kind": "allow_once", "name": "Allow"},
                                        {"optionId": "no", "kind": "reject_once", "name": "Reject"}]}})
            note("reply", answer_of(900))
        if mode in ("toolcall", "subagent"):
            kind = "tool_call" if mode == "toolcall" else "subagent_update"
            out({"jsonrpc": "2.0", "method": "session/update",
                 "params": {"sessionId": sid, "update": {"sessionUpdate": kind, "toolCallId": "t1"}}})
        if mode == "unknown":
            out({"jsonrpc": "2.0", "id": 901, "method": "fs/read_text_file", "params": {"path": "/etc/passwd"}})
            note("reply", answer_of(901))
        if mode == "huge":
            out({"jsonrpc": "2.0", "method": "session/update", "params": {"pad": "x" * (1 << 20)}})
        if mode in ("mixed", "foreign_only"):
            chunk("another-session", "unrelated")
            chunk(None, "no session")
            out({"jsonrpc": "2.0", "method": "session/update",
                 "params": {"update": {"sessionUpdate": "agent_message_chunk",
                                       "content": {"type": "text", "text": "missing"}}}})
            out({"jsonrpc": "2.0", "id": rid - 1, "result": {"stopReason": "cancelled"}})
        if mode == "near_miss_text_sessions":
            for foreign in (sid + "x", sid[:-1], "", 123):
                chunk(foreign, "unrelated")
        if mode == "non_integer_rpc_ids":
            for alias in (float(rid), str(rid)):
                out({"jsonrpc": "2.0", "id": alias, "result": {"stopReason": "cancelled"}})
        if mode in ("update_list", "update_null", "content_list", "content_null",
                    "foreign_tool_call", "foreign_tool_call_update", "foreign_subagent_update",
                    "null_session", "missing_session"):
            update = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "invalid"}}
            event = {"sessionId": sid, "update": update}
            if mode.startswith("update_"):
                event["update"] = [] if mode == "update_list" else None
            elif mode.startswith("content_"):
                update["content"] = [] if mode == "content_list" else None
            elif mode.startswith("foreign_"):
                event["sessionId"] = sid + "x"
                event["update"] = {"sessionUpdate": mode.removeprefix("foreign_"), "toolCallId": "t1"}
            else:
                event["update"] = {"sessionUpdate": "tool_call", "toolCallId": "t1"}
                if mode == "null_session":
                    event["sessionId"] = None
                else:
                    del event["sessionId"]
            out({"jsonrpc": "2.0", "method": "session/update", "params": event})
        if mode not in ("empty", "foreign_only"):
            chunk(sid, "Hello ")
            chunk(sid, "world")
        out({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "cancelled" if mode == "cancel" else "end_turn",
                                                     "usage": {"inputTokens": 3, "outputTokens": 2}}})
'''


def conn_id(n):
    return "aaaaaaaa-bbbb-4ccc-8ddd-%012d" % n


class GrokAcpTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.owner_state = self.root / "state"
        self.owner_state.mkdir()
        binary = self.root / "fake-grok"
        binary.write_text(f"#!{sys.executable}\n" + AGENT, encoding="utf-8")
        binary.chmod(0o700)
        self.log = self.root / "agent.log"
        grok = PROVIDERS["grok"]
        # The real environment (HOME, GROK_HOME, telemetry off) plus the fixture's own two variables.
        self.provider = replace(grok, binary=binary, available=lambda: True, environment=lambda profile: {
            **grok.environment(profile), "FAKE_LOG": os.environ["FAKE_LOG"], "FAKE_MODE": os.environ["FAKE_MODE"]})
        os.environ["FAKE_LOG"] = str(self.log)
        os.environ["FAKE_MODE"] = "ok"
        self.addCleanup(os.environ.pop, "FAKE_LOG", None)
        self.addCleanup(os.environ.pop, "FAKE_MODE", None)

    def app(self, number=1, provider=None):
        return ProviderApplication(provider or self.provider, Connection(conn_id(number), "grok", "subscription", 1, "K1"),
                                   self.owner_state)

    def ask(self, text="hi", number=1, mode="ok", provider=None):
        os.environ["FAKE_MODE"] = mode
        application = self.app(number, provider)
        with application.locked_profile():
            return application.reply(text)

    def entries(self, kind=None):
        rows = [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []
        return [row["v"] for row in rows if kind is None or row["k"] == kind]

    def methods(self):
        return [frame.get("method") for frame in self.entries("in") if frame.get("method")]

    def test_turn_is_tool_free_and_resumes_the_same_session(self):
        self.assertEqual(self.ask("first"), "Hello world")
        argv = self.entries("argv")[0]
        profile = self.app().profile
        definition = profile / ".grok-acp" / "nexus-answer.md"
        self.assertEqual(argv, ["agent", "--no-leader", "--agent-profile", str(definition), "stdio"])
        text = definition.read_text()
        self.assertIn("tools: []\n", text)
        self.assertIn("injectDefaultTools: false\n", text)
        self.assertIn("model: grok-4.7\n", text)
        self.assertEqual(GROK_ACP_MODEL, "grok-4.7")
        for name in grok_native.DENIED.split(","):
            self.assertIn("  - " + name + "\n", text)
        self.assertEqual(stat.S_IMODE(definition.stat().st_mode), 0o600)
        env = self.entries("env")[0]
        self.assertEqual((env["GROK_SUBAGENTS"], env["GROK_WEB_FETCH"], env["GROK_MEMORY"]), ("0", "0", "0"))
        self.assertEqual(env["GROK_SESSION_SUMMARY_MODEL"], "grok-4.7")
        self.assertEqual(env["GROK_HOME"], str(profile / ".grok"))
        hello, created, prompt = [f for f in self.entries("in") if f.get("method")]
        self.assertEqual(hello["params"]["clientCapabilities"],
                         {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False})
        self.assertEqual(created["params"]["mcpServers"], [])
        self.assertNotIn("_meta", created["params"])
        self.assertEqual(prompt["params"]["prompt"], [{"type": "text", "text": "first"}])
        stored = grok_acp.session_path(profile / ".grok-acp", conn_id(1))
        self.assertEqual(stored.read_text(), "sess-1\n")
        self.assertEqual(stat.S_IMODE(stored.stat().st_mode), 0o600)
        # P21: the second message of the same connection continues the stored Grok session;
        # the replayed history is not part of the new answer.
        self.log.unlink()
        self.assertEqual(self.ask("second"), "Hello world")
        self.assertEqual(self.methods(), ["initialize", "session/load", "session/prompt"])
        self.assertEqual(self.entries("in")[1]["params"]["sessionId"], "sess-1")
        self.assertEqual(self.entries("in")[2]["params"]["sessionId"], "sess-1")

    def test_agent_profile_text_is_pinned(self):
        # Exact text accepted by Grok CLI 1.0.98 at session/new (VM 119, 10. 12. 2026): no `memory` key and
        # `mcpServers: []`; `memory: false` and `mcpServers: {}` make the CLI reject the profile.
        expected = "\n".join(["---", "name: nexus-answer", "description: Plain-text answer for the Nexus bridge.",
                              "model: grok-4.7", "permissionMode: dontAsk", "injectDefaultTools: false",
                              "discoverSkills: false", "inheritSkills: false", "tools: []", "disallowedTools:"]
                             + ["  - " + name for name in grok_native.DENIED.split(",")]
                             + ["mcpServers: []", "---", "Answer in plain text.", ""])
        self.assertEqual(grok_acp.agent_profile(GROK_ACP_MODEL, grok_native.DENIED), expected)
        self.assertNotIn("memory", expected)

    def test_failed_load_starts_a_new_session(self):
        self.ask("first")
        self.ask("second", mode="loadfail")
        self.assertEqual(self.methods()[-4:], ["initialize", "session/load", "session/new", "session/prompt"])
        stored = grok_acp.session_path(self.app().profile / ".grok-acp", conn_id(1))
        self.assertEqual(stored.read_text(), "sess-2\n")

    def test_connections_keep_separate_conversations(self):
        self.ask(number=1)
        self.ask(number=2)
        state = self.app().profile / ".grok-acp"
        self.assertNotEqual(grok_acp.session_path(state, conn_id(1)), grok_acp.session_path(state, conn_id(2)))
        self.assertEqual(grok_acp.session_path(state, conn_id(2)).read_text(), "sess-2\n")

    def test_permission_is_refused_and_the_answer_dropped(self):
        with self.assertRaisesRegex(ProviderOutcomeUnknown, "provider_invalid_output"):
            self.ask(mode="perm")
        self.assertEqual(self.entries("reply")[0]["result"], {"outcome": {"outcome": "selected", "optionId": "no"}})

    def test_tool_call_or_subagent_drops_the_answer(self):
        for mode in ("toolcall", "subagent"):
            with self.subTest(mode=mode), self.assertRaisesRegex(ProviderOutcomeUnknown, "provider_invalid_output"):
                self.ask(mode=mode)

    def test_unknown_agent_request_gets_method_not_found(self):
        self.assertEqual(self.ask(mode="unknown"), "Hello world")
        self.assertEqual(self.entries("reply")[0]["error"]["code"], -32601)

    def test_silent_agent_hits_the_deadline_and_is_killed(self):
        started = time.monotonic()
        with self.assertRaisesRegex(ProviderOutcomeUnknown, "provider_timeout"):
            self.ask(mode="silent", provider=replace(self.provider, turn_timeout=2))
        self.assertLess(time.monotonic() - started, 6)
        pid = self.entries("pid")[0]
        time.sleep(0.2)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_only_the_prompt_session_can_contribute(self):
        self.assertEqual(self.ask(mode="mixed"), "Hello world")
        self.assertEqual(self.ask(mode="mixed"), "Hello world")
        with self.assertRaisesRegex(ProviderFailure, "provider_invalid_output"):
            self.ask(mode="foreign_only")

    def test_near_miss_text_session_ids_do_not_contribute(self):
        self.assertEqual(self.ask(mode="near_miss_text_sessions"), "Hello world")

    def test_rpc_response_ids_must_be_integers_including_initialize(self):
        self.assertEqual(self.ask(mode="non_integer_rpc_ids"), "Hello world")
        self.assertEqual(self.entries("in")[0]["id"], 1)

    def test_invalid_prompt_updates_are_outcome_unknown(self):
        for mode in ("update_list", "update_null", "content_list", "content_null", "foreign_only",
                     "foreign_tool_call", "foreign_tool_call_update", "foreign_subagent_update",
                     "null_session", "missing_session"):
            with self.subTest(mode=mode):
                with self.assertRaises(ProviderOutcomeUnknown) as caught:
                    self.ask(mode=mode)
                self.assertIs(type(caught.exception), ProviderOutcomeUnknown)
                self.assertEqual(str(caught.exception), "provider_invalid_output")
                self.assertEqual(caught.exception.acp_step, "prompt")

    def test_bad_turns_fail_with_fixed_codes(self):
        for mode, code in (("cancel", "provider_invalid_output"), ("empty", "provider_invalid_output"),
                           ("huge", "provider_output_too_large"), ("badproto", "provider_failed")):
            with self.subTest(mode=mode), self.assertRaisesRegex(ProviderFailure, code) as caught:
                self.ask(mode=mode)
            self.assertEqual(caught.exception.acp_step, "initialize" if mode == "badproto" else "prompt")

    def test_native_resume_id_is_refused_before_start(self):
        application = self.app()
        with application.locked_profile(), self.assertRaisesRegex(ProviderFailure, "provider_resume_unavailable"):
            application.reply("x", "native-id")
        self.assertFalse(self.log.exists())

    def test_bridge_message_is_answered_once(self):
        bridge = bridge_link.MemoryBridge(SESSION, conn_id(1))
        bridge.deliver(1, "question")
        self.assertEqual(ProviderLink(bridge, self.app()).run_once(), 1)
        self.assertEqual(bridge.replies, {"1": "Hello world"})
        self.assertEqual(self.methods().count("session/prompt"), 1)


if __name__ == "__main__":
    unittest.main()
