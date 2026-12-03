#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Check that a source tree is fit to be public.

Looks for patterns that point at a private installation: private network addresses, e-mail addresses,
home directories and drive letters, private keys and tokens, ticket references and words of a private
deny list. Documentation ranges (192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24, 2001:db8::/32) and
example domains (example.org, example.com, example.net, *.test) are allowed. The private deny list is
never part of the public tree: an installation passes it with --deny-file (one regular expression per
line, # starts a comment) so that its own host names, key names and people never leak.

A single line may be excused with a marker comment naming the rule and a reason, for example
    some code  # check-public: allow private-ip (loopback test)
The marker only excuses the named rule on that line.

Usage:
  check_public.py [--root DIR] [--deny-file FILE ...] [--git] [--json]
    --root   tree to check (default: the repository this file lives in)
    --git    check only files tracked by git and also the author and committer of every commit
Exit codes: 0 clean, 1 findings, 2 usage or read error.
"""
import argparse
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", "node_modules"}
BINARY_EXT = {".woff2", ".woff", ".ttf", ".otf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".zip", ".gz"}
MARKER = re.compile(r"check-public:\s*allow\s+([a-z0-9-]+(?:\s*,\s*[a-z0-9-]+)*)\s*\(([^)]{3,})\)")

IPV4 = re.compile(r"(?<![0-9.])((?:25[0-5]|2[0-4]\d|1?\d?\d)(?:\.(?:25[0-5]|2[0-4]\d|1?\d?\d)){3})(?![0-9]|\.[0-9])")
DOC_NETS = [ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24")]
ALLOWED_V4 = {"127.0.0.1", "0.0.0.0", "255.255.255.255"}
CGNAT = ipaddress.ip_network("100.64.0.0/10")  # check-public: allow private-ip (the rule itself)
IPV6_ULA = re.compile(r"(?i)\bf[cd][0-9a-f]{2}:[0-9a-f:]{2,}")
EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@([A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,})")
EMAIL_OK = re.compile(r"(?i)(^|\.)(example\.(org|com|net)|[a-z0-9-]+\.test|users\.noreply\.github\.com)$")
NOREPLY = re.compile(r"(?i)^no-?reply@")  # a role address that reaches nobody, e.g. a co-author trailer

RULES = [
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("token", re.compile(r"\b(ghp|gho|ghu|ghs|github_pat)_[A-Za-z0-9_]{20,}")),
    ("token", re.compile(r"\bsk-(ant|proj|live|test)?-?[A-Za-z0-9_\-]{20,}")),
    ("token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}")),
    ("token", re.compile(r"\bAKIA(?!IOSFODNN7EXAMPLE)[0-9A-Z]{16}\b")),
    ("token", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}")),
    ("token", re.compile(r"(?i)\b(password|passwd|secret|api[_-]?key|token)\s*[:=]\s*['\"][^'\"\s]{8,}['\"]")),
    ("home-path", re.compile(r"(?i)(/home/[a-z_][a-z0-9_-]*/|/Users/[A-Za-z][^/\s]*/|\b[A-Z]:\\(Users|work|dev)\\)")),
    ("ticket-ref", re.compile(r"(?i)\b(me|qms|lme|memory_entries|ecosystem_rules)\s*(id\s*)?#?\s*\d{3,}\b")),
    ("private-host", re.compile(r"(?i)\b[a-z0-9][a-z0-9-]*\.(lan|internal|intranet|corp|home\.arpa)\b")),
    ("private-ipv6", IPV6_ULA),
]


def private_ipv4(text):
    for m in IPV4.finditer(text):
        s = m.group(1)
        if s in ALLOWED_V4:
            continue
        ip = ipaddress.ip_address(s)
        if any(ip in n for n in DOC_NETS):
            continue
        if ip.is_private or ip in CGNAT or ip.is_link_local:
            yield s


def list_files(root, use_git):
    if use_git:
        out = subprocess.run(["git", "-C", root, "ls-files", "-z"], capture_output=True, check=True).stdout
        return sorted(p for p in out.decode("utf-8").split("\0") if p)
    files = []
    for d, dirs, names in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS)
        for n in names:
            files.append(os.path.relpath(os.path.join(d, n), root).replace(os.sep, "/"))
    return sorted(files)


def load_deny(paths):
    rules = []
    for p in paths:
        with open(p, encoding="utf-8") as f:
            for i, line in enumerate(f, 1):
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                try:
                    rules.append(("deny-list", re.compile(line, re.I), "%s:%d" % (os.path.basename(p), i)))
                except re.error as e:
                    raise SystemExit("deny list %s line %d is not a regular expression: %s" % (p, i, e))
    return rules


def excused(line, rule):
    m = MARKER.search(line)
    return bool(m) and rule in [r.strip() for r in m.group(1).split(",")]


def email_matches(text):
    # Anchor the existing expression to the local part of each address. Generated
    # source lines may contain megabytes of base64 without any at-sign.
    consumed = 0
    for at in re.finditer("@", text):
        start = at.start()
        if start <= consumed:
            continue
        while start > consumed and text[start - 1].isascii() and (
                text[start - 1].isalnum() or text[start - 1] in "._%+-"):
            start -= 1
        match = EMAIL.match(text, start)
        if match:
            consumed = match.end()
            yield match


def check_text(path, text, deny, findings, *, allow_markers=True, match_emails=EMAIL.finditer):
    for no, line in enumerate(text.splitlines(), 1):
        hits = []
        for ip in private_ipv4(line):
            hits.append(("private-ip", ip))
        for m in match_emails(line):
            if not EMAIL_OK.search(m.group(1)) and not NOREPLY.match(m.group(0)):
                hits.append(("email", m.group(0)))
        for rule, rx in RULES:
            m = rx.search(line)
            if m:
                hits.append((rule, m.group(0)))
        for rule, rx, where in deny:
            m = rx.search(line)
            if m:
                hits.append((rule, "pattern " + where))
        for rule, what in hits:
            if not allow_markers or not excused(line, rule):
                # the matched text of a deny-list rule is not repeated, so the report itself never leaks it
                shown = what if rule == "deny-list" else (what[:6] + "…" if rule in ("token", "private-key") else what)
                findings.append({"file": path, "line": no, "rule": rule, "match": shown})


def check_git(root, deny, findings):
    out = subprocess.run(["git", "-C", root, "log", "--all", "--format=%H%x00%an%x00%ae%x00%cn%x00%ce%x00%B%x01"],
                         capture_output=True, check=True).stdout.decode("utf-8", "replace")
    for rec in out.split("\x01"):
        rec = rec.strip("\n")
        if not rec:
            continue
        sha, an, ae, cn, ce, body = (rec.split("\x00") + [""] * 6)[:6]
        for who, mail in (("author", ae), ("committer", ce)):
            if not EMAIL_OK.search(mail.split("@")[-1]):
                findings.append({"file": "commit " + sha[:12], "line": 0, "rule": "commit-identity", "match": who + " e-mail is not a noreply address"})
        check_text("commit " + sha[:12], "\n".join((an, cn, body)), deny, findings)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=os.path.dirname(HERE))
    ap.add_argument("--deny-file", action="append", default=[])
    ap.add_argument("--git", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        deny = load_deny(a.deny_file)
        files = list_files(a.root, a.git)
    except (OSError, subprocess.CalledProcessError) as e:
        print("check_public: cannot read the tree: %s" % e, file=sys.stderr)
        return 2
    findings = []
    checked = 0
    for rel in files:
        full = os.path.join(a.root, rel)
        if os.path.islink(full) or not os.path.isfile(full):
            if rel.lower().endswith(".exe"):
                findings.append({"file": rel, "line": 0, "rule": "unreviewed-executable",
                                 "match": "Expected a regular executable file"})
            continue
        try:
            with open(full, "rb") as f:
                prefix = f.read(2)
                executable = prefix == b"MZ" or rel.lower().endswith(".exe")
                if not executable and os.path.splitext(rel)[1].lower() in BINARY_EXT:
                    continue
                data = prefix + f.read()
        except OSError as e:
            print("check_public: cannot read %s: %s" % (rel, e), file=sys.stderr)
            return 2
        if executable:
            inventory = Path(HERE, "public-foundation-files.txt").read_text(encoding="ascii").splitlines()
            name = "NexusSshAskpass.exe"
            if (rel != "foundation/" + name or prefix != b"MZ" or
                    name + " " + hashlib.sha256(data).hexdigest() not in inventory):
                findings.append({"file": rel, "line": 0, "rule": "unreviewed-executable",
                                 "match": "Unexpected executable path or digest"})
            checked += 1
            continue
        if b"\0" in data[:4096]:
            continue
        text = data.decode("utf-8", "replace")
        checked += 1
        check_text(rel, text, deny, findings)
    if a.git:
        try:
            check_git(a.root, deny, findings)
        except subprocess.CalledProcessError as e:
            print("check_public: git log failed: %s" % e, file=sys.stderr)
            return 2
    if a.json:
        print(json.dumps({"checked_files": checked, "findings": findings}, ensure_ascii=False, indent=1))
    else:
        for f in findings:
            print("%s:%d: %s: %s" % (f["file"], f["line"], f["rule"], f["match"]))
        print("check_public: %d files checked, %d findings" % (checked, len(findings)))
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
