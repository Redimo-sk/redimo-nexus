# Tvar API mosta a jadra (čo brána od jadra Nexusu čaká) – v6

Tvar je odvodený zo spôsobu, akým brána (`brana_boti.py`) odpovede číta. Most (`most.py`) je jeho vzor a skúšobná
implementácia. Kto napája jadro Nexusu (`UloziskoNexus`), musí zachovať polia označené **číta brána** a všetky pravidlá
z tohto dokumentu.

## Spoločné

- Počúva len na `127.0.0.1`. Každá požiadavka nesie `X-Nexus-Most-Token` (token zo súboru mosta, 0600). Chýba alebo
  nesedí: `401`, kód `zly_token`.
- Požiadavky bota nesú navyše hlavičky, za ktoré ručí brána (z overeného tokenu a aktuálneho stavu pripojenia):

  | Hlavička | Obsah |
  |---|---|
  | `X-Nexus-Identity`, `X-Nexus-Identity-Id` | meno a stabilné id identity bota (`idt_<hex>`) |
  | `X-Nexus-Uroven`, `X-Nexus-Uroven-Id` | meno a stabilné id úrovne (`lvl_<hex>`), pod ktorou bot beží |
  | `X-Nexus-Pripojenie`, `X-Nexus-Generacia` | id pripojenia (`con_<hex>`) a jeho generácia |
  | `X-Nexus-Operacia` | id operácie brány (UUID alebo `-`); jadro ho zapíše k auditu výsledku zápisu (v6, R12) |
  | `Idempotency-Key` | len pri zápise, ak ho bot poslal |

  Jadro overí: úroveň s týmto id existuje a má toto meno; identita s týmto id existuje, má toto meno a patrí tejto
  úrovni; pripojenie nie je v registri odvolaní s generáciou väčšou alebo rovnou. Inak `403` (`zla_identita`,
  `zle_pripojenie`, `neznama_uroven`, `pripojenie_odvolane`).
- **Oprávnenie bota je oprávnenie jeho úrovne.** Bot vidí a píše len v projektoch svojej úrovne. Nadradená úroveň
  projekty podriadenej nededí.
- **Objekt mimo dosahu = `404`, kód `nenajdene`.** Platí pre správu a úlohu podľa id, vlákno, potvrdenie a odpoveď na
  správu: či objekt neexistuje, patrí inej úrovni alebo identita nie je jeho účastníkom, navonok vyzerá rovnako. Skutočný
  dôvod ide do poľa `audit_reason` (len do auditu brány, botovi nie). Zápis do projektu mimo úrovne je `403`
  `mimo_urovne` (bot projekt sám pomenoval, nič sa tým neprezradí).
- Telo aj odpoveď sú JSON v UTF-8. Telo najviac 1 MiB; väčšie `413` už počas čítania.
- Chyba: `{"ok": false, "code": "<kód>", "audit_reason": "<dôvod, nepovinné>", "error": "<text>"}`.
  **Brána číta `code` a `audit_reason`** (stabilné krátke kódy: malé písmená, číslice, podčiarkovník, najviac 40 znakov).
  Iný tvar `code` brána nahradí `http_<kód HTTP>`. Pole `error` nesmie obsahovať obsah správy a brána ho nikam neposiela.
- **Brána overí každú odpoveď (v6, N6):** úspech je **presne `200`** (iný stav 2xx je chyba), typ `application/json`
  bez kompresie (brána posiela `Accept-Encoding: identity`), objekt a **všetky polia podľa schém nižšie** (typy, tvar id,
  kurzor, `replayed` ako bool, `ok` presne `true` pri potvrdení, časy ISO 8601 **s časovým pásmom**). Inak kód
  `neplatna_odpoved`; brána nič nedopĺňa ani nenahrádza. Odpoveď nad 8 MiB brána prestane čítať hneď po prekročení
  (streamovane, v6 N7).
- **Stránky (v6, N7):** inbox, vlákno aj úlohy sú stránky obmedzené počtom aj serializovanou veľkosťou (vo vzore 4 MiB).
  Keď sa ďalší objekt nezmestí, jadro stránku ukončí a vráti pokračovací kurzor. Jeden objekt má najviac 1 MiB (strop
  tela pri zápise), preto stránka vždy obsahuje aspoň jeden objekt a nadlimitný objekt nevznikne. Kurzor je nepriehľadný
  text `[A-Za-z0-9_.:+-]{1,200}`; kľúč kurzora je v odpovedi vždy (hodnota `null` = koniec).
- Identita v ceste (`{id}` inboxu) a `agentId` v tele sa musia zhodovať s hlavičkou: inbox inej identity `404`,
  cudzie `agentId` `403` `chyba_odosielatela`.
- Id správy má tvar `msg_<uuid>`, id úlohy `task_<uuid>`. Časy sú ISO 8601 v UTC.

## Autorita úrovní a identít

### `POST /api/levels/authorize`
Volá brána z riadiaceho socketu (príkaz `nexus-bot`). Stačí `X-Nexus-Most-Token`. Telo:

```json
{"principal": {"uid": 1000, "gid": 1000, "pid": 4242},
 "operation": "list | connect | revoke | renew",
 "level": "<meno úrovne alebo prázdne pri list>", "identity": "<meno identity>",
 "connection": {"id": "con_…", "generation": 1, "level_id": "lvl_…", "identity_id": "idt_…"},
 "operation_id": "<id operácie brány>"}
```

`principal` je overený subjekt volajúceho zo `SO_PEERCRED` (nie údaj, ktorý by si volajúci vybral). `connection` sa
posiela len pri `revoke` a `renew`, pre každé pripojenie zvlášť.

Odpoveď **povolené**: `{"allowed": true, "level": {"id", "name"}, "identity": {"id", "name"}, "visible_level_ids": [...]}`
- `identity` pri `connect`, `revoke`, `renew`; pri `connect` musí identita už byť v zozname povolení tejto úrovne
  (v6 ju jadro pri pripojení nezakladá);
- `visible_level_ids` pri `list`: úrovne, ktorých pripojenia volajúci vidí; `level` môže byť `null`, keď `level` nebol daný.

Odpoveď **zamietnuté**: `{"allowed": false, "code": "<kód>"}`. Kódy: `nepovolene-uid`, `neznama-uroven`,
`nepovolena-uroven` (principal nesmie konať za úroveň), `cudzia-uroven` (pripojenie nezaložila táto úroveň ani jej
podriadená), `identita-inej-urovne`, `neznama-identita` (identita nie je v zozname povolení), `nezname-pripojenie`,
`neznama-operacia`, `nepovolena-operacia` (rola identity nemá `pripojenie.connect` alebo `pripojenie.renew`).

**Fail-closed:** keď jadro neodpovie, odpovie inak ako `200 application/json` alebo v zlom tvare, brána nič nepovolí
(kód `most-nedostupny`).

Pravidlá vzoru (`UloziskoSqlite`): principal smie konať za úrovne z tabuľky `principaly` (uid → úroveň); `list` vidí
úroveň a všetky podriadené; `revoke` a `renew` smie úroveň, ktorá pripojenie založila, alebo jej nadradená. Úrovne
a principálov zapisuje `python most.py uroven --meno <L1> [--nadradena <L0>] [--projekty p1,p2] [--uid 1000,0]`,
vypíše `python most.py urovne`.

### Zoznam povolení (v6)

Každá operácia identity platí len vtedy, keď ju výslovne povoľuje riadok **identita → id úrovne → rola → projekt**
a rola tú operáciu obsahuje. Neznáma identita, rola alebo väzba znamená zamietnutie. Nič sa neodvodzuje z mena úrovne
(ani `L0+`) ani z úrovne dôveryhodnosti D0–D4.

| Operácia | Kde ju jadro vyžaduje |
|---|---|
| `pripojenie.connect`, `pripojenie.renew` | `POST /api/levels/authorize` (`connect`, `renew`); `revoke` rolu nevyžaduje, odvolať smie vždy úroveň podľa pravidiel vyššie |
| `spravy.citat` | inbox, správa podľa id, vlákno, `GET /api/state` |
| `spravy.pisat`, `spravy.potvrdit` | `POST /api/messages`, `POST /api/messages/{id}/ack` |
| `ulohy.citat`, `ulohy.zalozit` | `GET /api/tasks`, `GET /api/tasks/{id}`, `POST /api/tasks` |
| `ulohy.<akcia>` | `PATCH /api/tasks/{id}` pre akcie `accept`, `start`, `report`, `note`, `submit`, `return`, `approve`, `cancel` |

Kontext bota sa pri každej požiadavke zúži na projekty, v ktorých má identita danú operáciu. Bez takého projektu
jadro vráti `403 nepovolena_operacia` (dôvod `zoznam_povoleni`). Projekt mimo úrovne ostáva `404 nenajdene` ako doteraz.
Odobratie väzby alebo roly platí od nasledujúcej požiadavky.

Zápis (`UloziskoSqlite`): `python most.py rola --meno <rola> --operacie op1,op2`, `python most.py povolenie --identita <i>
--uroven <L> --rola <r> --projekty p1[,p2] [--zdroj <z>] --zname-identity <agent_key,…|@subor>`, `python most.py odober-povolenie …`,
`python most.py povolenia`, `python most.py nacitaj-povolenia <subor.json> --zname-identity <agent_key,…|@subor> [--suchy]`
(najprv overí celý súbor, potom zapisuje). Suchý beh overí tie isté podmienky ako zápis, vrátane toho, že existujúca
identita patrí tej istej úrovni a že súbor neviaže jednu identitu na dve úrovne. Zápis celého súboru (roly aj väzby)
je jedna transakcia: chyba v ktoromkoľvek riadku nezmení nič, ani rolu zo súboru (R7 k3, nález 2).

`--zname-identity` je povinný zoznam `agent_key` z `owner_manager_identity` jadra (čiarkou alebo `@subor`, jeden na riadok),
ktorý Nasadzovanie prečíta naživo pri zápise. Identita mimo neho sa zamietne aj pri `--suchy` a nezaloží sa; bez zoznamu sa
nenačíta nič. Suchý beh vypíše pri každej identite, či už existuje, alebo sa založí.

Overenie hlavičiek bota (`over_kontext`) je čisté čítanie. `lastSeen` účastníka (a jeho registráciu ako adresáta) zapisuje
osobitne `zaznamenaj_ucastnika`, ktoré handler volá až po úspešnom overení; odmietnutá požiadavka nič nezapíše.
Aj tento zápis beží v transakcii s opätovným overením registra odvolaní, takže odvolané pripojenie nezapíše `lastSeen`
(R7 k3, nález 1).

#### Vydané pravidlá politiky (architekt 7. 12. 2026 23:52 SEČ)

1. **Zástup:** zástup nie je. Zastupujúca identita dostane operácie len vlastným riadkom zoznamu, inak dostane zamietnutie.
2. **Prednosť:** model obsahuje len povolenia, záznamy zamietnutia neexistujú. Účinné povolenie identity je zjednotenie
   jej platných riadkov. Odobrať ho možno len dvoma spôsobmi: odstránením riadku alebo odvolaním pripojenia. Dva riadky si
   preto nemôžu protirečiť.
3. **`revoke` a `list` podľa hierarchie (v6):** principal (UID), ktorý smie konať za úroveň, smie vypísať a odvolať
   pripojenia svojej úrovne a jej podriadených úrovní aj bez operácie v role. Je to výslovné rozhodnutie politiky pre v6,
   pretože odvolanie je ochranná operácia. Každé odvolanie sa zapisuje do auditu brány v tej istej transakcii
   (`riadenie`: subjekt uid/gid/pid, žiadaná identita a úroveň, pripojenie, generácia, čas).
   Prechod na `pripojenie.revoke` a `pripojenie.list` v role (len `manazer-l0p`) ide spolu s podmienkou 7.
4. **Zdieľané UID:** pod jedným UID most identity neodlíši. Obmedzenie roly (napríklad dispečer bez `approve`, `cancel` a
   `return`) preto platí len pre poctivý proces. Ide o prijaté zostatkové riziko do splnenia podmienky 7
   (riadok 2000701). Dovtedy sa zoznam nerozširuje o ďalšie identity ani projekty.
5. **Platnosť v čase:** riadok platí od zápisu do odstránenia; časové okná `valid_from` a `valid_to` most zatiaľ nečíta.
   Keď jadro deaktivuje identitu, treba odstrániť aj jej riadky (`odober-povolenie`).
6. **Postup odoberania:** najprv odvolaj pripojenie identity (`nexus-bot odvolaj`). Odvolanie sa overuje znova v transakcii
   zápisu (N1), takže zastaví aj požiadavku, ktorá práve prebieha. Až potom odstráň riadok (`odober-povolenie`). Samotné
   odstránenie riadku platí od nasledujúcej požiadavky a opätovné overenie v transakcii zápisu príde v riadku 2000702.
7. **Neznámy adresát:** jednotná odpoveď pre neznámeho a nepovoleného adresáta príde v riadku 2000702 (Pi 11. 12. 2026).

### `POST /api/connections/revoke`
Telo: `{"connection": "con_…", "revoked_generation": <n>}`. Odpoveď `{"ok": true}`.
Jadro si zapamätá najvyššiu odvolanú generáciu a odmietne každú požiadavku bota s touto alebo staršou generáciou
pripojenia (`403 pripojenie_odvolane`). Brána volá po každom odvolaní; keď jadro neodpovie, brána volania pripojenia
odmieta aj tak a `nexus-bot` vypíše upozornenie.

## Správa (objekt)

| Pole | Typ | Číta brána | Poznámka |
|---|---|---|---|
| `id` | text | áno | `msg_<uuid>` (overuje tvar) |
| `agentId` | text | áno | odosielateľ; `hub_reply` mu posiela odpoveď |
| `sessionId` | text alebo null | áno | značka bota `<identita>:<bot>` |
| `projectId` | text | áno | povinné |
| `threadId` | text | áno | povinné; vlákno je dvojica (projekt, vlákno) |
| `type`, `subject` | text alebo null | áno | |
| `text` | text | áno | celý text |
| `replyToMessageId` | text alebo null | áno | |
| `to` | zoznam textov | áno | brána pri `len_priame` žiada identitu alebo `identita:*` |
| `createdAt` | text | áno | ISO 8601 s časovým pásmom (bez pásma alebo neplatný = `neplatna_odpoved`) |

## Cesty

### `GET /api/agents/{id}/inbox?unread=true&limit=<1-100>&after=<kurzor>`
Nepotvrdené správy pre identitu v projektoch úrovne, najstaršie prvé (podľa `createdAt`, potom `id`).
Odpoveď: `{"messages": [...], "nextCursor": "<kurzor alebo null>", "nextCheckSeconds": 900}`.
**Brána číta všetky tri.** Kurzor je nepriehľadný text (`[A-Za-z0-9_.:+-]{1,200}`); ďalšiu stranu bot vyžiada s `after`.
Vydaním správy jadro zapíše stav **prevzaté**. Brána už nevolá inbox po projektoch.

### `GET /api/messages/{id}`
Správa podľa plného id alebo jednoznačného začiatku `msg_xxxxxxxx` medzi správami identity. Odpoveď `{"message": <správa>}`.
Mimo dosahu alebo nejednoznačné: `404 nenajdene`.

### `GET /api/messages?thread=<v>&project=<p>&limit=<n>&before=<kurzor>`
Správy vlákna (oba parametre povinné: `chyba_vlakno`, `chyba_projekt`), najnovšia stránka, v nej od najstaršej.
Odpoveď `{"messages": [...], "olderCursor": "<kurzor alebo null>"}`; staršie správy s `before` (v6, N7). Vlákno vidí len
jeho účastník (niečo v ňom poslal alebo dostal); inak `404 nenajdene`.

### `POST /api/messages`
Telo: `agentId`, `to` (neprázdny zoznam), `text`, `projectId`, `threadId`; nepovinné `sessionId`, `type`, `subject`,
`replyToMessageId`. Odpoveď: `{"ok": true, "messageId": "msg_…", "replayed": false}`. **Brána číta `ok` (presne `true`), `messageId`
(`msg_<uuid>`) a `replayed` (bool).**
- Bez `threadId`: `400 chyba_vlakno` (žiadne predvolené vlákno).
- Odpoveď (`replyToMessageId`): pôvodná správa musí byť pre odosielateľa (inak `404 nenajdene`) a v tom istom projekte
  a vlákne (inak `400 ine_vlakno`). Jadro zapíše k pôvodnej správe stav **odpovedané** s id odpovede.
- Zápis do existujúceho vlákna bez odpovede smie len účastník vlákna (`403 cudzie_vlakno`).
- `Idempotency-Key`: rovnaký kľúč a rovnaké telo vráti pôvodné id s `replayed: true`; rovnaký kľúč a iné telo `409
  konflikt_idempotencie`. Kľúč platí pre identitu.

### `POST /api/messages/{id}/ack`
Telo `{"agentId": "<identita>"}`. Odpoveď `{"ok": true}`. **Brána číta `ok`.** Mimo dosahu alebo nie pre identitu:
`404 nenajdene`. Opakované potvrdenie je povolené; zapíše stav **potvrdené**.

### `GET /api/state`
Odpoveď: `{"agents": [{"id", "status", "lastSeen", "role"}], "projects": [{"id", "name", "agents": [...]}]}`.
Len projekty úrovne bota a ich členovia (a bot sám).

### `GET /api/tasks?limit=<n>&owner=<identita>&project=<p>&after=<kurzor>`
Odpoveď `{"tasks": [<úloha>, …], "nextCursor": "<kurzor alebo null>"}` len z projektov úrovne, od naposledy zmenenej
(`updatedAt`, potom `id`); ďalšia stránka s `after` (v6, N7). Schéma úlohy (v6, N6): `id` `task_<uuid>`; `projectId`,
`ownerAgentId`, `status` neprázdny text; `title` text; `creatorAgentId`, `description` text alebo null; `history`
zoznam objektov; `createdAt`, `updatedAt` čas s pásmom, `acceptedAt` čas s pásmom alebo null. Úloha: `id`, `projectId`, `ownerAgentId`, `creatorAgentId`,
`title`, `description`, `status`, `acceptedAt`, `updatedAt`, `createdAt`, `history`.

### `GET /api/tasks/{id}`
Odpoveď `{"task": <úloha>}`. Mimo projektov úrovne alebo neexistuje: `404 nenajdene`.

### `POST /api/tasks`
Telo: `agentId`, `projectId`, `ownerAgentId`, `title`, `description`. `Idempotency-Key` ako pri správe.
Odpoveď `{"ok": true, "taskId": "task_…", "replayed": false}`.

### `PATCH /api/tasks/{id}`
Telo `{"agentId", "action", "note"}`. Odpoveď `{"ok": true, "task": <úloha>}`. **Brána číta `task.status`.**
Akcie v `UloziskoSqlite`: `accept` → `accepted`, `start` → `in-progress`, `report`, `note` (stav sa nemení), `submit` →
`submitted-for-review`, `return` → `returned`, `approve` → `done`, `cancel` → `cancelled`. Neznáma akcia `400`;
akciu smie vlastník alebo zadávateľ, inak `403 cudzia_uloha`.

## Kódy (`code`)

| Kód | HTTP | Kedy |
|---|---|---|
| `zly_token` | 401 | chýba alebo nesedí `X-Nexus-Most-Token` |
| `zla_identita`, `zle_pripojenie`, `neznama_uroven` | 403 | hlavičky bota nesedia s autoritou jadra |
| `pripojenie_odvolane` | 403 | generácia pripojenia je odvolaná |
| `nepovolena_operacia` | 403 | zoznam povolení identite túto operáciu v projekte nedáva (dôvod `zoznam_povoleni`) |
| `nenajdene` | 404 | objekt mimo dosahu (dôvod v `audit_reason`: `neexistuje`, `mimo_urovne`, `nie_je_ucastnik`, `nie_je_prijemca`, `nejednoznacne`, `zly_tvar`, `cudzi_inbox`, `odpoved_na_cudziu_spravu`) |
| `mimo_urovne` | 403 | zápis do projektu mimo úrovne |
| `chyba_odosielatela` | 403 | `agentId` v tele nesedí s identitou |
| `cudzie_vlakno` | 403 | zápis do vlákna, ktorého odosielateľ nie je účastníkom |
| `cudzia_uloha` | 403 | akciu robí niekto iný ako vlastník alebo zadávateľ |
| `zle_telo`, `prazdny_text`, `chyba_adresat`, `chyba_nazov` | 400 | zlé telo |
| `chyba_vlakno`, `chyba_projekt`, `ine_vlakno` | 400 | vlákno chýba alebo nesedí s pôvodnou správou |
| `neznamy_projekt`, `neznamy_adresat` | 400 | projekt úrovne ešte neexistuje; adresát alebo vlastník úlohy neexistuje |
| `neznama_akcia`, `zly_kurzor`, `zly_kluc_idempotencie` | 400 | |
| `konflikt_idempotencie` | 409 | kľúč už bol použitý pre inú požiadavku |
| `privelke_telo` | 413 | telo nad 1 MiB |

Poradie kontrol pri zápise: idempotencia, úroveň (`mimo_urovne`), existencia projektu, adresáti, väzba odpovede.

**Zápis je jedna transakcia (v6, N1 a N5).** Každý zápis bota (správa, potvrdenie, úloha, akcia nad úlohou, aj
zápis `prevzate` pri čítaní schránky a zápis `lastSeen` podľa R7 k3) začne
zapisovaciu transakciu (`BEGIN IMMEDIATE` vo vzore) **pred** čítaním idempotencie a autorizačných podmienok
a drží ju až po uloženie výsledku. V tej istej transakcii znova overí register odvolaní pre id a generáciu
pripojenia z hlavičiek; odvolanie potvrdené po overení hlavičiek, ale pred zápisom, zápis zastaví
(`403 pripojenie_odvolane`). Odvolanie sa zapisuje tiež zapisovacou transakciou, takže je voči zápisom
serializované aj medzi procesmi. Rovnaký kľúč idempotencie z dvoch procesov naraz vráti obom to isté id
(druhému ako `replayed: true`). Skutočné jadro musí tieto záruky dodržať rovnako.

**Audit výsledku zápisu (v6, R12).** V tej istej transakcii ako zápis jadro zapíše audit výsledku: id operácie
z `X-Nexus-Operacia`, stabilné id identity, pripojenie a generácia, druh zápisu (`sprava`, `potvrdenie`, `uloha`,
`uloha.<akcia>`), id objektu a či išlo o opakovanie podľa kľúča idempotencie. Podľa id operácie sa spáruje audit
nástroja v bráne s tým, čo jadro naozaj zapísalo. Zlé id operácie: `400 zla_operacia`.

**Audit v bráne (v6, R3, R12, R13).** Smerovacie hodnoty (projekt, vlákno, adresát) ide do auditu brány len ako
odtlačok `h:<16 hex>/<dĺžka>`; priamo len id objektov, stabilné id a známe hodnoty (typ správy, akcia úlohy). Porucha
zápisu auditu neprepíše výsledok nástroja: udalosť sa odloží, doplní neskôr (pole `odlozene_s`) a výsledok dostane
`audit: odlozeny`.

**Oznámenie odvolania (v6, N1).** Brána uloží čakajúce oznámenie v tej istej transakcii ako lokálne odvolanie,
opakuje ho (aj po reštarte) a zmaže až po odpovedi `200` s JSON `{"ok": true}`.

## Tri stavy správy (len `UloziskoSqlite`)

Ku každej dvojici (správa, príjemca) je čas `prevzate`, `odpovedane` (s `odpoved_id`) a `potvrdene`.
Zobrazí ich `python most.py stav-spravy <id>`.

## Čo nie je overené

Tvar je vzor pre jadro; skutočné jadro Nexusu ho zatiaľ neimplementuje (`UloziskoNexus` je kostra). Názvy stavov
úloh sú odhad.
