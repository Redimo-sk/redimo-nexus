# Tvar API mosta (čo brána od mosta čaká)

Tvar je odvodený zo spôsobu, akým brána (`brana_boti.py`) odpovede číta. Most (`most.py`) ho dodržiava.
Kto napája jadro Nexusu (`UloziskoNexus`), musí zachovať polia označené **číta brána**.

## Spoločné

- Počúva len na `127.0.0.1`. Každá požiadavka nesie hlavičky:
  - `X-Nexus-Most-Token` – token zo súboru mosta. Chýba alebo nesedí: `401`.
  - `X-Nexus-Identity` – identita bota (`^[a-z0-9][a-z0-9-]{1,63}$`). Chýba alebo je zlá: `403`.
  - `X-Nexus-Uroven` – manažérska úroveň, pod ktorou bot beží (`^[A-Za-z0-9][A-Za-z0-9+._-]{0,39}$`).
    Chýba, je zlá alebo ju úložisko nepozná: `403`. Jedinou výnimkou je cesta `/api/levels/{id}`, ktorej stačí token mosta.
- **Oprávnenie bota je oprávnenie jeho úrovne.** Bot vidí a píše len v projektoch svojej úrovne. Čítanie sa na ne ticho
  obmedzí (inbox, vlákno, stav, úlohy). Výslovne vyžiadaný projekt mimo úrovne a každý zápis mimo nej (správa, potvrdenie,
  úloha, akcia nad úlohou) most odmietne: `403`, kód `mimo_urovne`. Nadradená úroveň projekty podriadenej nededí.
- Telo aj odpoveď sú JSON v UTF-8. Telo najviac 1 MiB.
- Chyba: `{"ok": false, "code": "<kód dôvodu>", "error": "<text>"}` s kódom HTTP 400, 401, 403 alebo 404.
  **Brána číta `code`.** Je to stabilný krátky kód (malé písmená, číslice, podčiarkovník; najviac 40 znakov).
  Brána ho vráti botovi a zapíše do auditu, bez argumentov volania a bez obsahu správy. Ak `code` chýba alebo má iný tvar,
  brána použije `http_<kód HTTP>`. Pole `error` je text pre človeka; nesmie obsahovať obsah správy a brána ho nikam neposiela.
- Identita v ceste (`{id}` inboxu) a `agentId` v tele sa musia zhodovať s hlavičkou, inak `403`.
- Id správy má tvar `msg_<uuid>`, id úlohy `task_<uuid>`. Brána podľa toho rozoznáva skrátené id (`msg_xxxxxxxx`)
  a tieto id nemaskuje v audite. Časť id za znakom `#` brána odreže.
- Časy sú ISO 8601 v UTC. Brána správy triedi podľa `createdAt` ako text.

## Čo musí vedieť jadro o úrovniach

Úložisko (`Ulozisko.uroven(id)`) odpovedá na tri otázky. Nič viac brána ani most o úrovniach nepotrebujú.

| Otázka | Kde sa použije |
|---|---|
| Existuje úroveň? | založenie, odvolanie a obnova pripojenia (`nexus-bot`); každá požiadavka bota |
| Ktoré úrovne sú jej nadradené (celá reťaz)? | odvolať a obnoviť pripojenie smie úroveň, ktorá ho založila, alebo jej nadradená |
| Ktoré projekty jej patria? | bot vidí a píše len v nich |

### `GET /api/levels/{id}`
Volá brána z riadiaceho socketu. Hlavička `X-Nexus-Most-Token`; identita ani úroveň sa neposielajú.
Odpoveď: `{"ok": true, "level": {"id": "L1", "parent": "L0", "ancestors": ["L0"], "projects": ["…"]}}`.
**Brána číta `level.id` a `level.ancestors`** (nadradené od najbližšej). Úroveň neexistuje: `404`, kód `neznama_uroven`.
Keď most neodpovie, brána pripojenie nezaloží, neodvolá ani neobnoví.

V `UloziskoSqlite` je to tabuľka `urovne` (`id`, `nadradena`, `projekty`); plní sa príkazom
`python most.py uroven --id <id> [--nadradena <id>] [--projekty <p1,p2>]`, vypíše ju `python most.py urovne`.

Čo úložisko nerieši a jadro by malo: či smie byť dané meno bota identitou bota (brána stráži len to, že meno pripojila
jedna úroveň; nevie, či rovnaké meno nenosí iný účastník v jadre).

## Správa (objekt)

| Pole | Typ | Číta brána | Poznámka |
|---|---|---|---|
| `id` | text | áno | `msg_<uuid>` |
| `agentId` | text | áno | odosielateľ; `hub_reply` mu posiela odpoveď |
| `sessionId` | text alebo null | áno | značka bota `<identita>:<bot>` |
| `projectId` | text alebo null | áno | |
| `threadId` | text | áno | chýbajúce = `general` |
| `type` | text | áno | napr. `update`, `reply`, `question` |
| `subject` | text alebo null | áno | |
| `text` | text | áno | celý text; na vstupe most prijme aj `body` |
| `replyToMessageId` | text alebo null | áno | na vstupe most prijme aj `replyTo` |
| `to` | zoznam textov | áno | brána pri `len_priame` žiada, aby v ňom bola identita |
| `createdAt` | text | áno | |

## Cesty

### `GET /api/agents/{id}/inbox?unread=true&limit=<n>&project=<p>`
Nepotvrdené správy pre identitu, najstaršie prvé. `project` je nepovinný.
Odpoveď: `{"messages": [<správa>, …], "nextCheckSeconds": 900}`.
`nextCheckSeconds` brána vráti botovi ako `dalsia_kontrola_s` (platný rozsah 60 až 86400, inak 900).
Vydaním správy most zapíše stav **prevzaté**.
Brána volá inbox raz bez projektu a potom raz pre každý projekt z `/api/state`; výsledky spája podľa `id`.

### `GET /api/messages?thread=<v>&project=<p>&limit=<n>`
Správy vlákna. Odpoveď: `{"messages": [<správa>, …]}`. Most ich vydá len účastníkovi vlákna.

### `POST /api/messages`
Telo: `agentId`, `to` (neprázdny zoznam), `text`; nepovinné `sessionId`, `projectId`, `threadId`, `type`, `subject`,
`replyToMessageId`.
Odpoveď: `{"ok": true, "messageId": "msg_…", "id": "msg_…"}`. **Brána číta `messageId`.**
Ak je uvedené `replyToMessageId`, most zapíše k pôvodnej správe a jej príjemcovi (= odosielateľ odpovede) stav
**odpovedané** s id odpovede.

### `POST /api/messages/{id}/ack`
Telo: `{"agentId": "<identita>"}`. Odpoveď: `{"ok": true}`. **Brána číta `ok`.**
Správa neexistuje alebo nie je pre identitu: `404` (brána z neho robí zrozumiteľnú chybu pre bota).
Opakované potvrdenie je povolené a čas prvého potvrdenia sa nemení. Zapíše stav **potvrdené**.

### `GET /api/state`
Odpoveď: `{"agents": [{"id", "status", "lastSeen", "role"}], "projects": [{"id", "name", "agents": [...]}]}`.
Len projekty úrovne bota a ich členovia (a bot sám).
Brána z `projects[].id` berie zoznam projektov pre inbox.

### `GET /api/tasks?limit=<n>&owner=<identita>&project=<p>`
Odpoveď: `{"tasks": [<úloha>, …]}`.
Úloha: `id`, `projectId`, `ownerAgentId`, `title`, `description`, `status`, `acceptedAt`, `updatedAt`, `createdAt`, `history`.
**Brána číta** `id`, `projectId`, `status`, `ownerAgentId`, `title`, `acceptedAt`, `updatedAt`.
Stavy, ktoré brána pozná: `done`, `cancelled` (vynechá ich pri `only_open`), `completed`, `rejected`,
`submitted-for-review` a predpony `superseded`, `cancelled`, `canceled`, `archived` (neráta ich medzi neprevzaté).

### `POST /api/tasks`
Telo: `agentId`, `projectId`, `ownerAgentId`, `title`, `description`.
Odpoveď: `{"ok": true, "taskId": "task_…"}`. Brána prijme aj `{"task": {"id"}}` alebo `{"id"}`.

### `PATCH /api/tasks/{id}`
Telo: `{"agentId", "action", "note"}`. Odpoveď: `{"ok": true, "task": <úloha>}`. **Brána číta `task.status`.**
Akcie a stavy v `UloziskoSqlite` (odhad, zdroj ich nepredpisuje): `accept` → `accepted` (zapíše `acceptedAt`),
`start` → `in-progress`, `report` a `note` → stav sa nemení, `submit` → `submitted-for-review`, `return` → `returned`,
`approve` → `done`, `cancel` → `cancelled`. Neznáma akcia: `400`. Akciu smie vykonať vlastník alebo zadávateľ, inak `403`.

## Kódy dôvodu (`code`)

| Kód | HTTP | Kedy |
|---|---|---|
| `zly_token` | 401 | chýba alebo nesedí `X-Nexus-Most-Token` |
| `zla_identita` | 403 | chýba alebo je zlá `X-Nexus-Identity` |
| `zla_uroven` | 403 | chýba alebo je zlá `X-Nexus-Uroven` |
| `neznama_uroven` | 403 / 404 | úroveň z hlavičky neexistuje (403); `GET /api/levels/{id}` neznámej úrovne (404) |
| `mimo_urovne` | 403 | projekt nepatrí úrovni bota: vyžiadané čítanie alebo akýkoľvek zápis mimo projektov úrovne |
| `cudzi_inbox` | 403 | inbox inej identity |
| `chyba_odosielatela` | 403 | `agentId` v tele nesedí s identitou |
| `zle_telo` | 400 | telo nie je objekt JSON alebo je priveľké |
| `prazdny_text` | 400 | správa bez textu |
| `chyba_adresat` | 400 | chýba `to` |
| `neznamy_projekt` | 400 | správa alebo úloha do projektu úrovne, ktorý ešte neexistuje |
| `neznamy_adresat` | 400 | adresát správy alebo vlastník úlohy neexistuje |
| `neznama_sprava` | 400 / 404 | odpoveď na správu, ktorá nie je pre odosielateľa (400); potvrdenie takej správy (404) |
| `cudzie_vlakno` | 403 | zápis do existujúceho vlákna, ktorého odosielateľ nie je účastníkom |
| `chyba_vlakno` | 400 | čítanie vlákna bez parametra `thread` |
| `chyba_nazov` | 400 | úloha bez názvu |
| `neznama_uloha` | 404 | úloha neexistuje |
| `cudzia_uloha` | 403 | akciu robí niekto iný ako vlastník alebo zadávateľ |
| `neznama_akcia` | 400 | neznáma akcia nad úlohou |

Poradie kontrol pri zápise: najprv úroveň (`mimo_urovne`), až potom existencia projektu. Bot sa tak nedozvie,
či projekt mimo jeho úrovne existuje.
V `UloziskoSqlite` je projekt známy, keď v ňom už je správa alebo úloha; zakladá ho vlastník prvou správou
(`most.py vloz`). Adresát je známy, keď už niečo poslal alebo sa hlásil mostu.
Úložisko odmietnutie hlási výnimkou `Odmietnute(kod, text, http)`.

## Tri stavy správy (len `UloziskoSqlite`)

Ku každej dvojici (správa, príjemca) je čas `prevzate`, `odpovedane` (s `odpoved_id`) a `potvrdene`.
Zobrazí ich `python most.py stav-spravy <id>`.

## Čo nie je overené

Tvar skutočného API, z ktorého brána pochádza, je odvodený len z kódu brány. Polia, ktoré brána nečíta
(napr. presné názvy stavov úloh), sú odhad.
