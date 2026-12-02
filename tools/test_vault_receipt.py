# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Exercise only local publication of synthetic encrypted receipts; no upstream service."""
import importlib.util
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('owner', Path(__file__).resolve().parents[1] / 'foundation/vault-owner.py')
owner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(owner)


class ReceiptTests(unittest.TestCase):
    def test_partial_write_then_retry(self):
        def interrupted(_, out):
            out.write('{')
            raise OSError('interrupted write')
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            receipt = {'fingerprint': 'test A'}
            with patch.object(owner.json, 'dump', interrupted), self.assertRaises(OSError):
                owner.save_envelope(home, receipt)
            self.assertEqual(list(home.iterdir()), [])
            owner.save_envelope(home, receipt)
            owner.save_envelope(home, receipt)
            self.assertEqual(json.loads((home / 'nexus-envelope.json').read_bytes()), receipt)

    def test_different_recipients_do_not_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            candidates = [{'fingerprint': name} for name in ('A', 'B')]
            with ThreadPoolExecutor(2) as pool:
                results = [pool.submit(owner.save_envelope, home, item) for item in candidates]
            errors = [future.exception() for future in results]
            self.assertEqual(errors.count(None), 1)
            self.assertEqual(sum(isinstance(err, ValueError) for err in errors), 1)
            winner = candidates[errors.index(None)]
            self.assertEqual(json.loads((home / 'nexus-envelope.json').read_bytes()), winner)
            self.assertEqual(len(list(home.iterdir())), 1)


if __name__ == '__main__':
    unittest.main()
