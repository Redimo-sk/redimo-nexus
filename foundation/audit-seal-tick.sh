#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# One tick of the audit sealing timer: the existing procedure audit_seal() moves committed pending rows into
# the chain, then the age of the remaining queue is checked. Exit 1 when a pending row stays older than
# 5 minutes after sealing (the same limit as audit_health). Open gaps are reported, never acknowledged here.
set -eu
socket=${1:-/run/mysqld/mysqld.sock}
db() { /usr/bin/mariadb --no-defaults --protocol=socket --socket="$socket" -N -B nexus "$@"; }
sealed=$(db -e "CALL audit_seal()")
health=$(db -e "SELECT pending, COALESCE(TIMESTAMPDIFF(SECOND, oldest_pending_at, UTC_TIMESTAMP(3)), 0), open_gaps, state FROM audit_health")
set -- $health
echo "audit-seal: sealed=$sealed pending=$1 oldest_pending_s=$2 open_gaps=$3 state=$4"
if [ "$2" -gt 300 ]; then
    echo "audit-seal: a pending audit row is older than 5 minutes after sealing" >&2
    exit 1
fi
