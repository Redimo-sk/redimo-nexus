#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
"""Assemble the clean installer's register from the project's migration sources."""
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCES = (
    "db/migrations/0001_m1_register.sql",
    "db/reference/0001_trust_level.sql",
    "db/migrations/0003_audit_log.sql",
)
BASELINE = "foundation-mariadb.sql"
HEADER = b"-- Clean installation baseline; adapted from redimo-nexus 292eea6343fe3e0290c82f70f95cc74a446d4d41\n"


def replace_once(data, original, replacement):
    if data.count(original) != 1:
        raise ValueError("The M1 migration changed. Review the clean installation policy.")
    return data.replace(original, replacement)


def render(read):
    register, trust_levels, audit = (read(path) for path in SOURCES)
    register = replace_once(register, b"\nCREATE DATABASE IF NOT EXISTS nexus ",
                            b"\nCREATE DATABASE nexus ")
    legacy_replication_note = (
        b"-- Not written to the binary log: schema nexus is not replicated (in the reference installation "
        b"the replica copies only the legacy schema), and DDL on the master\n"
        b"-- must never reach the replica (a DDL statement that reached a replica once stopped it).\n"
    )
    audit = replace_once(audit, legacy_replication_note, b"")
    audit = replace_once(audit, b"\nSET SESSION sql_log_bin = 0;\n",
                         b"\n-- Inherit the instance replication policy.\n")
    return HEADER + b"\n".join((register, trust_levels, audit))


if __name__ == "__main__":
    def working_copy(path):
        return (ROOT / path).read_bytes().replace(b"\r\n", b"\n")

    (ROOT / "foundation" / BASELINE).write_bytes(render(working_copy))
