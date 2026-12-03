# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import claude_native as claude


class ClaudeAccess(unittest.TestCase):
    def setUp(self):
        self.addCleanup(claude.disconnect)
        self.key = "-".join(("sk", "ant", "api03", uuid.uuid4().hex))
        self.model = "claude-sonnet-4-6"

    def test_existing_or_dangling_policy_blocks_only_automated_route(self):
        import l0_catalog
        import provider_prepare
        from unittest.mock import Mock
        cur = Mock()
        cur.fetchall.return_value = [dict(provider_key="claude", subscription_mode=True)]
        with tempfile.TemporaryDirectory() as work, patch.object(claude, "installed", return_value=True):
            policy = Path(work) / "managed"
            with patch.object(claude, "MANAGED", policy):
                self.assertTrue(claude.available())
                policy.symlink_to(Path(work) / "missing")
                self.assertFalse(claude.available())
                row = l0_catalog.catalogue(cur, "claude")[0]
                methods = {m["id"]: m for m in row["access"]["methods"]}
                self.assertTrue(row["app_installed"])
                self.assertTrue(methods["claude_personal"]["app_installed"])
                self.assertFalse(methods["anthropic_api"]["app_installed"])
                self.assertFalse(methods["anthropic_api"]["prepare_allowed"])
                self.assertEqual(row["modes"], [])
                self.assertEqual(provider_prepare.APPS["claude"][-1], "installed")
                with patch.object(claude, "_session", ("synthetic", self.model)):
                    self.assertFalse(claude.ready())
                    with self.assertRaises(claude.ProviderError):
                        claude.plan("synthetic")

    @patch.object(claude, "_run", return_value="OK")
    def test_only_explicit_console_billing_can_authorize_work(self, run):
        for value in (None, False, 1, "true"):
            with self.assertRaises(claude.ProviderError):
                claude.finish(self.key, self.model, api_consent=value)
        personal = "-".join(("sk", "ant", "oat01", uuid.uuid4().hex))
        admin = "-".join(("sk", "ant", "admin01", uuid.uuid4().hex))
        for key in (personal, admin, "sessionKey", None):
            with self.assertRaises(claude.ProviderError):
                claude.finish(key, self.model, api_consent=True)
        run.assert_not_called()
        claude.finish(self.key, self.model, api_consent=True)
        self.assertEqual(run.call_args.args[-1], "0.10")
        with self.assertRaises(claude.ProviderError):
            claude.finish(self.key, self.model)
        claude.plan("A synthetic planning request")
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args.args[-1], "0.75")
        claude.disconnect()
        with self.assertRaises(claude.ProviderError):
            claude.plan("A synthetic planning request")


if __name__ == "__main__":
    unittest.main()
