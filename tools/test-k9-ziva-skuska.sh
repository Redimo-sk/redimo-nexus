#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Focused tests of the K9 live check (R374) as root in a disposable container without network: a disposable MariaDB
# for the gap lock and the read-only snapshot, then tools/test_k9_ziva_skuska.py once for every script given (default:
# the script next to this file; further scripts are comparisons, e.g. an older revision), the outcome of every test
# as JSON and one table at the end. No product, no real key. Exit status: the result of the first script.
#   tools/test-k9-ziva-skuska.sh [SCRIPT ...]
set -u
here=$(cd "$(dirname "$0")" && pwd)
[ "$(id -u)" = 0 ] || { echo 'K9: root in a disposable container only'; exit 2; }
[ $# -gt 0 ] || set -- "$here/k9_ziva_skuska_kluca.py"
d=$(mktemp -d /tmp/k9-ziva-test.XXXXXX)
mariadb-install-db --no-defaults --force --skip-test-db --datadir="$d/db" > "$d/install.log" 2>&1 \
    || { echo 'K9: mariadb-install-db failed'; tail -5 "$d/install.log"; exit 1; }
mariadbd --no-defaults --skip-networking --user=root --datadir="$d/db" --socket="$d/sock" --pid-file="$d/pid" \
    --innodb-buffer-pool-size=64M > "$d/server.log" 2>&1 &
server=$!
for _ in $(seq 1 300); do [ -S "$d/sock" ] && break; sleep 0.1; done
[ -S "$d/sock" ] || { echo 'K9: mariadbd did not start'; tail -5 "$d/server.log"; exit 1; }
echo "MariaDB $(mariadb --no-defaults --socket="$d/sock" --user=root -N -e 'SELECT VERSION()')," \
     "python $(python3 -I -c 'import sys; print(sys.version.split()[0])')," \
     "pymysql $(python3 -I -c 'import pymysql; print(pymysql.__version__)')"
first=1; n=0
for script in "$@"; do
    n=$((n + 1))
    echo "== $n: $script sha256 $(sha256sum < "$script" | cut -c1-16)"
    K9_ZIVA_SKRIPT=$script K9_TEST_MARIADB=$d/sock K9_TEST_VYSLEDKY=$d/out-$n.json \
        python3 -I -B "$here/test_k9_ziva_skuska.py" 2>&1
    rc=$?
    echo "== $n: rc=$rc"
    [ $n -eq 1 ] && first=$rc
done
kill "$server" 2>/dev/null; wait "$server" 2>/dev/null
python3 -I - "$d" "$@" <<'PY'
import json
import sys
from pathlib import Path
d, scripts = Path(sys.argv[1]), sys.argv[2:]
runs = [json.loads((d / ('out-%d.json' % n)).read_text()) if (d / ('out-%d.json' % n)).exists() else {}
        for n in range(1, len(scripts) + 1)]
names = sorted(set().union(*runs))
width = max(len(name) for name in names) if names else 10
print('== tabulka (stlpce = skripty v poradi argumentov)')
for n, script in enumerate(scripts, 1):
    print('   %d: %s' % (n, script))
print('%-*s  %s' % (width, 'test', '  '.join('%-10s' % n for n in range(1, len(scripts) + 1))))
for name in names:
    print('%-*s  %s' % (width, name, '  '.join('%-10s' % run.get(name, '-') for run in runs)))
for n, run in enumerate(runs, 1):
    counts = {}
    for kind in run.values():
        counts[kind] = counts.get(kind, 0) + 1
    print('suhrn %d: %s' % (n, ' '.join('%s=%d' % kv for kv in sorted(counts.items()))))
PY
exit "$first"
