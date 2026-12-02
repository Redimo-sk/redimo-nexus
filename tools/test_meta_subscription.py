# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import meta_subscription as sub


class Membership(unittest.TestCase):
    def test_paid_native_evidence(self):
        allowance = {"tier": "Muse Code Power Usage", "asOfMs": int(time.time() * 1000)}
        self.assertTrue(sub.paid_allowance({"schemaVersion": 1, "allowance": allowance}))
        for data in ({}, {"schemaVersion": 1, "reason": "api_key", "allowance": None},
                     {"schemaVersion": 1, "allowance": {}}, {"schemaVersion": True, "allowance": allowance},
                     {"schemaVersion": 1, "allowance": dict(allowance, tier="free")},
                     {"schemaVersion": 1, "allowance": dict(allowance, asOfMs=0)}):
            self.assertFalse(sub.paid_allowance(data))

    def test_login_is_not_membership_and_dispatch_rechecks_it(self):
        with patch.object(sub, "_login", Mock(returncode=0, poll=lambda: 0)), patch.object(sub, "_timer", Mock()), \
                patch.object(sub, "_state", "pending"), patch.object(sub, "_account", False), \
                patch.object(sub, "_last_check", 0), patch.object(sub, "_allowance", return_value=False), \
                patch.object(sub.muse, "_run") as run:
            self.assertEqual(sub.status(), {"login_state": "unverified", "account_verified": True, "ready": False})
            with self.assertRaises(sub.ProviderError):
                sub.plan("Synthetic plan")
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
