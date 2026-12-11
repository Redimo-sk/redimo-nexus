#!/bin/bash
# Prepnutie brány botov po prevode R6a3e na vnútorný režim (prázdne NEXUS_BRANA_URL, NEXUS_BRANA_BEZ_ADRESY=1) a návrat.
# Grok Boti 11. 12. 2026 pre architekta (qms 7155, bod 3). Spúšťa len Nasadzovanie po GO architekta, ako root:
#   bash vnutorny-rezim-brany.sh kontrola | zapni | navrat <CAS>
# Vnútorný režim: brána nepočúva na 8766 (žiadne HTTP), beží len riadiaci soket vlastnik.sock a b1.sock. Boti „Grok
# v Nexuse“ fungujú, boti zvonku dostanú v karte 409 no_public_address, obnova externého pripojenia „bez-adresy“;
# odvolanie (nexus-bot odvolaj) funguje v oboch režimoch.
# Produkt nemá príkaz na prepnutie: install_grokbot.py brana.env pri existujúcom súbore nemení a značka pôvodu
# grokbot-origin.sha256 (digest NEXUS_BRANA_URL zo zapnutia) by pri prázdnej adrese prípravu odmietla („Zmena pôvodu
# vyžaduje samostatný postup vlastníka“). Skript ju preto odloží (nemaže) a pri návrate vráti.
# Nič sa nemaže: brana.env.pred-vnutorny-CAS, grokbot-origin.sha256.vnutorny-CAS, brana.env.vnutorny-CAS (po návrate).
# Hodnoty brana.env sa nevypisujú. rc: 0 PASS, 1 kontrola neprešla (nič sa nezmenilo) alebo návrat zlyhal,
# 2 zlé použitie, 3 zapnutie zlyhalo a automatický návrat PREŠIEL, 4 zapnutie zlyhalo a návrat ZLYHAL.
set -u
ETC=/etc/redimo-nexus-brana-boti
ENVF=$ETC/brana.env
ZN=$ETC/grokbot-origin.sha256
U=redimo-nexus-brana-boti.service
INST=/opt/redimo-nexus/current/install_grokbot.py
RUN=/run/redimo-nexus-brana-boti
fail=0
ok()   { echo "OK   $*"; }
bad()  { echo "FAIL $*"; fail=1; }
info() { echo "INFO $*"; }
sha()  { sha256sum "$1" 2>/dev/null | cut -d" " -f1; }
ex()   { systemctl show -p ExecStart --value "$1" | grep -o "path=[^ ;]*" | head -1 | cut -d= -f2; }
pocuva() { ss -ltnH "sport = :8766" 2>/dev/null | grep -q .; }
acl()  { getfacl -p "$1" 2>/dev/null | grep -c "^user:$2:rw-$"; }
cakaj() {
    for i in $(seq 90); do
        systemctl is-active -q $U && [ -S $RUN/vlastnik.sock ] && [ "$(acl $RUN/vlastnik.sock nexus-console)" = 1 ] && return 0
        sleep 1
    done
    return 1
}
url_nastavena() { grep -q "^NEXUS_BRANA_URL=." "$ENVF"; }

kontrola() {
    [ "$(id -u)" = 0 ] || { bad "spustiť ako root"; return; }
    case "$(ex $U)" in /opt/nexus-grokbot/*) ok "brána beží z produktovej inštalácie ($(ex $U))";; *) bad "brána nebeží z /opt/nexus-grokbot (najprv prevod R6a3e)";; esac
    systemctl is-active -q $U && ok "brána active" || bad "brána nie je active"
    [ -f "$INST" ] && ok "install_grokbot.py aktívneho vydania je" || bad "chýba $INST"
}

zapni_kroky() {
    local C=$1 tmp
    cp -a "$ENVF" "$ENVF.pred-vnutorny-$C"
    [ -e "$ZN" ] && cp -a "$ZN" "$ZN.pred-vnutorny-$C"
    tmp=$(mktemp "$ETC/.brana.env.XXXXXX")
    sed "s/^NEXUS_BRANA_URL=.*/NEXUS_BRANA_URL=/" "$ENVF" | grep -v "^NEXUS_BRANA_BEZ_ADRESY=" > "$tmp"
    echo "NEXUS_BRANA_BEZ_ADRESY=1" >> "$tmp"
    chown --reference="$ENVF" "$tmp" && chmod --reference="$ENVF" "$tmp" && mv "$tmp" "$ENVF"
    [ -e "$ZN" ] && mv "$ZN" "$ZN.vnutorny-$C"
    out=$(/usr/bin/python3 -IB "$INST" 2>&1); echo "$out" | sed "s/^/  priprava: /"
    echo "$out" | grep -q "^GrokBot local_gateway_internal" && ok "príprava: local_gateway_internal" || bad "príprava nevrátila local_gateway_internal"
    systemctl restart $U
    cakaj && ok "brána active, ACL konzoly na vlastnik.sock" || bad "brána nenabehla do 90 s"
    pocuva && bad "brána stále počúva na 8766" || ok "brána nepočúva na 8766 (bez verejného HTTP)"
    [ -S $RUN/b1.sock ] && [ "$(acl $RUN/b1.sock nexus-grok-nexus)" = 1 ] && ok "b1.sock s ACL spúšťača B1" || info "b1.sock bez ACL spúšťača (B1 vypnuté?)"
    grep -q "^NEXUS_BRANA_URL=$" "$ENVF" && grep -q "^NEXUS_BRANA_BEZ_ADRESY=1$" "$ENVF" && ok "brana.env: URL prázdne, BEZ_ADRESY=1" || bad "brana.env nemá očakávaný tvar"
}

navrat() {
    local C=$1
    [ -f "$ENVF.pred-vnutorny-$C" ] || { echo "beh $C nemá zálohu brana.env"; exit 2; }
    cp -a "$ENVF" "$ENVF.vnutorny-$C"
    cp -a "$ENVF.pred-vnutorny-$C" "$ENVF"
    [ -e "$ZN.vnutorny-$C" ] && mv "$ZN.vnutorny-$C" "$ZN"
    out=$(/usr/bin/python3 -IB "$INST" 2>&1); echo "$out" | sed "s/^/  priprava: /"
    systemctl restart $U
    cakaj && ok "brána active, ACL konzoly" || bad "brána nenabehla do 90 s"
    [ "$(sha "$ENVF")" = "$(sha "$ENVF.pred-vnutorny-$C")" ] && ok "brana.env bajtovo ako pred zapnutím" || bad "brana.env sa líši"
    if [ -e "$ZN.pred-vnutorny-$C" ]; then
        [ "$(sha "$ZN")" = "$(sha "$ZN.pred-vnutorny-$C")" ] && ok "značka pôvodu vrátená" || bad "značka pôvodu sa líši"
    fi
    if url_nastavena; then
        echo "$out" | grep -q "^GrokBot local_gateway_active" && ok "príprava: local_gateway_active" || bad "príprava nevrátila local_gateway_active"
        for i in $(seq 20); do pocuva && break; sleep 1; done
        pocuva && ok "brána znova počúva na 8766" || bad "brána nepočúva na 8766"
    fi
}

CAS=$(date -u +%Y%m%dT%H%M%SZ)
LOGD=/var/log/redimo-nexus-prevod-brany
mkdir -p -m 0700 "$LOGD" 2>/dev/null
exec > >(umask 077; tee -a "$LOGD/vnutorny-${1:-x}-$CAS.log") 2>&1
case "${1:-}" in
kontrola)
    kontrola
    url_nastavena && info "NEXUS_BRANA_URL je nastavená (zapni ju vyprázdni)" || info "NEXUS_BRANA_URL je prázdna"
    [ "$fail" = 0 ] && { echo "VYSLEDOK PASS"; exit 0; } || { echo "VYSLEDOK FAIL"; exit 1; };;
zapni)
    kontrola
    url_nastavena || bad "NEXUS_BRANA_URL už je prázdna (nič na prepnutie)"
    grep -q "^NEXUS_BRANA_BEZ_ADRESY=1$" "$ENVF" && bad "NEXUS_BRANA_BEZ_ADRESY=1 už je"
    [ "$fail" = 0 ] || { echo "kontrola neprešla, nič sa nemení"; echo "VYSLEDOK FAIL"; exit 1; }
    echo "CAS $CAS"
    zapni_kroky "$CAS"
    [ "$fail" = 0 ] && { echo "VYSLEDOK PASS (návrat: bash $0 navrat $CAS)"; exit 0; }
    echo "zapnutie zlyhalo: automatický návrat $CAS"; fail=0
    navrat "$CAS"
    [ "$fail" = 0 ] && { echo "VYSLEDOK FAIL, návrat PASS"; exit 3; } || { echo "VYSLEDOK FAIL, návrat FAIL"; exit 4; };;
navrat)
    [ -n "${2:-}" ] || { echo "použitie: $0 navrat <CAS>"; exit 2; }
    navrat "$2"
    [ "$fail" = 0 ] && { echo "VYSLEDOK PASS"; exit 0; } || { echo "VYSLEDOK FAIL"; exit 1; };;
*) echo "použitie: $0 kontrola | zapni | navrat <CAS>"; exit 2;;
esac
