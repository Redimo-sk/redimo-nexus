#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Self-test of tools/select_tests.py on a throw-away git repository (no network, no database)."""
import json
import os
import subprocess
import sys
import tempfile

SEL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "select_tests.py")
fails = []


def sh(root, *a):
    subprocess.run(["git", "-C", root, *a], check=True, capture_output=True)


def write(root, path, text):
    os.makedirs(os.path.join(root, os.path.dirname(path)), exist_ok=True)
    with open(os.path.join(root, path), "w", encoding="utf-8") as fh:
        fh.write(text)


def commit(root, files):
    for p, t in files.items():
        write(root, p, t)
    sh(root, "add", "-A")
    sh(root, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "x")
    return subprocess.run(["git", "-C", root, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()


def run(root, base, *extra):
    rec = os.path.join(root, "..", "rec.jsonl")
    r = subprocess.run([sys.executable, "-I", "-B", SEL, "--root", root, "--base", base, "--json", "--record", rec, *extra],
                       capture_output=True, text=True)
    out = json.loads(r.stdout) if r.stdout.strip().startswith("{") else {}
    return r.returncode, out


def check(name, ok):
    print(("OK   " if ok else "ZLE  ") + name, flush=True)
    if not ok:
        fails.append(name)


tmp = tempfile.mkdtemp()
root = os.path.join(tmp, "repo")
os.makedirs(root)
sh(root, "init", "-q")
base = commit(root, {
    "tools/test-map.json": json.dumps({"core": ["foundation/core.sql"], "no_test": ["docs/*"],
                                       "only": {"foundation/SHA256SUMS": ["tools/check_distribution.py"]}}),
    "tools/test-a.sh": "mariadb < foundation/a.sql\n",
    "tools/test_b.py": "import helper  # uses helper.py; also reads SHA256SUMS\n",
    "tools/helper.py": "PATH = 'b.py'\n",
    "tools/check_distribution.py": "# reads SHA256SUMS\n",
    "foundation/a.sql": "SELECT 1;\n", "foundation/b.py": "x = 1\n", "foundation/core.sql": "--\n",
    "foundation/SHA256SUMS": "0\n", "foundation/c.txt": "c\n", "docs/x.md": "doc\n",
})
head = commit(root, {"foundation/a.sql": "SELECT 2;\n"})
rc, o = run(root, base)
check("touched file -> only its test", rc == 0 and o.get("tests") == ["tools/test-a.sh"] and not o.get("full_required"))
b2 = head
head = commit(root, {"foundation/b.py": "x = 2\n"})
rc, o = run(root, b2)
check("dependency through a helper", rc == 0 and o.get("tests") == ["tools/test_b.py"])
b3 = head
head = commit(root, {"docs/x.md": "doc 2\n"})
rc, o = run(root, b3)
check("documentation only -> no test", rc == 0 and o.get("tests") == [] and not o.get("unmapped"))
b4 = head
head = commit(root, {"foundation/core.sql": "-- 2\n"})
rc, o = run(root, b4)
check("shared core -> full run with the reason", rc == 0 and o.get("full_required") and o.get("core_hits") == ["foundation/core.sql"])
b5 = head
head = commit(root, {"foundation/c.txt": "c2\n"})
rc, o = run(root, b5)
check("unmapped file -> rc 3", rc == 3 and o.get("unmapped") == ["foundation/c.txt"])
rc, o = run(root, b5, "--reason", "c.txt is an inert sample")
check("unmapped file with a reason -> rc 0, reason recorded", rc == 0 and o.get("reason") == "c.txt is an inert sample")
b6 = head
head = commit(root, {"foundation/SHA256SUMS": "1\n", "foundation/a.sql": "SELECT 3;\n"})
rc, o = run(root, b6)
check("derived checksum file -> only its listed test", rc == 0 and o.get("tests") == ["tools/check_distribution.py", "tools/test-a.sh"])
rc, o = run(root, b6, "--full")
check("--full without a reason -> rc 2", rc == 2)
rc, o = run(root, b6, "--full", "--reason", "owner asked")
check("--full with a reason -> recorded", rc == 0 and o.get("full_required") and o.get("requested_full"))
b7 = head
head = commit(root, {"tools/test-a.sh": "mariadb < foundation/a.sql # v2\n"})
rc, o = run(root, b7)
check("changed test runs itself", rc == 0 and o.get("tests") == ["tools/test-a.sh"])
lines = open(os.path.join(tmp, "rec.jsonl"), encoding="utf-8").read().splitlines()
check("every decision is recorded", len(lines) == 9 and all("selector_sha256" in json.loads(x) for x in lines))
print(f"RESULT {'PASS' if not fails else 'FAIL'} failed={len(fails)}")
sys.exit(1 if fails else 0)