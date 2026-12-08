#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Unprivileged tests of nexus_bridge_launcher. No root, DB, provider or network.

Live boundary cases (real setuid to the holder, EPERM for 0 and a foreign uid, zero capability sets
of both children, registration on project 1 / thread 4) run on skusky-01 (tools/test-bridge-launcher-live.sh).
"""
import json
import os
import pwd
import socket
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "foundation"))
import nexus_bridge_launcher as L  # noqa: E402

ME = pwd.getpwuid(os.getuid())


class ConfigTest(unittest.TestCase):
    def test_refuses_root_self_and_range_holders(self):
        for raw in ({"holders": ["root"]}, {"holders": [ME.pw_name]}, {"holders": []}, {"holders": "x"},
                    {"holders": ["root"], "worker_uid_range": [0, 10]}):
            with self.assertRaises((ValueError, KeyError)):
                L.Config(raw)

    def test_config_file_must_be_root_owned(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            json.dump({"holders": ["nobody"]}, f)
        try:
            with (mock.patch.object(Path, "stat", return_value=SimpleNamespace(st_uid=65534)),
                  self.assertRaisesRegex(ValueError, "config_owner")):
                L.Config.load(Path(f.name))
        finally:
            os.unlink(f.name)

    def test_only_the_configured_provider_holders_are_admitted(self):
        claude = pwd.struct_passwd(("claude-holder", "x", 4242, 4242, "", "/home/claude", "/usr/sbin/nologin"))
        grok = pwd.struct_passwd(("grok-holder", "x", 4243, 4243, "", "/home/grok", "/usr/sbin/nologin"))
        setup = dict(name=grok.pw_name, provider="grok", connection="aaaaaaaa-bbbb-4ccc-8ddd-000000000075",
                     thread=4, account=2, owner_state="/home/grok/state")
        raw = {"holders": [claude.pw_name, setup]}
        accounts = {entry.pw_name: entry for entry in (claude, grok)}
        with mock.patch.object(pwd, "getpwnam", side_effect=accounts.__getitem__) as lookup:
            self.assertEqual(L.Config(raw).holders, {claude.pw_name: claude})
            lookup.assert_called_once_with(claude.pw_name)
            lookup.reset_mock()
            self.assertEqual(L.Config(raw, "grok").holders, {grok.pw_name: grok})
            lookup.assert_called_once_with(grok.pw_name)


class SpawnTest(unittest.TestCase):
    def test_setpriv_drops_everything(self):
        entry = pwd.struct_passwd(("h", "x", 4242, 4343, "", "/home/h", "/bin/sh"))
        seen = {}

        class P:
            pid, stdin, stdout, stderr = 1, None, None, None
            def poll(self): return 1
            def terminate(self): pass
            def wait(self, *a): return 1
        def fake(cmd, **kw):
            seen.update(cmd=cmd, kw=kw); return P()
        with mock.patch.object(subprocess, "Popen", fake), self.assertRaisesRegex(RuntimeError, "spawn_identity"):
            L.spawn(entry, ["/usr/bin/true"], {"PATH": "/usr/bin:/bin"})
        cmd = seen["cmd"]
        self.assertEqual(cmd[0], "/usr/bin/setpriv")
        for flag in ("--reuid=4242", "--regid=4343", "--clear-groups", "--inh-caps=-all", "--ambient-caps=-all",
                     "--bounding-set=-all", "--no-new-privs", "--pdeathsig=SIGTERM"):
            self.assertIn(flag, cmd)
        guard = cmd[cmd.index("--") + 1:]
        self.assertEqual(guard[:3], ["/usr/bin/python3", "-I", "-B"])
        self.assertTrue(guard[3].endswith("/bridge_child_guard.py") and guard[4].isdigit())
        self.assertEqual(guard[5:], ["--", "/usr/bin/true"])
        self.assertEqual(seen["kw"]["env"], {"PATH": "/usr/bin:/bin"})
        self.assertTrue(seen["kw"]["close_fds"])
        print("PASS setpriv: own uid/gid, no groups, no capabilities, pdeathsig, explicit environment")


class ProviderTest(unittest.TestCase):
    def run_fake(self, lines):
        script = "import sys,json\nsys.stdin.readline()\n" + "".join(
            f"print({json.dumps(l)},flush=True)\n" for l in lines)
        return subprocess.Popen([sys.executable, "-I", "-c", script], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, bufsize=0)

    def test_answer_from_result_event(self):
        p = self.run_fake(['{"type":"system"}', 'garbage', '{"type":"result","result":"Dobrý deň","is_error":false}'])
        self.assertEqual(L.Provider(p, b"").ask("Ahoj", 10), "Dobrý deň"); p.wait()
        print("PASS provider: one question, final result text")

    def test_empty_or_error_answer_is_refused(self):
        for last in ('{"type":"result","result":"  ","is_error":false}', '{"type":"result","result":"x","is_error":true}'):
            p = self.run_fake([last])
            with self.assertRaises(ValueError):
                L.Provider(p, b"").ask("Ahoj", 10)
            p.wait()
        p = self.run_fake([])
        with self.assertRaises(EOFError):
            L.Provider(p, b"").ask("Ahoj", 10)
        p.wait()
        print("PASS provider: empty, error or missing answer is never recorded")


class SocketTest(unittest.TestCase):
    def test_foreign_peer_is_denied(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "launch.sock"
            cfg = mock.Mock(holders={"nobody": pwd.getpwnam("nobody")})
            wake = {"nobody": threading.Event()}
            with mock.patch.object(L, "SOCKET", path):
                threading.Thread(target=L.listener, args=(cfg, wake), daemon=True).start()
                for _ in range(200):
                    if path.exists():
                        break
                    threading.Event().wait(0.01)
                c = socket.socket(socket.AF_UNIX); c.connect(str(path))
                self.assertEqual(c.recv(16), b"denied\n"); c.close()
            self.assertFalse(wake["nobody"].is_set())
        print("PASS socket: a peer uid that is not a configured holder is denied and wakes nothing")


class IdentityTest(unittest.TestCase):
    def test_refuses_any_other_account(self):
        with mock.patch("sys.stderr"):
            self.assertEqual(L.main(), 2)
        print("PASS main: runs only as nexus-bridge-registrar")


if __name__ == "__main__":
    unittest.main(verbosity=1)
