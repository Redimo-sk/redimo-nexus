# Pripojenie cloudového bota k REDIMO Nexus

Cloudový bot beží v aplikácii svojho poskytovateľa. K vášmu serveru sa pripája cez bránu, ktorá je súčasťou tohto balíka.
Bot nedostane žiadne heslo ani kľúč. Dostane jednorazovú adresu pripojenia, ktorú mu vydá manažérska úroveň v Nexuse.
Pripojenie nikto ručne nepotvrdzuje. Bot má presne také oprávnenie ako úroveň, pod ktorou beží.

Tento sprievodca je pracovná verzia. Kroky 1, 3 a 4 sú vyskúšané automatickou skúškou na jednom stroji.
Krok 2 (verejná adresa), skutočná aplikácia bota a jednotky systemd v tomto balíku vyskúšané neboli.

## Čo treba vedieť vopred

- **Adresa pripojenia je do prvého pripojenia ako kľúč.** Kto ju získa skôr než váš bot, pripojí sa namiesto neho.
  Dajte ju len botovi, pre ktorého je, a po kroku 4 si overte, že sa pripojil práve on.
- Adresa prijme jedno pripojenie. Predvolene naň čaká 30 minút, potom prestane platiť.
- Po pripojení bota adresa nikoho ďalšieho neprijme, ani keby ju neskôr niekto videl.
- Bot vidí a píše len v projektoch svojej úrovne.
- Pripojenie môže kedykoľvek odvolať úroveň, ktorá ho založila, alebo jej nadradená úroveň.
- Zabudované úložisko mosta (sqlite) je skúšobné. Úrovne a ich projekty doň zapisujete príkazom (krok 1).
  Napojenie na úrovne priamo z Nexusu v tomto balíku ešte nie je.

## Čo budete potrebovať

- server s Linuxom a Pythonom 3.12, na ktorom beží Nexus,
- právo správcu na tomto serveri,
- bota v aplikácii poskytovateľa, ktorá vie pridať server MCP s prihlásením OAuth.

## Príprava (raz)

1. Vytvorte účet služby: `sudo useradd --system --no-create-home --shell /usr/sbin/nologin redimo-nexus-brana`.
2. Skopírujte balík do `/opt/redimo-nexus-brana-boti` a v ňom vytvorte prostredie:
   `python3 -m venv venv && venv/bin/pip install -r requirements.txt`.
3. Skopírujte `brana.env.priklad` do `/etc/redimo-nexus-brana-boti/brana.env` a upravte ho (krok 2 nižšie).
4. Skopírujte obe jednotky z priečinka `systemd/` do `/etc/systemd/system/` a spustite:
   `sudo systemctl daemon-reload && sudo systemctl enable --now redimo-nexus-most redimo-nexus-brana-boti`.

Príkaz `nexus-bot` spúšťajte cez `sudo`. Bez `sudo` funguje len účtu, ktorého číslo (UID) je
v `NEXUS_BRANA_VLASTNIK_UID` a ktorý je v skupine `redimo-nexus-brana`.
Za ktorú úroveň smie volajúci konať, rozhoduje jadro Nexusu (most) podľa jeho overeného čísla účtu (UID), nie brána.
Účet, ktorý jadro k úrovni nepriradilo, dostane odmietnutie „Tvoj účet nesmie konať za túto úroveň“.
Keď jadro neodpovedá, brána nič nezaloží, neodvolá ani neobnoví.

## Krok 1: Zvoľte úroveň, meno bota a projekt

1. Zvoľte manažérsku úroveň, pod ktorou bot pobeží, napríklad `L1`. So skúšobným úložiskom ju zapíšte takto:

```
cd /opt/redimo-nexus-brana-boti
sudo -u redimo-nexus-brana env NEXUS_MOST_SQLITE=/var/lib/redimo-nexus-most/most.sqlite \
  venv/bin/python most.py uroven --meno L1 --nadradena L0 --projekty skuska --uid 0
```

   `--nadradena` je úroveň nad ňou (smie pripojenia tejto úrovne odvolať), `--projekty` sú projekty, v ktorých bot smie
   pracovať, `--uid` sú čísla účtov, ktoré smú za úroveň konať (`0` je `sudo`). Príkaz vypíše stabilné id úrovne
   (`lvl_…`). Nadradenú úroveň zapíšte rovnako, ak má sama zakladať alebo odvolávať pripojenia.
   Úrovne, ich principálov a identity vypíše `most.py urovne`.
2. Zvoľte meno bota, napríklad `bot-1`. Povolené sú malé písmená, číslice a pomlčka. Meno patrí úrovni, ktorá ho pripojila prvá.
3. Rozmyslite si, v ktorom projekte a vlákne budete s botom hovoriť. Projekt musí patriť úrovni bota.

Jedna úroveň môže mať viac botov a jeden bot viac pripojení.

## Krok 2: Zapnite verejnú adresu

Aplikácia bota sa pripája z internetu, preto brána potrebuje verejnú adresu s https.
Brána sama počúva len na `127.0.0.1:8766`. Zverejnite výlučne tento port. Port mosta (8770) nezverejňujte nikdy.

Certifikát musí byť verejne dôveryhodný, lebo sa k bráne pripája cloud poskytovateľa bota, nie váš počítač.
Vlastná certifikačná autorita (napríklad LAN CA) ani certifikát podpísaný sám sebou tu nestačia.

Vyberte jednu z možností. Všetky vedú k tomu istému výsledku: adrese `https://…`, ktorá posiela požiadavky na
`127.0.0.1:8766`. Ktorú si vyberiete, rozhodujete vy. Nexus nevyžaduje žiadnu konkrétnu službu ani účet.

| Možnosť | Kedy sa hodí | Čo potrebujete | Adresa |
|---|---|---|---|
| A. Tailscale Funnel | Tailscale už používate alebo nechcete otvárať porty | účet Tailscale, Funnel povolený v nastaveniach siete | stála, `https://<stroj>.<sieť>.ts.net` |
| B. Vlastná doména a Caddy | máte doménu a verejnú IP adresu | záznam DNS, otvorený port 443 | stála, vaša doména |
| C. Vlastná doména a nginx | nginx už na serveri beží | záznam DNS, port 443, certifikát (napríklad Let's Encrypt) | stála, vaša doména |
| D. Pomenovaný tunel (napríklad Cloudflare Tunnel) | nemáte verejnú IP adresu, doména je u poskytovateľa tunela | účet u poskytovateľa tunela | stála, vaša doména |
| E. Rýchly tunel na skúšku | chcete len vyskúšať, či bot funguje | nič | dočasná, mení sa pri každom spustení |
| F. Služba Redimo (voliteľná) | nechcete nič z toho nastavovať sami | dohodu s Redimom | podľa dohody |

Možnosť F je len ponuka. Brána funguje rovnako s ktoroukoľvek z možností A až E a bez akejkoľvek väzby na Redimo.

### A. Tailscale Funnel

1. V administrácii Tailscale zapnite pre sieť HTTPS certifikáty a pre tento stroj povoľte Funnel.
2. Na serveri: `sudo tailscale funnel --bg 8766`. Funnel zverejní port 8766 na adrese `https://<stroj>.<sieť>.ts.net`.
3. Kontrola: `tailscale funnel status` ukáže práve jedno pravidlo, a to na `127.0.0.1:8766` (alebo `localhost:8766`).
   Iný port nezverejňujte.
4. Funnel posiela požiadavky zo samotného stroja. Hlavičku adresy klienta nechajte vypnutú, kým si neoveríte,
   že ju Funnel nastavuje sám a klient ju nevie podvrhnúť. Dovtedy brána počíta limity spoločne pre všetkých.

### B. Vlastná doména a Caddy

Záznam DNS (A alebo AAAA) nasmerujte na server a otvorte port 443. Do `Caddyfile` pridajte:

```
bot.vasa-domena.sk {
    reverse_proxy 127.0.0.1:8766
}
```

Caddy si certifikát vybaví sám. Direktívu `log` do tohto bloku nedávajte. V `brana.env` nastavte
`NEXUS_BRANA_ADRESA_HLAVICKA=X-Forwarded-For` a `NEXUS_BRANA_PROXY=127.0.0.1,::1`.

### C. Vlastná doména a nginx

```
server {
    listen 443 ssl;
    server_name bot.vasa-domena.sk;
    ssl_certificate     /etc/letsencrypt/live/bot.vasa-domena.sk/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/bot.vasa-domena.sk/privkey.pem;
    access_log off;
    error_log /var/log/nginx/brana-botov.error.log crit;
    location / {
        proxy_pass http://127.0.0.1:8766;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_http_version 1.1;
        proxy_buffering off;
    }
}
```

V `brana.env` nastavte `NEXUS_BRANA_ADRESA_HLAVICKA=X-Real-IP` a `NEXUS_BRANA_PROXY=127.0.0.1,::1`.
`proxy_buffering off` je potrebné kvôli priebežným odpovediam MCP.

### D. Pomenovaný tunel

Pri Cloudflare Tunnel založte tunel (`cloudflared tunnel create brana-botov`) a v jeho nastavení dajte jediné
pravidlo `ingress` pre vašu doménu na `http://127.0.0.1:8766`, potom `http_status:404`. Úroveň záznamov tunela
nastavte na `warn`. Adresu klienta posiela hlavička `Cf-Connecting-Ip`: zapíšte ju do
`NEXUS_BRANA_ADRESA_HLAVICKA` a `NEXUS_BRANA_PROXY=127.0.0.1,::1`.

### E. Rýchly tunel na skúšku

Napríklad `cloudflared tunnel --url http://127.0.0.1:8766`. Adresa sa mení pri každom spustení, takže po
reštarte tunela treba zmeniť `NEXUS_BRANA_URL` a všetkých botov pripojiť znova. Na trvalú prevádzku sa nehodí.

### F. Služba Redimo (voliteľná)

Redimo vie verejnú adresu pripraviť a spravovať za vás. Podmienky sa dohodnú osobitne. Na vašom serveri sa aj tak
zverejňuje len port 8766 a ostatné kroky tohto sprievodcu sa nemenia.

### Po ktorejkoľvek možnosti

Výslednú adresu zapíšte do `NEXUS_BRANA_URL` (bez cesty a bez lomky na konci) a reštartujte bránu.
Ak vaša proxy alebo tunel posiela adresu klienta v hlavičke, zapíšte názov tej hlavičky do `NEXUS_BRANA_ADRESA_HLAVICKA`.
Brána potom počíta limity pre každého klienta zvlášť. Podrobnosti sú v `brana.env.priklad`.
**Záznamy proxy, tunela a trasovania (povinné, v6 R3).** Adresa pripojenia je súčasťou cesty (`/p/<kód>/…`),
hlavička `Authorization` nesie token a query pri prihlásení nesie kódy OAuth. Nič z toho nesmie ísť do záznamov:

- **Caddy:** v bloku brány nedávajte direktívu `log` (bez nej Caddy prístupy nezapisuje).
- **nginx:** v `location` brány `access_log off;` a pre server brány `error_log … crit;` (chybový záznam nginx obsahuje
  riadok požiadavky s cestou).
- **Tunel (napríklad cloudflared) a Tailscale Funnel:** úroveň záznamov najviac `warn`, bez záznamu požiadaviek.
- **Trasovanie a monitoring (OpenTelemetry, APM, WAF):** na bráne a jej proxy ich nezapínajte. Ak sú nutné, len
  s nahradením cesty za `/p/<skryté>/…` a bez hlavičiek a query.
- **Brána sama:** prístupový záznam Uvicornu je vypnutý a knižnice HTTP (`httpx`, `httpcore`) zapisujú až od úrovne
  `warning`, teda bez adries požiadaviek (dokladá skúška R3 v `testy/skuska_v6.py`).

Skúška po nastavení: zvonka zavolajte `curl -s -o /dev/null "$NEXUS_BRANA_URL/p/ZNACKA-SKUSKY-R3-0000000000000000000000000/mcp?x=ZNACKA-SKUSKY-R3"`
a potom prehľadajte záznamy proxy, tunela, trasovania aj brány (`journalctl -u redimo-nexus-brana-boti -u redimo-nexus-most --since -5min`)
na reťazec `ZNACKA-SKUSKY-R3`. Výsledok musí byť prázdny; inak nastavenie opravte skôr, než pripojíte prvého bota.
Keď sa verejná adresa zmení, botov treba pripojiť znova.

Overenie zvonka, z iného počítača:

```
curl -s -o /dev/null -w '%{http_code}\n' https://VASA-ADRESA/zdravie
curl -s -o /dev/null -w '%{http_code}\n' -X POST https://VASA-ADRESA/mcp
```

Prvý príkaz má vypísať `200`, druhý `404`. Mimo adresy pripojenia brána nič neponúka.

## Krok 3: Založte pripojenie

Na serveri spustite:

```
sudo nexus-bot pripoj --uroven L1 --identita bot-1 --texty
```

Príkaz vypíše adresu pripojenia v tvare `https://VASA-ADRESA/p/<kód>/mcp`, čas, dokedy čaká na prvé pripojenie,
a tri texty pre bota. Adresu brána neukladá. Ak ju stratíte, založte nové pripojenie.
Inú dobu čakania nastavíte prepínačom `--platnost` v sekundách, napríklad `--platnost 600`.

## Krok 4: Vložte tri texty do aplikácie bota

1. Prvý text pošlite botovi ako požiadavku, aby si pridal server MCP.
2. Druhý vložte do trvalých pokynov bota.
3. Tretí nastavte ako rutinu, ktorá sa spúšťa každých 15 minút.

Bot sa prihlási sám, nič nepotvrdzujete. Potom si pripojenie overte:

```
sudo nexus-bot stav
```

Pri bote má byť stav `spojené` a názov jeho aplikácie. Ak je stav `spojené` a váš bot pripojený nie je, pripojil sa niekto iný:
pripojenie hneď odvolajte (`sudo nexus-bot odvolaj --uroven L1 bot-1`) a založte nové.
Ak bot pripojenie nestihol, stav je `vypršané`. Zopakujte krok 3.

## Skúšobná správa

So skúšobným úložiskom (sqlite) pošlete botovi správu takto:

```
cd /opt/redimo-nexus-brana-boti
sudo -u redimo-nexus-brana env NEXUS_MOST_SQLITE=/var/lib/redimo-nexus-most/most.sqlite \
  venv/bin/python most.py vloz --od vlastnik --pre bot-1 --projekt skuska --vlakno skuska --text "Ahoj, odpovedz jednou vetou."
```

Projekt musí byť medzi projektmi úrovne bota, inak bot správu neuvidí.
Príkaz vypíše id správy. Bot si správu prevezme pri najbližšej kontrole, teda najneskôr o 15 minút. Stav zistíte takto:

```
sudo -u redimo-nexus-brana env NEXUS_MOST_SQLITE=/var/lib/redimo-nexus-most/most.sqlite \
  venv/bin/python most.py stav-spravy ID-SPRAVY
```

Pri správe uvidíte tri časy: kedy ju bot prevzal, kedy odpovedal a kedy ju potvrdil. Pri odpovedi je aj jej text.

## Prehľad, odvolanie a obnova

- `sudo nexus-bot stav` ukáže pripojenia: bota, úroveň, stav a posledné volanie. `--uroven L1` ukáže len pripojenia jednej úrovne.
- `sudo nexus-bot odvolaj --uroven L1 bot-1` bota okamžite odpojí. Jeho adresa aj prístup prestanú platiť.
  Odvolať smie úroveň, ktorá pripojenie založila, alebo jej nadradená. Iná úroveň dostane odmietnutie.
- `sudo nexus-bot obnov --uroven L1 bot-1` za odvolané pripojenie vydá **novú** adresu (vyššia generácia). Pôvodná adresa
  ani staré tokeny už neplatia. Novú adresu dajte botovi ako pri kroku 4; platia rovnaké pravidlá ako pri novej adrese
  (pozri „Čo treba vedieť vopred“). V `stav` je pôvodné pripojenie označené ako nahradené.
- `--pripojenie con_…` pri `odvolaj` a `obnov` vyberie jedno pripojenie, keď ich má bot viac.
- `sudo nexus-bot texty --adresa ADRESA-PRIPOJENIA --identita bot-1` vypíše tri texty znova.

## Čo brána zapisuje

Každé volanie bota a každé založenie, odvolanie a obnova pripojenia ide do tabuľky `audit` v úložisku `brana.sqlite`
v adresári z `NEXUS_BRANA_STAV`, v tej istej transakcii ako samotná zmena, spolu s úrovňou, ktorá krok urobila,
a s tým, o čo žiadala. Text správ sa do auditu nezapisuje.
Prístupové tokeny a kód adresy pripojenia sa ukladajú len ako odtlačky (sha256), nie v čitateľnej podobe.
Úložisko má práva 0600 a adresár 0700.

## Skúšobný rozhovor K7 v jadre

Čistá migrácia 0076 pripraví schému a poskytovateľa GrokBot. Nevytvorí žiadneho bota, skúšobné vlákno, používateľskú rolu ani spojenie.
Syntetické údaje pre izolovanú skúšku sú v `tools/fixtures/k7-disposable-bots.sql`. Do inštalácie vlastníka nepatria.
Vlastník potvrdzuje dve samostatné pripojenia vo svojej inštancii. Postup nižšie opisuje výhradne príklad v skúšobnom prostredí.
Správca skúšobnej databázy vloží schválené číselné UID obsluhy do `nexus.k7_bot_principal(uid)`.
Rovnaké UID sa pridá do `NEXUS_BRANA_VLASTNIK_UID` a má mať prístup k riadiacemu socketu brány. Úrovne a povolenia
v režime Nexus spravuje MariaDB. Príkazy na správu SQLite zapisujú skúšobnú databázu SQLite.

Brána aj most pre K7 čítajú z rovnakého súboru prostredia `NEXUS_MOST_ULOZISKO=nexus`. Most používa socket
`NEXUS_MOST_MARIADB_SOCKET` a účet `redimo-nexus-brana@localhost` s overením `unix_socket`. Brána povoľuje identity
`iris,eunomia` cez `NEXUS_BRANA_IDENTITY`. Pre odoslanie z konzoly musí správca zapnúť existujúci prepínač správ AI
manažérom. Správy K7 používajú textový formát v6.

Obsluha vydá pre každého bota vlastnú adresu cez `nexus-bot pripoj --uroven K7-skuska --identita iris` a rovnakým
príkazom pre `eunomia`. Adresu zadá priamo do nastavenia MCP príslušného bota a dokončí OAuth. Adresu považuje za
tajomstvo a nekopíruje ju do akceptačného záznamu. Po OAuth konzola umožní vybrať obe identity. Odpovede viazané na
správu sa zobrazia vo vlákne s menom bota. Pri `nexus-bot odvolaj --uroven K7-skuska iris --pripojenie <ID-skúšobného-spojenia>` má výsledok potvrdiť,
že jadro odvolanie prijalo. Stav oboch identít zostáva dostupný v konzole aj cez `nexus-bot stav --uroven K7-skuska`.
