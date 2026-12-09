#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Registered launcher cycles through ProviderApplication and a synthetic ACP agent."""
from contextlib import contextmanager, ExitStack, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import pwd
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import uuid

from test_grok_acp import AGENT, conn_id, SESSION

import bridge_grok_start
import bridge_link
import local_bridge_registrar as registrar
import nexus_bridge_launcher as launcher

FOUNDATION = Path(bridge_grok_start.__file__).parent
CONNECTION = conn_id(75)
HOLDER = pwd.struct_passwd(("grok-holder", "x", 48127, 48127, "", "/home/grok-holder", "/usr/sbin/nologin"))
WORKER = pwd.struct_passwd(("nxbridge-7", "x", 61007, 61007, "", "/nonexistent", "/usr/sbin/nologin"))
MESSAGE = "synthetic owner text"

# The driver substitutes the ACP executable and observes runtime file access.
DRIVER = '''
from dataclasses import replace
from pathlib import Path
import os
import sys

def guard_runtime(event, args):
    if event == "open" and isinstance(args[0], (str, bytes)):
        path = os.path.abspath(os.fsdecode(args[0]))
        if path == "/run" or path.startswith("/run/"):
            print("unexpected_runtime_access", file=sys.stderr)
            raise PermissionError("unexpected_runtime_access")

sys.addaudithook(guard_runtime)
sys.path.insert(0, sys.argv[1])
import bridge_grok_start as start
provider = start.PROVIDERS["grok"]
start.PROVIDERS["grok"] = replace(provider, binary=Path(sys.argv[2]), available=lambda: True, turn_timeout=1.5,
    environment=lambda profile: {**provider.environment(profile), "FAKE_MODE": sys.argv[3], "FAKE_LOG": sys.argv[4]})
try:
    sys.exit(start.serve(sys.stdin.buffer, sys.stdout.buffer))
except Exception:
    print("grok_start_unavailable", file=sys.stderr)
    sys.exit(75)
'''


class DurableReceipts(bridge_link.MemoryBridge):
    """Model the SQL ACK compare-and-set while allowing read replay after reconnect."""
    def ack(self, message_id):
        previous = message_id in self.acked
        result = super().ack(message_id)
        return dict(result, state="already_received") if previous else result

    def read(self, after_id):
        item, after = super().read(after_id)
        if item is None:
            raise bridge_link.BridgeError("bridge_channel")
        return item, after


class GrokRegistrarTest(unittest.TestCase):
    def test_only_the_grok_principal_registers_a_grok_start(self):
        start = registrar.ApprovedStart("grok", registrar.GROK_AUTHORITY, 1, CONNECTION, 3, 1, 4,
                                        HOLDER.pw_name, WORKER.pw_name, SESSION)
        provider, worker = object(), object()
        db = MagicMock()
        cursor = db.cursor.return_value.__enter__.return_value
        cursor.nextset.return_value = None
        with ExitStack() as stack:
            watch_fd, write_fd = os.pipe()
            stack.callback(os.close, watch_fd)
            stack.callback(os.close, write_fd)
            db._sock = watch_fd
            stack.enter_context(patch.object(registrar.os, "getuid", return_value=48128))
            stack.enter_context(patch.object(registrar.os, "geteuid", return_value=48128))
            account = stack.enter_context(patch.object(registrar.pwd, "getpwuid"))
            users = {entry.pw_name: entry for entry in (HOLDER, WORKER)}
            stack.enter_context(patch.object(registrar.pwd, "getpwnam", side_effect=users.__getitem__))
            stack.enter_context(patch.object(registrar, "watch_child", return_value=watch_fd))
            stack.enter_context(patch.object(registrar, "handshake", return_value=(4242, SESSION)))
            connect = stack.enter_context(patch.object(registrar, "_connect", return_value=db))
            account.return_value = SimpleNamespace(pw_name=registrar.REGISTRAR)
            with self.assertRaises(registrar.Unavailable), registrar.registered(start, provider, worker):
                self.fail("Claude registrar accepted the Grok context")
            connect.assert_not_called()
            account.return_value = SimpleNamespace(pw_name=registrar.GROK_REGISTRAR)
            with registrar.registered(start, provider, worker):
                connect.assert_called_once_with(registrar.DB_SOCKET, registrar.GROK_REGISTRAR)
                cursor.execute.assert_called_once_with(
                    "CALL bridge_register_grok(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (SESSION, CONNECTION, 3, 1, 1, 4, HOLDER.pw_name + "-grok", WORKER.pw_name, 4242, SESSION))
            db.close.assert_called_once()


class RegisteredGrokTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        base = Path(directory.name)
        self.state = base / "state"
        self.state.mkdir(mode=0o700)
        self.log = base / "agent.log"
        self.binary = base / "fake-grok"
        key_observation = 'note("key_absent", "XAI_API_KEY" not in os.environ)'
        agent = AGENT.replace('note("pid", os.getpid())', 'note("pid", os.getpid())\n' + key_observation)
        # `grok models` reports the local sign-in state of the profile without a model turn.
        agent = agent.replace('log = open(os.environ["FAKE_LOG"], "a")',
                              'if sys.argv[1:] == ["models"]:\n'
                              '    print({"signed_out": "You are not authenticated.", "status_empty": "",'
                              ' "status_unknown": "Something new"}.get(os.environ.get("FAKE_MODE"),'
                              ' "Default model: grok-build\\nAvailable models:\\n  grok-build (default)"), end="")\n'
                              '    sys.exit(0)\n'
                              'log = open(os.environ["FAKE_LOG"], "a")')
        self.binary.write_text(f"#!{sys.executable}\n" + agent, encoding="utf-8")
        self.binary.chmod(0o700)
        with patch.object(launcher.pwd, "getpwnam", return_value=HOLDER):
            self.cfg = launcher.Config({"holders": [
                {"name": HOLDER.pw_name, "provider": "grok", "connection": CONNECTION, "thread": 4,
                 "account": 2, "owner_state": str(self.state)}]}, "grok")
        self.link = DurableReceipts(SESSION, CONNECTION)
        self.link.deliver(10, MESSAGE)

    def driver_command(self, behavior):
        return [sys.executable, "-I", "-B", "-c", DRIVER, str(FOUNDATION),
                str(self.binary), behavior, str(self.log)]

    def cycle(self, behavior="ok", login="subscription"):
        captured = StringIO()
        context = dict(v=1, session=str(uuid.uuid4()), connection=CONNECTION, generation=3,
                       owner=1, project=1, thread=4, agent=7, mode=login)

        def spawn(entry, argv, env):
            self.assertNotIn("XAI_API_KEY", env)
            if entry == WORKER:
                self.assertEqual(Path(argv[-3]).name, "addressed_message_bridge.py")
                return None
            self.assertEqual(entry, HOLDER)
            self.assertEqual(Path(argv[-1]).name, "bridge_grok_start.py")
            child = subprocess.Popen(self.driver_command(behavior),
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     env={**env, "XAI_API_KEY": "ignored-inherited-key"}, bufsize=0)
            child.nexus_pidfd = os.pidfd_open(child.pid)
            child.nexus_start_codes = True
            return child

        @contextmanager
        def registered(start, provider, worker, **_):
            self.assertEqual(start, registrar.ApprovedStart("grok", registrar.GROK_AUTHORITY, 1, CONNECTION,
                                                           3, 1, 4, HOLDER.pw_name, WORKER.pw_name, context["session"]))
            self.assertIsNone(worker)
            self.assertIsNone(provider.poll())
            yield self.link

        with (patch.object(launcher.pwd, "getpwnam", return_value=WORKER),
              patch.object(launcher, "spawn", side_effect=spawn),
              patch.object(registrar, "grok_context", return_value=context) as discover,
              patch.object(bridge_link, "registered_stdio", registered),
              redirect_stdout(captured)):
            outcome = launcher.cycle(self.cfg, HOLDER.pw_name)
        discover.assert_called_once_with(HOLDER.pw_name, CONNECTION, 4)
        logs = captured.getvalue()
        self.assertNotIn(MESSAGE, logs)
        self.assertNotIn("Hello world", logs)
        return outcome, [json.loads(line) for line in logs.splitlines()]

    def entries(self, kind):
        if not self.log.exists():
            return []
        rows = [json.loads(line) for line in self.log.read_text().splitlines()]
        return [row["v"] for row in rows if row["k"] == kind]

    def prompts(self):
        return [frame for frame in self.entries("in") if frame.get("method") == "session/prompt"]

    def test_registered_holder_answers_once_across_cycles(self):
        self.cycle()
        self.cycle()
        self.assertEqual(self.link.replies, {"10": "Hello world"})
        self.assertEqual(len(self.prompts()), 1)
        self.assertEqual(self.entries("key_absent"), [True])

    def test_isolated_worker_entry_point_can_import_the_release(self):
        run = subprocess.run([*launcher.worker_command(True), "--help"], capture_output=True,
                             text=True, timeout=5, check=True)
        self.assertIn("--connection-id", run.stdout)

    def test_uncertain_turn_is_not_replayed(self):
        outcome, logs = self.cycle("silent")
        self.assertEqual(outcome, "provider")
        self.assertIn("provider_outcome_unknown", [entry.get("code") for entry in logs])
        self.cycle()
        self.assertEqual(self.link.replies, {})
        self.assertEqual(set(self.link.acked), {"10"})
        self.assertEqual(len(self.prompts()), 1)

    def test_tool_call_and_permission_have_no_reply(self):
        for mid, behavior in ((10, "toolcall"), (11, "perm")):
            with self.subTest(behavior=behavior):
                if mid == 11:
                    self.link.deliver(mid, MESSAGE)
                outcome, logs = self.cycle(behavior)
                self.assertEqual(outcome, "provider")
                self.assertIn("provider_outcome_unknown", [entry.get("code") for entry in logs])
                self.assertIn(str(mid), self.link.acked)
                self.assertNotIn(str(mid), self.link.replies)
        self.assertEqual(self.entries("reply")[0]["result"]["outcome"]["optionId"], "no")

    def test_lost_reply_receipt_does_not_repeat_the_turn(self):
        self.link.fail_next["reply"] = "bridge_channel"
        self.cycle()
        self.cycle()
        self.assertEqual(self.link.replies, {})
        self.assertEqual(len(self.prompts()), 1)

    def test_signed_out_holder_is_not_acknowledged(self):
        setup = dict(context=dict(connection=CONNECTION, mode="subscription"),
                     account=2, owner_state=str(self.state))
        child = subprocess.run(self.driver_command("signed_out"), input=json.dumps(setup) + "\n",
                               capture_output=True, text=True, timeout=10)
        self.assertEqual(child.returncode, 75)
        self.assertEqual(child.stdout, "")
        self.assertEqual(child.stderr, "provider_start_signed_out\n")

        outcome, logs = self.cycle("signed_out")
        self.assertEqual(outcome, "signed_out")
        self.assertIn("signed_out", [entry.get("code") for entry in logs])
        self.assertEqual(self.link.acked, {})
        self.assertEqual(self.link.replies, {})
        self.assertEqual(self.prompts(), [])
        # After the holder signs in, the same unread message is answered exactly once.
        self.cycle()
        self.assertEqual(self.link.replies, {"10": "Hello world"})
        self.assertEqual(len(self.prompts()), 1)

    def test_unverified_status_is_not_signed_in(self):
        # Codex R415: an exit code 0 with an empty or unknown `grok models` output is not a sign-in.
        for mode in ("status_empty", "status_unknown"):
            with self.subTest(mode=mode):
                setup = dict(context=dict(connection=CONNECTION, mode="subscription"),
                             account=2, owner_state=str(self.state))
                child = subprocess.run(self.driver_command(mode), input=json.dumps(setup) + "\n",
                                       capture_output=True, text=True, timeout=10)
                self.assertEqual(child.returncode, 75)
                self.assertEqual(child.stdout, "")
                self.assertEqual(child.stderr, "provider_start_signed_out\n")
                self.assertEqual(self.link.acked, {})
                self.assertEqual(self.prompts(), [])

    def test_api_is_rejected_before_launch_context_and_ack(self):
        setup = dict(context=dict(connection=CONNECTION, mode="api"),
                     account=2, owner_state=str(self.state))
        child = subprocess.run(self.driver_command("ok"), input=json.dumps(setup) + "\n",
                               capture_output=True, text=True, timeout=5)
        self.assertEqual(child.returncode, 75)
        self.assertEqual(child.stdout, "")
        self.assertEqual(child.stderr, "provider_api_via_k9\n")

        outcome, _ = self.cycle(login="api")
        self.assertEqual(outcome, "unavailable")
        self.assertEqual(self.link.acked, {})
        self.assertEqual(self.link.replies, {})
        self.assertFalse(self.log.exists())


if __name__ == "__main__":
    unittest.main()
