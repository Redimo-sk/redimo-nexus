#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Nexus schema test: runs the migration, the reference data, the valid rows and the rows that must be rejected
# in a throwaway MariaDB container without network. Data lives in memory only and the container is removed at the end.
# Usage: run_schema_test.sh [image]     (default image: mariadb:10.11.14; the image must already be present locally)
# m1_negative.txt has one test per line: name|text expected in the error|statement
set -u
IMAGE="${1:-mariadb:10.11.14}"
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
NAME="nexus-schema-test-$$"
fail=0
cleanup() { docker rm -f "$NAME" >/dev/null 2>&1; }
trap cleanup EXIT
echo "image=$IMAGE utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
docker image inspect "$IMAGE" >/dev/null 2>&1 || { echo "FAIL image not present locally: $IMAGE"; exit 2; }
docker run -d --name "$NAME" --network none --memory 512m --cpus 1 --tmpfs /var/lib/mysql:rw,size=700m \
  -e MARIADB_ALLOW_EMPTY_ROOT_PASSWORD=1 "$IMAGE" \
  --character-set-server=utf8mb4 --collation-server=utf8mb4_general_ci \
  --sql-mode=STRICT_TRANS_TABLES,ERROR_FOR_DIVISION_BY_ZERO,NO_AUTO_CREATE_USER,NO_ENGINE_SUBSTITUTION \
  --innodb-strict-mode=1 --skip-log-bin --innodb-buffer-pool-size=128M >/dev/null || { echo "FAIL container did not start"; exit 2; }
for i in $(seq 1 60); do docker logs "$NAME" 2>&1 | grep -q "init process done" && break; sleep 2; done
for i in $(seq 1 40); do docker exec "$NAME" mariadb-admin ping --silent >/dev/null 2>&1 && break; sleep 2; done
sleep 2
echo "server=$(docker exec "$NAME" mariadb -N -B -e 'SELECT VERSION()' 2>&1)"
for f in migrations/0001_m1_register.sql reference/0001_trust_level.sql; do
  out=$(docker exec -i "$NAME" mariadb --show-warnings < "$ROOT/$f" 2>&1); rc=$?
  if [ $rc -ne 0 ] || [ -n "$out" ]; then echo "FAIL $f rc=$rc: $(echo "$out" | head -3)"; fail=1; else echo "OK   $f"; fi
done
# the reference data must be safe to run twice
out=$(docker exec -i "$NAME" mariadb --show-warnings < "$ROOT/reference/0001_trust_level.sql" 2>&1); rc=$?
if [ $rc -ne 0 ] || [ -n "$out" ]; then echo "FAIL reference data second run rc=$rc: $(echo "$out" | head -2)"; fail=1; else echo "OK   reference data second run"; fi
counts=$(docker exec "$NAME" mariadb -N -B -e "SELECT CONCAT((SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='nexus' AND table_type='BASE TABLE'),' tables, ',(SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='nexus' AND table_type='VIEW'),' views, ',(SELECT COUNT(*) FROM information_schema.table_constraints WHERE constraint_schema='nexus' AND constraint_type='FOREIGN KEY'),' foreign keys, ',(SELECT COUNT(*) FROM information_schema.table_constraints WHERE constraint_schema='nexus' AND constraint_type='CHECK'),' checks, ',(SELECT COUNT(*) FROM nexus.trust_level),' trust levels')" 2>&1)
echo "schema: $counts"
[ "$counts" = "23 tables, 2 views, 58 foreign keys, 19 checks, 5 trust levels" ] || { echo "FAIL unexpected schema counts"; fail=1; }
out=$(docker exec -i "$NAME" mariadb -N -B --show-warnings < "$HERE/m1_positive.sql" 2>&1); rc=$?
val() { echo "$out" | awk -F'\t' -v k="$1" '$1==k{ $1=""; sub(/^ /,""); print }'; }
if [ $rc -eq 0 ] && [ "$(val ROW_COUNT)" = "38" ] && [ "$(val TREE_EDGES)" = "9" ] && [ "$(val LATEST_WEEKLY_LIMIT)" = "20.0" ] && [ "$(val DEFAULT_SEAT)" = "3 D4 unverified 0" ]; then
  echo "OK   valid rows: 38 rows in 23 tables, tree view 9 edges, latest limit picks the newest measurement, a new seat defaults to manual-only D4"
else
  echo "FAIL valid rows rc=$rc rows=$(val ROW_COUNT) tree=$(val TREE_EDGES) limit=$(val LATEST_WEEKLY_LIMIT) seat=$(val DEFAULT_SEAT): $(echo "$out" | grep -m2 -i error)"; fail=1
fi
ok=0; bad=0; total=0
while IFS='|' read -r name want sql; do
  [ -z "$name" ] && continue
  total=$((total+1))
  out2=$(docker exec -i "$NAME" mariadb nexus 2>&1 <<<"$sql"); rc=$?
  if [ $rc -ne 0 ] && echo "$out2" | grep -q -F "$want"; then ok=$((ok+1)); else bad=$((bad+1)); echo "FAIL not rejected as expected: $name | wanted: $want | got: $(echo "$out2" | grep -m1 ERROR | cut -c1-120)"; fi
done < "$HERE/m1_negative.txt"
echo "rejected as expected: $ok of $total, wrong: $bad"
[ "$bad" -eq 0 ] && [ "$total" -ge 29 ] || fail=1
after=$(docker exec "$NAME" mariadb -N -B nexus -e "SELECT CONCAT((SELECT COUNT(*) FROM person),' ',(SELECT COUNT(*) FROM device),' ',(SELECT COUNT(*) FROM seat),' ',(SELECT COUNT(*) FROM identity))" 2>&1)
[ "$after" = "1 2 2 2" ] && echo "OK   rejected statements left no rows behind" || { echo "FAIL rows changed by rejected statements: $after"; fail=1; }
if [ $fail -eq 0 ]; then echo "RESULT PASS"; else echo "RESULT FAIL"; fi
exit $fail
