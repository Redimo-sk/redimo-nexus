# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Check only the current OS user's own native Muse Code login. No model turn."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import meta_subscription as subscription
from meta_api_native import available
from meta_native import BINARY


if __name__ == "__main__":
    if os.getuid() == 0:
        raise SystemExit("Spusti pod vlastným používateľským účtom.")
    if not available():
        raise SystemExit("Pripnutá inštalácia Muse Code sa nepodarila overiť.")
    env = {k: os.environ[k] for k in ("HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME",
           "XDG_RUNTIME_DIR", "XDG_CACHE_HOME") if os.environ.get(k)}
    env.update(PATH="/usr/bin:/bin", LANG="C.UTF-8")
    with tempfile.TemporaryDirectory(dir="/dev/shm") as home:
        try:
            result = subprocess.run([str(BINARY), "usage", "--json"], cwd=home, env=env, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=12)
            report = json.loads(result.stdout) if result.returncode == 0 and len(result.stdout) <= 16000 else {}
        except (ValueError, OSError, subprocess.SubprocessError):
            report = {}
    version = isinstance(report, dict) and type(report.get("schemaVersion")) is int and report["schemaVersion"] == 1
    print(json.dumps({"recognized_schema": version, "api_key_billing": version and report.get("reason") == "api_key",
                      "paid_subscription_confirmed": subscription.paid_allowance(report)}))
