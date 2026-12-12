#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Skúška tools/vm119/preinstalacia-brany.sh (2001161) na kópii stromu: náhradný systemctl a inštalátor, nič zo systému.
# Spúšťa sa len v jednorazovom kontajneri dielne ako root:  bash tools/test-preinstalacia-brany.sh [skript]
set -u
export LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin
TOP=$(cd "$(dirname "$0")/.." && pwd)
SKRIPT=${1:-$TOP/tools/vm119/preinstalacia-brany.sh}
B=$(/usr/bin/python3 -IB -c "import sys; sys.path.insert(0,'$TOP/foundation'); import install_grokbot as g; print(g.BUNDLE)")
fail=0
bod() { if [ "$2" = 0 ]; then echo "OK   $1"; else echo "ZLE  $1"; fail=1; fi; }
priprav() {   # $1 = cesta ExecStart brány pred behom
    T=$(mktemp -d); export ROOT=$T
    mkdir -p $T/etc/systemd/system $T/etc/redimo-nexus $T/etc/redimo-nexus-brana-boti $T/state
    for u in redimo-nexus-most.service redimo-nexus-brana-boti.service; do
        printf '# predosly balik\nExecStart=%s x\n' "$1" > $T/etc/systemd/system/$u
    done
    printf 'NEXUS_BRANA_URL=\nNEXUS_MOST_ULOZISKO=nexus\nNEXUS_BRANA_BEZ_ADRESY=1\n' > $T/etc/redimo-nexus-brana-boti/brana.env
    chmod 0600 $T/etc/redimo-nexus-brana-boti/brana.env
    cat > $T/systemctl <<EOF
#!/bin/bash
case "\$1" in
show) echo "{ path=\$(sed -n 's/^ExecStart=\\([^ ]*\\).*/\\1/p' $T/etc/systemd/system/\$5) ; argv[]=x }";;
is-active) exit 0;;
*) echo "\$*" >> $T/state/volania;;
esac
EOF
    cat > $T/install <<EOF
#!/bin/bash
# náhrada install_grokbot.py: nový balík, jednotky, uid vlastníka; INSTAL_ZLE=1 zlyhá po zmene
for u in redimo-nexus-most.service redimo-nexus-brana-boti.service; do
    printf '# balik $B\nExecStart=/opt/nexus-grokbot/$B/venv/bin/python x\n' > $T/etc/systemd/system/\$u
done
f=$T/etc/redimo-nexus-brana-boti/brana.env; t=\$(mktemp -p $T/etc/redimo-nexus-brana-boti)
{ cat \$f; echo NEXUS_BRANA_VLASTNIK_UID=0,1000; } > \$t; chmod 0600 \$t; mv \$t \$f
[ "\${INSTAL_ZLE:-0}" = 1 ] && { echo "chyba"; exit 1; }
echo local_gateway_internal
EOF
    chmod +x $T/systemctl $T/install
    export SYSTEMCTL=$T/systemctl INSTALL=$T/install REL=$TOP/foundation
}
odtlacok() { (cd $ROOT && find etc state -type f ! -name volania | sort | xargs sha256sum); }

priprav /opt/nexus-grokbot/6723a7d6/venv/bin/python
pred=$(odtlacok); out=$(bash "$SKRIPT" kontrola 2>&1); rc=$?
bod "kontrola na produktovej bráne: PASS, nič sa nezmenilo" $([ $rc = 0 ] && [ "$(odtlacok)" = "$pred" ] && echo 0 || { echo "$out" >&2; echo 1; })
priprav /opt/redimo-nexus-brana-boti/venv/bin/python
out=$(bash "$SKRIPT" instalacia 2>&1); rc=$?
bod "ručná brána: odmietne (najprv prevod-brany-r6a3e.sh), nič sa nezmenilo" $([ $rc = 1 ] && echo "$out" | grep -q "prevod-brany-r6a3e" \
    && [ ! -e $ROOT/etc/redimo-nexus-brana-boti/brana.env.pred-* ] && echo 0 || { echo "$out" >&2; echo 1; })
priprav /opt/nexus-grokbot/6723a7d6/venv/bin/python
out=$(bash "$SKRIPT" instalacia 2>&1); rc=$?
C=$(echo "$out" | sed -n 's/^CAS \([0-9TZ]*\) .*/\1/p')
bod "inštalácia: PASS, uid vlastníka (0,1000), zálohy, rovnaké práva" $([ $rc = 0 ] && [ -n "$C" ] \
    && grep -qx "NEXUS_BRANA_VLASTNIK_UID=0,1000" $ROOT/etc/redimo-nexus-brana-boti/brana.env \
    && [ -f $ROOT/etc/redimo-nexus-brana-boti/brana.env.pred-$C ] && [ "$(stat -c %a $ROOT/etc/redimo-nexus-brana-boti/brana.env)" = 600 ] && echo 0 || { echo "$out" >&2; echo 1; })
pred_inst=$(cd $ROOT && sha256sum etc/redimo-nexus-brana-boti/brana.env.pred-$C | cut -d" " -f1)
out=$(bash "$SKRIPT" navrat "$C" 2>&1); rc=$?
bod "návrat po inštalácii: brana.env, jednotky a balík ako predtým" $([ $rc = 0 ] \
    && [ "$(sha256sum < $ROOT/etc/redimo-nexus-brana-boti/brana.env | cut -d' ' -f1)" = "$pred_inst" ] \
    && grep -q "predosly balik" $ROOT/etc/systemd/system/redimo-nexus-brana-boti.service && echo 0 || { echo "$out" >&2; echo 1; })
priprav /opt/nexus-grokbot/6723a7d6/venv/bin/python
pred=$(cd $ROOT && sha256sum etc/systemd/system/*.service etc/redimo-nexus-brana-boti/brana.env)
out=$(INSTAL_ZLE=1 bash "$SKRIPT" instalacia 2>&1); rc=$?
bod "zlyhaná inštalácia: automatický návrat (rc 3), jednotky a brana.env presne ako predtým" $([ $rc = 3 ] \
    && [ "$(cd $ROOT && sha256sum etc/systemd/system/*.service etc/redimo-nexus-brana-boti/brana.env)" = "$pred" ] && echo 0 || { echo "$out" >&2; echo 1; })
[ $fail = 0 ] && echo "VYSLEDOK PASS" || echo "VYSLEDOK FAIL"
exit $fail
