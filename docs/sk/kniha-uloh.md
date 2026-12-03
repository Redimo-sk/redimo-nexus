# Kniha úloh

*English: [../task-book.md](../task-book.md)*

Kniha úloh mení správy vlastníka a požiadavky agentov na úlohy. Manažér alebo agent úlohu
prevezme, pracuje na nej pod číslovaným prenájmom a odovzdá ju s dôkazom. Schéma a pravidlá
sú v `foundation/task-book.sql`, klienti v `foundation/task_book.py` a odosielač fronty
v `foundation/task_dispatcher.py`. MariaDB 10.11, Python len so štandardnou knižnicou.

## Tabuľky

| Tabuľka | Účel |
|---|---|
| `task` | jediný aktuálny stav úlohy: pôvod (`owner`, `manager`, `agent`, `schedule`, `import`), vlákno, prípadne správa rozhovoru, priorita, požadovaný stupeň dôvery, pridelený agent, prenájom (`lease_session`, `lease_epoch`, `lease_expires_at`, `heartbeat_at`), pokusy, príznaky kontroly, `evidence_ref`, `row_version`, jedinečný `idempotency_key` |
| `task_event` | história len na pridávanie, jedinečné (`task_id`, `seq`), jedinečný kľúč každej udalosti, reťaz SHA-256 (`prev_hash`, `hash`, `task_event_digest`) |
| `task_request` | uložený výsledok každej prijatej požiadavky; opakovaný kľúč ho vráti bez zmeny |
| `task_assignment` | história pridelení: pokus, číslovaný prenájom, identita, relácia, pridelené, prevzaté, uvoľnené, dôvod |
| `task_dependency` | väzby `hard` a `soft`, kontrola cyklu pri zápise |
| `task_outbox` | fronta budenia: `pending`, `in_flight`, `sent`, `delivered`, `unknown_result`, `failed`, `undeliverable`; kľúč `ev:<event_id>:agent:<agent_id>`; náklad obsahuje len čísla (stráži to obmedzenie tabuľky) |
| `task_delivery` | jeden riadok na pokus doručenia: `delivered`, `rejected`, `timeout`, `unknown`, `error` |
| `task_state_transition` | každý povolený prechod a kto ho smie urobiť |
| `task_agent_binding`, `task_agent_scope` | ktoré miestne prihlásenie SQL patrí ktorému agentovi, jeho kanál budenia a jeho vlákna |
| `task_mirror_event` | len na pridávanie: rad zrkadla prvého plánu, ktorý píšu spúšťače onboardingu (vlákno, poskytovateľ, `request_id`, stav pokusu, odtlačok odpovede, nový pokus alebo zmena stavu) |
| `task_mirror_applied` | postup spracovateľa: riadok za každú spracovanú udalosť radu (`mirrored`, `skipped`, `failed`) |
| `task_mirror_processor` | jeden riadok, na ktorom sa spracovatelia radia |
| `task_mirror_failure` | len na pridávanie: zlyhaný zápis do radu alebo zlyhané zrkadlo prvého plánu (čas, vlákno, poskytovateľ, `request_id`, stav pokusu, kód chyby) |

## Stavy

`new`, `ready`, `waiting_human`, `waiting_limit`, `assigned`, `notified`, `claimed`,
`in_progress`, `submitted`, `in_review`, `done`, `failed`, `unknown_result`, `cancelled`.
`done` a `cancelled` sú konečné. Povolené zmeny sú riadky `task_state_transition`. Každú inú
zmenu `task_move` odmietne chybou `invalid_transition`.

## Jeden zapisovateľ

Každá zmena prebehne v jednej transakcii procedúry: kontrola vstupu, `SELECT … FOR UPDATE`,
kontrola opakovaného kľúča, kontrola `row_version` (`version_conflict`), pri agentovi kontrola
prenájmu (`lease_lost`), kontrola prechodu, zápis, udalosť v reťazi a riadky fronty, `COMMIT`.
Pri chybe procedúra urobí `ROLLBACK`, takže odmietnutá požiadavka nezanechá udalosť ani riadok
fronty. Chybové kódy: `invalid_request`, `invalid_transition`, `version_conflict`, `lease_lost`,
`evidence_required`, `scope_unavailable`, `permission_denied`, `idempotency_conflict`,
`request_conflict`, `review_same_family`, `dependency_pending`, `dependency_cycle`,
`delivery_stale`.

## Prenájom

Prevzatie vytvorí prenájom na 15 minút s novým `lease_epoch` a záznam pridelenia. Tep a priebeh
ho predĺžia. Prvý tep zmení `claimed` na `in_progress`. Zápis so starým číslom prenájmu, z inej
relácie alebo po vypršaní skončí chybou `lease_lost`. Vypršané prenájmy spracuje
`task_core_sweep`: `claimed` ide na `ready`; `in_progress` ide na `unknown_result`, ak má úloha
vedľajšie účinky, inak na `ready` alebo `failed` podľa zostávajúcich pokusov. Z dvoch súbežných
prevzatí uspeje presne jedno. Čas sa berie z hodín servera, nie z relácie.

## Dôkaz, kontrola a neurčitý výsledok

`submit` bez `evidence_ref` skončí chybou `evidence_required`. Pri `review_required` ide úloha
na `in_review`. Schváliť ju smie len agent inej rodiny modelov alebo vlastník. Vrátenie ju pošle
na `assigned` tomu istému agentovi. Stav `unknown_result` vlastník zosúladí na `ready`,
`submitted` (s dôkazom), `failed` alebo `waiting_human`. Nič sa nespúšťa naslepo znova.

## Fronta a odosielač

Pridelenie úlohy agentovi s kanálom budenia vloží v tej istej transakcii riadok fronty.
Odosielač vyberie splatné riadky cez `FOR UPDATE SKIP LOCKED`, označí ich `in_flight`
s `locked_until`, zavolá adaptér budenia kanála len s číslom úlohy a za každý pokus zapíše
riadok doručenia. Po neúspešnom pokuse čaká ďalší `min(60 s × 2^attempts, 1 h)`, kde
`attempts` je počet doterajších pokusov (120, 240, 480, 960 s). Po 5 pokusoch je riadok
`undeliverable` a úloha ide späť na `ready`, alebo na `waiting_human`, ak už nezostáva pokus.
Výsledok `unknown` sa raz zopakuje s tým istým kľúčom. Potom riadok ostane `unknown_result`
a agent úlohu stále nájde vo svojej schránke. Potvrdené doručenie zmení úlohu z `assigned`
na `notified` cez toho istého zapisovateľa.

## Pomenovaní adresáti

Správa rozhovoru môže byť určená pomenovaným poskytovateľom: riadky `owner_message_recipient`
alebo staršie `owner_message.draft_provider_id`. Takú správu smie dostať len agent jedného
z týchto poskytovateľov. Samotný prístup k vláknu nestačí. Poskytovateľa agenta určí jeho
identita manažéra (`owner_manager_identity`) alebo jeho miesto (seat). Agent bez nich alebo
s dvoma rôznymi nie je adresát.

- `owner_task_create` nad adresovanou správou založí jednu úlohu pre každého pomenovaného
  poskytovateľa v poradí poskytovateľov, s `recipient_provider_id` a kľúčom
  `owner:<request_id>:<provider_id>`. Žiadny adresát sa nevynechá. Nepovinný pridelený agent
  musí patriť jednému z nich a dostane úlohu svojho poskytovateľa, ostatné ostanú `ready`.
  `OwnerTasks.create_tasks` vráti všetky riadky, `OwnerTasks.create` práve jeden.
- Opakovaný `request_id` vráti tie isté riadky a nič nezapíše. Zámok riadku správy sa berie
  pred prvým čítaním, takže aj dve súbežné opakovania založia úlohy len raz.
- Pravidlo kontroluje `task_assign_to` na každej ceste pridelenia: vlastník
  (`owner_task_create`, `owner_task_assign`), jadro (`task_core_assign`, `task_core_create`),
  požiadavky agentov aj každé nové pridelenie po uvoľnení, vypršaní prenájmu alebo
  nedoručenom budení. Vrátenie z kontroly ho overí znova pre toho istého agenta. Prevzatie,
  tep, odovzdanie a uvoľnenie ho overia cez `task_agent_lock`. Porušenie skončí
  `scope_unavailable` a nič nezapíše.
- Čítanie a kontrola (`agent_task_inbox`, `agent_task_read`, `agent_task_review`) sú otvorené
  agentom ktoréhokoľvek pomenovaného adresáta správy. Kontrolór inej rodiny teda musí byť tiež
  adresát, inak kontroluje vlastník.
- Správa bez pomenovaných adresátov má ako doteraz rozsah vlákna.

## Rozhrania

- Agent (`agent_task_inbox`, `_read`, `_claim`, `_heartbeat` s nepovinným priebehom, `_submit`,
  `_release` s dôvodom `limit`, `failed` alebo `handoff`, `_ask_human`, `_review`, `_create`,
  `_cancel`): práva sa dávajú každému prihláseniu SQL zvlášť cez
  `task_book.grant_statements(login)`. Prihlásenie potrebuje aj väzbu a rozsah vlákien.
  Tieto práva nemá žiadna rola.
- Konzola vlastníka (`owner_task_create` zo správy rozhovoru podľa `request_id`,
  `owner_task_assign`, `owner_task_decide`, pohľad `owner_console_task_book`): práva má
  `nexus_owner_console`, len vo vlastných vláknach.
- Jadro (`task_core_create`, `_step`, `_assign`, `_add_dependency`, `_sweep`,
  `task_outbox_claim`, `task_outbox_report`): rola `nexus_task_core`. Inštalátor ju zatiaľ
  nedáva žiadnemu účtu.
- Prvý plán migrácie z onboardingu je bežná úloha. Každý `owner_migration_attempt` je jeden
  pokus úlohy pre svoje vlákno a poskytovateľa. `uncertain` sa zmení na `unknown_result`
  a `answered` na `done` s odtlačkom SHA-256 odpovede ako dôkazom, a to po behu spracovateľa
  (pozri „Spúšťanie spracovateľa“).

## Rad udalostí zrkadla prvého plánu

Spúšťače nad `owner_migration_attempt` patria staršiemu zapisovateľovi onboardingu. Jeho zápis
preto nesmú odmietnuť ani ho nechať čakať. Každý spúšťač urobí presne jeden zápis: zavolá
`task_mirror_enqueue` a ten pridá jeden riadok do radu `task_mirror_event`, do ktorého sa len
pripisuje (vlákno, poskytovateľ, `request_id`, stav pokusu, SHA-256 odpovede, nový pokus alebo
zmena stavu). Spúšťač nikdy nečíta, nezamyká ani nemení riadok knihy úloh.

- Rad má len primárny kľúč s automatickým číslovaním. Nemá jedinečný ani cudzí kľúč a nikto ho
  nečíta so zámkom, takže zápis nikdy nečaká na iný riadok a nekoliduje s ním.
- Deadlock (1213, SQLSTATE 40001) a ďalšie stavy, pri ktorých server už vrátil príkaz alebo
  transakciu (1205, 1317, 1927, 1969), posunie handler pre tieto čísla chýb ďalej cez
  `RESIGNAL`. Handler na číslo chyby má prednosť pred handlerom `SQLEXCEPTION`. Po deadlocku
  MariaDB už vrátila celú transakciu. Keby sa chyba zhltla, príkaz onboardingu by vyzeral
  úspešne, ale jeho zápis by bol preč. Príkaz preto viditeľne zlyhá a volajúci ho môže
  zopakovať, presne ako bez spúšťača.
- Inú chybu zápisu do radu handler zachytí a namiesto udalosti pridá jeden riadok do
  `task_mirror_failure` (vo vlastnom handleri typu continue). Ak zlyhá aj ten, onboarding aj
  tak prejde. Stratenú udalosť obnoví dorovnanie zo samotného pokusu.
- Na ceste zo spúšťača nie je `START TRANSACTION`, `COMMIT`, `ROLLBACK` ani savepoint.

Existujúca fronta `task_outbox` sa na to nepoužíva. Je to fronta budenia, ktorej riadky
odosielač mení a zamyká (`FOR UPDATE SKIP LOCKED`), jej kľúč a náklad patria k udalostiam úloh
a údaje pokusu nenesie. Samostatný rad len na pripisovanie drží spúšťač mimo všetkých zámkov
odosielača.

Spracovateľ je `task_plan_reconcile` (rola `nexus_task_core`, `CoreTasks.reconcile_plans`,
vnútorne `task_plan_reconcile_run`):

1. `task_mirror_drain_run` číta rad podľa čísla len konzistentným čítaním bez zámku a každú
   spracovanú udalosť zapíše do vlastnej tabuľky postupu `task_mirror_applied` (`mirrored`,
   `skipped` alebo `failed`). Na rade nikdy nepoužije `FOR UPDATE` ani rozsahové zámky.
2. `task_plan_reconcile_attempts` potom prečíta posledný pokus každého (vlákno, poskytovateľ)
   z `owner_migration_attempt`, tiež bez zámku, a knihu k nemu dorovná.

Oba zapisujú jeden plán v jednej transakcii cez `task_plan_apply`. Spracovatelia sa radia na
jedinom riadku `task_mirror_processor`, ktorý zapisovateľ onboardingu nikdy nepoužíva. Nový pokus,
ktorý už v knihe je (z radu alebo z dorovnania), alebo ktorý nahradil neskorší pokus toho istého
plánu, sa len posunie, nikdy sa nespustí druhýkrát (`task_plan_attempt_mirrored`). Rad
a dorovnanie preto môžu niesť tú istú udalosť v ľubovoľnom poradí a koľkokoľvek ráz: vždy je
jeden plán na (vlákno, poskytovateľ) v stave posledného pokusu. Zlyhanie v spracovateľovi sa
vráti a zapíše do `task_mirror_failure`, udalosť dostane `failed` a ďalšie dorovnanie plán opraví,
keď príčina zmizne. Ten istý spracovateľ beží aj na konci `task_book_import_m3()`.

## Spúšťanie spracovateľa

Prvý plán je v knihe až po behu spracovateľa, nie okamžite.

1. **Kto ho dnes spúšťa.** Volajú ho len tieto miesta:
   - koniec `task_book_import_m3()` (`foundation/task-book.sql`), teda pri každom aplikovaní
     jednotky `task-book.sql`, na čistej inštalácii aj pri aktualizácii;
   - `CoreTasks.reconcile_plans()` (`foundation/task_book.py`), ktorá volá
     `task_plan_reconcile`; nič v základe túto metódu automaticky nevolá;
   - skúšky (`tools/test_task_book.py` a režim `fresh` skriptu `tools/test-manager-bootstrap.sh`
     po skutočnom toku onboardingu).
   Automaticky ho nespúšťa žiadna služba, časovač, požiadavka konzoly ani `task_dispatcher.py`.
2. **Keď nebeží.** Onboarding to neovplyvní: pokus, odpoveď aj prehľad onboardingu pre
   vlastníka fungujú ako doteraz. Rad pribúda o jeden riadok za každý pokus a zmenu stavu.
   Pohľad vlastníka na knihu (`owner_console_task_book`) neukáže úlohu prvého plánu alebo ukáže
   starý stav, kým spracovateľ nebeží. Nič sa nestratí: ďalší beh (alebo ďalšie aplikovanie
   jednotky) spracuje rad v poradí a dorovnanie dá každý plán do stavu posledného pokusu.
3. **Návrh najmenšieho spúšťača (neimplementované).** Volať `CoreTasks(...).reconcile_plans()`
   v existujúcom takte `task_dispatcher.py` vedľa `Dispatcher.run_once` a `sweep`, pod identitou
   jadra, vo vlastnom spojení a transakcii. Rozsah: niekoľko riadkov v `task_dispatcher.py`
   a rozhodnutie o identite jadra a o behu odosielača ako služby (už otvorený bod). Riziká:
   kým odosielač nebeží ako služba, plán je stále odložený; chyba spracovateľa sa musí zapísať
   do logu a nesmie zastaviť budenie; oneskorenie určuje perióda taktu. Alternatíva je volanie
   po skončení požiadavky onboardingu mimo jej transakcie v `foundation/onboarding.py`. Plán by
   bol v knihe hneď, ale zasahuje do často meneného súboru a proces konzoly by potreboval rolu
   jadra.

## Zaradenie do migrácií

`task-book.sql` je jednotka typu expand v `foundation/schema-migrations.json` (opakovateľná, za
`m3-task-recipient-scope.sql`). Na čistej inštalácii ju aplikuje `nexus_migrate.py apply --clean`
a pri aktualizácii `nexus_migrate.py apply`, rovnako ako každú inú jednotku. Žiadny inštalátor ju
neaplikuje osobitne. Poznámka k návratu: staršie aplikácie knihu úloh nepoužívajú, preto pridané
tabuľky, procedúry, práva aj spúšťače zrkadla prvého plánu ostávajú.

Jednotka má `"allow": ["blocking trigger"]`. Offline kontrola označí každý spúšťač so `SIGNAL`
v tele. Táto jednotka má dva druhy:

- Spúšťače `append_only` na `task_event`, `task_delivery`, `task_mirror_failure`
  a `task_mirror_event` odmietnu zmenu a mazanie v tabuľkách, ktoré vytvára táto jednotka
  (pravidlo migrácií a, výnimka netreba).
- `task_book_plan_insert` a `task_book_plan_update` sú spúšťače na existujúcej tabuľke
  `owner_migration_attempt`, do ktorej ďalej zapisuje zapisovateľ onboardingu predchádzajúceho
  vydania. Povoľuje ich pravidlo migrácií c (spúšťač na existujúcej tabuľke, ktorý zápis
  neodmietne), a to len vďaka vlastnostiam opísaným vyššie:
  - Čo robia: jeden zápis do `task_mirror_event`, nič iné.
  - Prečo zápis neodmietnu: zápis do radu nemôže kolidovať a každú inú jeho chybu handler
    zachytí a zapíše. Udalosť obnoví dorovnanie.
  - Čo robia pri 1213: `RESIGNAL`. Server transakciu už vrátil, preto musí príkaz onboardingu
    viditeľne zlyhať a nesmie vyzerať úspešne bez svojho zápisu.
  - Prečo nečakajú na zámky knihy: nedotknú sa žiadneho riadku knihy a spracovateľ číta rad len
    bez zámku.
  - Dôkaz (`tools/test_task_book.py`, režim `task-book` skriptu `tools/test-manager-bootstrap.sh`):
    „mirror queue: a held task book lock does not delay onboarding …“ (zápisy pri držanom zámku
    riadku úlohy s predvoleným `innodb_lock_wait_timeout`, každý zmeraný pod 2 s), „mirror queue:
    a deadlock (1213) in the queue write fails the onboarding statement visibly …“, „mirror
    queue: another queue write error keeps the onboarding write …“, „mirror queue: a failing
    failure row still keeps the onboarding write …“, „onboarding: a forced mirror failure in the
    processor …“ a „mirror queue: queue and reconciliation in both orders, twice, give one plan
    …“. Režim `fresh` spustí skutočný tok onboardingu a potom spracovateľa.
  - Zvyškové prípady, poctivo: prvý plán je odložený, kým spracovateľ nebeží, a automaticky ho
    zatiaľ nespúšťa nič; prerušené spojenie alebo zastavenie servera vráti otvorenú transakciu
    aj s riadkom radu, presne ako bez spúšťača; udalosti potvrdené mimo poradia čísel sa môžu
    spracovať až pri ďalšom behu, dorovnanie však v každom behu vynúti posledný pokus; rad
    a tabuľka postupu len rastú (čistenie je neskoršie rozhodnutie).

Keď je výnimka uvedená, offline kontrola pri tejto jednotke spúšťače vôbec neprehľadáva. To, že
spúšťače zápis neodmietnu, preto drží zdôvodnenie vyššie, nie kontrola. Každá zmena spúšťačov
alebo `task_mirror_enqueue` potrebuje rovnaké posúdenie.

## Aktualizácia

`task-book.sql` len pridáva tabuľky, procedúry a spúšťače. Inštalácia zaregistrovaná pred
`m3-task-recipient-scope.sql` najprv potrebuje samostatne schválený oplotený prechod tejto
jednotky. Dovtedy bežec aktualizáciu odmietne. Na inštalácii s dátami m3 nechá
tabuľky m3 bez zmeny a raz prenesie každú tieňovú úlohu so správou a posledný pokus prvého
plánu pre každé vlákno a poskytovateľa. Tieňové procedúry m3 fungujú ďalej.

- Tieňová úloha: `reported` → `done`, `effect_started` a `uncertain` → `unknown_result`,
  ostatné → `waiting_human`.
- Pri správe s pomenovanými adresátmi vznikne jedna úloha pre každého poskytovateľa (kľúč
  `import:m3:<id>:<provider_id>`, `recipient_provider_id`). Prenájom len cez vlákno nikdy
  nepreukázal doručenie takému poskytovateľovi, preto sa `reported` prenesie ako
  `waiting_human` so zachovaným `evidence_ref` a rozhodne vlastník.
- Plán, ktorého zrkadlo zlyhalo alebo ktorý má udalosti v rade, sa neprenáša importom.
  Spracovateľ ho založí ako bežnú úlohu.

## Skúšky

`tools/test-manager-bootstrap.sh task-book` a `tools/test-manager-bootstrap.sh
task-book-upgrade` spustia `tools/test_task_book.py` nad súkromnou MariaDB, ktorú zostaví
bežec manifestu. Overia každý riadok prechodov, odmietnutý prechod pre každý stav,
idempotenciu, súbežné prevzatie, prenájmy, dôkaz a kontrolu, návrat transakcie, odstup
odosielača, tok od správy po `done` aj s právami, pomenovaných adresátov (obe formy, vlastník
aj jadro, jeden aj dvaja adresáti, opakovanie), prvý plán cez rad a spracovateľa, držaný zámok
knihy, vynútený deadlock, zlyhanie radu aj zrkadla s dorovnaním, bez duplicít medzi radom
a dorovnaním, cykly závislostí, reťaz hashov a aktualizáciu s adresovanou tieňovou úlohou. Režim
aktualizácie nainštaluje manifest po jednotku pred `m3-task-recipient-scope.sql` a zapíše
historické údaje m3 a prvého plánu (aj prenájom a hlásenie, ktoré by dnešný kontrakt adresátov
odmietol). Potom overí, že bežec neoplotený kontrakt odmietne, aplikuje a zapíše kontrakt ako
náhradu jeho oploteného prechodu a knihu úloh nechá aplikovať bežcom.
