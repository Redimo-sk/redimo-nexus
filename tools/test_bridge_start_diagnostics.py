#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Startup diagnostics with local process pipes and a fake clock. No DB, account or model."""
import os
from pathlib import Path
import subprocess
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'foundation'))
import nexus_bridge_launcher as L


class StartupTest(unittest.TestCase):
    def child(self, wire, status=75, claude=True):
        proc = subprocess.Popen(
            [sys.executable, '-I', '-B', '-c', 'import os,sys;os.write(2,bytes.fromhex(sys.argv[1]));'
             'sys.exit(int(sys.argv[2]))', wire.hex(), str(status)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        self.addCleanup(L.stop, proc)
        proc.nexus_claude_start = claude
        proc.wait(timeout=5)
        return proc

    def before_context(self, wire, status=75, claude=True):
        child = self.child(wire, status, claude)
        cfg = SimpleNamespace(holders={'fixture': SimpleNamespace(pw_dir='/nonexistent')}, grok={})
        with mock.patch.object(L, 'spawn', return_value=child) as spawn, \
                mock.patch.object(L.Provider, 'ask') as ask, mock.patch.object(L, 'log') as log:
            outcome = L.cycle(cfg, 'fixture')
        self.assertEqual(spawn.call_count, 1)
        ask.assert_not_called()
        self.assertEqual(log.call_count, 1)
        return outcome, log.call_args

    def test_exact_wire_codes_before_registration(self):
        for suffix in ('identity', 'signed_out', 'no_scope', 'terminal_open', 'profile', 'not_attached'):
            with self.subTest(suffix=suffix):
                expected = 'provider_start_identity' if suffix == 'identity' else suffix
                outcome, logged = self.before_context(('provider_start_' + suffix + '\n').encode())
                self.assertEqual(logged, mock.call('cycle_unavailable', holder='fixture', code=expected))
                self.assertEqual(outcome, suffix if suffix in ('signed_out', 'no_scope') else 'unavailable')

    def test_unknown_wrong_process_and_contaminated_output_stay_generic(self):
        for wire, rc, claude in ((b'',75,True), (b'provider_start_unknown\n',75,True),
                (b'provider_start_signed_out\nextra\n',75,True), (b'provider_start_no_scope',75,True),
                (b'fixture\nprovider_start_profile\n',75,True), (b'x'*1024,75,True),
                (b'provider_start_no_scope\n',1,True), (b'provider_start_no_scope\n',75,False)):
            with self.subTest(case=(len(wire),rc,claude)):
                outcome, logged = self.before_context(wire, rc, claude)
                self.assertEqual(outcome, 'unavailable')
                self.assertEqual(logged, mock.call('cycle_unavailable', holder='fixture', code='EOFError'))

    def test_context_is_consumed_without_consulting_stderr(self):
        cfg = SimpleNamespace(holders={'fixture': SimpleNamespace(pw_dir='/nonexistent')}, grok={})
        child = self.child(b'provider_start_signed_out\n')
        with mock.patch.object(L, 'spawn', return_value=child), \
                mock.patch.object(L, 'read_line', return_value=(b'{"agent":0}', b'')), \
                mock.patch.object(L, 'startup_code') as decode, mock.patch.object(L, 'log') as log:
            self.assertEqual(L.cycle(cfg, 'fixture'), 'unavailable')
        decode.assert_not_called()
        log.assert_called_once_with('cycle_unavailable', holder='fixture', code='ValueError')

    def test_generic_exception_does_not_log_details(self):
        cfg = SimpleNamespace(holders={'fixture': SimpleNamespace(pw_dir='/nonexistent')}, grok={})
        with mock.patch.object(L, 'spawn', side_effect=RuntimeError('private-test-marker')), \
                mock.patch.object(L, 'log') as log:
            self.assertEqual(L.cycle(cfg, 'fixture'), 'unavailable')
        log.assert_called_once_with('cycle_unavailable', holder='fixture', code='RuntimeError')

    def test_spawn_exit_before_uid_sample(self):
        proc = self.child(b'provider_start_signed_out\n')
        entry = SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid())
        with mock.patch.object(L.subprocess, 'Popen', return_value=proc), self.assertRaises(L.ProviderStartError) as err:
            L.spawn(entry, [L.PYTHON, '-I', '-B', str(L.HERE / 'bridge_provider_start.py')], {})
        self.assertEqual(err.exception.code, 'signed_out')
        self.assertTrue(proc.stderr.closed)

    def test_unrelated_open_writer_does_not_hold_or_confirm_partial_result(self):
        proc = self.child(b'')
        r, w = os.pipe()
        proc.stderr.close()
        proc.stderr = os.fdopen(r, 'rb', buffering=0)
        self.addCleanup(os.close, w)
        os.write(w, b'provider_start_signed_out\n')
        self.assertIsNone(L.startup_code(proc))

    def test_wakes_do_not_shorten_auth_backoff_and_ok_resets(self):
        event = threading.Event()
        event.set()
        with mock.patch.object(L.time, 'sleep', side_effect=lambda delay: event.set()) as pause, \
                mock.patch.object(event, 'wait', return_value=True) as wait:
            delay = 5
            for outcome, expected in (('signed_out',60),('no_scope',120),('signed_out',120)):
                delay = L.wait_cycle(outcome, delay, event)
                self.assertEqual(delay, expected)
                pause.assert_called_with(expected)
                self.assertFalse(event.is_set())
            wait.assert_not_called()
            self.assertEqual(pause.call_count, 3)
            delay = L.wait_cycle('ok', delay, event)
            self.assertEqual(delay, 1)
            wait.assert_called_once_with(1)
            self.assertEqual(L.wait_cycle('unavailable', delay, event), 2)
            self.assertEqual(pause.call_count, 3)

if __name__ == '__main__':
    unittest.main()
