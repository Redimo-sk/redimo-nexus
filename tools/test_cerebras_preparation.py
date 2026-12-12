# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Verify the normal Cerebras preparation path using an isolated SDK fixture."""
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import cerebras_sdk
import provider_bootstrap


class Preparation:
    installed = False

    def packaged(self, name):
        assert name == "cerebras"
        return True

    def request_install(self, name):
        assert name == "cerebras"
        self.installed = True
        return "available"


with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    sdk = root / "cerebras" / "cloud" / "sdk.py"
    sdk.parent.mkdir(parents=True)
    sdk.write_text("raise ImportError('synthetic native dependency missing')\n", encoding="utf-8")
    backend = Preparation()
    with patch.object(cerebras_sdk, "ROOT", root), patch.object(
            cerebras_sdk, "available", side_effect=lambda: backend.installed):
        assert provider_bootstrap.component("cerebras", False, (), backend=backend) == "not_prepared"
        assert not backend.installed
        assert provider_bootstrap.component("cerebras", True, (), backend=backend) == "failed"
        assert backend.installed
        sdk.write_text(
            "import os\n"
            "assert not os.getenv('CEREBRAS_API_KEY')\n"
            "class Cerebras:\n"
            "    def __init__(self): raise AssertionError('client must not be constructed')\n"
            "class DefaultHttpxClient:\n"
            "    def __init__(self): raise AssertionError('transport must not be constructed')\n",
            encoding="utf-8",
        )
        with patch.dict("os.environ", {"CEREBRAS_API_KEY": "synthetic-only"}):
            assert provider_bootstrap.component("cerebras", False, (), backend=backend) == "verified"
    assert not list(root.rglob("__pycache__"))

print("PASS Cerebras preparation: no installation on check, unusable SDK fails, usable SDK verifies offline")
