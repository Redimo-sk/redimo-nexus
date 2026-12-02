#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
if [[ ${1:-} != --inside ]]; then
    [[ $EUID = 0 && $# = 1 && -d $1 ]]
    exec unshare --mount --net --fork bash "$0" --inside "$(realpath -- "$1")"
fi
[[ $EUID = 0 && $# = 2 && $(stat -Lc %i /proc/self/ns/mnt) != $(stat -Lc %i /proc/1/ns/mnt) ]]
mount --make-rprivate /
ip link set lo up
mount -t tmpfs -o size=600m,mode=755 tmpfs /opt
repo=$(cd -- "$(dirname -- "$0")/.." && pwd)
bash "$repo/foundation/install-mistral-chat.sh" --wheelhouse "$2"
bash "$repo/foundation/install-mistral-chat.sh" --wheelhouse "$2"
python3 -B "$repo/tools/test_mistral_chat.py"
