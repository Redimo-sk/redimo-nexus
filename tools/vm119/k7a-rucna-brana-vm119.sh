#!/bin/bash
# K7a do ručnej brány botov na VM 119 (2000726, po R5 eadcced3). Grok Boti 9. 12. 2026, v2 (13:05Z), v3 (14:30Z, R7 Codexa:
# vykonaj zapíše záznam behu k7a-beh-<CAS>.stav; pri chybe a pri navrat sa vracia LEN to, čo vytvoril ten istý beh;
# console-socket.py sa zálohuje a pri návrate obnoví; beh bez záznamu (v2) drop-in ani console-socket.py nemení).
# 1) Vymení tri súbory v /opt/redimo-nexus-brana-boti za verzie K7a, ktoré nesie R5 v /opt/redimo-nexus/current/.
# 2) Prístup konzoly k vlastnik.sock rovnakým mechanizmom ako produkt (grokbot-gateway.unit z R5):
#    ExecStartPost console-socket.py (pin c8e76c08) nastaví ACL len pre účet nexus-console (--x na adresár, rw- na soket).
#    Doplní sa drop-in redimo-nexus-brana-boti.service.d/k7a-konzola.conf. Skupiny, jednotka konzoly ani práva
#    pre ostatných sa nemenia; sprísnenie jednotky brány ostáva (drop-in pridáva len ExecStartPost).
# brana.env, venv, ulozisko_brany.py, nexus-bot ani stav brány sa nemenia. Nič sa nemaže (návrat premenúva).
# Spúšťa LEN Nasadzovanie po áno architekta, po snímke VM 119.
#   sudo bash k7a-rucna-brana-vm119.sh kontrola      -> len čítanie, nič nemení (predvolené)
#   sudo bash k7a-rucna-brana-vm119.sh vykonaj       -> výmena + drop-in + reštart dvoch služieb + kontrola
#   sudo bash k7a-rucna-brana-vm119.sh navrat <CAS>  -> vráti súbory *.pred-k7a-<CAS>, vypne drop-in, reštart
set -u
export LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin
REZIM=${1:-kontrola}
DIR=/opt/redimo-nexus-brana-boti
REL=/opt/redimo-nexus/current
DROPDIR=/etc/systemd/system/redimo-nexus-brana-boti.service.d
DROPIN=$DROPDIR/k7a-konzola.conf
CSOCK_PIN=c8e76c08e21476ea84de955caf2fcc6dfa090dc3649555c373371c871060b68e
declare -A PIN=(
  [brana_boti.py]=35f8b0a85daa4f4489b711352bc00776d54c763d0801fd62a8ee688d8f1707ca
  [most.py]=34fb12628f5d7a3ef8e9bcbd192c9b9c825a1a9546133280f8eed72192011f79
  [texty.py]=86a5228920fb952e7ab02d16114249556ef939fcdbe18d36909bb7954cece239
)
declare -A STARY=(
  [brana_boti.py]=772518eb07916543
  [most.py]=c456a6ca59538701
  [texty.py]=77e6813eb1aa3e61
)
UNITS="redimo-nexus-most redimo-nexus-brana-boti"
fail=0
ok()   { echo "OK   $*"; }
bad()  { echo "FAIL $*"; fail=1; }
info() { echo "INFO $*"; }
koniec() { [ "$fail" = 0 ] && { echo "VYSLEDOK PASS"; exit 0; } || { echo "VYSLEDOK FAIL"; exit 1; }; }
echo "K7a ručná brána VM 119 v2, režim $REZIM, $(date -u +%Y-%m-%dT%H:%M:%SZ)"
[ "$(id -u)" = 0 ] || { echo "spusti cez sudo"; exit 2; }

# zdroj console-socket.py z R5 (cesta podľa rozloženia current/)
CSOCK_SRC=""
for c in "$REL/grokbot-console-socket.py" "$REL/foundation/grokbot-console-socket.py" "$REL/console-socket.py"; do
  [ -f "$c" ] && [ ! -L "$c" ] && { CSOCK_SRC=$c; break; }
done

konzola_pristup() {  # $1 = povinne (1) alebo len informacia (0)
  if ! id nexus-console >/dev/null 2>&1; then bad "účet nexus-console chýba"; return; fi
  if runuser -u nexus-console -- test -w /run/redimo-nexus-brana-boti/vlastnik.sock; then
    ok "nexus-console smie písať do vlastnik.sock (karta botov)"
  elif [ "$1" = 1 ]; then
    bad "nexus-console NEMÔŽE písať do vlastnik.sock (karta botov nebude fungovať)"
  else
    info "nexus-console zatiaľ nemôže písať do vlastnik.sock – opraví to režim vykonaj (drop-in ACL)"
  fi
}

zdravie() {  # $1 = povinny pristup konzoly
  curl --noproxy '*' -fsS --max-time 3 --retry 6 --retry-connrefused --retry-max-time 20 http://127.0.0.1:8770/zdravie >/dev/null \
    && ok "most 8770 /zdravie" || bad "most 8770 /zdravie"
  curl --noproxy '*' -fsS --max-time 3 --retry 6 --retry-connrefused --retry-max-time 20 http://127.0.0.1:8766/zdravie >/dev/null \
    && ok "brána 8766 /zdravie" || bad "brána 8766 /zdravie"
  for u in $UNITS; do systemctl is-active -q "$u" && ok "$u active" || bad "$u nie je active"; done
  konzola_pristup "$1"
}

predpoklady() {
  for f in brana_boti.py most.py texty.py; do
    src="$REL/grokbot-k7-$f"
    if [ -f "$src" ] && [ ! -L "$src" ]; then
      s=$(sha256sum "$src" | cut -c1-64)
      [ "$s" = "${PIN[$f]}" ] && ok "zdroj $src pin ${s:0:16}" || bad "zdroj $src má ${s:0:16}, čakané ${PIN[$f]:0:16}"
    else bad "zdroj $src chýba alebo je odkaz"; fi
    cur=$(sha256sum "$DIR/$f" 2>/dev/null | cut -c1-64)
    case "$cur" in
      "${PIN[$f]}") ok "$DIR/$f už je K7a";;
      "${STARY[$f]}"*) ok "$DIR/$f je K7 ${cur:0:16} (na výmenu)";;
      *) bad "$DIR/$f má neznámu verziu ${cur:0:16} – nemeniť bez architekta";;
    esac
  done
  if [ -n "$CSOCK_SRC" ]; then
    s=$(sha256sum "$CSOCK_SRC" | cut -c1-64)
    [ "$s" = "$CSOCK_PIN" ] && ok "zdroj $CSOCK_SRC pin ${s:0:16}" || bad "zdroj $CSOCK_SRC má ${s:0:16}, čakané ${CSOCK_PIN:0:16}"
  else bad "console-socket.py z R5 nenájdený v $REL (grokbot-console-socket.py)"; fi
  [ -x /usr/bin/setfacl ] && ok "/usr/bin/setfacl je k dispozícii" || bad "/usr/bin/setfacl chýba (balík acl)"
  [ -x /usr/bin/python3 ] && ok "/usr/bin/python3 je k dispozícii" || bad "/usr/bin/python3 chýba"
  if [ -e "$DROPIN" ]; then
    grep -qx "ExecStartPost=/usr/bin/python3 -IB $DIR/console-socket.py" "$DROPIN" && ok "drop-in už je ($DROPIN)" \
      || bad "$DROPIN existuje s iným obsahom – nemeniť bez architekta"
  else ok "drop-in zatiaľ nie je (doplní vykonaj)"; fi
  for f in ulozisko_brany.py nexus-bot requirements.txt; do
    [ -f "$DIR/$f" ] && ok "$f ostáva $(sha256sum "$DIR/$f" | cut -c1-16)" || bad "$DIR/$f chýba"
  done
  for u in $UNITS; do
    exe=$(systemctl show -p ExecStart --value "$u" 2>/dev/null)
    case "$exe" in *"$DIR/"*) ok "$u spúšťa z $DIR";; *) bad "$u nespúšťa z $DIR";; esac
  done
}

vrat_beh() {  # vráti LEN zmeny behu $1 podľa jeho záznamu; nič nemaže (premenúva na .vratene-$1)
  local c=$1 st="$DIR/k7a-beh-$1.stav" f z
  for f in brana_boti.py most.py texty.py; do
    z="$DIR/$f.pred-k7a-$c"
    if [ -f "$z" ]; then cp -a "$z" "$DIR/$f" && ok "$f vrátený $(sha256sum "$DIR/$f" | cut -c1-16)" || bad "návrat $f"
    else info "$f: záloha behu $c nie je (beh ho nezmenil)"; fi
  done
  [ -f "$st" ] || return 0
  if grep -qx "csock=zaloha" "$st"; then
    cp -a "$DIR/console-socket.py.pred-k7a-$c" "$DIR/console-socket.py" && ok "console-socket.py obnovený $(sha256sum "$DIR/console-socket.py" | cut -c1-16)" || bad "obnova console-socket.py"
  elif grep -qx "csock=novy" "$st" && [ -f "$DIR/console-socket.py" ]; then
    mv -f "$DIR/console-socket.py" "$DIR/console-socket.py.vratene-$c" && ok "console-socket.py (vytvoril beh $c) -> .vratene-$c" || bad "console-socket.py"
  fi
  if grep -qx "dropin=vytvoril" "$st" && [ -f "$DROPIN" ]; then
    mv -f "$DROPIN" "$DROPIN.vratene-$c" && ok "drop-in (vytvoril beh $c) vypnutý" || bad "drop-in"
  else info "drop-in nepatrí behu $c – nemením"; fi
}

case "$REZIM" in
kontrola)
  predpoklady; zdravie 0; koniec;;
vykonaj)
  predpoklady
  [ "$fail" = 0 ] || { echo "predpoklady nesplnené, nič som nezmenil"; koniec; }
  CAS=$(date -u +%Y%m%dT%H%M%SZ)
  echo "CAS=$CAS (návrat: sudo bash $0 navrat $CAS)"
  systemctl stop redimo-nexus-brana-boti redimo-nexus-most || { bad "stop zlyhal"; koniec; }
  for f in brana_boti.py most.py texty.py; do
    cp -a "$DIR/$f" "$DIR/$f.pred-k7a-$CAS" || { bad "záloha $f"; break; }
    install -o root -g root -m 0644 "$REL/grokbot-k7-$f" "$DIR/$f.novy-$CAS" && mv -f "$DIR/$f.novy-$CAS" "$DIR/$f" || bad "kópia $f"
    s=$(sha256sum "$DIR/$f" | cut -c1-64); [ "$s" = "${PIN[$f]}" ] && ok "$f -> ${s:0:16}" || bad "$f po kópii ${s:0:16}"
  done
  # v3 (R7 Codexa): záznam behu $STAV hovorí, čo tento beh vlastní; návrat a oprava pri chybe menia len to.
  STAV="$DIR/k7a-beh-$CAS.stav"
  : > "$STAV" && chmod 0600 "$STAV" || { bad "záznam behu $STAV"; }
  if [ -e "$DIR/console-socket.py" ]; then
    cp -a "$DIR/console-socket.py" "$DIR/console-socket.py.pred-k7a-$CAS" && echo "csock=zaloha" >> "$STAV" || bad "záloha console-socket.py"
  else echo "csock=novy" >> "$STAV"; fi
  if [ "$fail" = 0 ]; then
    install -o root -g root -m 0644 "$CSOCK_SRC" "$DIR/console-socket.py.novy-$CAS" && mv -f "$DIR/console-socket.py.novy-$CAS" "$DIR/console-socket.py" || bad "kópia console-socket.py"
    [ "$(sha256sum "$DIR/console-socket.py" | cut -c1-64)" = "$CSOCK_PIN" ] && ok "console-socket.py -> ${CSOCK_PIN:0:16}" || bad "console-socket.py po kópii"
  fi
  if [ "$fail" = 0 ] && [ ! -e "$DROPIN" ]; then
    install -d -o root -g root -m 0755 "$DROPDIR" || bad "adresár drop-in"
    printf '# K7a (Grok Boti 9. 12. 2026): ACL konzoly na vlastnik.sock ako grokbot-gateway.unit z R5. Návrat: skript navrat.\n[Service]\nExecStartPost=/usr/bin/python3 -IB %s/console-socket.py\n' "$DIR" > "$DROPIN.novy-$CAS" \
      && chmod 0644 "$DROPIN.novy-$CAS" && mv -f "$DROPIN.novy-$CAS" "$DROPIN" && echo "dropin=vytvoril" >> "$STAV" && ok "drop-in $DROPIN (vytvoril tento beh)" || bad "drop-in"
  else
    echo "dropin=nemenil" >> "$STAV"; [ -e "$DROPIN" ] && info "drop-in už existoval, tento beh ho nemení"
  fi
  if [ "$fail" != 0 ]; then
    echo "chyba – vraciam len zmeny tohto behu ($STAV)"
    vrat_beh "$CAS"
  fi
  systemctl daemon-reload || bad "daemon-reload"
  systemctl start redimo-nexus-most && systemctl start redimo-nexus-brana-boti || bad "start zlyhal"
  zdravie 1; koniec;;
navrat)
  CAS=${2:?chýba CAS}
  STAV="$DIR/k7a-beh-$CAS.stav"
  if [ ! -f "$STAV" ]; then
    # beh bez záznamu (v2 alebo cudzí): súbory sa vrátia zo záloh, drop-in a console-socket.py sa nemenia
    info "chýba záznam behu $STAV (beh pred v3) – drop-in a console-socket.py nemením; o nich rozhodne architekt"
    fail=1
  fi
  systemctl stop redimo-nexus-brana-boti redimo-nexus-most
  vrat_beh "$CAS"
  systemctl daemon-reload || bad "daemon-reload"
  systemctl start redimo-nexus-most && systemctl start redimo-nexus-brana-boti || bad "start zlyhal"
  zdravie 0; koniec;;
*) echo "režim: kontrola | vykonaj | navrat <CAS>"; exit 2;;
esac
