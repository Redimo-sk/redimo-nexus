#!/usr/bin/env python3
"""PROOF: every MANAGER_FILES pin in foundation/terminal_access.py equals the sha256 of the file in the same tree.
Usage: check_manager_pins.py <git-dir> <commit>   (reads blobs with git show, writes nothing)"""
import ast, hashlib, subprocess, sys
repo, rev = sys.argv[1], sys.argv[2]
show = lambda p: subprocess.run(["git", "-C", repo, "show", f"{rev}:{p}"], check=True, capture_output=True).stdout
src = show("foundation/terminal_access.py").decode()
pins = None
for node in ast.parse(src).body:
    if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "MANAGER_FILES" for t in node.targets):
        pins = ast.literal_eval(node.value)
assert pins, "MANAGER_FILES not found"
bad = 0
for name, want in pins.items():
    got = hashlib.sha256(show(f"foundation/{name}")).hexdigest()
    ok = got == want; bad += not ok
    print(("OK  " if ok else "BAD ") + f"{name} pin {want[:12]} file {got[:12]}")
print(f"PINS {rev[:8]} {len(pins) - bad}/{len(pins)} {'PASS' if not bad else 'FAIL'}")
sys.exit(1 if bad else 0)
