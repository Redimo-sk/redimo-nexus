#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Run in a disposable, offline Linux QA environment with a MariaDB distribution.
# Only this script's new data directory is used. It never accepts a socket argument.
set -euo pipefail
[[ $EUID = 0 ]] || { echo 'Run inside the disposable QA user namespace.' >&2; exit 2; }
cd "$(dirname "$0")/.."
B=${B:-/usr}
PY=${QA_PYTHON:-python3}
q=$(mktemp -d)
touch "$q/.xai-lifecycle-disposable"
pid=
cleanup() {
  if [[ -n $pid ]]; then kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; fi
  rm -rf -- "$q"
}
trap cleanup EXIT
"$B/bin/mariadb-install-db" --no-defaults --basedir="$B" --datadir="$q/db" --user=root \
  --auth-root-authentication-method=normal >"$q/init" 2>&1 || { tail -15 "$q/init"; exit 1; }
"$B/sbin/mariadbd" --no-defaults --basedir="$B" --datadir="$q/db" --user=root --socket="$q/s" \
  --pid-file="$q/pid" --skip-networking --log-error="$q/error" &
pid=$!
db() { "$B/bin/mariadb" --no-defaults -uroot --socket="$q/s" -NB "$@"; }
for i in {1..80}; do if db -e 'SELECT 1' >/dev/null 2>&1; then break; fi; sleep .2; done
db -e 'SELECT VERSION(),@@skip_networking'
python3 -IB foundation/nexus_migrate.py apply --clean --socket "$q/s" --client "$B/bin/mariadb" >"$q/migrate" 2>&1 || { tail -15 "$q/migrate"; exit 1; }
# 0000 is used only for the test classification record. No release unit is reserved.
sed 's/@UNIT_ID@/0000/g' tools/pending-migrations/xai-account-lifecycle.sql | db nexus
sed 's/@UNIT_ID@/0000/g' tools/pending-migrations/xai-account-lifecycle.sql | db nexus
db nexus <<'SQL' >/dev/null
SET @terms=SHA2('fixture terms',256);
INSERT INTO risk_owner_install SELECT 1,UUID(),owner_id,'unix:1000:fixture' FROM owner_thread WHERE thread_key='first';
INSERT INTO risk_owner_terms VALUES(@terms,'fixture terms');
INSERT INTO risk_owner_decision(instance_id,owner_id,digest,accepted)
 SELECT instance_id,owner_id,@terms,1 FROM risk_owner_install;
CALL owner_change_setup_roster(UUID(),0,'managers','2','["claude","grok"]');
CALL readiness_bind_selected_managers();
SQL
"$PY" -B tools/test_xai_lifecycle_db.py "$q/s"
