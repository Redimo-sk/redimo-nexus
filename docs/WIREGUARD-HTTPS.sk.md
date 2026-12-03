# Prístup k Nexusu z jediného notebooku cez WireGuard

Správca môže k bežnej súkromnej LAN pridať jeden notebook s adresou z rozsahu CGNAT. WireGuard musí končiť priamo v Ubuntu s Nexusom. Ak tunel končí na inom smerovači, tento postup sa na také spojenie nevzťahuje.

1. Na schválenom vydaní s príkazom `vpn-peer` over, že WireGuard je funkčný. Jeho konfigurácia musí priradiť presnú zdrojovú IPv4 notebooku jedinému overenému peeru. Na firewalle povoľ iba dohodnutú kombináciu vstupného WireGuard rozhrania, zdrojovej /32, cieľovej adresy servera a TCP portu 8443. Tú istú zdrojovú adresu na ostatných vstupoch odmietni. Pôvodný LAN prístup správcu si ponechaj na overenie a obnovu.
2. Na dôveryhodnej konzole Ubuntu zadaj `sudo python3 -EB /opt/redimo-nexus/current/lan_tls_setup.py vpn-peer ROZHRANIE ADRESA/32`. Názov a adresu nahraď už schválenými hodnotami. Príkaz overí Linux WireGuard rozhranie a uloží jednu politiku do `/etc/redimo-nexus/vpn-peer.json`. Nové zadanie nahradí predošlého voliteľného klienta.
3. Počas dohodnutého servisného okna reštartuj službu `redimo-nexus`. Reštart ukončí jej dočasné relácie a pri dočasnom certifikáte vyžaduje overenie nového odtlačku. Over verejný spojovací údaj z dôveryhodnej konzoly a riadne prihlásenie vlastníka z notebooku cez VPN aj z pôvodnej LAN. Ak sa rozhranie vytvorí až po službe alebo sa zruší a vytvorí znova, po jeho sprevádzkovaní je potrebný nový reštart služby. Webové rozhranie používa pôvodnú adresu servera a TLS port.
4. Pre návrat na samotnú LAN zadaj `sudo python3 -EB /opt/redimo-nexus/current/lan_tls_setup.py clear-vpn-peer` a v dohodnutom okne opäť reštartuj službu. Over funkčný LAN vstup a odmietnutie dodatočného spojenia cez VPN.

V predchádzajúcom vydaní bez tejto funkcie najskôr použi riadne vydanú a overenú aktualizáciu podľa postupu správcu. Konfigurácia VPN patrí do súboru v adresári `/etc` mimo nainštalovaných verzií. Oprávnenie na bežné párovanie a prvotné prihlásenie vlastníka stále overuje Nexus.
