#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Module obchod of the Core API against a throwaway MariaDB without network. Three instances of the core with the synthetic adapter (normal,
# one that leaks on purpose, one with a tight request budget). Tokens come from a test key set made now; nothing leaves this host.
# A private layer (folder core/private, when it exists) is tested by its own runner in the private repository, which reuses these checks.
# The container, the processes and the work folder are removed at the end.
# Usage: run_obchod_test.sh [image] [folder that contains pymysql/]
set -u
IMAGE="${1:-mariadb:10.11.14}"; PYM="${2:-}"
HERE="$(cd "$(dirname "$0")" && pwd)"; CORE="$(cd "$HERE/.." && pwd)"; ROOT="$(cd "$CORE/.." && pwd)"; DB="$ROOT/db"
SRV="$CORE/nexus_core.py"; PKG="$CORE/modules/obchod"
NAME="nexus-obchod-test-$$"; WORK="$(mktemp -d /tmp/nexus-obchod-test.XXXXXX)"; SOCK="$WORK/sock/mysqld.sock"; fail=0; ok=0; PIDS=""
SQLMODE=STRICT_TRANS_TABLES,ERROR_FOR_DIVISION_BY_ZERO,NO_AUTO_CREATE_USER,NO_ENGINE_SUBSTITUTION
cleanup() { for p in $PIDS; do kill "$p" 2>/dev/null; done; docker rm -f "$NAME" >/dev/null 2>&1; rm -rf "$WORK"; }
trap cleanup EXIT
pass() { ok=$((ok+1)); echo "OK   $*"; }
bad() { fail=1; echo "FAIL $*"; }
check() { [ "$2" = "$3" ] && pass "$1 ($2)" || bad "$1: got [$2] expected [$3]"; }
sql() { docker exec "$NAME" mariadb -N -B -e "$1" 2>&1; }
wait_port() { python3 - "$1" <<'EOF'
import socket, sys, time
for _ in range(80):
    try:
        socket.create_connection(("127.0.0.1", int(sys.argv[1])), 1).close()
        sys.exit(0)
    except OSError:
        time.sleep(0.5)
sys.exit(1)
EOF
}
loadsql() { out=$(docker exec -i "$NAME" mariadb --show-warnings < "$1" 2>&1); rc=$?
  if [ $rc -ne 0 ] || [ -n "$out" ]; then bad "load $(basename "$1") rc=$rc: $(echo "$out" | grep -E "ERROR|Warning|Note" | head -3 | cut -c1-300)"; else pass "loaded $(basename "$1")"; fi; }
echo "image=$IMAGE utc=$(date -u +%Y-%m-%dT%H:%M:%SZ) core_sha256=$(sha256sum "$SRV" | cut -c1-16) obchod_sha256=$(cat "$PKG"/*.py | sha256sum | cut -c1-16)"
docker image inspect "$IMAGE" >/dev/null 2>&1 || { echo "FAIL image not present locally: $IMAGE"; exit 2; }
export PYTHONPATH="$PYM"
export NEXUS_OBCHOD_TEST=1  # lets the private mail adapter use a socket login in the tests; a production check has no such variable
python3 -c "import pymysql, jwt, cryptography" || { echo "FAIL pymysql, PyJWT or cryptography not importable"; exit 2; }

# ---------- 0. the code itself ----------
python3 -m py_compile "$SRV" "$PKG"/*.py && pass "core and module compile" || bad "compile"
check "no private address in the module code" "$(cat "$PKG"/*.py | grep -cE '192\.168\.|(^|[^0-9.])10\.[0-9]+\.[0-9]+\.[0-9]+')" "0"
check "the module code has the licence header" "$(for f in "$PKG"/*.py; do head -3 "$f" | grep -c 'AGPL-3.0-only'; done | sort -u | tr '\n' ' ')" "1 "
python3 "$SRV" --openapi --module obchod > "$WORK/openapi-business.json" 2>"$WORK/openapi.err"; check "OpenAPI description with the module generated" "$?" "0"
if [ -f "$CORE/openapi-obchod.json" ]; then cmp -s "$WORK/openapi-business.json" "$CORE/openapi-obchod.json" && pass "openapi-obchod.json in the repository equals the code" || bad "openapi-obchod.json differs from the code (regenerate: nexus_core.py --openapi --module obchod)"; else bad "openapi-obchod.json missing"; fi
check "OpenAPI with the module: the core routes plus the module routes" "$(python3 -c "import json,sys; print(len(json.load(open(sys.argv[1]))['paths']))" "$WORK/openapi-business.json")" "$(python3 "$SRV" --openapi | python3 -c "import json,sys; print(len(json.load(sys.stdin)['paths']))" | python3 -c "import re,sys; n=int(sys.stdin.read()); print(n + len(re.findall(r'^    \(\"obchod\.', open(sys.argv[1]).read(), re.M)))" "$PKG/routes.py")"
check "the module is listed in the description" "$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['info']['x-nexus-modules'])" "$WORK/openapi-business.json")" "['obchod']"
check "every module route is a GET" "$(python3 -c "import json,sys; d=json.load(open(sys.argv[1])); print(sum(1 for p,i in d['paths'].items() for m in i if m!='get'))" "$WORK/openapi-business.json")" "0"
python3 -I -B "$ROOT/tools/check_public.py" --root "$ROOT" > "$WORK/public.out" 2>&1; check "public tree check (check_public.py)" "$?" "0"
python3 - "$ROOT" "$WORK" <<'EOF2'
import json, os, sys
c = json.load(open(os.path.join(sys.argv[1], "deploy/templates/console.example.json"))); c["modules"] = ["obchod"]
json.dump(c, open(os.path.join(sys.argv[2], "console-obchod.json"), "w"))
EOF2
python3 -I -B "$ROOT/console/nexus_console.py" --config "$WORK/console-obchod.json" --check > "$WORK/console.out" 2>&1; check "the console starts with the module enabled (--check)" "$?" "0"
python3 "$HERE/check_obchod_console.py" "$ROOT" > "$WORK/console-mod.txt" 2>&1; rc=$?; cat "$WORK/console-mod.txt"; n_ok=$(grep -c "^OK " "$WORK/console-mod.txt"); ok=$((ok+n_ok)); [ "$rc" = 0 ] || fail=1
if command -v node >/dev/null 2>&1; then cp "$ROOT/console/modules/obchod/static/obchod.js" "$WORK/obchod.mjs"; node --check "$WORK/obchod.mjs"; check "the page script passes node --check" "$?" "0"; else echo "SKIP node --check: node is not installed"; fi

# ---------- 1. server and schema ----------
mkdir -p "$WORK/sock" && chmod 777 "$WORK/sock"
docker run -d --name "$NAME" --network none --memory 640m --cpus 1 --tmpfs /var/lib/mysql:rw,size=700m -v "$WORK/sock:/run/mysqld" \
  -e MARIADB_ALLOW_EMPTY_ROOT_PASSWORD=1 "$IMAGE" --server-id=1 --log-bin=mysql-bin --binlog-format=MIXED --character-set-server=utf8mb4 \
  --collation-server=utf8mb4_general_ci --sql-mode=$SQLMODE --innodb-strict-mode=1 --innodb-buffer-pool-size=128M >/dev/null || { echo "FAIL container did not start"; exit 2; }
for i in $(seq 1 60); do docker logs "$NAME" 2>&1 | grep -q "init process done" && break; sleep 2; done
for i in $(seq 1 40); do docker exec "$NAME" mariadb-admin ping --silent >/dev/null 2>&1 && break; sleep 2; done; sleep 2
echo "server=$(sql 'SELECT VERSION()')"
for f in "$DB/migrations/0001_m1_register.sql" "$DB/reference/0001_trust_level.sql" "$DB/migrations/0003_audit_log.sql"; do loadsql "$f"; done
cat > "$WORK/account.sql" <<'EOF'
CREATE USER 'nexus_core'@'localhost' IDENTIFIED VIA unix_socket;
GRANT SELECT ON nexus.* TO 'nexus_core'@'localhost';
GRANT INSERT ON nexus.audit_log TO 'nexus_core'@'localhost';
EOF
loadsql "$WORK/account.sql"
[ -n "${EXTRA_SQL:-}" ] && for f in $EXTRA_SQL; do loadsql "$f"; done
U=$(id -u); ex=$(docker exec "$NAME" getent passwd "$U" | cut -d: -f1)
if [ -n "$ex" ]; then docker exec "$NAME" usermod -l nexus_core "$ex" >/dev/null 2>&1; else docker exec "$NAME" useradd -u "$U" -M -s /usr/sbin/nologin nexus_core >/dev/null 2>&1; fi
check "uid $U is nexus_core inside the container" "$(docker exec "$NAME" getent passwd "$U" | cut -d: -f1)" "nexus_core"

# ---------- 2. test identity provider and configurations ----------
python3 "$HERE/tokens.py" "$WORK" > "$WORK/tokens.out" 2>&1; check "test keys and tokens made" "$?" "0"
read -r SYNP LEAKP LIMP REALP JP WAITP < <(python3 -c "
import socket
ss = [socket.socket() for _ in range(6)]
for s in ss: s.bind(('127.0.0.1', 0))
print(' '.join(str(s.getsockname()[1]) for s in ss))")
(cd "$WORK/jwks" && exec python3 -m http.server --bind 127.0.0.1 "$JP" >/dev/null 2>&1) & PIDS="$PIDS $!"
wait_port "$JP"; check "test key set is served" "$?" "0"
WORK="$WORK" SOCK="$SOCK" SYNP="$SYNP" LEAKP="$LEAKP" LIMP="$LIMP" REALP="$REALP" WAITP="$WAITP" JP="$JP" python3 - <<'EOF'
import json, os
e = os.environ
w = e["WORK"]
base = {"db": {"unix_socket": e["SOCK"], "user": "nexus_core", "database": "nexus", "legacy_database": os.environ.get("LEGACY_DB", "legacy_db"), "pool_size": 4, "connect_timeout_s": 2, "read_timeout_s": 5, "statement_timeout_s": 10},
        "auth": {"issuer": "https://id.example.test/realms/redimo", "jwks_uri": "http://127.0.0.1:%s/certs" % e["JP"], "allow_plain_http_jwks": True, "audience": "nexus-core",
                 "allowed_azp": ["nexus-console"], "d1_role": "nexus-ceo", "role_claims": ["realm_access.roles", "resource_access.nexus-core.roles"], "algorithms": ["RS256", "ES256"], "leeway_s": 30},
        "health_open_on_loopback": True, "limits": {"requests_per_minute": 100000, "failed_auth_per_10min": 1000}, "audit": {"enabled": False, "reads": True},
        "modules": ["obchod"]}
AREAS = {m: {"adapter": "synthetic"} for m in ("accounting", "payments", "invoices", "projects", "mail")}
def cfg(name, port, section, audit=False, modules=None):
    c = json.loads(json.dumps(base)); c["listen"] = [{"host": "127.0.0.1", "port": port}]; c["audit"]["enabled"] = audit
    if section is not None:
        c["module_config"] = {"obchod": section}
    if modules is not None:
        c["modules"] = modules
    json.dump(c, open(os.path.join(w, name), "w"), indent=1)
cfg("synth.json", int(e["SYNP"]), {"requests_per_minute": 600, "areas": AREAS})
cfg("leak.json", int(e["LEAKP"]), {"requests_per_minute": 600, "areas": {m: {"adapter": "synthetic", "leak_test": True} for m in AREAS}})
cfg("limit.json", int(e["LIMP"]), {"requests_per_minute": 5, "areas": AREAS})
cfg("wait.json", int(e["WAITP"]), {"requests_per_minute": 600, "areas": dict(AREAS, invoices={"adapter": "waiting"})})
ports = {"synth": int(e["SYNP"]), "leak": int(e["LEAKP"]), "limit": int(e["LIMP"]), "wait": int(e["WAITP"]), "jwks": int(e["JP"])}
bad = {"bad-area": {"areas": {"nonsense": {"adapter": "synthetic"}}}, "bad-adapter": {"areas": {"accounting": {"adapter": "nonsense"}}}, "bad-empty": {"areas": {}},
       "bad-page": {"page": {"max": 5000}, "areas": AREAS}, "bad-rate": {"requests_per_minute": 0, "areas": AREAS}, "bad-noareas": {"requests_per_minute": 10}}
if os.environ.get("EXTRA_CONFIG"):
    exec(open(os.environ["EXTRA_CONFIG"], encoding="utf-8").read())
for n, b in bad.items():
    cfg(n + ".json", 1, b)
cfg("bad-unlisted.json", 1, {"areas": AREAS}, modules=[])
json.dump(ports, open(os.path.join(w, "ports.json"), "w"))
open(os.path.join(w, "bad.list"), "w").write(" ".join(list(bad) + ["bad-unlisted"]))
EOF
python3 "$SRV" --config "$WORK/synth.json" --check > "$WORK/check.out" 2>&1; check "configuration with the module accepted" "$?" "0"
for b in $(cat "$WORK/bad.list"); do python3 "$SRV" --config "$WORK/$b.json" --check > "$WORK/$b.out" 2>&1; check "configuration refused: $b" "$?" "2"; done
if [ -f "$WORK/real.json" ]; then env -u NEXUS_OBCHOD_TEST python3 "$SRV" --config "$WORK/real.json" --check > "$WORK/real-prod.out" 2>&1; check "a socket login of the mail database is refused without the test variable" "$?|$(grep -c 'for the tests only' "$WORK/real-prod.out")" "2|1"; fi
if [ -f "$WORK/prod-example.json" ]; then env -u NEXUS_OBCHOD_TEST python3 "$SRV" --config "$WORK/prod-example.json" --check > "$WORK/prod-example.out" 2>&1; check "the production example configuration passes the check" "$?" "0"; fi
for c in synth leak limit wait real; do [ -f "$WORK/$c.json" ] && { NEXUS_RELEASE="obchod-test" python3 "$SRV" --config "$WORK/$c.json" > "$WORK/core-$c.log" 2>&1 & PIDS="$PIDS $!"; }; done
st=0; for p in $SYNP $LEAKP $LIMP $WAITP; do wait_port "$p" || st=1; done; if [ -f "$WORK/real.json" ]; then wait_port "$REALP" || st=1; fi
check "instances started" "$st" "0"

# ---------- 3. unit tests and the API ----------
python3 -B "$HERE/test_obchod_units.py" > "$WORK/units.txt" 2>&1; rc=$?; tail -4 "$WORK/units.txt"; check "unit tests of the module (masking, positions, configuration)" "$rc" "0"
python3 "$HERE/test_obchod_api.py" "$WORK" "$NAME" "$CORE" > "$WORK/api.txt" 2>&1; rc=$?
cat "$WORK/api.txt"
n_ok=$(grep -c '^OK ' "$WORK/api.txt"); n_bad=$(grep -c '^FAIL ' "$WORK/api.txt")
ok=$((ok+n_ok)); [ "$rc" = 0 ] && [ "$n_bad" = 0 ] || fail=1
if [ -n "${EXTRA_TEST:-}" ]; then python3 "$EXTRA_TEST" "$WORK" "$NAME" "$CORE" > "$WORK/api2.txt" 2>&1; rc=$?; cat "$WORK/api2.txt"
  n_ok=$(grep -c '^OK ' "$WORK/api2.txt"); n_bad=$(grep -c '^FAIL ' "$WORK/api2.txt"); ok=$((ok+n_ok)); [ "$rc" = 0 ] && [ "$n_bad" = 0 ] || fail=1; fi
if [ -f "$WORK/real.json" ]; then
  out=$(python3 "$SRV" --config "$WORK/real.json" --verify-audit 2>&1); rc=$?
  check "audit chain intact, reads recorded" "$rc|$(echo "$out" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["ok"], d["rows"] > 40)' 2>&1)" "0|True True"
fi

# ---------- 4. logs ----------
check "no stack trace in the core logs" "$(cat "$WORK"/core-*.log | grep -c 'Traceback')" "0"
check "no business value of the fixtures in the core logs" "$(cat "$WORK"/core-*.log | grep -cE 'Alpha Counterparty|SECRET BODY|TAX-SECRET|TESTBANK|owner@example.org|secret.recipient|SK3112000000198742637541')" "0"
check "every log line is JSON" "$(python3 -c "
import json, sys, glob
bad = 0
for p in glob.glob(sys.argv[1] + '/core-*.log'):
    for line in open(p, encoding='utf-8'):
        try: json.loads(line)
        except ValueError: bad += 1
print(bad)" "$WORK")" "0"
echo "     requests logged: $(cat "$WORK"/core-*.log | grep -c '"event":"request"'), errors logged: $(cat "$WORK"/core-*.log | grep -c '"level":"error"')"
cat "$WORK"/core-*.log | grep '"level":"error"' | grep -v dependency_down | head -5 | cut -c1-400
echo "checks: $ok ok"
if [ $fail -eq 0 ]; then echo "RESULT PASS"; else echo "RESULT FAIL"; fi
exit $fail
