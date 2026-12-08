# Pôvod kódu

## Vlastný kód

- Autor a vlastník: vlastný kód ekosystému Redimo.
- Zdroj: `xai-brana-boti/brana.py` z CT 251.
- sha256 zdroja: `1235755f99b3fc677fef2f9b0ccfd4b464e3cd945b1c98ad75fab9055856505d` (1118 riadkov).
- Dátum prevzatia: 7. 12. 2026.
- `brana_boti.py` vznikol úpravou zdroja. V prvej verzii balíka ostalo zo 1118 riadkov zdroja 604 bez zmeny
  (porovnanie po riadkoch); po tretej verzii je ich menej, znova sa to nepočítalo.
- `most.py`, `nexus-bot`, `texty.py` a `testy/skuska_e2e.py` sú nové súbory napísané pre tento balík.

## Zmeny oproti zdroju (`brana_boti.py`), prvá verzia balíka

Tento oddiel opisuje prvú verziu. Čo z neho tretia verzia zrušila alebo nahradila, je v oddiele „Tretia verzia“ nižšie.

Odstránené:

- nástroje `ekosystem_katalog`, `memory_search`, `memory_write`, `db_query`, `idrac_stav`, `serena_tools`, `serena_call`,
  `agenthub_tools`, `agenthub_call`;
- dynamické zrkadlo cudzích nástrojov (`dynamicke`, `_schema`, `BranaMCP.call_tool`); v `BranaMCP.list_tools` ostalo len
  skracovanie popisov na 1000 znakov;
- kľúče SSH a vzdialené skripty cez SSH (funkcie `ssh_kluc`, `serena_relacia`, `agenthub_relacia`, `vysledok_nastroja`
  a funkcia vzdialeného volania), konštanty `ZAKLADNE_PROJEKTY`, `SERENA`, `AGENTHUB_SSH`, `SSH_KLUCE`, `MAPA_NASTROJOV`,
  `NEDOSTUPNE` a konštanta príkazu SSH k databáze;
- modul politiky čítania (import aj použitie);
- čítanie konfiguračných súborov (`nacitaj_env`, `nacitaj_tajne`, `tajne`, `TAJNE_ENV`, `TAJNE_MAX_VEK`, `HUB`, `KONF`);
- schvaľovanie cez sieťovú identitu: `tailnet_identita`, `SCHVALOVATELIA`, `TAILNET`, formulár s tokenom CSRF (`csrf`),
  diagnostická cesta `/kto`;
- zápis registra botov do databázy v `bot_register`.

Zmenené:

- konfigurácia len z prostredia s predponou `NEXUS_BRANA_`; `NEXUS_BRANA_URL` je povinná;
- `ja()`: identita musí byť v `NEXUS_BRANA_IDENTITY` a nesmie byť v `odvolane.json`;
- `kluc()`: namiesto kľúča identity vracia token mosta, ktorý číta pri každom volaní zo súboru;
- `hub()`: posiela hlavičky `X-Nexus-Identity` a `X-Nexus-Most-Token`;
- `neprecitane()`: projekty berie z mosta (`GET /api/state`); nepovinný parameter `info` odovzdá `dalsia_kontrola_s`;
- `hub_inbox`: odpoveď má navyše pole `dalsia_kontrola_s`;
- `BranaOAuth.schval()`: bez CSRF, volá sa len z vlastníckeho socketu, vracia kód chyby;
- cesta `/schvalenie`: POST vždy 403; GET čaká alebo vydá kód (oddelené dokončenie ostalo);
- `brana_navod` a pokyny servera: neutrálny text zo slovníka `texty.py`;
- predvolená povolená návratová adresa je už len jedna;
- parametre v adresách mosta sa kódujú (`quote`);
- spúšťanie: `asyncio.run(hlavna())`, aby v tej istej slučke bežal aj vlastnícky socket.

Pridané:

- vlastnícky socket (`vlastnik_server`, `vlastnik_spojenie`, `vlastnik_op`) s overením volajúceho cez `SO_PEERCRED`;
- `odvolane()`, `zapis_odvolane()`, `aktivna()`, `BranaOAuth.odvolaj()`, `zamietni()`, `cakajuce()`, `pocty()`, `posledne_volania()`;
- operácia `obnov` (zrušenie odvolania) – nad rámec zadania, aby odvolanie nebolo slepou uličkou;
- kontrola tvaru identít pri štarte (identita je súčasťou názvu súboru);
- odvolaná identita nevymení kód ani obnovovací token.

Identifikátory zo zdroja ostali (`ja`, `kluc`, `boti`, `over_bot`, `hub`, `neprecitane`, `BranaOAuth`, `nastroj`, `Straz`, …).
Popisy nástrojov a chybové hlásenia pre bota ostali na mieste v kóde, bez diakritiky ako v zdroji.
Texty pre človeka sú v slovníku `texty.py`.

## Spevnenie 7. 12. 2026 (druhá verzia balíka)

- Registrácia klientov: klient, ktorého vlastník ešte nikdy nepotvrdil, vyprší (`NEXUS_BRANA_KLIENT_TTL`); pri plnom strope
  (`NEXUS_BRANA_MAX_KLIENTOV`) vypadnú najstarší nepotvrdení. Potvrdení ostávajú. Evidencia je v `klienti_meta` v `oauth.json`.
- Neúspešné prihlásenia sa počítajú na pôvodcu (adresa klienta; pri výmene tokenu známeho klienta adresa a `client_id`),
  nie spoločne. Spoločný strop ostal ako poistka a neblokuje požiadavky s platným prístupovým alebo obnovovacím tokenom.
- Limit požiadaviek: s platným tokenom na identitu, bez neho na adresu klienta. Adresa sa z hlavičky berie len pri
  nastavenej `NEXUS_BRANA_ADRESA_HLAVICKA`; `uvicorn` už adresu spojenia podľa hlavičiek neprepisuje.
- Token je viazaný na adresu servera MCP: `validate_token_resource=True` v nastavení knižnice a rovnaká kontrola
  v `load_access_token` a pri obnovovacom tokene. Žiadosť pre adresu iného servera sa odmietne už pri `authorize`.
  Klient, ktorý adresu neuvedie, dostane token viazaný na tento server.
- Kód sa spotrebuje pri prvom predložení (`load_authorization_code`), teda aj pri nesprávnom verifieri.
- Odmietnutie mostom: `hub()` vyhodí `MostOdmietol` s krátkym kódom dôvodu; kód ide botovi aj do auditu, bez argumentov.
- Most: každá chyba má stabilný kód v poli `code`; zápis bota do neznámeho projektu, neznámemu adresátovi a do cudzieho
  vlákna sa odmieta (`Odmietnute`).

## Tretia verzia 7. 12. 2026: bez schvaľovania človekom, oprávnenie z manažérskej úrovne

Odstránené (oproti prvej a druhej verzii):

- potvrdzovanie pripojenia vlastníkom: `BranaOAuth.schval()`, `zamietni()`, `cakajuce()`, `pocty()`, cesta `/schvalenie`
  a jej stránka, operácie socketu `schval`, `zamietni`, `cakajuce`, príkazy `nexus-bot schval / zamietni / cakajuce`;
- `odvolane.json`, `odvolane()`, `zapis_odvolane()`, `aktivna()`: odvolanie je stav pripojenia, nie zoznam identít;
- vypršanie nepotvrdených klientov (`NEXUS_BRANA_KLIENT_TTL`); `klienti_meta` teraz drží, ku ktorému pripojeniu klient patrí;
- texty stránky v `texty.py` (`stranka.*`).

Zmenené:

- pripojenie zakladá manažérska úroveň cez riadiaci socket (`riadenie_op`: `pripoj`, `odvolaj`, `obnov`, `stav`);
  socket ostal na tej istej ceste a s tou istou kontrolou UID (`SO_PEERCRED`);
- všetky cesty OAuth aj MCP sú pod predponou `/p/<kód>/…`. Robí to obal `Straz`: overí kód (v stave je len jeho sha256),
  predponu odstráni a v odpovediach prepíše adresy v metadátach a v hlavičke `WWW-Authenticate`. Knižnica `mcp` o predpone
  nevie; jej metadáta sú statické, preto sa prepisujú v obale, nie v knižnici. Mimo platnej predpony je 404 (okrem `/zdravie`);
- `authorize` vydá kód hneď, bez čakania na človeka; po prvej úspešnej výmene je pripojenie `spojene` a ďalšiu novú
  autorizáciu na tej istej adrese odmietne. PKCE, povolené návratové adresy a jednorazový kód ostali;
- token nesie identitu, úroveň a pripojenie; platí len na adrese svojho pripojenia a len kým pripojenie nie je odvolané;
- `hub()` posiela mostu navyše `X-Nexus-Uroven`; audit má pri každom volaní `uroven` a `pripojenie` (prvých 12 znakov odtlačku);
- `NEXUS_BRANA_IDENTITY` je už len nepovinné obmedzenie mien; `NEXUS_BRANA_MAX_KLIENTOV` platí na jedno pripojenie;
  `NEXUS_BRANA_URL` musí byť bez cesty;
- `nexus-bot`: príkazy `pripoj`, `stav`, `odvolaj`, `obnov`, `texty`; `texty` berie adresu pripojenia parametrom,
  lebo brána ju v čitateľnej podobe neukladá;
- `most.py`: tabuľka `urovne`, hlavička `X-Nexus-Uroven`, obmedzenie na projekty úrovne (`mimo_urovne`),
  `GET /api/levels/{id}`, príkazy `uroven` a `urovne`.

Pridané:

- `BranaOAuth.zaloz()`, `odvolaj()`, `obnov()`, `prehlad()`, `stav_pripojenia()`, `platne()`;
- `PRIPOJENIE` (kontext požiadavky), `rozloz()`, `prepis_adresy()`, `most_uroven()`, `smie_riadit()`;
- nové nastavenie `NEXUS_BRANA_PLATNOST`.

Zachované z medzistavu koordinátora: `args_audit` (audit bez textu správ) a skúška g3.

## Piata verzia 8. 12. 2026: oprava 15 nálezov R7 (1. kolo)

Tento oddiel nahrádza v štvrtej verzii: súborový stav `oauth.json`, súbor `audit.jsonl` (`NEXUS_BRANA_LOG`), spoločnú
poistku `NEXUS_BRANA_ZLE_SPOLU`, `GET /api/levels/{id}`, obnovu pôvodnej adresy a predvolené vlákno `general`.

Nové súbory: `ulozisko_brany.py` (transakčné úložisko brány). Všetky súbory balíka napísal Claude (Opus 5.5) pre tento
balík; nič cudzie sa nepreberalo.

Zmenené a pridané:

- **Úložisko:** SQLite (WAL, `synchronous=FULL`, `BEGIN IMMEDIATE`) s tabuľkami pripojení, klientov, kódov, tokenov
  (len sha256), použitých obnovovacích tokenov, botov, dispečera, odoslaných a auditu. Audit sa zapisuje v tej istej
  transakcii ako zmena. Odmietnutie s vedľajším účinkom (`Odmietnutie`) zmenu aj audit potvrdí a chybu knižnice vyhodí až
  po transakcii. Súbor 0600, adresár 0700.
- **Autorita jadra:** pripojiť, odvolať, obnoviť aj vypísať pripojenia povolí len jadro (`POST /api/levels/authorize`)
  podľa principála zo `SO_PEERCRED`. Pri chybe alebo nedostupnosti jadra brána nič nepovolí.
- **Stabilné id:** úrovne `lvl_…`, identity `idt_…`, pripojenia `con_…`; brána ich posiela mostu v hlavičkách a most ich
  overuje.
- **Odvolanie:** register odvolaní v jadre (`POST /api/connections/revoke`); jadro odmietne generáciu pripojenia
  menšiu alebo rovnú odvolanej.
- **Obnova** vydá novú adresu a novú generáciu (`nahrada_za`); stará adresa ani tokeny už neplatia.
- **OAuth:** kód sa spotrebuje až pri výmene; registrácia nad strop sa odmietne (nikto nevypadne); rotácia obnovovacieho
  tokenu s odhalením opakovaného použitia (zneplatní celú sériu); kontrola `resource` pri `authorize` aj pri `/token`
  (voliteľne povinná: `NEXUS_BRANA_RESOURCE_POVINNY`); verejný klient (`--verejny-klient`).
- **Väzba odpovede:** odpoveď a správa s `reply_to` dedí projekt a vlákno pôvodnej správy; nesúlad je chyba. Vlákno je
  povinné.
- **Objekty mimo dosahu** vracajú `404 nenajdene`; skutočný dôvod ide len do auditu (`audit_reason`).
- **Most:** idempotencia zápisov (`Idempotency-Key`, `409 konflikt_idempotencie`), stránkovanie inboxu (`after`,
  `nextCursor`), `GET /api/messages/{id}`, `GET /api/tasks/{id}`, telo nad limit `413` už počas čítania.
- **Stráž:** povolené `Host` a `Origin`, presné cesty (bez `%`, `//` a koncovej lomky), limity podľa pripojenia a adresy
  aj podľa identity, poistka jedného pripojenia (`NEXUS_BRANA_ZLE_PRIPOJENIE`), adresa klienta z hlavičky len od
  dôveryhodnej proxy (`NEXUS_BRANA_PROXY`), bezpečnostné hlavičky (`no-store`, `no-referrer`, `nosniff`), `WWW-Authenticate`
  skladaný z overených polí, záznam prístupov `uvicorn` vypnutý.
- **Overenie odpovedí mosta:** stav 2xx, JSON, objekt a typy čítaných polí; inak `neplatna_odpoved`.
- `nexus-bot`: `--pripojenie`, `--verejny-klient`; stav ukazuje generáciu a nahradené pripojenia.
- Skúška `testy/skuska_e2e.py`: 73 bodov vrátane [R1]–[R15], na .230 7. 12. 2026 20:41Z OK 73, ZLE 0.

## Šiesta verzia 8. 12. 2026, krok 1: zoznam povolení (priorita CEO)

Vlastný kód (Claude, Opus 5.5), nič cudzie sa neprevzalo. Jadro (`most.py`) povoľuje operáciu len podľa výslovného
riadku identita → id úrovne → rola → projekt. Neznáma identita, rola alebo väzba znamená zamietnutie. Nič sa neodvodzuje
z mena úrovne (ani `L0+`) ani z D0–D4. Pripojenie už neznámu identitu nezakladá. `renew` potrebuje `pripojenie.renew`,
`revoke` ostáva bez roly. Každá cesta bota zúži kontext na projekty, kde má identita danú operáciu (inak `403
nepovolena_operacia`). Príkazy `rola`, `povolenie`, `odober-povolenie`, `povolenia`, `nacitaj-povolenia [--suchy]`;
`povolenie` a `nacitaj-povolenia` založia identitu len zo zoznamu `--zname-identity` (agent_key jadra), inak zamietnu.
`over_kontext` nič nezapisuje; `lastSeen` zapíše handler osobitne po úspešnom overení (podmienky architekta 2, 3 a 8).
Súbor `povolenia-navrh-prvy-manazer.json` je prázdna šablóna. Čistá inštancia nemá vopred priradené účty ani roly. Vlastník vyberie účet a schváli pripojenie vo svojej inštancii.
Skúška `testy/skuska_povolenia.py`: 14 bodov, na v5 zlyhá, na v6 prejde. Opravy nálezov R7 k2 (N1–N7) nasledujú
v ďalších krokoch v6.

Opravy nálezov R7 k3 (Codex, 8. 12. 2026), vlastný kód (Claude, Opus 5.5): čítanie schránky (`neprecitane`, zápis
`prevzate`) a zápis `lastSeen` (`zaznamenaj_ucastnika`) bežia v transakcii s opätovným overením odvolania ako ostatné
zápisy (nález 1). Suchý beh `nacitaj-povolenia` overí aj úroveň existujúcej identity a rozpor v súbore a celý import
(roly aj väzby) je jedna transakcia (nález 2). Skúška `testy/skuska_r7k3.py`: 7 bodov, na 7966c72 zlyhá 5 (K2 je
súbeh a na starom kóde môže prejsť náhodou), po oprave prejde všetkých 7.

## Cudzie závislosti a ich licencie

Podľa metadát balíkov v prostredí (venv) po `pip install -r requirements.txt`, 7. 12. 2026. Len výpis, bez posúdenia.
Priamo sa používajú `mcp`, `httpx`, `starlette` a `uvicorn`; ostatné sú ich závislosti.

| Balík | Verzia | Licencia (metadáta) |
|---|---|---|
| annotated-types | 0.8.0 | MIT |
| anyio | 4.16.0 | MIT |
| attrs | 26.1.0 | MIT |
| certifi | 2026.11.20 | MPL-2.0 |
| cffi | 2.1.1 | MIT-0 |
| click | 8.5.1 | BSD-3-Clause |
| cryptography | 51.0.1 | Apache-2.0 OR BSD-3-Clause |
| h11 | 0.16.0 | MIT |
| httpcore | 1.0.9 | BSD-3-Clause |
| httpx | 0.29.0 | BSD-3-Clause |
| httpx-sse | 0.4.3 | MIT |
| idna | 3.21 | BSD-3-Clause |
| jsonschema | 4.26.0 | MIT |
| jsonschema-specifications | 2025.9.1 | MIT |
| mcp | 1.30.0 | MIT |
| pycparser | 3.12 | BSD-3-Clause |
| pydantic | 2.14.4 | MIT |
| pydantic-settings | 2.16.4 | MIT |
| pydantic_core | 2.50.5 | MIT |
| PyJWT | 2.15.1 | MIT |
| python-dotenv | 1.2.4 | BSD-3-Clause |
| python-multipart | 0.0.34 | Apache-2.0 |
| referencing | 0.37.0 | MIT |
| rpds-py | 2026.9.1 | MIT |
| sse-starlette | 3.7.1 | BSD-3-Clause |
| starlette | 1.10.0 | BSD-3-Clause |
| typing-inspection | 0.4.5 | MIT |
| typing_extensions | 4.16.0 | PSF-2.0 |
| uvicorn | 0.56.0 | BSD-3-Clause |

`pip` (24.0, MIT) je len nástroj inštalácie. Príkaz `nexus-bot` a `texty.py` používajú iba štandardnú knižnicu Pythonu.
