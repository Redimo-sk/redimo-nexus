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
app=/opt/nexus-grokbot/f46f452c
# This isolation check also prevents replacing an existing operator origin, connection or test state.
[[ ! -e $app && ! -e $conf && ! -e /var/lib/redimo-nexus-brana-boti/brana.sqlite ]]
python3 -B tools/test_grokbot_install.py
python3 -IB "$active/install_grokbot.py"
[[ $(cat /etc/redimo-nexus/grokbot-preparation) = customer_https_origin_required ]]
systemctl is-active --quiet redimo-nexus-most.service
! systemctl is-active --quiet redimo-nexus-brana-boti.service
# .test is a reserved DNS suffix. There is no public relay and no cloud pairing.
printf '%s\n' '# Synthetic local-only origin for disposable QA' >>"$conf"
sed -i 's|^NEXUS_BRANA_URL=$|NEXUS_BRANA_URL=https://gateway.example.test|' "$conf"
python3 -IB "$active/install_grokbot.py"
[[ $(cat /etc/redimo-nexus/grokbot-preparation) = local_gateway_active ]]
for u in redimo-nexus-most redimo-nexus-brana-boti; do systemctl is-active --quiet "$u"; done
state=/var/lib/redimo-nexus-brana-boti/brana.sqlite
[[ -f $state ]]
procs(){ systemctl show redimo-nexus-most.service redimo-nexus-brana-boti.service -p MainPID --value; }
before=$(procs)
cfg=$(sha256sum "$conf")
inode=$(stat -c '%d:%i:%U:%G:%a' "$state")
python3 -IB "$active/install_grokbot.py"
[[ $(procs) = "$before" && $(sha256sum "$conf") = "$cfg" && $(stat -c '%d:%i:%U:%G:%a' "$state") = "$inode" ]]
cd "$active"
runuser -u nexus-console -- python3 -IB -c 'import sys;sys.path.insert(0,sys.argv[1]);import grokbot_bridge_probe as g; assert all(g.verified(k) for k in g.UNITS)' "$active"
cd "$root"
# Existing K7 tests already create their own mount/network namespaces and temporary databases.
export K7_PYTHON="$app/venv/bin/python"
"$K7_PYTHON" -IB -c 'import importlib.metadata as m,platform;print(platform.python_version(),*(f"{n}={m.version(n)}" for n in ("mcp","httpx","starlette","uvicorn","pymysql")))'
mariadb --version
bash tools/test-manager-bootstrap.sh k7-two-bots
bash tools/test-manager-bootstrap.sh k7-bot-connect
printf '%s\n' 'PASS real local services, unchanged PIDs, configuration and state inode after repeat, K7 QA. No first-party account or public TLS tested.'

