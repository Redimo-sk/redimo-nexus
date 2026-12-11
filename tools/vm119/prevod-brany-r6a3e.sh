#!/bin/bash
# Prevod brány botov na VM 119 z ručnej inštalácie (/opt/redimo-nexus-brana-boti, jednotky ec54d80f/c12c0034,
# drop-in K7a k7a-konzola.conf) na produktovú inštaláciu aktívneho vydania (install_grokbot.py, /opt/nexus-grokbot/<BUNDLE>)
# a návrat späť do presne dnešného stavu. Grok Boti 11. 12. 2026 (architekt qms 7133/7135).
# Spúšťa LEN Nasadzovanie po áno architekta, AŽ po apply R6a3e (/opt/redimo-nexus/current = R6a3e) a po snímke VM 119.
#   sudo bash prevod-brany-r6a3e.sh kontrola        -> len čítanie, nič nemení (predvolené)
#   sudo bash prevod-brany-r6a3e.sh prevod          -> prevod; pri chybe sám vykoná návrat
#   sudo bash prevod-brany-r6a3e.sh navrat <CAS>    -> návrat behu <CAS> (z výpisu prevodu)
# Návratové kódy: 0 PASS; 1 kontrola alebo návrat neprešli (pri kontrole sa nič nezmenilo); 2 zlé použitie;
# 3 prevod zlyhal a automatický návrat PREŠIEL (stav VM 119 je ako pred prevodom); 4 prevod zlyhal a automatický
# návrat ZLYHAL (zasiahnuť ručne: sudo bash prevod-brany-r6a3e.sh navrat <CAS>, potom snímka).
# Log každého behu: /var/log/redimo-nexus-prevod-brany/<režim>-<čas>.log (root 0600), hodnoty brana.env v ňom nie sú.
# Nič sa nemaže: ručný priečinok, ručné jednotky (*.pred-prevod-CAS), drop-in (*.vypnute-CAS), produktové jednotky
# (*.produkt-CAS), balík /opt/nexus-grokbot/<BUNDLE>, účet nexus-grok-nexus aj stav brány ostávajú.
# Stav brány (StateDirectory /var/lib/redimo-nexus-brana-boti, brana.sqlite) je ten istý pre obe inštalácie a nemení sa;
# produkt doň pridá len tabuľky b1_* (CREATE IF NOT EXISTS). most.token si most vytvorí pri štarte v /run.
# brana.env: ak NEXUS_BRANA_URL je prázdne a NEXUS_BRANA_BEZ_ADRESY chýba, doplní sa NEXUS_BRANA_BEZ_ADRESY=1
# (architekt 04:47Z, bod 5); pôvodný súbor ostane ako brana.env.pred-prevod-CAS a návrat ho vráti. Hodnoty sa nevypisujú.
set -u
export LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin
REZIM=${1:-kontrola}
SYSD=/etc/systemd/system
M=/opt/redimo-nexus-brana-boti
REL=/opt/redimo-nexus/current
ETC=/etc/redimo-nexus-brana-boti
ENVF=$ETC/brana.env
DROPIN=$SYSD/redimo-nexus-brana-boti.service.d/k7a-konzola.conf
ZNACKA=$ETC/grokbot-prevod-povoleny
RUN=/run/redimo-nexus-brana-boti
U_MOST=redimo-nexus-most.service
U_BRANA=redimo-nexus-brana-boti.service
U_B1=redimo-nexus-grok-nexus.service
H_MOST=ec54d80f1b575e7e35570c4c2c26e5e84f724fcf963de4d61fb337498f04076d
H_BRANA=c12c003448f44037f4fd7f2baf2a9e699ce5eb9857e9a63707c95ae47da5c417
fail=0
ok()   { echo "OK   $*"; }
bad()  { echo "FAIL $*"; fail=1; }
info() { echo "INFO $*"; }
sha()  { sha256sum "$1" 2>/dev/null | cut -d" " -f1; }
ex()   { systemctl show -p ExecStart --value "$1" | grep -o "path=[^ ;]*" | head -1 | cut -d= -f2; }
acl()  { getfacl -p "$1" 2>/dev/null | grep -c "^user:$2:$3$"; }
koniec() { [ "$fail" = 0 ] && { echo "VYSLEDOK PASS"; exit 0; } || { echo "VYSLEDOK FAIL"; exit 1; }; }
cakaj_acl() { for _ in $(seq 75); do [ "$(acl $RUN/vlastnik.sock nexus-console rw-)" = 1 ] && return 0; sleep 1; done; return 1; }
[ "$(id -u)" = 0 ] || { echo "spusti cez sudo"; exit 2; }
LOGDIR=/var/log/redimo-nexus-prevod-brany
install -d -m 0700 -o root -g root $LOGDIR
LOG=$LOGDIR/$REZIM-$(date -u +%Y%m%dT%H%M%SZ).log
( umask 077; : > "$LOG" )
exec > >(tee -a "$LOG") 2>&1
echo "Prevod brány R6a3e, režim $REZIM, $(date -u +%Y-%m-%dT%H:%M:%SZ), log $LOG"
bundle() { /usr/bin/python3 -IB -c "import sys; sys.path.insert(0,'$REL'); import install_grokbot as g; print(g.BUNDLE)" 2>/dev/null; }

kontrola() {   # ručný tvar VM 119 ako východisko prevodu
    [ "$(sha $SYSD/$U_MOST)" = $H_MOST ] && ok "$U_MOST ručná (ec54d80f)" || bad "$U_MOST nie je ručná ec54d80f"
    [ "$(sha $SYSD/$U_BRANA)" = $H_BRANA ] && ok "$U_BRANA ručná (c12c0034)" || bad "$U_BRANA nie je ručná c12c0034"
    [ -f "$DROPIN" ] && info "drop-in K7a $(sha $DROPIN)" || info "drop-in K7a chýba"
    local ine; ine=$(ls $SYSD/redimo-nexus-brana-boti.service.d/ $SYSD/redimo-nexus-most.service.d/ 2>/dev/null | grep -v "^k7a-konzola.conf$\|^$\|:$\|\.vypnute-" || true)
    [ -z "$ine" ] && ok "iné drop-iny nie sú" || bad "iné drop-iny: $ine (produkt ich odmietne)"
    [ "$(ex $U_BRANA)" = "$M/venv/bin/python" ] && ok "brána beží z $M" || bad "brána nebeží z $M ($(ex $U_BRANA))"
    systemctl is-active -q $U_BRANA && systemctl is-active -q $U_MOST && ok "most a brána active" || bad "most alebo brána nie je active"
    [ -f $REL/install_grokbot.py ] && B=$(bundle) && [ -n "$B" ] && ok "aktívne vydanie $(readlink -f $REL), BUNDLE $B" || bad "aktívne vydanie bez install_grokbot.py"
    [ -e "$ZNACKA" ] && bad "značka prevodu už existuje" || ok "značka prevodu nie je"
    [ -d /etc/redimo-nexus ] && ok "/etc/redimo-nexus je (inštalátor doň zapíše grokbot-preparation)" || bad "/etc/redimo-nexus chýba (inštalácia Nexusu?)"
    local kluce; kluce=$(grep -o "^[A-Z0-9_]*=" "$ENVF" | tr -d = | tr "\n" " ")
    info "brana.env kľúče: $kluce"
    grep -qv "^NEXUS_\(BRANA\|MOST\)_[A-Z0-9_]*=\|^#\|^$" "$ENVF" && bad "brana.env má iné kľúče ako NEXUS_BRANA_*/NEXUS_MOST_* (produkt ich odmietne)"
    grep -q "^NEXUS_MOST_ULOZISKO=nexus$" "$ENVF" && ok "NEXUS_MOST_ULOZISKO=nexus" || bad "NEXUS_MOST_ULOZISKO nie je nexus"
    grep -q "^NEXUS_BRANA_KONZOLA_UID=." "$ENVF" && bad "NEXUS_BRANA_KONZOLA_UID nie je prázdne (produkt ho odmietne)"
    if grep -q "^NEXUS_BRANA_URL=https://." "$ENVF"; then info "NEXUS_BRANA_URL nastavené (ostane bez zmeny)"
    elif grep -q "^NEXUS_BRANA_BEZ_ADRESY=1$" "$ENVF"; then info "NEXUS_BRANA_BEZ_ADRESY=1 už je"
    else info "NEXUS_BRANA_URL prázdne: prevod doplní NEXUS_BRANA_BEZ_ADRESY=1"; fi
    [ -f /etc/redimo-nexus/bridge-launcher.json ] && info "bridge-launcher.json je (spúšťač B1 sa spustí)" || info "bridge-launcher.json chýba (spúšťač B1 sa nespustí, ConditionPathExists)"
}

navrat() {   # $1 = CAS
    local C=$1
    [ -f $SYSD/$U_MOST.pred-prevod-$C ] && [ -f $SYSD/$U_BRANA.pred-prevod-$C ] || { echo "beh $C nemá zálohu jednotiek"; exit 2; }
    systemctl stop $U_B1 $U_BRANA $U_MOST 2>/dev/null
    systemctl disable -q $U_B1 2>/dev/null
    for u in $U_MOST $U_BRANA; do
        [ -f $SYSD/$u ] && [ "$(sha $SYSD/$u)" != "$(sha $SYSD/$u.pred-prevod-$C)" ] && cp -a $SYSD/$u $SYSD/$u.produkt-$C
        cp -a $SYSD/$u.pred-prevod-$C $SYSD/$u
    done
    [ -f "$DROPIN.vypnute-$C" ] && mv "$DROPIN.vypnute-$C" "$DROPIN"
    [ -f "$ENVF.pred-prevod-$C" ] && { cp -a "$ENVF" "$ENVF.produkt-$C"; cp -a "$ENVF.pred-prevod-$C" "$ENVF"; }
    [ -e "$ZNACKA" ] && mv "$ZNACKA" "$ZNACKA.vratene-$C"
    systemctl daemon-reload
    systemctl start $U_MOST $U_BRANA
    cakaj_acl
    [ "$(sha $SYSD/$U_MOST)" = $H_MOST ] && [ "$(sha $SYSD/$U_BRANA)" = $H_BRANA ] && ok "jednotky ručné (ec54d80f, c12c0034)" || bad "jednotky nie sú ručné"
    if [ -f "$ETC/prevod-$C.stav" ]; then
        local d0; d0=$(grep "^dropin=" "$ETC/prevod-$C.stav" | cut -d= -f2)
        [ "$(sha $DROPIN)" = "$d0" ] && ok "drop-in K7a ako pred prevodom (${d0:0:8})" || bad "drop-in K7a iný ako pred prevodom"
        [ "${d0:0:8}" = 4ee3d404 ] || info "drop-in pred prevodom nebol 4ee3d404 (tvar VM 119 z 11. 12.)"
        local e0; e0=$(grep "^env=" "$ETC/prevod-$C.stav" | cut -d= -f2)
        [ "$(sha $ENVF)" = "$e0" ] && ok "brana.env ako pred prevodom" || bad "brana.env iné ako pred prevodom"
    fi
    [ "$(ex $U_BRANA)" = "$M/venv/bin/python" ] && systemctl is-active -q $U_BRANA && systemctl is-active -q $U_MOST && ok "most a brána bežia z $M" || bad "brána nebeží z $M"
    [ "$(acl $RUN/vlastnik.sock nexus-console rw-)" = 1 ] && ok "ACL konzoly na vlastnik.sock" || bad "ACL konzoly chýba"
    systemctl is-enabled -q $U_B1 2>/dev/null && bad "$U_B1 je stále povolená" || ok "$U_B1 vypnutá"
}

case $REZIM in
kontrola)
    kontrola; koniec;;
prevod)
    kontrola
    [ "$fail" = 0 ] || { echo "kontrola neprešla, nič sa nemení"; koniec; }
    C=$(date -u +%Y%m%dT%H%M%SZ)
    printf "dropin=%s\nenv=%s\nmost=%s\nbrana=%s\nrel=%s\n" "$(sha $DROPIN)" "$(sha $ENVF)" "$(sha $SYSD/$U_MOST)" \
        "$(sha $SYSD/$U_BRANA)" "$(readlink -f $REL)" > "$ETC/prevod-$C.stav"
    echo "CAS $C (návrat: sudo bash $0 navrat $C)"
    systemctl stop $U_BRANA $U_MOST
    cp -a $SYSD/$U_MOST $SYSD/$U_MOST.pred-prevod-$C
    cp -a $SYSD/$U_BRANA $SYSD/$U_BRANA.pred-prevod-$C
    [ -f "$DROPIN" ] && mv "$DROPIN" "$DROPIN.vypnute-$C"
    if ! grep -q "^NEXUS_BRANA_URL=https://." "$ENVF" && ! grep -q "^NEXUS_BRANA_BEZ_ADRESY=1$" "$ENVF"; then
        cp -a "$ENVF" "$ENVF.pred-prevod-$C"
        printf "NEXUS_BRANA_BEZ_ADRESY=1\n" >> "$ENVF"
        info "doplnené NEXUS_BRANA_BEZ_ADRESY=1"
    fi
    systemctl daemon-reload
    install -m 0644 -o root -g root /dev/null "$ZNACKA"
    out=$(/usr/bin/python3 -IB $REL/install_grokbot.py 2>&1); rc=$?
    info "install_grokbot.py rc $rc: $(echo "$out" | tail -3 | tr "\n" " ")"
    B=$(bundle)
    if [ $rc = 0 ] && echo "$out" | grep -q "local_gateway_active\|local_gateway_internal"; then
        cakaj_acl
        [ "$(ex $U_BRANA)" = "/opt/nexus-grokbot/$B/venv/bin/python" ] && [ "$(ex $U_MOST)" = "/opt/nexus-grokbot/$B/venv/bin/python" ] \
            && systemctl is-active -q $U_BRANA && systemctl is-active -q $U_MOST && ok "most a brána bežia z /opt/nexus-grokbot/$B" || bad "brána nebeží z balíka $B"
        [ "$(acl $RUN/vlastnik.sock nexus-console rw-)" = 1 ] && [ "$(acl $RUN nexus-console --x)" = 1 ] && ok "ACL konzoly" || bad "ACL konzoly chýba"
        if [ -S $RUN/b1.sock ]; then
            [ "$(acl $RUN/b1.sock nexus-grok-nexus rw-)" = 1 ] && [ "$(acl $RUN nexus-grok-nexus --x)" = 1 ] \
                && ok "b1.sock $(stat -c '%U:%G %a' $RUN/b1.sock), ACL nexus-grok-nexus" || bad "b1.sock bez ACL spúšťača"
        else bad "b1.sock chýba"; fi
        [ "$(stat -c '%U %a' $RUN/most.token 2>/dev/null)" = "redimo-nexus-brana 600" ] && ok "most.token" || bad "most.token chýba"
        systemctl is-enabled -q $U_B1 && ok "$U_B1 povolená ($(systemctl is-active $U_B1))" || bad "$U_B1 nie je povolená"
        journalctl -u $U_BRANA -b --no-pager -o cat 2>/dev/null | grep "console-socket:" | tail -1 | sed "s/^/INFO /"
    else
        bad "install_grokbot.py neskončil aktívnou bránou"
    fi
    if [ "$fail" != 0 ]; then
        echo "PREVOD ZLYHAL, vykonávam automatický návrat $C"
        fail=0; navrat "$C"
        if [ "$fail" = 0 ]; then echo "VYSLEDOK PREVOD ZLYHAL, NAVRAT PASS (rc 3)"; exit 3; fi
        echo "VYSLEDOK PREVOD ZLYHAL, NAVRAT FAIL (rc 4): sudo bash $0 navrat $C"; exit 4
    fi
    koniec;;
navrat)
    [ -n "${2:-}" ] || { echo "chýba CAS"; exit 2; }
    navrat "$2"; koniec;;
*) echo "režim: kontrola | prevod | navrat <CAS>"; exit 2;;
esac
