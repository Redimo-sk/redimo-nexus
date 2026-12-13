#!/bin/bash
# Riadená opätovná inštalácia brány botov na VM 119 z aktívneho vydania (2001161, Grok Boti 12. 12. 2026, R7 kolo 2).
# Vlastnú logiku nemá: zálohuje, zavolá ten istý install_grokbot.py aktívneho vydania ako setup-ubuntu.sh a overí výsledok.
# install_grokbot.py nainštaluje súbory brány do nového balíka, vymení jednotky predošlého balíka a doplní uid vlastníka
# do NEXUS_BRANA_VLASTNIK_UID (záznam vlastníka inštalácie + väzba konzoly). nexus_upgrade ho nespúšťa, preto tento skript.
# Spúšťa LEN Nasadzovanie po áno architekta, AŽ po apply vydania s 2001161 a po snímke VM 119.
#   sudo bash preinstalacia-brany.sh kontrola        -> len čítanie, nič nemení ani nezapisuje (predvolené)
#   sudo bash preinstalacia-brany.sh instalacia      -> overená záloha, inštalácia; pri chybe sám vykoná návrat
#   sudo bash preinstalacia-brany.sh navrat <CAS>    -> návrat behu <CAS> (z výpisu inštalácie)
# Návratové kódy: 0 PASS; 1 kontrola, záloha alebo návrat neprešli (pri kontrole a zlyhanej zálohe sa nič nezmenilo);
# 2 zlé použitie alebo beží iný beh; 3 inštalácia zlyhala a automatický návrat PREŠIEL; 4 inštalácia zlyhala a návrat
# ZLYHAL (sudo bash … navrat <CAS>, snímka).
# Ručne inštalovaná brána (/opt/redimo-nexus-brana-boti) sem nepatrí: najprv prevod-brany-r6a3e.sh (volá ten istý inštalátor).
# Nič sa nemaže: predošlý balík /opt/nexus-grokbot/<starý> a záloha behu (adresár zaloha-CAS) ostávajú.
# Log instalacia a navrat: /var/log/redimo-nexus-prevod-brany/reinstal-<režim>-<CAS>.log (root 0600). Hodnoty brana.env sa
# nevypisujú, len kľúče a uid. Súbežný beh odmietne zámok (flock).
# Premenné ROOT, REL, SYSTEMCTL, INSTALL a CP slúžia len skúške v dielni (kópia stromu); na VM 119 ostávajú predvolené.
set -u
export LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin
REZIM=${1:-kontrola}
R=${ROOT:-}
SYSD=$R/etc/systemd/system
REL=${REL:-/opt/redimo-nexus/current}
ETCB=$R/etc/redimo-nexus-brana-boti
ENVF=$ETCB/brana.env
U_MOST=redimo-nexus-most.service
U_BRANA=redimo-nexus-brana-boti.service
SYSTEMCTL=${SYSTEMCTL:-systemctl}
INSTALL=${INSTALL:-/usr/bin/python3 -IB $REL/install_grokbot.py}
CP=${CP:-cp}
fail=0
ok()   { echo "OK   $*"; }
bad()  { echo "FAIL $*"; fail=1; }
info() { echo "INFO $*"; }
sha()  { sha256sum "$1" 2>/dev/null | cut -d" " -f1; }
ex()   { $SYSTEMCTL show -p ExecStart --value "$1" | grep -o "path=[^ ;]*" | head -1 | cut -d= -f2; }
# celý príkaz ExecStart (interpret aj argumenty), nie len cesta interpretu (R7 kolo 2, H2)
argv() { $SYSTEMCTL show -p ExecStart --value "$1" | grep -o "argv\[\]=[^;]*" | head -1 | sed 's/^argv\[\]=//; s/ *$//'; }
uidy() { grep "^NEXUS_BRANA_VLASTNIK_UID=" "$1" 2>/dev/null | tail -1 | cut -d= -f2 | tr -d '\r'; }
# zoznam UID ako množina čísel (rovnaké pravidlo ako brána: okrajové medzery a prázdne položky sa ignorujú, úvodné nuly
# nemenia číslo: 01000 = 1000); neplatná položka je X (R7 kolo 2, M5)
mnozina() { echo "$1" | tr ',' '\n' | tr -d ' \t' | grep -v '^$' \
    | awk '/^[0-9]+$/ { sub(/^0+/, ""); print ($0 == "" ? "0" : $0); next } { print "X" }' | sort -u; }
# práva voľnejšie ako 0640 (akýkoľvek bit mimo rw-r-----)
volne() { [ $(( 8#$1 & ~8#640 )) != 0 ]; }
koniec() { [ "$fail" = 0 ] && { echo "VYSLEDOK PASS"; exit 0; } || { echo "VYSLEDOK FAIL"; exit 1; }; }
bundle() { /usr/bin/python3 -IB -c "import sys; sys.path.insert(0,'$REL'); import install_grokbot as g; print(g.BUNDLE)" 2>/dev/null; }
[ "$(id -u)" = 0 ] || { echo "spusti cez sudo"; exit 2; }
case $REZIM in kontrola|instalacia|navrat) ;; *) echo "režim: kontrola | instalacia | navrat <CAS>"; exit 2;; esac

if [ "$REZIM" != kontrola ]; then
    LOGDIR=$R/var/log/redimo-nexus-prevod-brany
    install -d -m 0700 -o root -g root "$LOGDIR" || { echo "log nejde založiť"; exit 2; }
    exec 9>"$LOGDIR/.zamok" && flock -n 9 || { echo "beží iný beh opätovnej inštalácie"; exit 2; }
    C=$(date -u +%Y%m%dT%H%M%S)-$$
    [ "$REZIM" = navrat ] && C=${2:-}
    [ -n "$C" ] || { echo "chýba CAS"; exit 2; }
    LOG=$LOGDIR/reinstal-$REZIM-$(date -u +%Y%m%dT%H%M%SZ)-$$.log
    ( umask 077; set -o noclobber; : > "$LOG" ) || { echo "log už existuje"; exit 2; }
    exec > >(tee -a "$LOG") 2>&1
fi
echo "Opätovná inštalácia brány, režim $REZIM, $(date -u +%Y-%m-%dT%H:%M:%SZ)${LOG:+, log $LOG}"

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
    info "NEXUS_BRANA_VLASTNIK_UID pred inštaláciou: $(uidy "$ENVF" || true)"
}

# kópia so zachovaním práv a overením obsahu; zlyhanie = nenulový kód
kopia() { $CP -a "$1" "$2" && [ -f "$2" ] && [ "$(sha "$1")" = "$(sha "$2")" ]; }
# záloha behu sedí so snímkou v stav (odtlačky troch súborov, vlastník a práva brana.env): overuje sa voči odtlačkom
# zapísaným PRED kopírovaním, nie voči živým súborom (R7 kolo 2, H2)
zaloha_ok() {
    local Z=$1 s; s=$(cat "$Z/stav" 2>/dev/null) || return 1
    v() { echo "$s" | grep "^$1=" | cut -d= -f2-; }
    [ -n "$(v env)" ] && [ "$(sha "$Z/brana.env")" = "$(v env)" ] && [ "$(sha "$Z/$U_MOST")" = "$(v most)" ] \
        && [ "$(sha "$Z/$U_BRANA")" = "$(v brana)" ] && [ "$(stat -c '%U:%G %a' "$Z/brana.env")" = "$(v env_prava)" ]
}

navrat() {   # $1 = CAS; každý krok sa kontroluje, výsledok overí odtlačky aj beh mosta a brány
    local C=$1 Z=$ETCB/zaloha-$1
    [ -f "$Z/stav" ] && [ -f "$Z/brana.env" ] && [ -f "$Z/$U_BRANA" ] && [ -f "$Z/$U_MOST" ] || { echo "beh $C nemá úplnú zálohu"; exit 2; }
    local s; s=$(cat "$Z/stav")
    hod() { echo "$s" | grep "^$1=" | cut -d= -f2-; }
    # najprv overiť zálohu voči snímke, až potom zastaviť a prepísať (poškodená záloha nesmie prepísať funkčné súbory)
    zaloha_ok "$Z" || { bad "záloha behu $C nesedí so snímkou: nič sa nezastavilo ani neprepísalo"; return; }
    $SYSTEMCTL stop $U_BRANA $U_MOST || bad "stop mosta a brány zlyhal"
    for u in $U_MOST $U_BRANA; do
        if [ "$(sha $SYSD/$u)" != "$(sha $Z/$u)" ]; then
            kopia "$SYSD/$u" "$Z/$u.po" || bad "odloženie $u po inštalácii zlyhalo"
        fi
        kopia "$Z/$u" "$SYSD/$u" || bad "obnova $u zlyhala"
    done
    if [ "$(sha $ENVF)" != "$(sha $Z/brana.env)" ]; then
        kopia "$ENVF" "$Z/brana.env.po" || bad "odloženie brana.env po inštalácii zlyhalo"
    fi
    kopia "$Z/brana.env" "$ENVF" || bad "obnova brana.env zlyhala"
    $SYSTEMCTL daemon-reload || bad "daemon-reload zlyhal"
    $SYSTEMCTL start $U_MOST $U_BRANA || bad "štart mosta a brány zlyhal"
    [ "$(sha $SYSD/$U_MOST)" = "$(hod most)" ] && [ "$(sha $SYSD/$U_BRANA)" = "$(hod brana)" ] \
        && ok "jednotky ako pred inštaláciou" || bad "jednotky iné ako pred inštaláciou"
    [ "$(sha $ENVF)" = "$(hod env)" ] && [ "$(stat -c '%U:%G %a' "$ENVF")" = "$(hod env_prava)" ] \
        && ok "brana.env ako pred inštaláciou (obsah aj práva)" || bad "brana.env iné ako pred inštaláciou"
    [ "$(ex $U_BRANA)" = "$(hod exec)" ] && [ "$(argv $U_BRANA)" = "$(hod exec_argv)" ] && $SYSTEMCTL is-active -q $U_BRANA \
        && ok "brána beží z pôvodného balíka (celý ExecStart)" || bad "brána nebeží z pôvodného balíka"
    [ "$(ex $U_MOST)" = "$(hod exec_most)" ] && [ "$(argv $U_MOST)" = "$(hod exec_most_argv)" ] && $SYSTEMCTL is-active -q $U_MOST \
        && ok "most beží z pôvodného balíka (celý ExecStart)" || bad "most nebeží z pôvodného balíka"
}

case $REZIM in
kontrola)
    kontrola; koniec;;
instalacia)
    kontrola
    [ "$fail" = 0 ] || { echo "kontrola neprešla, nič sa nemení"; koniec; }
    Z=$ETCB/zaloha-$C
    # záloha pred inštaláciou: nový adresár behu (CAS s PID, zámok), stav s odtlačkami a tri overené kópie;
    # akékoľvek zlyhanie = inštalátor sa nespustí
    mkdir -m 0700 "$Z" || { bad "adresár zálohy $Z nejde založiť"; echo "záloha zlyhala, nič sa nemení"; koniec; }
    ( umask 077; printf "env=%s\nenv_prava=%s\nmost=%s\nbrana=%s\nexec=%s\nexec_most=%s\nexec_argv=%s\nexec_most_argv=%s\nrel=%s\nuid=%s\n" \
        "$(sha $ENVF)" "$(stat -c '%U:%G %a' "$ENVF")" "$(sha $SYSD/$U_MOST)" "$(sha $SYSD/$U_BRANA)" "$(ex $U_BRANA)" "$(ex $U_MOST)" \
        "$(argv $U_BRANA)" "$(argv $U_MOST)" "$(readlink -f $REL)" "$(uidy "$ENVF")" > "$Z/stav" ) || bad "zápis stavu zálohy zlyhal"
    [ -n "$(sha $ENVF)" ] && [ -n "$(sha $SYSD/$U_MOST)" ] && [ -n "$(sha $SYSD/$U_BRANA)" ] || bad "chýba súbor na zálohu"
    kopia "$ENVF" "$Z/brana.env" || bad "záloha brana.env zlyhala"
    kopia "$SYSD/$U_MOST" "$Z/$U_MOST" || bad "záloha $U_MOST zlyhala"
    kopia "$SYSD/$U_BRANA" "$Z/$U_BRANA" || bad "záloha $U_BRANA zlyhala"
    # kópie musia sedieť s odtlačkami zapísanými pred kopírovaním (zmena zdroja medzi krokmi = záloha neplatí)
    [ "$fail" = 0 ] && { zaloha_ok "$Z" || bad "záloha nesedí so snímkou (zdroj sa medzitým zmenil)"; }
    [ "$fail" = 0 ] || { echo "záloha zlyhala, inštalátor sa nespustil, nič sa nezmenilo"; koniec; }
    ok "záloha overená ($Z)"
    echo "CAS $C (návrat: sudo bash $0 navrat $C)"
    out=$($INSTALL 2>&1); rc=$?
    info "install_grokbot.py rc $rc: $(echo "$out" | tail -3 | tr '\n' ' ')"
    B=$(bundle)
    if [ $rc = 0 ] && echo "$out" | grep -q "local_gateway_active\|local_gateway_internal"; then
        case "$(ex $U_BRANA) $(argv $U_BRANA)" in
            "/opt/nexus-grokbot/$B/venv/bin/python /opt/nexus-grokbot/$B/venv/bin/python"*)
                $SYSTEMCTL is-active -q $U_BRANA && ok "brána beží z /opt/nexus-grokbot/$B" || bad "brána nie je active" ;;
            *) bad "brána nebeží z balíka $B" ;;
        esac
        case "$(ex $U_MOST) $(argv $U_MOST)" in
            "/opt/nexus-grokbot/$B/venv/bin/python /opt/nexus-grokbot/$B/venv/bin/python"*)
                $SYSTEMCTL is-active -q $U_MOST && ok "most beží z /opt/nexus-grokbot/$B" || bad "most nie je active" ;;
            *) bad "most nebeží z balíka $B" ;;
        esac
        # UID číselne (R7 kolo 2, M5): nič neodobraté, žiadna neplatná položka, uid vlastníka (z výpisu inštalátora) je
        # v zozname a je > 0; bez predošlého zoznamu presne {0, uid vlastníka}
        pred=$(mnozina "$(grep '^uid=' "$Z/stav" | cut -d= -f2-)"); po=$(mnozina "$(uidy "$ENVF")")
        vl=$(echo "$out" | sed -n 's/^GrokBot: vlastník brány uid \([0-9]*\) je v NEXUS_BRANA_VLASTNIK_UID\.$/\1/p' | tail -1)
        vl=$(mnozina "$vl")
        chyba_uid=$(comm -23 <(echo "$pred") <(echo "$po") | grep -c .)
        if [ -z "$vl" ] || [ "$vl" = 0 ] || [ "$vl" = X ]; then bad "inštalátor neuviedol uid vlastníka"
        elif echo "$po" | grep -qx X; then bad "NEXUS_BRANA_VLASTNIK_UID má neplatnú položku"
        elif [ "$chyba_uid" != 0 ]; then bad "NEXUS_BRANA_VLASTNIK_UID: inštalátor odobral uid"
        elif ! echo "$po" | grep -qx "$vl"; then bad "NEXUS_BRANA_VLASTNIK_UID: chýba uid vlastníka $vl"
        elif [ -z "$pred" ] && [ "$po" != "$(printf '0\n%s\n' "$vl" | sort -u)" ]; then bad "NEXUS_BRANA_VLASTNIK_UID po inštalácii nie je 0 a uid vlastníka"
        else ok "NEXUS_BRANA_VLASTNIK_UID: nič neodobraté, uid vlastníka $vl je v zozname"; fi
        # práva: vlastník rovnaký; výsledok nikdy voľnejší ako 0640; voľnejšie práva musia byť sprísnené práve na 0640
        pp=$(grep '^env_prava=' "$Z/stav" | cut -d= -f2-); pa=$(stat -c '%U:%G %a' "$ENVF"); mp=${pp##* }; ma=${pa##* }
        if [ "${pa% *}" != "${pp% *}" ]; then bad "brana.env: zmenený vlastník alebo skupina"
        elif volne "$ma"; then bad "brana.env: práva $ma voľnejšie ako 640"
        elif [ "$ma" = "$mp" ]; then ok "brana.env: rovnaké práva a vlastník"
        elif volne "$mp" && [ "$ma" = 640 ]; then ok "brana.env: voľnejšie práva $mp sprísnené na 640"
        else bad "brana.env: zmenené práva ($mp -> $ma)"; fi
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
    navrat "$C"; koniec;;
esac
