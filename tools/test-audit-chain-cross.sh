#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# tools/audit_chain_cross.py runs only against a disposable test database and leaves the chain valid
# (R7 V3 round 2, finding 5). Run as root inside a disposable container: bash tools/test-audit-chain-cross.sh
# Three servers of this container: a disposable one (data and socket under a mktemp directory), one
# with its data directory outside /tmp and /var/tmp, and one on the installed socket path. Synthetic data.
set -uo pipefail
ROOT=$(cd -- "$(dirname -- "$0")/.." && pwd)
[[ $EUID = 0 && ( -e /.dockerenv || -e /run/.containerenv ) ]] || { echo "Run as root inside a disposable container." >&2; exit 2; }
W=$(mktemp -d /tmp/audit-cross-test.XXXXXX); chmod 0755 "$W"
fail=0; pids=()
ok()  { echo "OK   $*"; }
bad() { echo "FAIL $*"; fail=1; }
cleanup() { for p in "${pids[@]}"; do kill "$p" 2>/dev/null; wait "$p" 2>/dev/null; done; rm -rf -- "$W"; }
trap cleanup EXIT
getent passwd nexus-console >/dev/null || useradd --system --no-create-home --shell /usr/sbin/nologin nexus-console
start_db() {  # $1 data directory, $2 socket
    mkdir -p -m 0755 "$1" "$(dirname "$2")"; chown mysql: "$1" "$(dirname "$2")"
    mariadb-install-db --no-defaults --user=mysql --datadir="$1/data" >"$W/install.log" 2>&1 || { tail -5 "$W/install.log" >&2; return 1; }
    mariadbd --no-defaults --user=mysql --datadir="$1/data" --socket="$2" --pid-file="$1/db.pid" --skip-networking \
        --character-set-server=utf8mb4 --collation-server=utf8mb4_general_ci --log-error="$1/error.log" &
    pids+=($!)
    for _ in $(seq 1 100); do mariadb --no-defaults --socket="$2" -N -e 'SELECT 1' >/dev/null 2>&1 && break; sleep .2; done
    [[ -S $2 ]] || { tail -5 "$1/error.log" >&2; return 1; }
    (cd "$ROOT/foundation" && sh ./init-owner-db.sh "$2" nexus-console >/dev/null) || return 1
}
q() { mariadb --no-defaults --socket="$1" -N --batch nexus -e "$2"; }
state() { q "$1" "SELECT CONCAT(COUNT(*),':',COALESCE(MAX(id),0)) FROM audit_log"; }
# 1. Disposable database: PASS and the chain is valid afterwards.
S1=$W/one/db.sock
start_db "$W/one" "$S1" || { bad "disposable server"; exit 1; }
before=$(state "$S1")
out=$(python3 -I "$ROOT/tools/audit_chain_cross.py" "$S1"); rc=$?
echo "$out" | sed 's/^/  | /'
[[ $rc = 0 && $(tail -1 <<<"$out") = "RESULT AUDIT CHAIN PASS" ]] && ok "disposable database: PASS" || bad "disposable database: rc=$rc"
v=$(q "$S1" "CALL audit_verify()"); [[ $(cut -f2 <<<"$v") = 1 ]] && ok "the chain is valid after the cross-check" || bad "chain left broken: $v"
[[ $(q "$S1" "SELECT COUNT(*) FROM audit_log WHERE action='tampered'") = 0 ]] && ok "no tampered row remains" || bad "tampered row remains"
[[ $(state "$S1") != "$before" ]] && ok "the synthetic rows were written to the disposable database" || bad "no rows written"
# 2. Data directory outside /tmp and /var/tmp: refused, nothing written.
D2=/srv/kc2-audit-cross-$$; S2=$W/two/db.sock
start_db "$D2" "$S2" || { bad "second server"; exit 1; }
before=$(state "$S2")
out=$(python3 -I "$ROOT/tools/audit_chain_cross.py" "$S2"); rc=$?
[[ $rc = 2 && $out = *datadir_not_disposable* ]] && ok "a data directory outside /tmp and /var/tmp is refused" || bad "non-disposable data directory: rc=$rc $(tail -1 <<<"$out")"
[[ $(state "$S2") = "$before" ]] && ok "nothing was written there" || bad "rows written to a non-disposable database"
kill "${pids[-1]}"; wait "${pids[-1]}" 2>/dev/null; rm -rf -- "$D2"
# 3. The installed socket path: refused, nothing written.
S3=/run/mysqld/mysqld.sock
if [[ -e $S3 ]]; then bad "the installed socket already exists in this container"; else
    start_db "$W/three" "$S3" || { bad "third server"; exit 1; }
    before=$(state "$S3")
    out=$(python3 -I "$ROOT/tools/audit_chain_cross.py" "$S3"); rc=$?
    [[ $rc = 2 && $out = *installed_socket* ]] && ok "the installed socket is refused" || bad "installed socket: rc=$rc $(tail -1 <<<"$out")"
    [[ $(state "$S3") = "$before" ]] && ok "nothing was written there" || bad "rows written through the installed socket"
fi
[[ $fail = 0 ]] && echo "PASS audit-chain-cross" || echo "FAIL audit-chain-cross"
exit $fail
