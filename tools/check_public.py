#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Check that a source tree is fit to be public.

Looks for patterns that point at a private installation: private network addresses, e-mail addresses,
home directories and drive letters, private keys and tokens, ticket references, private host names,
tokens of an anonymizing gateway and words of a private deny list. Documentation ranges (192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24,
2001:db8::/32) and example domains (example.org, example.com, example.net, *.test) are allowed. The
private deny list is never part of the public tree: an installation passes it with --deny-file (one
regular expression per line, # starts a comment) so that its own host names, key names and people
never leak.

What is read:
  - every text line, and inside it every base64 run of 48 characters or more, decoded;
  - the printable strings of media, fonts and other binary files (metadata such as EXIF, XMP or ID3);
  - with --git, the author, committer and message of every commit;
  - with --history, every file version reachable from any ref, including deleted files.
Symbolic links, executables other than the one reviewed Windows helper, archives and NUL bytes in a
text file are findings by themselves. Every media, font or other binary file must be listed with its
exact path and SHA-256 in tools/public-binaries.txt; an unlisted binary, a changed one and a listed one
that no longer exists are findings. With --history this holds for every older version as well.

Only the rule private-ip can be excused, and only on a reviewed line. The line carries a marker comment
"check-public" + ": allow private-ip (reason)" and the SHA-256 of the whole stripped line is listed in
tools/check-public-allow.txt. A marker for any other rule, a marker on a line that is not listed and a
listed line that no longer exists are findings. Any change of an excused line therefore needs a new
review of the list, and a release pins the digest of that list (--pin) outside the public tree.

A file that cannot carry a marker (a pinned unit of the foundation) can have one exact exception for a
deny-list finding: a line "file <sha256 of the whole file> <path>:<line> deny-list (reason)" in the same
list. It excuses that rule on that line of that exact file version and nothing else; any change of the
file, another line or another path is a finding again, and an exception that excuses nothing is stale.

A release is published as one new commit without the development history (a commit of the reviewed
tree), so that nothing ever deleted during development becomes public. --release runs in the
repository that is going to be published and reads every version reachable there.

Usage:
  check_public.py [--root DIR] [--deny-file FILE ...] [--git] [--history] [--json]
  check_public.py --release --deny-file FILE --pin FILE [--root DIR]
    --root     tree to check (default: the repository this file lives in)
    --git      check only files tracked by git and also the author, committer and message of every commit
    --history  also check every file version in the history of all refs (implies --git)
    --release  release review: requires --deny-file and --pin, implies --history
    --pin      file with the reviewed digests ("inventory <sha256>", "allow <sha256>" and "binaries <sha256>"),
               kept outside the tree
    --print-pin  print the digests a release owner reviews and pins
Exit codes: 0 clean, 1 findings, 2 usage or read error.
"""
import argparse
import base64
import binascii
import hashlib
import io
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", "node_modules"}
# Media and fonts: no lines, but their printable strings (metadata) are scanned.
BINARY_EXT = {".woff2", ".woff", ".ttf", ".otf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico",
              ".mp3", ".wav", ".ogg", ".flac"}
# Containers whose content cannot be read without unpacking: never part of the public tree.
CONTAINER_EXT = {".zip", ".gz", ".tgz", ".tar", ".7z", ".rar", ".jar", ".xz", ".bz2", ".zst", ".pdf",
                 ".docx", ".xlsx", ".pptx", ".odt", ".ods"}
ALLOW_FILE = os.path.join(HERE, "check-public-allow.txt")
INVENTORY_FILE = os.path.join(HERE, "public-foundation-files.txt")
PIN_FILES = (("inventory", "tools/public-foundation-files.txt"), ("allow", "tools/check-public-allow.txt"),
             ("binaries", "tools/public-binaries.txt"))
REVIEWED_EXE = "foundation/NexusSshAskpass.exe"

MARKER_ANY = re.compile(r"check-public:\s*allow\b")
MARKER_OK = re.compile(r"check-public:\s*allow\s+private-ip\s*\([^)]{3,}\)")
EXCUSABLE = "private-ip"
EXACT_RULES = {"deny-list"}
EXACT_LINE = re.compile(r"file ([0-9a-f]{64}) (\S+):([1-9]\d*) (\S+) \(([^)]{3,})\)")
EXEC_MAGIC = (b"\x7fELF", b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf", b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe",
              b"\xca\xfe\xba\xbe", b"\x00asm", b"dex\n")
B64 = re.compile(r"[A-Za-z0-9+/]{48,}={0,2}")
STRINGS = re.compile(rb"[\x20-\x7e]{6,}")

IPV4 = re.compile(r"(?<![0-9.])((?:25[0-5]|2[0-4]\d|1?\d?\d)(?:\.(?:25[0-5]|2[0-4]\d|1?\d?\d)){3})(?![0-9]|\.[0-9])")
DOC_NETS = [ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24")]
ALLOWED_V4 = {"127.0.0.1", "0.0.0.0", "255.255.255.255"}
CGNAT = ipaddress.ip_network("100.64.0.0/10")  # check-public: allow private-ip (the rule itself)
IPV6_ULA = re.compile(r"(?i)\bf[cd][0-9a-f]{2}:[0-9a-f:]{2,}")
EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@([A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,})")
EMAIL_IN_BINARY = re.compile(r"[A-Za-z0-9._%+\-]{2,}@([A-Za-z0-9\-]{2,}(?:\.[A-Za-z0-9\-]{2,})*\.[a-z]{2,})")
EMAIL_OK =re.compile(r"(?i)(^|\.)(example\.(org|com|net)|[a-z0-9-]+\.test|users\.noreply\.github\.com)$")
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
    ("private-host", re.compile(r"(?i)\b[a-z0-9][a-z0-9-]*\.(lan|internal|intranet|corp|home\.arpa|local|localdomain|ts\.net)\b")),
    ("private-ipv6", IPV6_ULA),
    # An anonymizing gateway replaces a protected value with a numbered placeholder ("<word> <N>") or a typed
    # label ("[<kind>]"). Such a token in the tree means that anonymized text was copied back; the original value
    # is unknown, so the line has to be rewritten from its source. It is never excusable.
    ("anonymization-token", re.compile(r"(?<![\w-])(?:Zamestnanec|Účet|Osoba|Firma) \d{1,6}(?![\w-])")),
    ("anonymization-token", re.compile(r"\[(?:rodné číslo|IBAN|platobná karta|e-mail|telefón|IČO/DIČ|IP adresa|MAC"
                                       r"|cesta|port|zariadenie|suma|klient|osobny-udaj)\]")),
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


def line_digest(line):
    return hashlib.sha256(line.strip().encode("utf-8")).hexdigest()


def load_allow(path=ALLOW_FILE):
    """Reviewed lines whose private-ip finding is excused: {sha256 of the stripped line: path it was reviewed in}.
    A path written as "history:<path>" marks a line that exists only in older versions."""
    allow = {}
    if not os.path.exists(path):
        return allow
    with open(path, encoding="utf-8") as f:
        for i, line in enumerate(f, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            fields = line.split(None, 1)
            if fields[0] == "file":
                continue  # exact exceptions, see load_exact
            if not re.fullmatch(r"[0-9a-f]{64}", fields[0]) or fields[0] in allow:
                raise SystemExit("allow list %s line %d: expected '<sha256> <path>' once per line" % (path, i))
            allow[fields[0]] = fields[1] if len(fields) > 1 else ""
    return allow


def parse_exact(text, where="tools/check-public-allow.txt"):
    """Exact exceptions of an allow list: {(path, line, rule): sha256 of the whole file}. Only rules in EXACT_RULES."""
    exact = {}
    for i, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line.startswith("file "):
            continue
        m = EXACT_LINE.fullmatch(line)
        key = m and (m.group(2), int(m.group(3)), m.group(4))
        if not m or m.group(4) not in EXACT_RULES or key in exact:
            raise ValueError("allow list %s line %d: expected 'file <sha256> <path>:<line> deny-list (reason)' "
                             "once per line" % (where, i))
        exact[key] = m.group(1)
    return exact


def load_exact(path=ALLOW_FILE):
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return parse_exact(f.read(), path)


ALLOW = None
EXACT = None


def default_allow():
    global ALLOW
    if ALLOW is None:
        ALLOW = load_allow()
    return ALLOW


def default_exact():
    global EXACT
    if EXACT is None:
        EXACT = load_exact()
    return EXACT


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


def report(findings, path, no, rule, what):
    # the matched text of a deny-list rule is not repeated, so the report itself never leaks it
    shown = what if rule == "deny-list" else (what[:6] + "…" if rule in ("token", "private-key") else what)
    findings.append({"file": path, "line": no, "rule": rule, "match": shown})


def line_hits(line, deny, strings=False):
    """strings: the line is a printable run cut out of binary data, where short look-alikes of an
    address (one letter, "@", two letters, ".", two letters, cut out of audio frames) are noise; there an address needs a local part and
    labels of two characters or more and a lower-case top-level domain."""
    hits = []
    for ip in private_ipv4(line):
        hits.append(("private-ip", ip))
    for m in (EMAIL_IN_BINARY if strings else EMAIL).finditer(line):
        if not EMAIL_OK.search(m.group(1)) and not NOREPLY.match(m.group(0)):
            hits.append(("email", m.group(0)))
    for rule, rx in RULES:
        m = rx.search(line)
        if m:
            hits.append((rule, m.group(0)))
    for rule, rx, where in deny:
        if rx.search(line):
            hits.append((rule, "pattern " + where))
    return hits


def decoded_runs(line):
    """Base64 runs of a line, decoded. Text comes back as text; anything else as its printable strings."""
    for m in B64.finditer(line):
        run = m.group(0)
        try:
            data = base64.b64decode(run + "=" * (-len(run) % 4), validate=True)
        except (binascii.Error, ValueError):
            continue
        try:
            text = data.decode("utf-8")
            if "\0" not in text:
                yield text, False
                continue
        except UnicodeDecodeError:
            pass
        yield "\n".join(s.decode("ascii") for s in STRINGS.findall(data)), True


def check_text(path, text, deny, findings, allow=None, used=None, decode=True, exact=None, eused=None, file_sha=None):
    allow = default_allow() if allow is None else allow
    exact = default_exact() if exact is None else exact
    for no, line in enumerate(text.splitlines(), 1):
        excused = False
        if MARKER_ANY.search(line):
            digest = line_digest(line)
            if not MARKER_OK.search(line):
                report(findings, path, no, "allow-marker", "a marker may only excuse private-ip")
            elif digest not in allow:
                report(findings, path, no, "allow-marker", "line not reviewed in tools/check-public-allow.txt")
            else:
                excused = True
                if used is not None:
                    used.add(digest)
        for rule, what in line_hits(line, deny):
            key = (path, no, rule)
            if file_sha is not None and exact.get(key) == file_sha:
                if eused is not None:
                    eused.add(key)
                continue
            if not (excused and rule == EXCUSABLE):
                report(findings, path, no, rule, what)
        if decode:
            for inner, strings in decoded_runs(line):
                for rule, what in sorted(set(h for l in inner.splitlines() for h in line_hits(l, deny, strings))):
                    report(findings, path, no, rule, "in base64: " + what if rule != "deny-list" else what)


def check_binary(path, data, deny, findings):
    """Printable strings of a binary file: metadata, embedded comments, paths."""
    text = "\n".join(s.decode("ascii") for s in STRINGS.findall(data))
    for rule, what in sorted(set(h for l in text.splitlines() for h in line_hits(l, deny, strings=True))):
        report(findings, path, 0, rule, "in binary strings: " + what if rule != "deny-list" else what)


def reviewed_executable(rel, data):
    if rel != REVIEWED_EXE or not data.startswith(b"MZ"):
        return False
    try:
        inventory = Path(INVENTORY_FILE).read_text(encoding="ascii").splitlines()
    except OSError:
        return False
    return os.path.basename(rel) + " " + hashlib.sha256(data).hexdigest() in inventory


def load_binaries(path):
    """Reviewed binary files: {(path, sha256)}. Lines "<sha256> <path>", # starts a comment."""
    listed = set()
    if not os.path.exists(path):
        return listed
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            fields = line.split(None, 1)
            if len(fields) != 2 or not re.fullmatch(r"[0-9a-f]{64}", fields[0]) or (fields[1], fields[0]) in listed:
                raise ValueError("invalid line in the list of reviewed binaries: " + line[:80])
            listed.add((fields[1], fields[0]))
    return listed


def reviewed_binary(rel, data, findings, binaries, bused):
    key = (rel, hashlib.sha256(data).hexdigest())
    if key in binaries:
        if bused is not None:
            bused.add(key)
        return
    report(findings, rel, 0, "unreviewed-binary", "binary file not listed with this path and SHA-256 in tools/public-binaries.txt")


def check_blob(rel, data, deny, findings, used=None, binaries=frozenset(), bused=None, eused=None):
    """One file version. Returns True when it was read."""
    ext = os.path.splitext(rel)[1].lower()
    if data.startswith(b"MZ") or ext == ".exe" or any(data.startswith(m) for m in EXEC_MAGIC):
        if not reviewed_executable(rel, data):
            report(findings, rel, 0, "unreviewed-executable", "only the reviewed Windows helper may be an executable")
        return True
    if ext in CONTAINER_EXT:
        report(findings, rel, 0, "container", "archives and documents with packed content are not reviewable")
        return True
    if ext in BINARY_EXT:
        reviewed_binary(rel, data, findings, binaries, bused)
        check_binary(rel, data, deny, findings)
        return True
    if b"\0" in data:
        report(findings, rel, 0, "binary-in-text", "NUL byte in a text file")
        check_binary(rel, data, deny, findings)
        return True
    check_text(rel, data.decode("utf-8", "replace"), deny, findings, used=used, eused=eused,
               file_sha=hashlib.sha256(data).hexdigest())
    return True


def list_files(root, use_git):
    """[(path, is_symlink)]"""
    if use_git:
        out = subprocess.run(["git", "-C", root, "ls-files", "-s", "-z"], capture_output=True, check=True).stdout
        files = []
        for rec in out.decode("utf-8").split("\0"):
            if not rec:
                continue
            meta, path = rec.split("\t", 1)
            files.append((path, meta.split()[0] == "120000"))
        return sorted(files)
    files = []
    for d, dirs, names in os.walk(root):
        for x in list(dirs):
            if os.path.islink(os.path.join(d, x)):
                files.append((os.path.relpath(os.path.join(d, x), root).replace(os.sep, "/"), True))
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS and not os.path.islink(os.path.join(d, x)))
        for n in names:
            full = os.path.join(d, n)
            files.append((os.path.relpath(full, root).replace(os.sep, "/"), os.path.islink(full)))
    return sorted(files)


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
        check_text("commit " + sha[:12], "\n".join((an, cn, body)), deny, findings, allow={}, exact={})


def check_history(root, deny, findings, skip=(), binaries=frozenset()):
    """Every blob reachable from any ref, deleted files included. Returns how many were read."""
    objs = subprocess.run(["git", "-C", root, "rev-list", "--objects", "--all"], capture_output=True, check=True).stdout
    blobs = {}
    for line in objs.decode("utf-8", "replace").splitlines():
        sha, _, path = line.partition(" ")
        if path and sha not in skip and sha not in blobs:
            blobs[sha] = path
    if not blobs:
        return 0
    kinds = subprocess.run(["git", "-C", root, "cat-file", "--batch-check=%(objectname) %(objecttype)"],
                           input="\n".join(blobs).encode(), capture_output=True, check=True).stdout.decode().split("\n")
    wanted = [l.split()[0] for l in kinds if l.endswith(" blob")]
    # communicate() feeds and drains at the same time; writing all names first would deadlock on full pipes
    out = io.BytesIO(subprocess.run(["git", "-C", root, "cat-file", "--batch"], input="\n".join(wanted).encode() + b"\n",
                                    capture_output=True, check=True).stdout)
    n = 0
    for sha in wanted:
        header = out.readline().split()
        size = int(header[2])
        data = out.read(size)
        out.read(1)
        sub = []
        check_blob(blobs[sha], data, deny, sub, binaries=binaries)
        for f in sub:
            f["file"] = "history %s %s" % (sha[:12], f["file"])
            findings.append(f)
        n += 1
    return n


def tree_blob_ids(root):
    out = subprocess.run(["git", "-C", root, "ls-files", "-s", "-z"], capture_output=True, check=True).stdout
    return {rec.split()[1] for rec in out.decode("utf-8").split("\0") if rec}


def pin_digests(root):
    out = {}
    for key, rel in PIN_FILES:
        with open(os.path.join(root, rel), "rb") as f:
            out[key] = hashlib.sha256(f.read()).hexdigest()
    return out


def read_pin(path):
    pin = {}
    with open(path, encoding="ascii") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            key, value = line.split()
            if key not in dict(PIN_FILES) or not re.fullmatch(r"[0-9a-f]{64}", value) or key in pin:
                raise ValueError("invalid release pin line: " + line)
            pin[key] = value
    if set(pin) != set(dict(PIN_FILES)):
        raise ValueError("the release pin needs 'inventory', 'allow' and 'binaries'")
    return pin


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=os.path.dirname(HERE))
    ap.add_argument("--deny-file", action="append", default=[])
    ap.add_argument("--git", action="store_true")
    ap.add_argument("--history", action="store_true")
    ap.add_argument("--release", action="store_true")
    ap.add_argument("--pin")
    ap.add_argument("--print-pin", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if a.print_pin:
        for k, v in pin_digests(a.root).items():
            print(k, v)
        return 0
    if a.release:
        if not a.deny_file or not a.pin:
            print("check_public: --release needs --deny-file and --pin", file=sys.stderr)
            return 2
        a.history = True
    if a.history:
        a.git = True
    global ALLOW, EXACT
    try:
        deny = load_deny(a.deny_file)
        ALLOW = load_allow(os.path.join(a.root, "tools", "check-public-allow.txt"))
        EXACT = load_exact(os.path.join(a.root, "tools", "check-public-allow.txt"))
        binaries = load_binaries(os.path.join(a.root, "tools", "public-binaries.txt"))
        files = list_files(a.root, a.git)
    except (OSError, ValueError, subprocess.CalledProcessError) as e:
        print("check_public: cannot read the tree: %s" % e, file=sys.stderr)
        return 2
    findings = []
    if a.pin:
        try:
            pin, actual = read_pin(a.pin), pin_digests(a.root)
        except (OSError, ValueError) as e:
            print("check_public: cannot read the release pin: %s" % e, file=sys.stderr)
            return 2
        for key, _ in PIN_FILES:
            if pin[key] != actual[key]:
                findings.append({"file": "release pin", "line": 0, "rule": "release-pin",
                                 "match": "%s differs from the reviewed digest" % key})
    checked = 0
    used = set()
    bused = set()
    eused = set()
    for rel, is_link in files:
        full = os.path.join(a.root, rel)
        if is_link or os.path.islink(full):
            report(findings, rel, 0, "symlink", "symbolic links are not part of the public tree")
            continue
        if not os.path.isfile(full):
            continue
        try:
            with open(full, "rb") as f:
                data = f.read()
        except OSError as e:
            print("check_public: cannot read %s: %s" % (rel, e), file=sys.stderr)
            return 2
        check_blob(rel, data, deny, findings, used, binaries, bused, eused)
        checked += 1
    for rel, sha in sorted(binaries - bused):
        findings.append({"file": "tools/public-binaries.txt", "line": 0, "rule": "binaries-stale",
                         "match": "listed binary not present: %s %s" % (sha[:12], rel)})
    for digest, where in sorted(ALLOW.items()):
        # "history:" entries were reviewed in older versions only and are checked by --history
        if digest not in used and not where.startswith("history:"):
            findings.append({"file": "tools/check-public-allow.txt", "line": 0, "rule": "allow-stale",
                             "match": "reviewed line no longer present: %s %s" % (digest[:12], where)})
    for (rel, no, rule), sha in sorted(EXACT.items()):
        if (rel, no, rule) not in eused:
            findings.append({"file": "tools/check-public-allow.txt", "line": 0, "rule": "allow-stale",
                             "match": "exact exception excuses nothing: %s %s:%d %s" % (sha[:12], rel, no, rule)})
    history = 0
    if a.git:
        try:
            check_git(a.root, deny, findings)
            if a.history:
                history = check_history(a.root, deny, findings, skip=tree_blob_ids(a.root), binaries=binaries)
        except subprocess.CalledProcessError as e:
            print("check_public: git failed: %s" % e, file=sys.stderr)
            return 2
    if a.json:
        print(json.dumps({"checked_files": checked, "history_versions": history, "findings": findings},
                         ensure_ascii=False, indent=1))
    else:
        for f in findings:
            print("%s:%d: %s: %s" % (f["file"], f["line"], f["rule"], f["match"]))
        print("check_public: %d files checked, %d older versions checked, %d findings" % (checked, history, len(findings)))
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
