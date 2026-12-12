# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
"""Check catalogue caching only. No real installation, account or network."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import antigravity_native as native
import l0_catalog as catalog


class Hint(unittest.TestCase):
    def test_invalidate_and_retry(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "agy"
            outcomes = iter((False, True, False, "change", True))
            def probe():
                result = next(outcomes)
                if result == "change":
                    path.write_bytes(b"replaced")
                    return True
                return result
            with patch.object(native, "BIN", path), patch.object(native, "trusted_parents") as trusted, \
                    patch.object(native, "installed", side_effect=probe) as verify:
                def check():
                    return catalog.application("antigravity")[1]
                self.assertFalse(check())
                verify.assert_not_called()
                path.write_bytes(b"fixture")
                self.assertFalse(check())
                self.assertTrue(check())
                self.assertTrue(check())
                self.assertEqual(verify.call_count, 2)
                trusted.side_effect = ValueError()
                self.assertFalse(check())
                trusted.side_effect = None
                path.write_bytes(b"new")
                self.assertFalse(check())
                self.assertFalse(check())
                self.assertTrue(check())
                self.assertEqual(verify.call_count, 5)
                path.unlink()
                self.assertFalse(check())
                catalog._agy_digest.cache_clear()


if __name__ == "__main__":
    unittest.main()
