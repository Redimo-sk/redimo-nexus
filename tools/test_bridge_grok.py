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
KEY = "synthetic-vault-key"

# The driver substitutes only the ACP executable and the test's private equivalent of /run.
DRIVER = '''
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
import os, stat, sys
from types import SimpleNamespace
sys.path.insert(0, sys.argv[1])
import bridge_grok_start as start
start.RUNTIME = Path(sys.argv[2])
provider = start.PROVIDERS["grok"]
start.PROVIDERS["grok"] = replace(provider, binary=Path(sys.argv[3]), available=lambda: True, turn_timeout=1.5,
    environment=lambda profile: {**provider.environment(profile), "FAKE_MODE": sys.argv[4], "FAKE_LOG": sys.argv[5]})
fstat = os.fstat
def fixture_stat(fd):
    info = fstat(fd)
    if stat.S_ISDIR(info.st_mode):
        return SimpleNamespace(st_mode=info.st_mode, st_uid=0)
    return info
# Root ownership for fixture directory handles also when the tests run unprivileged.
read_api_key = start.read_api_key
def fixture_key(connection):
    with patch.object(start.os, "fstat", fixture_stat):
        return read_api_key(connection)
start.read_api_key = fixture_key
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
                    (SESSION, CONNECTION, 3, 1, 1, 4, HOLDER.pw_name, WORKER.pw_name, 4242, SESSION))
            db.close.assert_called_once()


class RegisteredGrokTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        base = Path(directory.name)
        self.state = base / "state"
        self.state.mkdir(mode=0o700)
        self.runtime = base / "run"
        self.keys = self.runtime / bridge_grok_start.KEY_DIRECTORY
        self.keys.mkdir(parents=True, mode=0o755)
        self.key = self.keys / (CONNECTION + ".key")
        self.log = base / "agent.log"
        self.binary = base / "fake-grok"
        key_observation = f'''note("vault_key", os.environ.get("XAI_API_KEY") == {KEY!r})
note("key_absent", "XAI_API_KEY" not in os.environ)
'''
        agent = AGENT.replace('note("pid", os.getpid())', 'note("pid", os.getpid())\n' + key_observation)
        self.binary.write_text(f"#!{sys.executable}\n" + agent, encoding="utf-8")
        self.binary.chmod(0o700)
        with patch.object(launcher.pwd, "getpwnam", return_value=HOLDER):
            self.cfg = launcher.Config({"holders": [
                {"name": HOLDER.pw_name, "provider": "grok", "connection": CONNECTION, "thread": 4,
                 "account": 2, "owner_state": str(self.state)}]}, "grok")
        self.link = DurableReceipts(SESSION, CONNECTION)
        self.link.deliver(10, MESSAGE)

    def cycle(self, behavior="ok", login="subscription"):
        captured = StringIO()
        context = dict(v=1, session=str(uuid.uuid4()), connection=CONNECTION, generation=3,
                       owner=1, project=1, thread=4, agent=7, mode=login)

        def spawn(entry, argv, env):
            self.assertNotIn(KEY, repr(argv))
            self.assertNotIn("XAI_API_KEY", env)
            if entry == WORKER:
                self.assertEqual(Path(argv[-3]).name, "addressed_message_bridge.py")
                return None
            self.assertEqual(entry, HOLDER)
            self.assertEqual(Path(argv[-1]).name, "bridge_grok_start.py")
            child = subprocess.Popen([sys.executable, "-I", "-B", "-c", DRIVER, str(FOUNDATION),
                                      str(self.runtime), str(self.binary), behavior, str(self.log)],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     env={**env, "XAI_API_KEY": "ignored-inherited-key"}, bufsize=0)
            child.nexus_pidfd = os.pidfd_open(child.pid)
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
        self.assertNotIn(KEY, logs)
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

    def test_api_uses_only_the_protected_runtime_file(self):
        self.assertEqual(str(bridge_grok_start.RUNTIME), "/run")
        self.assertEqual(self.cycle(login="api")[0], "unavailable")
        self.assertEqual(self.link.acked, {})
        self.key.write_text(KEY + "\n", encoding="ascii")
        self.key.chmod(0o644)
        self.assertEqual(self.cycle(login="api")[0], "unavailable")
        self.assertEqual(self.link.acked, {})
        self.key.chmod(0o600)
        target = self.key.with_suffix(".elsewhere")
        self.key.rename(target)
        self.key.symlink_to(target)
        self.assertEqual(self.cycle(login="api")[0], "unavailable")
        self.key.unlink()
        target.rename(self.key)
        self.cycle(login="api")
        self.assertEqual(self.entries("vault_key"), [True])
        self.assertTrue(all(KEY not in repr(argv) for argv in self.entries("argv")))
        self.assertEqual(self.link.replies, {"10": "Hello world"})


if __name__ == "__main__":
    unittest.main()
