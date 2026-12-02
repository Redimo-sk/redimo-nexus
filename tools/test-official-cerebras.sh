#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
root=$(cd -- "$(dirname -- "$0")/.." && pwd)
if [[ ${1:-} != --inside ]]; then
    [[ $EUID = 0 && $# = 1 && -d $1 ]]
    exec unshare --mount --net --propagation private /bin/bash "$0" --inside "$(realpath -- "$1")"
fi
ip link set lo up
mount -t tmpfs -o mode=0755 tmpfs /opt
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj '/CN=Nexus fixture CA' -keyout ca.key -out ca.pem 2>/dev/null
openssl req -new -newkey rsa:2048 -nodes -subj '/CN=api.cerebras.ai' -keyout leaf.key -out leaf.csr 2>/dev/null
echo 'subjectAltName=DNS:api.cerebras.ai' > extensions
openssl x509 -req -in leaf.csr -days 1 -CA ca.pem -CAkey ca.key -CAcreateserial -extfile extensions -out leaf.crt 2>/dev/null
printf '%s\n' '127.0.0.1 localhost api.cerebras.ai' > hosts
mount --bind hosts /etc/hosts
mount --bind ca.pem /etc/ssl/certs/ca-certificates.crt
bash "$root/foundation/install-cerebras.sh" --wheelhouse "$2"
bash "$root/foundation/install-cerebras.sh" --wheelhouse "$2"
python3 -IB "$root/tools/test_cerebras_sdk.py" "$work"
printf 'changed' >> /opt/redimo-nexus/providers/cerebras-sdk-2.0.0/cerebras/cloud/sdk/_client.py
if bash "$root/foundation/install-cerebras.sh" --wheelhouse "$2" >/dev/null 2>&1; then exit 1; fi
echo 'Official SDK verified installation, account, response, billing isolation and tamper rejection.'
