#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
#
# Packaging test of install-brana-botov.sh (row 2000855). Runs ONLY as root in a disposable Ubuntu 24.04 container
# without network, for example:
#   docker run --rm --network none -v "$PWD:/w:ro" -v "$WHEELS:/wh:ro" -w /w redimo-nexus-k7-test:24.04 \
#       bash tools/test-install-brana.sh /wh --disposable-container
# The real bridge (most.py, sqlite store) and the real gateway (brana_boti.py) are started from the installed units'
# ExecStart lines by a small service-manager wrapper (no systemd in the container). MariaDB is not part of this test:
# the account check is answered by a stub, and the bridge runs with the sqlite store.
set -euo pipefail
repo=$(cd -- "$(dirname "$0")/.." && pwd)
wheels=$(realpath -e "${1:?pass the wheelhouse directory}")
[[ ${2-} = --disposable-container && $EUID = 0 && -f /.dockerenv ]] || { echo "run only as root in a disposable container" >&2; exit 2; }

pick() {  # release file: foundation/ first (after integration), else brana-botov/ (source of truth)
    for d in "$repo/foundation" "$repo/brana-botov" "$repo/brana-botov/systemd"; do
        if [[ -f $d/$1 ]]; then printf '%s\n' "$d/$1"; return; fi
    done
    echo "missing release file $1" >&2; exit 2
}
names=(install-brana-botov.sh brana-runtime.lock brana.env.priklad brana_boti.py most.py texty.py ulozisko_brany.py nexus-bot
       redimo-nexus-most.service redimo-nexus-brana-boti.service)
release() {  # release <dir> : a release directory with SHA256SUMS, made current
    local dir=/opt/redimo-nexus/$1
    mkdir -p "$dir"
    for n in "${names[@]}"; do cp "$(pick "$n")" "$dir/$n"; done
    (cd "$dir" && sha256sum -- "${names[@]}" > SHA256SUMS)
    ln -sfn "$dir" /opt/redimo-nexus/current
}
reseal() { (cd "/opt/redimo-nexus/$1" && sha256sum -- "${names[@]}" > SHA256SUMS); }

# --- service manager wrapper: starts the unit's real ExecStart as the unit's user ---
mkdir -p /tmp/commands /run/fake-systemd /run/lock
cat > /tmp/commands/systemctl <<'SH'
#!/bin/bash
set -eu
log=/run/fake-systemd/calls; echo "$*" >> "$log"
unitfile() { echo "/etc/systemd/system/$1"; }
start() {
    local u=$1 f; f=$(unitfile "$u"); test -f "$f"
    if [[ -f /run/fake-systemd/$u.pid ]] && kill -0 "$(cat /run/fake-systemd/$u.pid)" 2>/dev/null; then return; fi
    install -d -o redimo-nexus-brana -g redimo-nexus-brana -m 0750 /run/redimo-nexus-brana-boti
    install -d -o redimo-nexus-brana -g redimo-nexus-brana -m 0700 /var/lib/redimo-nexus-most /var/lib/redimo-nexus-brana-boti
    local cmd; cmd=$(sed -n 's/^ExecStart=//p' "$f")
    # like systemd: the service inherits no descriptor of the caller (the installer's lock is fd 8)
    ( for fd in $(ls /proc/self/fd); do [[ $fd -le 2 ]] || eval "exec $fd>&-" 2>/dev/null || true; done
      set -a; . /etc/redimo-nexus-brana-boti/brana.env; set +a
      export NEXUS_MOST_ULOZISKO=sqlite   # no MariaDB in this test (see header)
      cd "$(sed -n 's/^WorkingDirectory=//p' "$f")"
      exec runuser -u redimo-nexus-brana -- $cmd ) >> "/run/fake-systemd/$u.out" 2>&1 &
    echo $! > "/run/fake-systemd/$u.pid"
}
stop() { local p=/run/fake-systemd/$1.pid; if [[ -f $p ]]; then kill "$(cat "$p")" 2>/dev/null || true; rm -f "$p"; sleep 1; fi; }
case "$1" in
  daemon-reload) ;;
  enable) shift; now=0; [[ $1 = --now ]] && { now=1; shift; }
          for u in "$@"; do touch "/run/fake-systemd/$u.enabled"; [[ $now = 0 ]] || start "$u"; done ;;
  try-restart) shift; for u in "$@"; do if [[ -f /run/fake-systemd/$u.pid ]]; then stop "$u"; start "$u"; fi; done ;;
  is-active) [[ $2 = --quiet ]] && shift; sleep 3; kill -0 "$(cat "/run/fake-systemd/$2.pid")" 2>/dev/null ;;
  *) exit 2 ;;
esac
SH
cat > /tmp/commands/mysql <<'SH'
#!/bin/sh
echo "${FAKE_MYSQL_COUNT:-1}"
SH
chmod 0755 /tmp/commands/systemctl /tmp/commands/mysql
export PATH=/tmp/commands:/usr/sbin:/usr/bin:/sbin:/bin HOME=/tmp LANG=C.UTF-8

snapshot() {  # every managed path: type, link target, mode, owner, content hash; plus the service account
    {
        find /opt/redimo-nexus-brana-boti /etc/systemd/system /etc/redimo-nexus-brana-boti /usr/local/sbin \
             -path '*/__pycache__' -prune -o -printf '%p %y %l %m %u:%g\n' 2>/dev/null | LC_ALL=C sort
        find /opt/redimo-nexus-brana-boti /etc/systemd/system /etc/redimo-nexus-brana-boti -path '*/__pycache__' -prune \
             -o -type f -print0 2>/dev/null | LC_ALL=C sort -z | xargs -0 -r sha256sum
        getent passwd redimo-nexus-brana || true
    } | sha256sum
}
run() { bash /opt/redimo-nexus/current/install-brana-botov.sh --wheelhouse "$wheels"; }
fails() { local want=$1; shift; set +e; "$@" > /tmp/out 2>&1; local rc=$?; set -e; [[ $rc = "$want" ]] || { cat /tmp/out; echo "expected rc $want, got $rc" >&2; exit 1; }; }
health() { python3 -IB - "$@" <<'PY'
import sys, time, urllib.request
for _ in range(20):
    try:
        r = urllib.request.Request("http://127.0.0.1:%s/zdravie" % sys.argv[1], headers={"Host": sys.argv[2]})
        if urllib.request.urlopen(r, timeout=3).status == 200:
            sys.exit(0)
    except Exception:
        pass
    time.sleep(1)
sys.exit("no /zdravie 200 on port %s" % sys.argv[1])
PY
}
ok() { echo "OK $*"; }

release rel-a
B=/opt/redimo-nexus-brana-boti

# 6 (first, on a clean machine): a manual gateway (plain files) stops the installer without any change
mkdir -p $B && chmod 0755 $B && echo manual > $B/brana_boti.py
s0=$(snapshot); fails 3 run; [[ $(snapshot) = "$s0" ]]; grep -q "Nothing was changed" /tmp/out
! getent passwd redimo-nexus-brana >/dev/null
rm -rf $B
ok "6 manual install (plain file) refused without change, owner step printed"

# 6b: missing database account (Nexus mode) stops the installer before the revision is built
s0=$(snapshot); FAKE_MYSQL_COUNT=0 fails 4 run; [[ $(snapshot) = "$s0" && ! -e $B/aktivna ]]
ok "6b missing database account from 0076 refused without change"

# 1 clean install: bridge running, gateway disabled, template without secret, links and seal
run > /tmp/out
rev=$(readlink $B/aktivna); [[ $rev =~ ^r-[0-9a-f]{12}$ ]]
for n in brana_boti.py most.py texty.py ulozisko_brany.py nexus-bot venv; do [[ $(readlink $B/$n) = aktivna/$n ]]; done
(cd $B/$rev && sha256sum --strict -c seal.sha256 >/dev/null)
[[ $(readlink /usr/local/sbin/nexus-bot) = $B/nexus-bot ]]
[[ $(stat -c '%a %U:%G' /etc/redimo-nexus-brana-boti/brana.env) = "640 root:redimo-nexus-brana" ]]
! grep -q '^NEXUS_BRANA_URL=' /etc/redimo-nexus-brana-boti/brana.env
grep -qx 'NEXUS_MOST_ULOZISKO=nexus' /etc/redimo-nexus-brana-boti/brana.env
for u in redimo-nexus-most.service redimo-nexus-brana-boti.service; do cmp /etc/systemd/system/$u /opt/redimo-nexus/current/$u; done
health 8770 127.0.0.1:8770
[[ -f /run/fake-systemd/redimo-nexus-most.service.enabled && ! -e /run/fake-systemd/redimo-nexus-brana-boti.service.enabled ]]
grep -q "gateway off until the owner sets a public address" /tmp/out
ok "1 clean install: $rev, bridge healthy over the installed links, gateway disabled, brana.env 0640 without public address"

# 2 with a public address the gateway is enabled and answers
printf 'NEXUS_BRANA_URL=https://brana.test\n' >> /etc/redimo-nexus-brana-boti/brana.env
run > /tmp/out
health 8766 brana.test
[[ -f /run/fake-systemd/redimo-nexus-brana-boti.service.enabled ]]
ok "2 with NEXUS_BRANA_URL both units active, gateway /zdravie 200"

# 3 second run changes nothing and restarts nothing
s1=$(snapshot); : > /run/fake-systemd/calls; run > /tmp/out
[[ $(snapshot) = "$s1" ]]; ! grep -q try-restart /run/fake-systemd/calls
ok "3 rerun: no change, no restart"

# 4 a unit changed on the machine stops the installer without change
echo '# local edit' >> /etc/systemd/system/redimo-nexus-most.service
s2=$(snapshot); fails 3 run; [[ $(snapshot) = "$s2" ]]
sed -i '$ d' /etc/systemd/system/redimo-nexus-most.service; cmp /etc/systemd/system/redimo-nexus-most.service /opt/redimo-nexus/current/redimo-nexus-most.service
ok "4 locally changed unit refused without change"

# 5 a wrong hash in the lock stops the installer; nothing is switched, no stage or revision is left behind
release rel-b
zeros=$(printf '0%.0s' {1..64})
sed -i "0,/--hash=sha256:[0-9a-f]\{64\}/s//--hash=sha256:$zeros/" /opt/redimo-nexus/rel-b/brana-runtime.lock
grep -q "sha256:$zeros" /opt/redimo-nexus/rel-b/brana-runtime.lock
printf '\n# rel-b\n' >> /opt/redimo-nexus/rel-b/texty.py; reseal rel-b
s3=$(snapshot); fails 1 run; [[ $(snapshot) = "$s3" && $(readlink $B/aktivna) = "$rev" ]]
! compgen -G "$B/.install.*" >/dev/null
ok "5 wrong lock hash refused: aktivna stays $rev, no stage left"

# 7 upgrade: changed gateway file -> new sealed revision, atomic switch, restart of both, old revision kept (rollback)
release rel-c
printf '\n# rel-c\n' >> /opt/redimo-nexus/rel-c/texty.py; reseal rel-c
: > /run/fake-systemd/calls; run > /tmp/out
rev2=$(readlink $B/aktivna); [[ $rev2 != "$rev" && -d $B/$rev && -d $B/$rev2 ]]
grep -q 'try-restart redimo-nexus-most.service redimo-nexus-brana-boti.service' /run/fake-systemd/calls
health 8770 127.0.0.1:8770; health 8766 brana.test
grep -q '# rel-c' $B/texty.py
ok "7 upgrade $rev -> $rev2: switched by one link, both restarted and healthy, $rev kept for rollback"

echo "PASS: test-install-brana.sh (6, 6b, 1, 2, 3, 4, 5, 7)"
