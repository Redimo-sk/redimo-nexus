#!/bin/bash
# Riadená opätovná inštalácia brány botov na VM 119 z aktívneho vydania (2001161, Grok Boti 12. 12. 2026).
# Vlastnú logiku nemá: zálohuje, zavolá ten istý install_grokbot.py aktívneho vydania ako setup-ubuntu.sh a overí výsledok.
# install_grokbot.py nainštaluje súbory brány do nového balíka, vymení jednotky predošlého balíka a doplní uid vlastníka
# do NEXUS_BRANA_VLASTNIK_UID (záznam vlastníka inštalácie + väzba konzoly). nexus_upgrade ho nespúšťa, preto tento skript.
# Spúšťa LEN Nasadzovanie po áno architekta, AŽ po apply vydania s 2001161 a po snímke VM 119.
#   sudo bash preinstalacia-brany.sh kontrola        -> len čítanie, nič nemení (predvolené)
#   sudo bash preinstalacia-brany.sh instalacia      -> inštalácia; pri chybe sám vykoná návrat
#   sudo bash preinstalacia-brany.sh navrat <CAS>    -> návrat behu <CAS> (z výpisu inštalácie)
# Návratové kódy: 0 PASS; 1 kontrola alebo návrat neprešli (pri kontrole sa nič nezmenilo); 2 zlé použitie;
# 3 inštalácia zlyhala a automatický návrat PREŠIEL; 4 inštalácia zlyhala a návrat ZLYHAL (sudo bash … navrat <CAS>, snímka).
# Ručne inštalovaná brána (/opt/redimo-nexus-brana-boti) sem nepatrí: najprv prevod-brany-r6a3e.sh (volá ten istý inštalátor).
# Nič sa nemaže: predošlý balík /opt/nexus-grokbot/<starý>, jednotky (*.pred-CAS) aj brana.env (brana.env.pred-CAS) ostávajú.
# Log: /var/log/redimo-nexus-prevod-brany/<režim>-<čas>.log (root 0600). Hodnoty brana.env sa nevypisujú, len kľúče a uid.
# Premenné ROOT a REL slúžia len skúške v dielni (kópia stromu); na VM 119 ostávajú prázdne / predvolené.
set -u
export LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin
REZIM=${1:-kontrola}
R=${ROOT:-}
SYSD=$R/etc/systemd/system
REL=${REL:-/opt/redimo-nexus/current}
ENVF=$R/etc/redimo-nexus-brana-boti/brana.env
RUN=$R/run/redimo-nexus-brana-boti
U_MOST=redimo-nexus-most.service
U_BRANA=redimo-nexus-brana-boti.service
SYSTEMCTL=${SYSTEMCTL:-systemctl}
INSTALL=${INSTALL:-/usr/bin/python3 -IB $REL/install_grokbot.py}
fail=0
ok()   { echo "OK   $*"; }
bad()  { echo "FAIL $*"; fail=1; }
info() { echo "INFO $*"; }
sha()  { sha256sum "$1" 2>/dev/null | cut -d" " -f1; }
ex()   { $SYSTEMCTL show -p ExecStart --value "$1" | grep -o "path=[^ ;]*" | head -1 | cut -d= -f2; }
uidy() { grep "^NEXUS_BRANA_VLASTNIK_UID=" "$ENVF" 2>/dev/null | tail -1 | cut -d= -f2; }
koniec() { [ "$fail" = 0 ] && { echo "VYSLEDOK PASS"; exit 0; } || { echo "VYSLEDOK FAIL"; exit 1; }; }
bundle() { /usr/bin/python3 -IB -c "import sys; sys.path.insert(0,'$REL'); import install_grokbot as g; print(g.BUNDLE)" 2>/dev/null; }
[ "$(id -u)" = 0 ] || { echo "spusti cez sudo"; exit 2; }
LOGDIR=$R/var/log/redimo-nexus-prevod-brany
install -d -m 0700 -o root -g root "$LOGDIR"
LOG=$LOGDIR/reinstal-$REZIM-$(date -u +%Y%m%dT%H%M%SZ).log
( umask 077; : > "$LOG" )
exec > >(tee -a "$LOG") 2>&1
echo "Opätovná inštalácia brány, režim $REZIM, $(date -u +%Y-%m-%dT%H:%M:%SZ), log $LOG"

kontrola() {
    B=$(bundle)
    [ -n "$B" ] && ok "aktívne vydanie $(readlink -f $REL), BUNDLE $B" || bad "aktívne vydanie bez install_grokbot.py"
    grep -q "OWNER_KEY" $REL/install_grokbot.py 2>/dev/null && ok "inštalátor dopĺňa vlastníka (2001161)" || bad "aktívne vydanie nemá 2001161"
    local e; e=$(ex $U_BRANA)
    case "$e" in
        /opt/nexus-grokbot/*/venv/bin/python) ok "brána beží z produktového balíka ${e#/opt/nexus-grokbot/}" ;;
        /opt/redimo-nexus-brana-boti/*) bad "brána je ručná: najprv prevod-brany-r6a3e.sh (volá ten istý inštalátor)" ;;
        *) bad "brána nebeží z produktového balíka ($e)" ;;
    esac
    $SYSTEMCTL is-active -q $U_BRANA && $SYSTEMCTL is-active -q $U_MOST && ok "most a brána active" || bad "most alebo brána nie je active"
    [ -d $R/etc/redimo-nexus ] && ok "/etc/redimo-nexus je" || bad "/etc/redimo-nexus chýba"
    [ -f "$ENVF" ] && info "brana.env kľúče: $(grep -o '^[A-Z0-9_]*=' "$ENVF" | tr -d = | tr '\n' ' ')" || bad "brana.env chýba"
    info "NEXUS_BRANA_VLASTNIK_UID pred inštaláciou: $(uidy || true)"
}

navrat() {   # $1 = CAS
    local C=$1
    [ -f "$ENVF.pred-$C" ] && [ -f "$SYSD/$U_BRANA.pred-$C" ] && [ -f "$SYSD/$U_MOST.pred-$C" ] || { echo "beh $C nemá zálohu"; exit 2; }
    $SYSTEMCTL stop $U_BRANA $U_MOST 2>/dev/null
    for u in $U_MOST $U_BRANA; do
        [ "$(sha $SYSD/$u)" != "$(sha $SYSD/$u.pred-$C)" ] && cp -a "$SYSD/$u" "$SYSD/$u.po-$C"
        cp -a "$SYSD/$u.pred-$C" "$SYSD/$u"
    done
    [ "$(sha $ENVF)" != "$(sha $ENVF.pred-$C)" ] && cp -a "$ENVF" "$ENVF.po-$C"
    cp -a "$ENVF.pred-$C" "$ENVF"
    $SYSTEMCTL daemon-reload
    $SYSTEMCTL start $U_MOST $U_BRANA
    local s; s=$(cat "$R/etc/redimo-nexus-brana-boti/reinstal-$C.stav" 2>/dev/null)
    [ "$(sha $SYSD/$U_MOST)" = "$(echo "$s" | grep '^most=' | cut -d= -f2)" ] && [ "$(sha $SYSD/$U_BRANA)" = "$(echo "$s" | grep '^brana=' | cut -d= -f2)" ] \
        && ok "jednotky ako pred inštaláciou" || bad "jednotky iné ako pred inštaláciou"
    [ "$(sha $ENVF)" = "$(echo "$s" | grep '^env=' | cut -d= -f2)" ] && ok "brana.env ako pred inštaláciou" || bad "brana.env iné ako pred inštaláciou"
    [ "$(ex $U_BRANA)" = "$(echo "$s" | grep '^exec=' | cut -d= -f2)" ] && $SYSTEMCTL is-active -q $U_BRANA && ok "brána beží z pôvodného balíka" || bad "brána nebeží z pôvodného balíka"
}

case $REZIM in
kontrola)
    kontrola; koniec;;
instalacia)
    kontrola
    [ "$fail" = 0 ] || { echo "kontrola neprešla, nič sa nemení"; koniec; }
    C=$(date -u +%Y%m%dT%H%M%SZ)
    printf "env=%s\nmost=%s\nbrana=%s\nexec=%s\nrel=%s\n" "$(sha $ENVF)" "$(sha $SYSD/$U_MOST)" "$(sha $SYSD/$U_BRANA)" \
        "$(ex $U_BRANA)" "$(readlink -f $REL)" > "$R/etc/redimo-nexus-brana-boti/reinstal-$C.stav"
    cp -a "$ENVF" "$ENVF.pred-$C"
    cp -a "$SYSD/$U_MOST" "$SYSD/$U_MOST.pred-$C"
    cp -a "$SYSD/$U_BRANA" "$SYSD/$U_BRANA.pred-$C"
    echo "CAS $C (návrat: sudo bash $0 navrat $C)"
    out=$($INSTALL 2>&1); rc=$?
    info "install_grokbot.py rc $rc: $(echo "$out" | tail -3 | tr '\n' ' ')"
    B=$(bundle)
    if [ $rc = 0 ] && echo "$out" | grep -q "local_gateway_active\|local_gateway_internal"; then
        [ "$(ex $U_BRANA)" = "/opt/nexus-grokbot/$B/venv/bin/python" ] && $SYSTEMCTL is-active -q $U_BRANA && $SYSTEMCTL is-active -q $U_MOST \
            && ok "most a brána bežia z /opt/nexus-grokbot/$B" || bad "brána nebeží z balíka $B"
        u=$(uidy)
        echo ",$u," | grep -q ",0," && [ "$(echo "$u" | tr ',' '\n' | grep -vc '^0$')" -ge 1 ] \
            && ok "NEXUS_BRANA_VLASTNIK_UID = $u (0 a uid vlastníka)" || bad "NEXUS_BRANA_VLASTNIK_UID bez 0 alebo vlastníka ($u)"
        [ "$(stat -c '%U:%G %a' "$ENVF")" = "$(stat -c '%U:%G %a' "$ENVF.pred-$C")" ] && ok "brana.env: rovnaké práva a vlastník" || bad "brana.env: zmenené práva"
    else
        bad "install_grokbot.py neskončil aktívnou bránou"
    fi
    if [ "$fail" != 0 ]; then
        echo "INŠTALÁCIA ZLYHALA, vykonávam automatický návrat $C"
        fail=0; navrat "$C"
        if [ "$fail" = 0 ]; then echo "VYSLEDOK INSTALACIA ZLYHALA, NAVRAT PASS (rc 3)"; exit 3; fi
        echo "VYSLEDOK INSTALACIA ZLYHALA, NAVRAT FAIL (rc 4): sudo bash $0 navrat $C"; exit 4
    fi
    koniec;;
navrat)
    [ -n "${2:-}" ] || { echo "chýba CAS"; exit 2; }
    navrat "$2"; koniec;;
*) echo "režim: kontrola | instalacia | navrat <CAS>"; exit 2;;
esac
