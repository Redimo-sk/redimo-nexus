# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"foundation"))
from antigravity_profile_worker import successful_usage

class ProfileState(unittest.TestCase):
    def test_published_success(self):
        self.assertTrue(successful_usage({"status":"SUCCESS","response":"synthetic quota result"}))
    def test_unknown_and_negative_shapes(self):
        for obj in ({},None,[],{"quota":{}},{"status":"RUNNING","response":"text"},
                    {"status":"WAITING","response":"text"},{"status":"SUCCESS","response":" "},
                    {"status":"ERROR","response":"text"},{"status":"SUCCESS","response":"text","error":"unavailable"},
                    {"status":"SUCCESS","response":"text","authenticated":False}):
            with self.subTest(obj=obj):self.assertFalse(successful_usage(obj))
