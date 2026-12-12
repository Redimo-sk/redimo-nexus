#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Skúška tools/vm119/preinstalacia-brany.sh (2001161) na kópii stromu: náhradný systemctl, cp a inštalátor, nič zo systému.
# Spúšťa sa len v jednorazovom kontajneri dielne ako root:  bash tools/test-preinstalacia-brany.sh [skript]
set -u
export LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin
TOP=$(cd "$(dirname "$0")/.." && pwd)
SKRIPT=${1:-$TOP/tools/vm119/preinstalacia-brany.sh}
B=$(/usr/bin/python3 -IB -c "import sys; sys.path.insert(0,'$TOP/foundation'); import install_grokbot as g; print(g.BUNDLE)")
fail=0
bod() { if [ "$2" = 0 ]; then echo "OK   $1"; else echo "ZLE  $1"; fail=1; fi; }
priprav() {   # $1 = cesta ExecStart brány pred behom, $2 = riadok NEXUS_BRANA_VLASTNIK_UID pred behom (prázdny = bez riadku)
    unset CP INSTAL_ZLE FAIL_START INSTAL_UID INSTAL_MODE
    T=$(mktemp -d); export ROOT=$T
    mkdir -p $T/etc/systemd/system $T/etc/redimo-nexus $T/etc/redimo-nexus-brana-boti $T/state
    for u in redimo-nexus-most.service redimo-nexus-brana-boti.service; do
        printf '# predosly balik\nExecStart=%s x\n' "$1" > $T/etc/systemd/system/$u
    done
    printf 'NEXUS_BRANA_URL=\nNEXUS_MOST_ULOZISKO=nexus\nNEXUS_BRANA_BEZ_ADRESY=1\n%s' "${2:+$2
}" > $T/etc/redimo-nexus-brana-boti/brana.env
    chmod 0600 $T/etc/redimo-nexus-brana-boti/brana.env
    cat > $T/systemctl <<EOF
#!/bin/bash
echo "\$*" >> $T/state/volania
case "\$1" in
show) echo "{ path=\$(sed -n 's/^ExecStart=\\([^ ]*\\).*/\\1/p' $T/etc/systemd/system/\$5) ; argv[]=x }";;
is-active) exit 0;;
start) [ "\${FAIL_START:-0}" = 1 ] && exit 1; exit 0;;
esac
EOF
    cat > $T/install <<EOF
#!/bin/bash
# náhrada install_grokbot.py: nový balík, jednotky, uid vlastníka; INSTAL_ZLE=1 zlyhá po zmene; INSTAL_UID = nový riadok
echo spustene >> $T/state/instalator
for u in redimo-nexus-most.service redimo-nexus-brana-boti.service; do
    printf '# balik $B\nExecStart=/opt/nexus-grokbot/$B/venv/bin/python x\n' > $T/etc/systemd/system/\$u
done
f=$T/etc/redimo-nexus-brana-boti/brana.env; t=\$(mktemp -p $T/etc/redimo-nexus-brana-boti)
{ grep -v '^NEXUS_BRANA_VLASTNIK_UID=' \$f; echo "NEXUS_BRANA_VLASTNIK_UID=\${INSTAL_UID:-0,1000}"; } > \$t; chmod \${INSTAL_MODE:-0600} \$t; mv \$t \$f
[ "\${INSTAL_ZLE:-0}" = 1 ] && { echo "chyba"; exit 1; }
echo local_gateway_internal
EOF
    # cp, ktorý zlyhá pri kopírovaní do cieľa obsahujúceho \$CP_ZLE (len pre skúšku zlyhanej zálohy)
    cat > $T/cp <<'EOF'
#!/bin/bash
for a in "$@"; do last=$a; done
case "$last" in *"$CP_ZLE"*) exit 1;; esac
exec /bin/cp "$@"
EOF
    chmod +x $T/systemctl $T/install $T/cp
    export SYSTEMCTL=$T/systemctl INSTALL=$T/install REL=$TOP/foundation
}
odtlacok() { (cd $ROOT && find etc state var -type f ! -name volania 2>/dev/null | sort | xargs -r sha256sum; find var 2>/dev/null | sort); }
povodne() { (cd $ROOT && sha256sum etc/systemd/system/*.service etc/redimo-nexus-brana-boti/brana.env; stat -c '%a %U' etc/redimo-nexus-brana-boti/brana.env); }
ukaz() { echo "$1" >&2; echo 1; }

priprav /opt/nexus-grokbot/6723a7d6/venv/bin/python ""
pred=$(odtlacok); out=$(bash "$SKRIPT" kontrola 2>&1); rc=$?
bod "kontrola: PASS, nič sa nezmenilo ani nezapísalo (ani log)" $([ $rc = 0 ] && [ "$(odtlacok)" = "$pred" ] && [ ! -e $ROOT/var ] && echo 0 || ukaz "$out")

priprav /opt/redimo-nexus-brana-boti/venv/bin/python ""
out=$(bash "$SKRIPT" instalacia 2>&1); rc=$?
bod "ručná brána: odmietne (najprv prevod-brany-r6a3e.sh), inštalátor sa nespustil" $([ $rc = 1 ] && echo "$out" | grep -q "prevod-brany-r6a3e" \
    && [ ! -e $ROOT/state/instalator ] && ! ls -d $ROOT/etc/redimo-nexus-brana-boti/zaloha-* >/dev/null 2>&1 && echo 0 || ukaz "$out")

priprav /opt/nexus-grokbot/6723a7d6/venv/bin/python ""
pred=$(povodne); env_pred=$(sha256sum < $ROOT/etc/redimo-nexus-brana-boti/brana.env)
out=$(bash "$SKRIPT" instalacia 2>&1); rc=$?
C=$(echo "$out" | sed -n 's/^CAS \([0-9T-]*\) .*/\1/p')
Z=$ROOT/etc/redimo-nexus-brana-boti/zaloha-$C
bod "inštalácia: PASS, uid vlastníka (0,1000), overená záloha v adresári behu, rovnaké práva" $([ $rc = 0 ] && [ -n "$C" ] \
    && grep -qx "NEXUS_BRANA_VLASTNIK_UID=0,1000" $ROOT/etc/redimo-nexus-brana-boti/brana.env \
    && [ "$(stat -c %a $Z)" = 700 ] && [ "$(sha256sum < $Z/brana.env)" = "$env_pred" ] && [ -f $Z/stav ] \
    && [ "$(stat -c %a $ROOT/etc/redimo-nexus-brana-boti/brana.env)" = 600 ] && echo 0 || ukaz "$out")
out=$(bash "$SKRIPT" navrat "$C" 2>&1); rc=$?
bod "návrat po inštalácii: brana.env (obsah aj práva), jednotky, most aj brána ako predtým" $([ $rc = 0 ] && [ "$(povodne)" = "$pred" ] \
    && grep -q "predosly balik" $ROOT/etc/systemd/system/redimo-nexus-most.service && echo 0 || ukaz "$out")

priprav /opt/nexus-grokbot/6723a7d6/venv/bin/python ""
pred=$(povodne)
out=$(INSTAL_ZLE=1 bash "$SKRIPT" instalacia 2>&1); rc=$?
bod "zlyhaná inštalácia: automatický návrat (rc 3), jednotky a brana.env presne ako predtým" $([ $rc = 3 ] && [ "$(povodne)" = "$pred" ] && echo 0 || ukaz "$out")

priprav /opt/nexus-grokbot/6723a7d6/venv/bin/python ""
pred=$(povodne)
out=$(CP=$ROOT/cp CP_ZLE=/zaloha- bash "$SKRIPT" instalacia 2>&1); rc=$?
bod "zlyhaná záloha: rc 1, inštalátor sa nespustil, nič sa nezmenilo" $([ $rc = 1 ] && [ ! -e $ROOT/state/instalator ] \
    && [ "$(povodne)" = "$pred" ] && echo "$out" | grep -q "záloha zlyhala" && echo 0 || ukaz "$out")

priprav /opt/nexus-grokbot/6723a7d6/venv/bin/python ""
out=$(INSTAL_ZLE=1 FAIL_START=1 bash "$SKRIPT" instalacia 2>&1); rc=$?
bod "zlyhaný štart pri návrate: rc 4 (nie PASS)" $([ $rc = 4 ] && echo "$out" | grep -q "štart mosta a brány zlyhal" && echo 0 || ukaz "$out")

priprav /opt/nexus-grokbot/6723a7d6/venv/bin/python ""
pred=$(povodne)
out=$(INSTAL_ZLE=1 CP=$ROOT/cp CP_ZLE=redimo-nexus-brana-boti.service.po bash "$SKRIPT" instalacia 2>&1); rc=$?
bod "zlyhané odloženie pri návrate: rc 4" $([ $rc = 4 ] && echo "$out" | grep -q "odloženie" && echo 0 || ukaz "$out")

priprav /opt/nexus-grokbot/6723a7d6/venv/bin/python "NEXUS_BRANA_VLASTNIK_UID=1000"
out=$(INSTAL_UID=1000 bash "$SKRIPT" instalacia 2>&1); rc=$?
bod "existujúci platný zoznam bez 0 (1000): PASS, 0 sa nevyžaduje" $([ $rc = 0 ] && echo 0 || ukaz "$out")

priprav /opt/nexus-grokbot/6723a7d6/venv/bin/python "NEXUS_BRANA_VLASTNIK_UID=0,1000,2000"
pred=$(povodne)
out=$(INSTAL_UID=0,1000,3000 bash "$SKRIPT" instalacia 2>&1); rc=$?
bod "inštalátor by odobral uid: FAIL a návrat (rc 3)" $([ $rc = 3 ] && [ "$(povodne)" = "$pred" ] && echo 0 || ukaz "$out")

priprav /opt/nexus-grokbot/6723a7d6/venv/bin/python ""
chmod 0644 $ROOT/etc/redimo-nexus-brana-boti/brana.env
out=$(INSTAL_MODE=0640 bash "$SKRIPT" instalacia 2>&1); rc=$?
bod "voľnejšie práva 0644 sprísnené inštalátorom na 0640: PASS" $([ $rc = 0 ] && echo "$out" | grep -q "sprísnené na 640" && echo 0 || ukaz "$out")

priprav /opt/nexus-grokbot/6723a7d6/venv/bin/python ""
out=$(INSTAL_MODE=0644 bash "$SKRIPT" instalacia 2>&1); rc=$?
bod "inštalátor by práva uvoľnil (0600 -> 0644): FAIL a návrat (rc 3)" $([ $rc = 3 ] && echo 0 || ukaz "$out")

priprav /opt/nexus-grokbot/6723a7d6/venv/bin/python ""
mkdir -p -m 0700 $ROOT/var/log/redimo-nexus-prevod-brany
( flock 9; sleep 5 ) 9>$ROOT/var/log/redimo-nexus-prevod-brany/.zamok & drzi=$!
sleep 1
out=$(bash "$SKRIPT" instalacia 2>&1); rc=$?
wait $drzi
bod "súbežný beh: odmietne zámok (rc 2), inštalátor sa nespustil" $([ $rc = 2 ] && [ ! -e $ROOT/state/instalator ] && echo 0 || ukaz "$out")

[ $fail = 0 ] && echo "VYSLEDOK PASS" || echo "VYSLEDOK FAIL"
exit $fail
