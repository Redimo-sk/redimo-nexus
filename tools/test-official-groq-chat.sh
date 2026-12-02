#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Requires Ubuntu 24.04, local verified artifacts, root and unshare. No external traffic.
set -euo pipefail
foundation=$(cd -- "$(dirname "$0")/../foundation" && pwd)
script=$(realpath "$0")
cache=$(realpath "${1:?Usage: test-official-groq-chat.sh ARTIFACT_DIRECTORY}")
if [[ ${2-} != --isolated ]]; then
    exec unshare --mount --net --pid --fork --mount-proc --kill-child bash "$script" "$cache" --isolated
fi
mount --make-rprivate /
ip link set lo up
mount -t tmpfs -o mode=0755 tmpfs /opt
mount -t tmpfs -o mode=0755 tmpfs /run
mkdir -m 0700 /run/redimo-nexus
chown nobody:nogroup /run/redimo-nexus
work=$(mktemp -d)
chmod 0755 "$work"
server=
cleanup() {
    if [[ -n $server ]]; then kill "$server" 2>/dev/null || true; wait "$server" 2>/dev/null || true; fi
    rm -rf -- "$work"
}
trap cleanup EXIT
printf '127.0.0.1 localhost api.groq.com\n' > "$work/hosts"
mount --bind "$work/hosts" /etc/hosts
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj '/CN=api.groq.com' -addext 'subjectAltName=DNS:api.groq.com' -keyout "$work/key.pem" -out "$work/cert.pem" 2>/dev/null
touch "$work/scenario" "$work/observations"
chown nobody:nogroup "$work/scenario"
bash "$foundation/install-groq-chat.sh" --wheelhouse "$cache"
bash "$foundation/install-groq-chat.sh" --wheelhouse "$cache"
test_script="$(dirname "$script")/test_groq_chat.py"
python3 -IB "$test_script" "$foundation" "$work" serve &
server=$!
for ((i=0;i<100;i++)); do [[ -f $work/listening ]] && break; sleep .1; done
test -f "$work/listening"
setpriv --reuid=nobody --regid=nogroup --clear-groups --bounding-set=-all /usr/bin/python3 -IB "$test_script" "$foundation" "$work"
