#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Disposable Linux QA, Python 3.12 x86_64, root, pinned offline wheelhouse.
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
[[ $EUID = 0 && $# = 1 && -d $1 ]]
exec unshare --mount --net --propagation private /bin/bash -s -- "$here" "$(realpath -- "$1")" <<'PRIVATE_QA'
set -euo pipefail
here=$1
ip link set lo up
mount -t tmpfs -o mode=0755 tmpfs /opt
umask 022
base=/opt/redimo-nexus/current
install -d -m 0755 "$base" /opt/qa/adapters
for name in k9_runtime.py k9_protocol.py local_vault.py k9-methods.json provider-access.json \
            cerebras_sdk.py cerebras-sdk-lock.json install-cerebras.sh install_cerebras.py; do
    install -m 0644 "$here/../foundation/$name" "$base/$name"
done
install -m 0755 "$here/../foundation/k9-adapter-cerebras_vault_api.py" /opt/qa/adapters/cerebras_vault_api
bash "$base/install-cerebras.sh" --wheelhouse "$2"
tls=$(mktemp -d /opt/qa/tls.XXXXXX)
cd "$tls"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj '/CN=Nexus QA CA' \
        -keyout ca.key -out ca.pem 2>/dev/null
openssl req -new -newkey rsa:2048 -nodes -subj '/CN=api.cerebras.ai' \
        -keyout leaf.key -out leaf.csr 2>/dev/null
echo 'subjectAltName=DNS:api.cerebras.ai' > extensions
openssl x509 -req -in leaf.csr -days 1 -CA ca.pem -CAkey ca.key -CAcreateserial \
        -extfile extensions -out leaf.crt 2>/dev/null
printf '%s\n' '127.0.0.1 localhost api.cerebras.ai' > hosts
mount --bind hosts /etc/hosts
mount --bind ca.pem /etc/ssl/certs/ca-certificates.crt
exec /usr/bin/python3 -IB "$here/test_cerebras_k9_worker.py" "$tls" /opt/qa
PRIVATE_QA
