#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
test_dir=$(cd -- "$(dirname -- "$0")" && pwd)
if [[ ${1:-} != --inside ]]; then
    [[ ( $# = 1 || $# = 4 || ( $# = 3 && $2 = billing ) || ( $# = 2 && $2 = registration ) ) && -f $1 && $EUID = 0 ]]
    exec unshare --mount --net --propagation private /bin/bash "$0" --inside "$(realpath -- "$1")" "${@:2}"
fi
mount -t tmpfs -o mode=0755 tmpfs /opt
ip link set lo up
bash "$test_dir/../foundation/install-grok.sh" --artifact "$2"
if [[ ${3:-} != billing && ${3:-} != registration ]]; then
    setpriv --reuid=nobody --regid=nogroup --clear-groups --bounding-set=-all python3 -IB "$test_dir/test_grok_native.py"
fi

# Only this namespace trusts the throwaway device issuer.
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj '/CN=Nexus fixture CA' -keyout ca.key -out ca.pem 2>/dev/null
openssl req -new -newkey rsa:2048 -nodes -subj '/CN=auth.x.ai' -keyout leaf.key -out leaf.csr 2>/dev/null
echo 'subjectAltName=DNS:auth.x.ai,DNS:accounts.x.ai,DNS:cli-chat-proxy.grok.com,DNS:api.x.ai' > extensions
openssl x509 -req -in leaf.csr -days 1 -CA ca.pem -CAkey ca.key -CAcreateserial -extfile extensions -out leaf.crt 2>/dev/null
echo '127.0.0.1 localhost auth.x.ai accounts.x.ai cli-chat-proxy.grok.com api.x.ai' > hosts
mount --bind hosts /etc/hosts
mount --bind ca.pem /etc/ssl/certs/ca-certificates.crt
if [[ ${3:-} = registration ]]; then
    python3 -B "$test_dir/test_grok_registration.py" "$work"
elif [[ ${3:-} = billing ]]; then
    python3 -B "$test_dir/test_grok_billing.py" "$work" "$4"
elif [[ $# = 5 ]]; then
    GROK_FIXTURE_TLS="$work" python3 -B "$test_dir/test_codex_k1_pilot.py" "$3" "$4" "$5" grok
else
    python3 -IB "$test_dir/test_grok_device.py" "$work"
fi
