#!/usr/bin/python3 -IB
"""Pre-login check for the installed release only. No account access or provider turn."""
import json
import subprocess
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"foundation"))
import codex_adapter
ok=False
if codex_adapter.available():
    try:
        p=subprocess.run([codex_adapter.BINARY,"--version"],env={"PATH":"/usr/bin:/bin","LANG":"C","HOME":"/nonexistent","CODEX_HOME":"/nonexistent"},cwd="/",stdin=subprocess.DEVNULL,capture_output=True,timeout=8)
        ok=p.returncode==0 and p.stdout.strip()==b"codex-cli 0.173.0"
    except (OSError,subprocess.TimeoutExpired):
        pass
print(json.dumps({"provider":"codex","prepared":ok,"connected":"not_checked","reply":"not_checked","model_calls":0}))
raise SystemExit(0 if ok else 1)
