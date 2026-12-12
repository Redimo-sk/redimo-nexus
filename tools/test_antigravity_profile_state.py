# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
import sys
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"foundation"))
from antigravity_profile_worker import pinned_version_runs, successful_usage

class ProfileState(unittest.TestCase):
    def test_published_success(self):
        self.assertTrue(successful_usage({"status":"SUCCESS","response":"synthetic quota result"}))
    def test_unknown_and_negative_shapes(self):
        for obj in ({},None,[],{"quota":{}},{"status":"RUNNING","response":"text"},
                    {"status":"WAITING","response":"text"},{"status":"SUCCESS","response":" "},
                    {"status":"ERROR","response":"text"},{"status":"SUCCESS","response":"text","error":"unavailable"},
                    {"status":"SUCCESS","response":"text","authenticated":False}):
            with self.subTest(obj=obj):self.assertFalse(successful_usage(obj))

    @patch.object(Path,"read_bytes",return_value=b'{"version":"1.5.26"}')
    @patch("antigravity_profile_worker.sp.run")
    def test_pinned_version_requires_success_and_exact_output(self, run, _pin):
        for code, output, ready in ((0,b"1.5.26\n",True),(0,b"1.5.25",False),
                                    (-4,b"",False),(1,b"1.5.26\n",False)):
            with self.subTest(code=code,output=output):
                run.return_value=CompletedProcess([],code,stdout=output)
                self.assertIs(pinned_version_runs(),ready)
        self.assertEqual(run.call_args.args[0],["/vendor/agy","--version"])
        self.assertEqual(run.call_args.kwargs["timeout"],25)
