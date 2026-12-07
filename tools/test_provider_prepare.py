# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import provider_prepare as prepare


class PrepareState(unittest.TestCase):
    def test_gemini_uses_the_local_prepare_socket(self):
        import gemini_native

        script, target, module, check = prepare.APPS["gemini"]
        self.assertEqual((script, target, module, check),
                         ("install-gemini.sh", str(gemini_native.ROOT), "gemini_native", "installed"))
        self.assertTrue(prepare.packaged("gemini"))
        with patch("provider_prepare.socket.socket") as connect:
            channel = connect.return_value.__enter__.return_value
            channel.makefile.return_value.__enter__.return_value.readline.return_value = b"pending\n"
            self.assertEqual(prepare.request_install("gemini"), "pending")
            channel.connect.assert_called_once_with(str(prepare.SOCKET))
            channel.sendall.assert_called_once_with(b"gemini")

    def test_mistral_lock_matches_before_fetching_wheels(self):
        import mistral_chat
        self.assertTrue(any(" --hash=sha256:" in line for line in mistral_chat.verified_lock()))
        with tempfile.TemporaryDirectory() as work:
            changed = Path(work) / "requirements.lock"
            changed.write_bytes(mistral_chat.LOCK.read_bytes() + b"\n")
            with patch.object(mistral_chat, "LOCK", changed), self.assertRaises(ValueError):
                mistral_chat.verified_lock()

    def test_supported_request_socket_and_stale_jobs(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            route = root / "broker.sock"
            (root / "install-codex.sh").touch()
            with patch.object(prepare, "RELEASE", root), patch.object(prepare, "SOCKET", route), \
                    patch.object(prepare, "STATE", root), patch.object(Path, "is_socket") as is_socket:
                is_socket.return_value = False
                self.assertEqual(prepare.status("codex"), "unavailable")
                is_socket.return_value = True
                self.assertEqual(prepare.status("codex"), "available")
                self.assertEqual(prepare.status("qwen"), "unavailable")
                self.assertEqual(prepare.request_install("../codex"), "unavailable")
                self.assertEqual(prepare.request_install(["codex"]), "unavailable")
                pid = os.getpid()
                prepare._write("codex", f"pending {pid} {prepare._process_start(pid)}")
                self.assertEqual(prepare.status("codex"), "pending")
                prepare._write("codex", f"pending {pid} 0")
                self.assertEqual(prepare.status("codex"), "failed")
                prepare._write("codex", "failed")
                self.assertEqual(prepare.status("codex"), "failed")
                prepare._write("codex", "available")
                self.assertEqual(prepare.status("codex"), "available")


if __name__ == "__main__":
    unittest.main()
