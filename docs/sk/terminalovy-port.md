# Terminál vlastníka pri dočasnom certifikáte (samostatný HTTPS port)

*English: [../terminal-port.md](../terminal-port.md)*

Pri dočasnom LAN certifikáte má konzola jedinú IP adresu a žiadne druhé DNS meno. Terminál preto beží na druhom HTTPS poslucháči tej istej IP adresy s tým istým certifikátom. Konzola ostáva na porte 8443. Terminál používa port 8444. Zmeniť ho môže `terminal_port` v `/etc/redimo-nexus/lan.json` (1024 – 65535, nie port konzoly). Poslucháč prijme len schválenú klientsku podsieť LAN. VPN poslucháč terminálu a jeho pravidlá firewallu nie sú súčasťou tohto kroku. Dočasná konfigurácia s DNS menom konzoly terminál neponúka, lebo IP terminál by bol iná stránka (site). Režim s vlastným certifikátom (`terminal_host` na porte 8443) sa nemení.

## Pravidlá požiadaviek

- Každý soket odpovedá len na svoj presný `Host:port`. Iná jediná autorita dostane na oboch soketoch `421 Misdirected Request`. Chýbajúci, zdvojený alebo preposlaný hostiteľ ostáva `403`.
- Prihlásená konzola vydá jednorazový lístok (`POST /terminal/open`). Platí najviac 60 sekúnd, je viazaný na reláciu prehliadača a okno terminálu a server si ho ukladá len ako hash SHA-256.
- Prvá navigácia je `POST /terminal/enter` na port terminálu s presným `Origin: https://<ip>:8443`, `Sec-Fetch-Site: same-site` a lístkom. Odpoveď je `303` s rozdelenou (partitioned) cookie grantu viazanou na hostiteľa. Druhé použitie je odmietnuté.
- Presmerované načítanie rámca (`GET` bez `Origin`, `Sec-Fetch-Site: same-site`, `Sec-Fetch-Dest: iframe`) prejde len pre dokument rámca a len s platnou cookie grantu.
- Každá ďalšia požiadavka prichádza z dokumentu terminálu: `Sec-Fetch-Site` musí byť `same-origin` (alebo chýbať) a `Origin`, ak je prítomný, presne `https://<ip>:8444`. WebSocket vždy potrebuje tento presný `Origin`. Iné metódy než `GET` sú odmietnuté. Podmienky prvej navigácie a tieto podmienky sa neprekrývajú.
- Načítanie na najvyššej úrovni (`Sec-Fetch-Dest: document`), požiadavka z inej stránky a každá požiadavka s prihlasovacím údajom konzoly (`X-Nexus-Key`) sú na porte terminálu odmietnuté.

## Cookies a odhlásenie

Prehliadače cookies podľa portu neoddeľujú (RFC 6265, časť 8.5). Konzola a terminál preto vidia cookies toho druhého. Konzola sa overuje len hlavičkou svojej relácie, nikdy cookie. Terminál prijme len svoju cookie grantu a cookie PAM. Proxy skladá každú požiadavku do Cockpitu nanovo: pevný `Host: localhost`, `Origin: http://localhost` a prípadne len `cockpit+nexus=<PAM relácia>`. Žiadna cookie Nexusu, prihlasovací údaj konzoly ani nesúvisiaca cookie neodíde upstream a nič z toho sa nezapisuje do logu.

Odhlásenie z konzoly odvolá všetky granty terminálu a PAM relácie toho istého vlastníka Ubuntu, aj tie otvorené z inej relácie prehliadača. Otvorené WebSockety dostanú `logout` pre Cockpit a zatvorenie podľa RFC 6455.

## sudo

Terminál je bežné PAM prihlásenie vlastníka cez Cockpit (`X-Superuser: none`). Členstvo v skupine `sudo` platí ako pri inom prihlásení a `sudo` sa pýta vlastné heslo vlastníka. Inštalátor nič nepridáva do sudoers ani do skupín.

## Skúšky

`sudo bash tools/test-terminal-port.sh` (potrebuje `python3-wsproto` a sieťový menný priestor) spustí skutočné TLS poslucháče na oboch portoch proti náhradnému Cockpitu, ktorý si zapisuje prijaté požiadavky.
