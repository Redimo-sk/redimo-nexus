#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Tests that need no database: public tree check, design package, attribution, distribution check, page script syntax.
# The schema test (db/tests/run_schema_test.sh) needs MariaDB in Docker and runs separately.
# Usage: tools/run_tests.sh [--deny-file FILE]     (exit 0 = all green)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
DENY=()
if [ "${1:-}" = "--deny-file" ] && [ -n "${2:-}" ]; then DENY=(--deny-file "$2"); fi
fail=0
step() { printf '== %s\n' "$1"; }
run() { if "$@"; then echo "   ok"; else echo "   FAILED: $*"; fail=1; fi; }

step "public tree check: its own tests"
run python3 -I -B tools/test_check_public.py
step "public tree check"
if [ "$(git -C "$ROOT" rev-parse --show-toplevel 2>/dev/null)" = "$ROOT" ]; then
  run python3 -I -B tools/check_public.py --root . --git "${DENY[@]}"
else
  run python3 -I -B tools/check_public.py --root . "${DENY[@]}"
fi
step "distribution check"
run python3 -B tools/test_public_distribution.py
step "design package equals its manifest"
run python3 -I -B tools/pin_design.py --verify --out console/static/theme/redimo
step "attribution (ADDITIONAL-TERMS.md)"
run python3 -B tools/test_attribution.py
step "page script syntax"
if command -v node >/dev/null 2>&1; then
  tmp="$(mktemp -d)"; cp foundation/app.js "$tmp/app.mjs"
  run node --check "$tmp/app.mjs"
  rm -f "$tmp/app.mjs"; rmdir "$tmp"
else
  echo "   skipped: node is not installed"
fi
[ "$fail" -eq 0 ] && echo "ALL GREEN" || echo "SOME TESTS FAILED"
exit "$fail"
