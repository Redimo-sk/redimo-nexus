#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
#
# The bot gateway and its bridge are developed in brana-botov/ and shipped in the release from foundation/.
# This copies the runtime files from brana-botov/ into foundation/ byte for byte and refreshes their lines in
# foundation/SHA256SUMS and tools/public-foundation-files.txt (installer and lock included). Run it after every change
# in brana-botov/ (for example after merging K7a); tools/test-brana-foundation-sync.sh fails while the copies differ.
#
#   tools/sync-brana-foundation.sh [--check]
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
check=0
[[ ${1:-} = --check ]] && check=1
declare -A copy=(
  [brana_boti.py]=brana-botov/brana_boti.py
  [most.py]=brana-botov/most.py
  [texty.py]=brana-botov/texty.py
  [ulozisko_brany.py]=brana-botov/ulozisko_brany.py
  [nexus-bot]=brana-botov/nexus-bot
  [brana.env.priklad]=brana-botov/brana.env.priklad
  [redimo-nexus-most.service]=brana-botov/systemd/redimo-nexus-most.service
  [redimo-nexus-brana-boti.service]=brana-botov/systemd/redimo-nexus-brana-boti.service
)
own=(brana-runtime.lock install-brana-botov.sh)
names=("${!copy[@]}" "${own[@]}")
bad=0
for name in "${!copy[@]}"; do
  if ! cmp -s "${copy[$name]}" "foundation/$name"; then
    if ((check)); then echo "differs: foundation/$name <- ${copy[$name]}" >&2; bad=1; continue; fi
    install -m "$(stat -c %a "${copy[$name]}")" "${copy[$name]}" "foundation/$name"
  fi
done
sums=$(mktemp); inv=$(mktemp); trap 'rm -f "$sums" "$inv"' EXIT
{
  grep -vE "^[0-9a-f]{64}  ($(IFS='|'; echo "${names[*]//./\\.}"))\$" foundation/SHA256SUMS
  for name in "${names[@]}"; do (cd foundation && sha256sum -- "$name"); done
} | LC_ALL=C sort -k2,2 > "$sums"
# inventory: keep its order, append the names it does not list yet
{
  cat tools/public-foundation-files.txt
  for name in "${names[@]}"; do grep -qxF -- "$name" tools/public-foundation-files.txt || echo "$name"; done | LC_ALL=C sort
} > "$inv"
if ((check)); then
  cmp -s "$sums" foundation/SHA256SUMS || { echo "foundation/SHA256SUMS is not current for the gateway files" >&2; bad=1; }
  cmp -s "$inv" tools/public-foundation-files.txt || { echo "tools/public-foundation-files.txt lacks gateway files" >&2; bad=1; }
  exit $bad
fi
cat "$sums" > foundation/SHA256SUMS
cat "$inv" > tools/public-foundation-files.txt
echo "sync-brana-foundation: ${#names[@]} files current"
