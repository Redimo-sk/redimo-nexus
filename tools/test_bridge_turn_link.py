#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Unit 0069 wiring without a database or login. link.working() hands the registered session,
connection and message to bridge_turn_activity; its liveness follows the channel, the registration
and both original children. The launcher wraps only the provider run, never read, delivery or ACK."""
import ast
import contextlib
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "foundation"))
import bridge_link  # noqa: E402
import bridge_turn_activity  # noqa: E402

SESSION = "11111111-2222-4333-8444-555555555555"
CONN = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"


class Start:
    session, connection = SESSION, CONN


class Wiring(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)

    def child(self):
        p = subprocess.Popen([sys.executable, "-I", "-c", "import sys;sys.stdin.buffer.read()"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

        def finish():
            if p.poll() is None:
                p.kill()
            p.wait(4)
            for s in (p.stdin, p.stdout, p.stderr):
                s.close()
        self.stack.callback(finish)
        return p

    def link(self):
        provider, worker, ended = self.child(), self.child(), threading.Event()
        return bridge_link._RegisteredStdio(Start(), provider, worker, ended, 1), provider, worker, ended

    def captured(self, link, message_id="5"):
        seen = {}

        def fake(session, connection, mid, alive):
            seen.update(args=(session, connection, mid), alive=alive)
            return contextlib.nullcontext()
        with patch.object(bridge_turn_activity, "working", fake), link.working(message_id):
            pass
        return seen

    def test_scope_and_liveness(self):
        link, provider, worker, ended = self.link()
        seen = self.captured(link)
        self.assertEqual(seen["args"], (SESSION, CONN, "5"))
        alive = seen["alive"]
        self.assertTrue(alive())
        ended.set()
        self.assertFalse(alive())                 # registration over
        ended.clear()
        self.assertTrue(alive())
        provider.kill()
        provider.wait(4)
        self.assertFalse(alive())                 # provider gone
        link, provider, worker, ended = self.link()
        alive = self.captured(link)["alive"]
        worker.kill()
        worker.wait(4)
        self.assertFalse(alive())                 # worker gone
        link, provider, worker, ended = self.link()
        alive = self.captured(link)["alive"]
        link.close()
        self.assertFalse(alive())                 # channel closed

    def test_real_module_without_database_never_raises(self):
        link = self.link()[0]
        with patch.object(bridge_turn_activity, "_connect", side_effect=OSError("no socket")):
            with link.working("5") as mark:
                pass
        self.assertGreaterEqual(mark.errors, 0)

    def test_launcher_marks_only_the_provider_run(self):
        tree = ast.parse((ROOT / "foundation" / "nexus_bridge_launcher.py").read_text())
        cycle = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "cycle")
        withs = [n for n in ast.walk(cycle) if isinstance(n, ast.With)
                 and any(isinstance(i.context_expr, ast.Call) and isinstance(i.context_expr.func, ast.Attribute)
                         and i.context_expr.func.attr == "working" for i in n.items)]
        self.assertEqual(len(withs), 1)
        body = [ast.unparse(s) for s in withs[0].body]
        self.assertEqual(body, ["answer = app.ask(message.get('text') or '')"])
        call = withs[0].items[0].context_expr
        self.assertEqual(ast.unparse(call), "link.working(mid)")
        calls = [ast.unparse(n) for n in ast.walk(cycle) if isinstance(n, ast.Call)]
        self.assertEqual(sum(".working(" in c for c in calls), 1)
        source = ast.unparse(cycle)
        self.assertLess(source.index("link.ack(mid)"), source.index("link.working(mid)"))
        self.assertLess(source.index("link.working(mid)"), source.index("link.reply(mid, answer)"))


if __name__ == "__main__":
    unittest.main()
