#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""The audit sealing timer: static wiring without root; with a socket, a tick against a disposable database.

    python3 tools/test_audit_seal_timer.py            static checks
    python3 tools/test_audit_seal_timer.py SOCKET     also run ticks against a disposable, migrated database
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
F = ROOT / "foundation"


def static():
    service = (F / "redimo-nexus-audit-seal.service").read_text(encoding="utf-8").splitlines()
    timer = (F / "redimo-nexus-audit-seal.timer").read_text(encoding="utf-8").splitlines()
    assert "User=nexus-console" in service and "Type=oneshot" in service and "Requires=mariadb.service" in service
    assert "ExecStart=/bin/sh /opt/redimo-nexus/current/audit-seal-tick.sh /run/mysqld/mysqld.sock" in service
    assert "OnUnitActiveSec=1min" in timer and "OnBootSec=1min" in timer and "WantedBy=timers.target" in timer
    setup = (F / "setup-ubuntu.sh").read_text(encoding="utf-8")
    assert setup.count('install -m 0644 "$target/redimo-nexus-audit-seal.$name" "/etc/systemd/system/redimo-nexus-audit-seal.$name"') == 1
    assert setup.count(" redimo-nexus-audit-seal.timer\n") == 1
    tick = (F / "audit-seal-tick.sh").read_text(encoding="utf-8")
    assert 'CALL audit_seal()' in tick and "audit_health" in tick and "audit_gap_acknowledge" not in tick
    names = (ROOT / "tools/public-foundation-files.txt").read_text(encoding="ascii").split()
    sums = (F / "SHA256SUMS").read_text(encoding="ascii")
    for name in ("audit-seal-tick.sh", "redimo-nexus-audit-seal.service", "redimo-nexus-audit-seal.timer"):
        assert name in names and "  " + name + "\n" in sums, name
    print("PASS the timer runs the existing audit_seal() every minute as nexus-console; setup installs and enables it")


def db(sock, sql):
    return subprocess.run(["mariadb", "--no-defaults", "--protocol=socket", "--socket=" + sock, "-N", "-B", "nexus", "-e", sql],
                          check=True, capture_output=True, text=True).stdout.strip()


def tick(sock):
    return subprocess.run(["sh", str(F / "audit-seal-tick.sh"), sock], capture_output=True, text=True)


def live(sock):
    # Rows the installation itself left pending (catalogue units such as 0063 write audit rows) are sealed first,
    # so the counts below concern only the two fixture rows.
    prime = tick(sock)
    assert prime.returncode == 0 and "pending=0" in prime.stdout, (prime.stdout, prime.stderr)
    before = int(db(sock, "SELECT COUNT(*) FROM audit_log"))
    db(sock, "INSERT INTO audit_pending (occurred_at, origin, actor_ref, action, object_type, object_id) VALUES "
             "(UTC_TIMESTAMP(3) - INTERVAL 10 MINUTE, 'console', 'fixture', 'fixture.old', 'fixture', '1'), "
             "(UTC_TIMESTAMP(3), 'console', 'fixture', 'fixture.new', 'fixture', '2')")
    assert db(sock, "SELECT state FROM audit_health") == "alarm"
    first = tick(sock)
    assert first.returncode == 0, (first.stdout, first.stderr)
    assert "sealed=2 pending=0 oldest_pending_s=0" in first.stdout, first.stdout
    assert int(db(sock, "SELECT COUNT(*) FROM audit_log")) == before + 2
    assert db(sock, "SELECT state FROM audit_health") == "ok"
    verify = db(sock, "CALL audit_verify()").split("\t")
    assert verify[1] == "1" and verify[4] == "1", verify
    again = tick(sock)
    assert again.returncode == 0 and "sealed=0 pending=0" in again.stdout, again.stdout
    missing = tick(sock + ".missing")
    assert missing.returncode != 0
    print("PASS a tick seals an old and a new pending row in order, the chain verifies, health is ok, a repeat seals nothing")


if __name__ == "__main__":
    static()
    if len(sys.argv) == 2:
        live(sys.argv[1])
    print("RESULT PASS")
