#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Codex in the manager bridge catalog (R6a): sign-in state, text-only turn, strict reply decoding.

A synthetic CLI stands in for the pinned official client; it records argv and environment."""
from dataclasses import replace
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

import provider_bridge_catalog as catalog
from provider_application import Connection, ProviderApplication, ProviderFailure

FAKE = r'''
import json, os, sys
log = os.environ["FAKE_LOG"]
with open(log, "a") as f:
    f.write(json.dumps({"argv": sys.argv[1:], "home": os.environ.get("CODEX_HOME"),
                        "key": "OPENAI_API_KEY" in os.environ}) + "\n")
args = sys.argv[1:]
mode = os.environ.get("FAKE_MODE", "ok")
if args[-2:] == ["login", "status"]:
    if mode == "signed_out":
        sys.stderr.write("Not logged in\n"); sys.exit(1)
    print("Logged in using ChatGPT"); sys.exit(0)
prompt = sys.stdin.read()
events = [{"type": "thread.started"}, {"type": "turn.started"},
          {"type": "item.completed", "item": {"type": "reasoning", "text": "x"}}]
if mode == "tool":
    events.append({"type": "item.started", "item": {"type": "command_execution", "command": "ls"}})
events.append({"type": "item.completed", "item": {"type": "agent_message", "text": "Odpoveď: " + prompt}})
if mode != "unfinished":
    events.append({"type": "turn.completed"})
print("\n".join(json.dumps(e) for e in events))
'''


class CodexCatalogTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        base = Path(directory.name)
        self.state = base / "state"
        self.state.mkdir(mode=0o700)
        self.log = base / "log"
        binary = base / "fake-codex"
        binary.write_text(f"#!{sys.executable}\n" + FAKE, encoding="utf-8")
        binary.chmod(0o700)
        base_env = catalog.PROVIDERS["codex"].environment
        self.provider = replace(catalog.PROVIDERS["codex"], binary=binary, available=lambda: True,
                                environment=lambda profile: {**base_env(profile), "FAKE_LOG": str(self.log),
                                                             "FAKE_MODE": os.environ.get("FAKE_MODE", "ok")})
        self.app = ProviderApplication(self.provider, Connection("aaaaaaaa-bbbb-4ccc-8ddd-000000000009", "codex", "subscription", 1, "manager"),
                                       self.state)
        self.addCleanup(os.environ.pop, "FAKE_MODE", None)

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_subscription_only(self):
        self.assertEqual(set(catalog.PROVIDERS["codex"].login_methods), {"subscription"})
        self.assertIsNone(catalog.PROVIDERS["codex"].addressed_link)

    def test_sign_in_state_without_model_turn(self):
        os.environ["FAKE_MODE"] = "signed_out"
        self.assertFalse(self.app.signed_in())
        os.environ["FAKE_MODE"] = "ok"
        self.assertTrue(self.app.signed_in())
        for call in self.calls():
            self.assertEqual(call["argv"][-2:], ["login", "status"])
            self.assertIn('forced_login_method="chatgpt"', call["argv"])
            self.assertTrue(call["home"].endswith("/.codex"))

    def test_text_only_turn_from_stdin(self):
        with self.app.locked_profile():
            answer = self.app.reply("otázka vlastníka")
        self.assertEqual(answer, "Odpoveď: otázka vlastníka")
        argv = self.calls()[-1]["argv"]
        self.assertNotIn("otázka vlastníka", " ".join(argv))
        exec_at = argv.index("exec")
        self.assertEqual(argv[exec_at:], ["exec", "--ignore-user-config", "--ignore-rules", "--ephemeral",
                                          "--skip-git-repo-check", "--sandbox", "read-only", "--json", "-"])
        for feature in ("shell_tool", "unified_exec", "apply_patch_freeform", "computer_use"):
            self.assertIn(feature, argv[:exec_at])
        self.assertIn('approval_policy="never"', argv)
        self.assertIn('mcp_servers={}', argv)
        self.assertIn('hooks.PreToolUse=[{hooks=[{type="command",command="exit 2",onFailure="block"}]}]', argv)
        self.assertFalse(self.calls()[-1]["key"])

    def test_tool_or_unfinished_turn_is_no_answer(self):
        for mode in ("tool", "unfinished"):
            with self.subTest(mode=mode):
                os.environ["FAKE_MODE"] = mode
                with self.app.locked_profile(), self.assertRaises(ProviderFailure):
                    self.app.reply("otázka")


if __name__ == "__main__":
    unittest.main()
