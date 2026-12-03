#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Cross-check of the audit chain: audit_append() in the database must produce the same hashes as the reference
algorithm of migration 0003 (Python, compact JSON, ensure_ascii=False). Synthetic values only.
Usage: audit_chain_cross.py SOCKET   (MariaDB client on PATH, root over the socket, schema nexus installed)"""
import datetime as dt
import hashlib
import json
import subprocess
import sys

COLS = ("occurred_at", "origin", "actor_ref", "identity_id", "action", "object_type", "object_id", "request_id",
        "result", "detail_json")


def reference_hash(prev, row):
    vals = [row[c] for c in COLS]
    vals[0] = vals[0].isoformat(timespec="milliseconds") + "Z"
    return hashlib.sha256((prev + json.dumps(vals, ensure_ascii=False, separators=(",", ":"))).encode("utf-8")).hexdigest()


def sql_literal(v):
    if v is None:
        return "NULL"
    if isinstance(v, int):
        return str(v)
    return "X'%s'" % v.encode("utf-8").hex()


def main(sock):
    def db(q):
        return subprocess.run(["mariadb", "--no-defaults", "--protocol=socket", "--socket=" + sock, "--batch", "--raw",
                               "--skip-column-names", "--default-character-set=utf8mb4", "nexus", "-e", q],
                              capture_output=True, text=True, encoding="utf-8", check=True).stdout

    tricky = [
        "plain", "", "quote \" backslash \\ slash /", "tab\tnewline\ncarriage\rbackspace\bformfeed\f",
        "ctrl \x01 \x1f del \x7f", "slovenčina ľščťžýáíé ÄÖÜ ß", "emoji 😀 and CJK 漢字", "line sep   para  ",
        "<script>&amp;</script>", "x" * 3000, "nul \x00 end \x0b\x0e\x1a", "literal \\u001A and \\\\u000B text",
        "".join(chr(c) for c in range(32)) + "\x7f\\\"/",
    ]
    base = db("SELECT COALESCE(MAX(id), 0), COALESCE((SELECT hash FROM audit_log ORDER BY id DESC LIMIT 1), REPEAT('0', 64)) "
              "FROM audit_log").split()
    rows = []
    for i, text in enumerate(tricky):
        detail = json.dumps({"k": text, "n": i}, ensure_ascii=False, separators=(",", ":"))
        rows.append(dict(origin=("console", "core", "import")[i % 3], actor_ref=text[:190] if i % 2 else None,
                         identity_id=(None, 0, 18446744073709551615, 7)[i % 4], action="test.%d" % i,
                         object_type=None if i % 3 == 0 else "fixture", object_id=text[:190],
                         request_id=None if i % 2 else "req-%d" % i, result=("ok", "denied", "error")[i % 3],
                         detail_json=detail if i % 4 else None))
    for r in rows:
        db("CALL audit_append(%s, '192.0.2.1')" % ", ".join(sql_literal(r[c]) for c in COLS[1:]))
    out = db("SELECT id, DATE_FORMAT(occurred_at, '%Y-%m-%d %H:%i:%s.%f'), prev_hash, hash FROM audit_log WHERE id > " + str(int(base[0])) + " ORDER BY id")
    stored = [line.split("\t") for line in out.splitlines()]
    assert len(stored) == len(rows), (len(stored), len(rows))
    prev, failures = base[1], 0
    for r, (rid, at, prev_hash, h) in zip(rows, stored):
        r = dict(r, occurred_at=dt.datetime.strptime(at, "%Y-%m-%d %H:%M:%S.%f"))
        want = reference_hash(prev, r)
        if prev_hash != prev or h != want:
            failures += 1
            print("MISMATCH id", rid, "action", r["action"])
        prev = h
    verdict = db("CALL audit_verify()").split("\t")
    print("rows", len(rows), "mismatches", failures, "audit_verify", verdict)
    db("UPDATE audit_log SET action = 'tampered' WHERE id = %s" % stored[3][0])
    tampered = db("CALL audit_verify()").split("\t")
    print("after tampering", tampered)
    ok = failures == 0 and verdict[1] == "1" and tampered[1] == "0" and tampered[2] == stored[3][0]
    print("RESULT AUDIT CHAIN", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
