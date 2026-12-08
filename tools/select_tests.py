#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Targeted test selection: which tests a change needs, and why.

Owner rule (8. 12. 2026): approved parts that a change does not touch keep their earlier evidence; after a partial
change run only the tests of the touched parts and their direct dependencies. A full run needs a recorded reason.

The dependency map is derived from the tree itself: a test depends on every tracked file it names (repository path
or file name), and on the files named by the non-test helpers under tools/ that it names (two levels).
tools/test-map.json adds what cannot be read from the text:
  core     globs of the shared core; touching one requires the full run (reason recorded automatically)
  no_test  globs that need no test (documentation, licences)
  extra    {"glob": ["test path", ...]} edges the text does not show
  only     {"glob": ["test path", ...]} derived files (manifests, checksums): only these tests, not every test that
           names them
Globs use fnmatch on the repository path ("*" also crosses "/").

Exit: 0 selection done, 2 usage or git error, 3 a changed file is neither tested, nor core, nor no_test and no
--reason was given (the map must be extended or the gap explained; nothing is skipped silently).
"""
import argparse
import datetime
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys

TEST_GLOBS = ("tools/test-*.sh", "tools/test_*.py", "tools/test-*.ps1", "tools/check_*.py", "tools/check_*.cjs",
              "tools/check_*.sh", "console/tests/test_*.py", "core/tests/test_*.py", "db/tests/*",
              "deploy/*/test_*.sh", "deploy/*/test_*.py")
HELPER_SUFFIXES = (".py", ".sh", ".cjs", ".mjs", ".ps1")
MAP = "tools/test-map.json"


def git(root, *args):
    r = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"git {' '.join(args)}: rc {r.returncode}")
    return r.stdout


def match(path, globs):
    return [g for g in globs if fnmatch.fnmatchcase(path, g)]


def is_test(path):
    return bool(match(path, TEST_GLOBS))


def show(root, rev, path):
    r = subprocess.run(["git", "-C", root, "show", f"{rev}:{path}"], capture_output=True)
    return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else ""


def mentions(text, files, by_name):
    """Tracked files named in text by repository path or by file name (whole token)."""
    found = {f for f in files if f in text}
    for token in set(re.findall(r"[A-Za-z0-9_.@+-]+", text)):
        found.update(by_name.get(token, ()))
    return found


def dependency_map(root, rev):
    files = [f for f in git(root, "ls-tree", "-r", "--name-only", rev).splitlines() if f]
    by_name = {}
    for f in files:
        by_name.setdefault(f.rsplit("/", 1)[-1], set()).add(f)
    texts, deps = {}, {}

    def text(path):
        if path not in texts:
            texts[path] = show(root, rev, path)
        return texts[path]

    for t in (f for f in files if is_test(f)):
        direct = mentions(text(t), files, by_name) - {t}
        seen = set(direct)
        for h in [h for h in direct if h.startswith("tools/") and h.endswith(HELPER_SUFFIXES) and not is_test(h)]:
            seen |= mentions(text(h), files, by_name) - {h, t}
        deps[t] = seen | {t}
    return files, deps


def select(root, base, head, test_map):
    changed = sorted({f for f in git(root, "diff", "--name-only", "--no-renames", f"{base}...{head}").splitlines() if f})
    files, deps = dependency_map(root, head)
    core = test_map.get("core", [])
    no_test = test_map.get("no_test", [])
    extra = test_map.get("extra", {})
    only = test_map.get("only", {})
    tests, reasons, core_hits, unmapped = set(), {}, [], []
    for f in changed:
        derived = [ts for g, ts in only.items() if fnmatch.fnmatchcase(f, g)]
        if derived:
            hit = [t for ts in derived for t in ts if t in files]
        else:
            hit = sorted(t for t, d in deps.items() if f in d)
        for g, ts in extra.items():
            if fnmatch.fnmatchcase(f, g):
                hit += [t for t in ts if t in files]
        if match(f, core):
            core_hits.append(f)
        if hit:
            tests.update(hit)
            reasons[f] = sorted(set(hit))
        elif not match(f, core) and not match(f, no_test):
            unmapped.append(f)
    missing_core = [g for g in core if not any(fnmatch.fnmatchcase(f, g) for f in files)]
    return dict(changed=changed, tests=sorted(tests), reasons=reasons, full_required=bool(core_hits),
                core_hits=core_hits, unmapped=unmapped, missing_core_globs=missing_core)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    ap.add_argument("--base", required=True, help="last revision whose tests passed (approved evidence)")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--reason", help="why unmapped files need no test, or why a full run is wanted anyway")
    ap.add_argument("--full", action="store_true", help="ask for the full run; requires --reason")
    ap.add_argument("--record", help="append the decision as one JSON line to this file")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    root = os.path.abspath(a.root)
    if a.full and not a.reason:
        print("--full needs --reason", file=sys.stderr)
        return 2
    try:
        base = git(root, "rev-parse", "--verify", f"{a.base}^{{commit}}").strip()
        head = git(root, "rev-parse", "--verify", f"{a.head}^{{commit}}").strip()
        test_map = json.loads(show(root, head, MAP) or "{}")
        result = select(root, base, head, test_map)
    except SystemExit as e:
        print(str(e), file=sys.stderr)
        return 2
    if a.full:
        result["full_required"] = True
    me = open(os.path.abspath(__file__), "rb").read()
    record = dict(at=datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), base=base, head=head,
                  **result, requested_full=a.full, reason=a.reason,
                  selector_sha256=hashlib.sha256(me).hexdigest(),
                  map_sha256=hashlib.sha256(show(root, head, MAP).encode()).hexdigest())
    if a.record:
        with open(a.record, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    if a.json:
        print(json.dumps(record, ensure_ascii=False, sort_keys=True, indent=1))
    else:
        print(f"changed {len(result['changed'])} files, {base[:12]}..{head[:12]}")
        for f, ts in result["reasons"].items():
            print(f"  {f}: {', '.join(ts)}")
        if result["full_required"]:
            why = ", ".join(result["core_hits"]) or "requested"
            print(f"FULL RUN required ({why}); reason: {a.reason or 'shared core changed'}")
        else:
            print(f"targeted run: {len(result['tests'])} tests")
            for t in result["tests"]:
                print(f"  {t}")
        for f in result["unmapped"]:
            print(f"UNMAPPED {f}")
        for g in result["missing_core_globs"]:
            print(f"WARNING core glob matches nothing: {g}")
    if result["unmapped"] and not a.reason:
        print("unmapped files: extend tools/test-map.json or give --reason", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())