# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Provider link tests: a synthetic CLI and the bridge contract in memory (bridge_link.MemoryBridge)."""
from contextlib import redirect_stderr, redirect_stdout
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import bridge_link
import grok_native
from provider_application import Connection, ProviderApplication, ProviderFailure
from provider_bridge import ProviderLink
from provider_bridge_catalog import GROK_MODEL, PROVIDERS
import provider_prepare

SESSION = "11111111-2222-4333-8444-555555555555"


def conn_id(n):
    return "aaaaaaaa-bbbb-4ccc-8ddd-%012d" % n


FIXTURE = '''\
import json
import os
from pathlib import Path
import sys
import time

profile = Path(os.environ["HOME"])
args = sys.argv[1:]
if args == ["login", "--device-auth"]:
    assert "XAI_API_KEY" not in os.environ
    print("Device challenge", flush=True, file=sys.stderr)
    (profile / "fixture-session").touch()
    sys.exit(0)
import stat
stdin = sys.stdin.read()
assert Path(os.environ["GROK_HOME"]) == profile / ".grok"
assert Path(os.environ["TMPDIR"]) == Path.cwd().parent
assert Path.cwd() != profile
assert os.environ["GROK_TELEMETRY_ENABLED"] == "0"
assert os.environ["GROK_SESSION_SUMMARY_MODEL"] == "grok-build"
if args[-2:-1] == ["--prompt-file"]:
    assert not stdin
    source = Path(args[-1])
    assert source.parent == Path(os.environ["TMPDIR"])
    assert stat.S_IMODE(source.stat().st_mode) == 0o600
    prompt = source.read_text(encoding="utf-8")
    args = args[:-1] + [prompt]                      # the record shows the prompt, never the path
else:
    prompt = stdin                                   # prompt_stdin
    args = args + ["<stdin>", prompt]
key = os.environ.get("XAI_API_KEY")
assert not key or all(key not in arg for arg in sys.argv)
assert all(prompt not in arg for arg in sys.argv[1:])
with (profile / "invocations").open("a") as stream:
    stream.write(json.dumps(args) + "\\n")
answer = "Answer " + prompt
if prompt == "fail":
    print(prompt, key, file=sys.stderr)
    sys.exit(1)
if prompt == "wait":
    time.sleep(5)
if prompt == "concurrent":
    time.sleep(0.1)
if prompt == "large":
    print("A" * (256 * 1024 + 1))
if prompt == "probe key":
    assert key == "-".join(("fixture", "only", "secret"))
    answer = "Key supplied"
if prompt == "echo key":
    answer = key
if prompt == "Reply only with the word OK.":
    if not (profile / "fixture-session").is_file():
        sys.exit(1)
    answer = "OK"
print(json.dumps({"type": "system", "subtype": "init", "model": "grok-build",
                  "tools": [], "mcp_servers": [], "skills": []}))
print(json.dumps({"type": "result", "subtype": "success", "is_error": False,
                  "num_turns": 1, "stop_reason": "end_turn", "result": answer}))
'''


class ProviderBridgeTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.owner_state = Path(temp.name)
        binary = self.owner_state / "fixture-cli"
        binary.write_text(f"#!{sys.executable}\n" + FIXTURE, encoding="utf-8")
        binary.chmod(0o700)
        self.provider = replace(PROVIDERS["grok"], binary=binary, available=lambda: True)
        self.bridges = {}

    def bridge(self, number=1):
        return self.bridges.setdefault(number, bridge_link.MemoryBridge(SESSION, conn_id(number)))

    def application(self, *, number=1, account=1, mode="subscription", get_key=None, provider=None):
        connection = Connection(conn_id(number), "grok", mode, account, "K1")
        return ProviderApplication(provider or self.provider, connection, self.owner_state, get_api_key=get_key)

    def link(self, number=1, **kw):
        return ProviderLink(self.bridge(number), self.application(number=number, **kw))

    def invocations(self, application):
        path = application.profile / "invocations"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def test_orders_messages_and_persists_cursor(self):
        b = self.bridge(1)
        b.deliver(19, "first")
        b.deliver(21, "second")
        self.bridge(2).deliver(20, "different connection")
        self.assertEqual(self.link(1).run_once(), 2)
        self.assertEqual(b.replies, {"19": "Answer first", "21": "Answer second"})
        self.assertEqual(self.link(1).run_once(), 0)                   # restart: nothing again
        self.assertEqual([a[-1] for a in self.invocations(self.application())], ["first", "second"])
        self.assertEqual(self.bridge(2).replies, {})
        state = self.owner_state / "provider-bridge" / conn_id(1) / "state.json"
        self.assertEqual(json.loads(state.read_text())["after_id"], SESSION + ":2")
        self.assertEqual(stat.S_IMODE(state.stat().st_mode), 0o600)

    def test_retries_pending_reply_without_rerunning_application(self):
        for committed in (False, True):
            with self.subTest(committed=committed):
                number = 1 + committed
                b = self.bridge(number)
                b.deliver(19, "first")
                application = self.application(number=number, account=number)
                original = b.reply

                def interrupted(message_id, text):
                    if committed:
                        original(message_id, text)
                    raise bridge_link.BridgeError("bridge_unavailable")

                with patch.object(b, "reply", interrupted), self.assertRaises(bridge_link.BridgeError):
                    ProviderLink(b, application).run_once()
                self.assertEqual(ProviderLink(b, self.application(number=number, account=number)).run_once(), 1)
                self.assertEqual(b.replies["19"], "Answer first")
                self.assertEqual(len(self.invocations(application)), 1)

    def test_concurrent_workers_do_not_run_twice(self):
        self.bridge(1).deliver(1, "concurrent")
        ready = Barrier(2, timeout=5)

        def poll(_):
            link = self.link(1)
            ready.wait()
            return link.run_once()

        with ThreadPoolExecutor(max_workers=2) as workers:
            self.assertEqual(sorted(workers.map(poll, (1, 2))), [0, 1])
        self.assertEqual(len(self.invocations(self.application())), 1)
        self.assertEqual(self.bridge(1).replies["1"], "Answer concurrent")

    def test_application_errors_do_not_stop_the_batch(self):
        b = self.bridge(1)
        for message_id, prompt in enumerate(("fail", "wait", "large", "after"), start=1):
            b.deliver(message_id, prompt)
        link = ProviderLink(b, self.application(provider=replace(self.provider, turn_timeout=1)))
        captured = io.StringIO()
        with redirect_stderr(captured), redirect_stdout(captured):
            self.assertEqual(link.run_once(), 4)
        self.assertEqual(captured.getvalue(), "")
        self.assertEqual([b.replies[str(i)] for i in range(1, 5)],
                         ["provider_failed", "provider_timeout", "provider_output_too_large", "Answer after"])

    def test_existing_different_reply_is_kept(self):
        b = self.bridge(1)
        b.deliver(5, "question")
        b.read("0")
        b.ack("5")
        b.reply("5", "earlier answer")
        events = []
        link = ProviderLink(b, self.application(), log=lambda e, **f: events.append((e, f)))
        self.assertEqual(link.run_once(), 1)
        self.assertEqual(b.replies["5"], "earlier answer")
        self.assertIn(("reply_conflict", {"message_id": "5"}), events)

    def test_accounts_have_private_persistent_profiles_and_separate_delivery(self):
        for account in (1, 2):
            self.bridge(account).deliver(3, f"account {account}")
            application = self.application(number=account, account=account)
            ProviderLink(self.bridge(account), application).run_once()
            self.assertEqual(application.profile, self.owner_state / "providers" / "grok" / str(account) / "subscription")
            self.assertEqual(stat.S_IMODE(application.profile.stat().st_mode), 0o700)
            self.assertEqual(len(self.invocations(application)), 1)
            self.assertFalse(application.profile.is_relative_to(Path("/run")))
            self.assertEqual(self.bridge(account).replies, {"3": f"Answer account {account}"})
        with self.assertRaisesRegex(ValueError, "provider_state_must_be_persistent"):
            ProviderApplication(self.provider, self.application().connection, Path("/run"))

    def test_link_refuses_other_connection(self):
        with self.assertRaisesRegex(ValueError, "provider_bridge_connection_mismatch"):
            ProviderLink(self.bridge(2), self.application(number=1))
        with self.assertRaisesRegex(ValueError, "invalid_provider_connection"):
            ProviderApplication(self.provider, Connection(7, "grok", "subscription", 1, "K1"), self.owner_state)

    def test_api_key_is_only_passed_in_child_environment(self):
        key = "-".join(("fixture", "only", "secret"))
        b = self.bridge(1)

        def vault(connection):
            self.assertEqual(connection.login, "api")
            self.assertTrue(b.acked)
            return key

        application = self.application(mode="api", get_key=vault)
        b.deliver(1, "probe key")
        b.deliver(2, "echo key")
        b.deliver(3, "fail")
        events = []
        captured = io.StringIO()
        with redirect_stderr(captured), redirect_stdout(captured):
            ProviderLink(b, application, log=lambda e, **f: events.append((e, f))).run_once()
        self.assertNotIn(key, repr(self.invocations(application)))
        self.assertNotIn(key, captured.getvalue())
        self.assertNotIn(key, repr(events))
        state = (self.owner_state / "provider-bridge" / conn_id(1) / "state.json").read_text()
        self.assertNotIn(key, state)
        self.assertEqual([b.replies[str(i)] for i in (1, 2, 3)],
                         ["Key supplied", "provider_invalid_output", "provider_failed"])

    def test_subscription_login_and_probe_use_only_the_cli(self):
        application = self.application()
        output = []
        with patch.dict(os.environ, {"XAI_API_KEY": "ignored-fixture-value"}):
            self.assertFalse(application.check_login())
            application.login(output.append)
            self.assertTrue(self.application().check_login())
        self.assertEqual(b"".join(output), b"Device challenge\n")
        self.assertFalse(self.application(account=2).check_login())
        with self.assertRaisesRegex(ProviderFailure, "provider_login_unavailable"):
            self.application(mode="api").login(output.append)

    def test_installed_grok_description_and_optional_resume(self):
        provider = PROVIDERS["grok"]
        self.assertEqual(provider.binary, grok_native.BINARY)
        self.assertEqual(provider.binary, Path(provider_prepare.APPS["grok"][1]))
        self.assertEqual(provider.command, (
            "--verbatim", "--model", GROK_MODEL, "--tools", "", "--disallowed-tools", grok_native.DENIED,
            "--no-memory", "--no-plan", "--no-subagents", "--disable-web-search", "--max-turns", "1",
            "--permission-mode", "dontAsk", "--system-prompt", "Answer in plain text.",
            "--output-format", "streaming-messages-json", "--prompt-file", "{prompt_file}",
        ))
        self.assertFalse(provider.resume_command)
        application = self.application(provider=replace(self.provider, resume_command=(
            "--synthetic-resume", "{provider_session_id}", "--prompt-file", "{prompt_file}",
        )))
        self.bridge(1).deliver(1, "continue")
        ProviderLink(self.bridge(1), application, provider_session_id="native-id").run_once()
        self.assertEqual(self.invocations(application),
                         [["--synthetic-resume", "native-id", "--prompt-file", "continue"]])
        self.assertIn("1", self.bridge(1).acked)

    def test_prompt_never_in_argv(self):
        for name, provider in PROVIDERS.items():
            with self.subTest(provider=name):
                for command in (provider.command, provider.resume_command):
                    self.assertFalse(any("{prompt}" in arg for arg in command))
        legacy = self.application(provider=replace(self.provider, command=("-p", "{prompt}")))
        self.bridge(1).deliver(1, "secret question")
        ProviderLink(self.bridge(1), legacy).run_once()
        self.assertEqual(self.bridge(1).replies["1"], "provider_prompt_in_argv")
        self.assertEqual(self.invocations(legacy), [])

    def test_prompt_on_stdin(self):
        application = self.application(provider=replace(self.provider, command=("--json",), prompt_stdin=True))
        self.bridge(1).deliver(1, "from stdin")
        ProviderLink(self.bridge(1), application).run_once()
        self.assertEqual(self.bridge(1).replies["1"], "Answer from stdin")
        self.assertEqual(self.invocations(application), [["--json", "<stdin>", "from stdin"]])


if __name__ == "__main__":
    unittest.main()
