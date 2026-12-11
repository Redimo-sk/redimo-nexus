#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Run only inside the assigned disposable Ubuntu/systemd QA with this release active.
# The QA owner creates /run/nexus-isolated-qa/allow-grokbot-install there. Never run on a customer machine.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
[[ $EUID = 0 && $(cat /proc/1/comm) = systemd && -f /run/nexus-isolated-qa/allow-grokbot-install ]]
root=$(git rev-parse --show-toplevel)
cd "$root"
active=$(readlink -e /opt/redimo-nexus/current)
[[ -n "$active" && -e "$active/install_grokbot.py" ]]
cmp "$active/SHA256SUMS" "$root/foundation/SHA256SUMS"
(cd "$active" && sha256sum --strict --check --quiet SHA256SUMS)
conf=/etc/redimo-nexus-brana-boti/brana.env
app=/opt/nexus-grokbot/6723a7d6
# This isolation check also prevents replacing an existing operator origin, connection or test state.
[[ ! -e $app && ! -e $conf && ! -e /var/lib/redimo-nexus-brana-boti/brana.sqlite ]]
python3 -B tools/test_grokbot_install.py
# Run K7 against the release's pinned wheels before its services or gateway account exist.
# Use a private test venv accessible to the fixture UIDs, independently of the product venv.
(
    umask 022
    qa=$(mktemp -d)
    trap 'rm -rf -- "$qa"' EXIT
    python3 -IB - "$active" "$qa" <<'PY'
from pathlib import Path
import sys
source, dest = map(Path, sys.argv[1:])
sys.path.insert(0, str(source))
from install_grokbot import wheels
wheels(source, dest)
PY
    python3 -Im venv "$qa/venv"
    export K7_PYTHON="$qa/venv/bin/python"
    "$K7_PYTHON" -Im pip --isolated --disable-pip-version-check install --no-index --no-cache-dir \
        --only-binary=:all: --require-hashes --find-links "$qa" -r "$active/grokbot-wheels.lock"
    chmod 0711 "$qa"
    "$K7_PYTHON" -IB -c 'import importlib.metadata as m,platform;print(platform.python_version(),*(f"{n}={m.version(n)}" for n in ("mcp","httpx","starlette","uvicorn","pymysql")))'
    mariadb --version
    bash tools/test-manager-bootstrap.sh k7-two-bots
    bash tools/test-manager-bootstrap.sh k7-bot-connect
)
python3 -IB "$active/install_grokbot.py"
[[ $(cat /etc/redimo-nexus/grokbot-preparation) = customer_https_origin_required ]]
systemctl is-active --quiet redimo-nexus-most.service
# B1: the launcher account (system, no shell) and its enabled unit; the gateway files of this release in the new bundle.
[[ $(getent passwd nexus-grok-nexus | cut -d: -f7) = /usr/sbin/nologin ]]
systemctl is-enabled --quiet redimo-nexus-grok-nexus.service
cmp "$active/redimo-nexus-grok-nexus.service" /etc/systemd/system/redimo-nexus-grok-nexus.service
cmp "$active/grokbot-k7-brana_boti.py" "$app/brana_boti.py"
if systemctl is-active --quiet redimo-nexus-brana-boti.service; then
    echo "Gateway unexpectedly active before HTTPS origin" >&2
    exit 1
fi
# .test is a reserved DNS suffix. There is no public relay and no cloud pairing.
printf '%s\n' '# Synthetic local-only origin for disposable QA' >>"$conf"
sed -i 's|^NEXUS_BRANA_URL=$|NEXUS_BRANA_URL=https://gateway.example.test|' "$conf"
python3 -IB "$active/install_grokbot.py"
[[ $(cat /etc/redimo-nexus/grokbot-preparation) = local_gateway_active ]]
for u in redimo-nexus-most redimo-nexus-brana-boti; do systemctl is-active --quiet "$u"; done
# B1 socket of the gateway exists (the launcher account existed when the gateway started)
[[ -S /run/redimo-nexus-brana-boti/b1.sock ]]
state=/var/lib/redimo-nexus-brana-boti/brana.sqlite
[[ -f $state ]]
procs(){ systemctl show redimo-nexus-most.service redimo-nexus-brana-boti.service redimo-nexus-grok-nexus.service -p MainPID --value; }
before=$(procs)
cfg=$(sha256sum "$conf")
inode=$(stat -c '%d:%i:%U:%G:%a' "$state")
python3 -IB "$active/install_grokbot.py"
[[ $(procs) = "$before" && $(sha256sum "$conf") = "$cfg" && $(stat -c '%d:%i:%U:%G:%a' "$state") = "$inode" ]]
cd "$active"
runuser -u nexus-console -- python3 -IB -c 'import sys;sys.path.insert(0,sys.argv[1]);import grokbot_bridge_probe as g; assert all(g.verified(k) for k in g.UNITS)' "$active"
cd "$root"
printf '%s\n' 'PASS real local services, unchanged PIDs, configuration and state inode after repeat, K7 QA. No first-party account or public TLS tested.'

