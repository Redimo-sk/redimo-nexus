#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
if [[ ${1:-} != --inside ]]; then
    [[ $EUID = 0 && $# = 0 ]]
    exec unshare --mount --propagation private /bin/bash "$0" --inside
fi
mount -t tmpfs -o mode=0755 tmpfs /opt
bash "$here/../foundation/install-groq.sh"
# Shut off networking for the independent personal terminal smoke.
unshare --net bash -c 'ip link set lo up;exec setpriv --reuid=nobody --regid=nogroup --clear-groups --bounding-set=-all /usr/bin/python3 -I -B "$1"' _ "$here/test_groq_personal.py"
printf x >> /opt/redimo-nexus-groq/1.0.2/app/dist/core/cli.js
if bash "$here/../foundation/install-groq.sh";then exit 1;fi
echo 'PASS isolated installation and corruption rejection.'
