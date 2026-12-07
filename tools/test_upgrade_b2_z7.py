#!/usr/bin/python3
"""Replay the released archives with the real release gate and a fault-injected private OS model."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest

HERE = Path(__file__).resolve().parent


def module(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


g = module(HERE.parent / "foundation/nexus_upgrade.py")
w = module(HERE / "upgrade_b2_z7.py")
OLD, NEW = map(Path, sys.argv[1:3])
del sys.argv[1:3]


class Node(g.Node):
    def health(self, rev, _services):
        if self.current() != rev or self.fault == rev:
            raise g.Failed("synthetic process unavailable")
        return {"served": rev, "state": 403}

    def restart(self, _services):
        if self.interrupt and self.current() == w.Z7:
            self.interrupt = False
            raise KeyboardInterrupt()


class MockOS:
    uid = 1001

    def __init__(self):
        self.held = self.installed = self.fail_install = False

    def baseline(self, _rev):
        pass

    def fresh(self, _retained, _files):
        if self.installed:
            raise RuntimeError()

    def hold(self):
        self.held = True

    def release(self):
        self.held = False

    def install(self, slot, _retained):
        assert self.held and all((slot / name).is_file() for name in w.TEMPLATES)
        self.installed = True
        if self.fail_install:
            raise RuntimeError("interrupted system setup")

    def withdraw(self, _slot):
        assert self.held
        self.installed = False
        return True

    def inactive(self, _unit):
        return True


class Flow(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.node = Node(types.SimpleNamespace(base=base, state=base / "state", lock=base/"lock",
                systemctl=None, port=0, health_seconds=0, socket=None, db_unit=None, backups=None))
        self.oslayer = MockOS()
        self.node.fault = None
        self.node.interrupt = False
        (base/"releases").mkdir()
        self.node.state.mkdir()
        files, rev = g.read_archive(OLD)
        self.assertEqual(rev, w.B2)
        self.node.stage(files, rev)
        (base/"current").symlink_to(base/"releases"/rev)
        (self.node.state/"revision").write_text(rev+"\n")

    def use(self, mode, pin=None, archive=NEW):
        return w.workflow(g, self.node, self.oslayer, mode, pin or
                          (w.Z7 if mode in ("plan","apply") else w.B2), archive, g.Report(mode))

    def test_return_preserves_external_terminal(self):
        # A detached real tmux on a private socket represents independent pre-existing user work.
        sock = str(Path(self.temp.name)/"tmux")
        command = ["tmux", "-f", "/dev/null", "-S", sock]
        subprocess.run(command+["new-session", "-d", "exec sleep 120"], check=True)
        self.addCleanup(subprocess.run, command+["kill-server"], capture_output=True)
        def pane():
            return subprocess.check_output(command+["list-panes", "-F", "#{pane_pid}"])
        pid = pane()
        self.assertEqual(self.use("plan"), "planned")
        self.assertEqual(self.use("apply"), "ok")
        self.assertEqual(self.node.current(), w.Z7)
        self.assertEqual(self.use("rollback"), "returned_to_b2")
        self.assertEqual(self.node.current(), w.B2)
        self.assertEqual(pane(), pid)

    def test_interrupted_switch(self):
        self.node.interrupt = True
        with self.assertRaises(KeyboardInterrupt):
            self.use("apply")
        with self.assertRaises(RuntimeError):
            self.use("recover", w.Z7)
        self.assertEqual(self.use("recover"), "returned_to_b2")
        self.assertFalse(self.oslayer.installed)
        self.assertFalse(self.oslayer.held)

    def test_health_failure(self):
        self.node.fault = w.Z7
        with self.assertRaises(g.Failed):
            self.use("apply")
        self.assertEqual(self.node.current(), w.B2)
        self.assertFalse(self.oslayer.installed)

    def test_failed_install(self):
        self.oslayer.fail_install = True
        with self.assertRaises(RuntimeError):
            self.use("apply")
        self.assertFalse(self.oslayer.installed)
        self.assertEqual(self.node.current(), w.B2)

    def test_reject_other_archive_and_drift(self):
        with self.assertRaises(RuntimeError):
            self.use("apply", archive=OLD)
        with self.assertRaises(RuntimeError):
            self.use("apply", w.B2)
        (self.node.base/"current"/"first-chat.js").write_text("drift")
        with self.assertRaises(g.Refused):
            self.use("apply")
        self.assertFalse((self.node.state/w.JOURNAL).exists())


if __name__ == "__main__":
    unittest.main()
