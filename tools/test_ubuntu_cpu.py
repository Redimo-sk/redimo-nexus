# SPDX-License-Identifier: AGPL-3.0-only
"""Check the CPU contract used by both local and remote installers."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import ubuntu_cpu


def record(index, flags):
    return f"processor : {index}\nflags : {' '.join(sorted(flags))}\n"


class CpuCheck(unittest.TestCase):
    def test_exact_baseline(self):
        self.assertTrue(ubuntu_cpu.supports_vector_runtime("x86_64", record(0, ubuntu_cpu.REQUIRED)))

    def test_every_feature_on_every_cpu(self):
        for flag in ubuntu_cpu.REQUIRED:
            with self.subTest(flag=flag):
                first = record(0, ubuntu_cpu.REQUIRED)
                second = record(1, ubuntu_cpu.REQUIRED - {flag})
                self.assertFalse(ubuntu_cpu.supports_vector_runtime("x86_64", first + "\n" + second))

    def test_missing_evidence(self):
        for data in ("", "processor : 0\n", "processor : 0\nflags : \n"):
            with self.assertRaises(ValueError):
                ubuntu_cpu.supports_vector_runtime("x86_64", data)

    def test_installer_exit_codes(self):
        with patch.object(ubuntu_cpu.platform, "machine", return_value="x86_64"):
            for flags, result in [(ubuntu_cpu.REQUIRED, 0), ({"sse", "sse2"}, 42)]:
                with patch.object(Path, "read_text", return_value=record(0, flags)):
                    self.assertEqual(ubuntu_cpu.main(), result)
            with patch.object(Path, "read_text", side_effect=OSError):
                self.assertEqual(ubuntu_cpu.main(), 2)


if __name__ == "__main__":
    unittest.main()
