#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
# No mount or network change on the host. A fresh user + mount + network namespace is mandatory.
base=$(cd -- "$(dirname -- "$0")" && pwd)
if [[ ${1:-} != --inside ]]; then
    command -v unshare >/dev/null
    exec unshare --user --map-root-user --mount --net --propagation private bash "$0" --inside "$(readlink /proc/self/ns/net)" "$(readlink /proc/self/ns/mnt)"
fi
[[ $(readlink /proc/self/ns/net) != "$2" && $(readlink /proc/self/ns/mnt) != "$3" ]]
[[ $(ip -o link show | wc -l) == 1 ]]
ip link set lo up
mount -t tmpfs -o mode=1777 tmpfs /tmp
temp=$(mktemp -d)
printf '%s\n' '127.0.0.1 localhost api.mistral.ai' > "$temp/hosts"
mount --bind "$temp/hosts" /etc/hosts
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj '/CN=api.mistral.ai' \
 -addext 'subjectAltName=DNS:api.mistral.ai' -keyout "$temp/server.key" -out "$temp/server.crt" >/dev/null 2>&1
mount --bind "$temp/server.crt" /etc/ssl/certs/ca-certificates.crt
python3 -IB "$base/test_mistral_k9_offline.py" "$temp"
