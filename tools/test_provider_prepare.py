# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
import os
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import provider_prepare as prepare


class PrepareState(unittest.TestCase):
    def test_supported_request_socket_and_stale_jobs(self):
        with tempfile.TemporaryDirectory() as work, socket.socket(socket.AF_UNIX) as server:
            root = Path(work)
            route = root / "broker.sock"
            (root / "install-codex.sh").touch()
            with patch.object(prepare, "RELEASE", root), patch.object(prepare, "SOCKET", route), patch.object(prepare, "STATE", root):
                self.assertEqual(prepare.status("codex"), "unavailable")
                server.bind(str(route))
                server.listen()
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
