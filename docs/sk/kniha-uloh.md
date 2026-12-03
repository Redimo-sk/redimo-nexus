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
| `task_mirror_failure` | len na pridávanie: zlyhané zrkadlo prvého plánu (čas, vlákno, poskytovateľ, `request_id`, stav pokusu, kód chyby) |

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
  a `answered` na `done` s odtlačkom SHA-256 odpovede ako dôkazom.

## Zlyhanie zrkadla prvého plánu

Spúšťače nad `owner_migration_attempt` patria staršiemu zapisovateľovi onboardingu, preto
zrkadlo nesmie zrušiť jeho zápis. Volajú `task_plan_mirror_guarded`: nastaví savepoint, spustí
zrkadlo a pri akejkoľvek chybe vráti len zmeny zrkadla po savepoint a pridá jeden riadok do
`task_mirror_failure`. Cesta zo spúšťača neobsahuje `START TRANSACTION`, `COMMIT` ani
`ROLLBACK`. MariaDB savepoint v spúšťači povoľuje.

`task_plan_reconcile` (rola `nexus_task_core`, `CoreTasks.reconcile_plans`) dorovná chýbajúce
a zaostalé zrkadlá podľa posledného pokusu pre každé vlákno a poskytovateľa, každý plán
v samostatnej transakcii, a vráti počet opravených. To isté dorovnanie spustí aj koniec
`task_book_import_m3()`. Plán, ktorý zlyhá znova, sa znova zapíše a ostatné pokračujú.

## Zaradenie do migrácií

`task-book.sql` je jednotka typu expand v `foundation/schema-migrations.json` (opakovateľná, za
`m3-task-recipient-scope.sql`). Na čistej inštalácii ju aplikuje `nexus_migrate.py apply --clean`
a pri aktualizácii `nexus_migrate.py apply`, rovnako ako každú inú jednotku. Žiadny inštalátor ju
neaplikuje osobitne. Poznámka k návratu: staršie aplikácie knihu úloh nepoužívajú, preto pridané
tabuľky, procedúry, práva aj spúšťače zrkadla prvého plánu ostávajú.

Jednotka má `"allow": ["blocking trigger"]`. Offline kontrola označí každý spúšťač so `SIGNAL`
v tele. Táto jednotka má dva druhy:

- Spúšťače `append_only` na `task_event`, `task_delivery` a `task_mirror_failure` odmietnu zmenu
  a mazanie v tabuľkách, ktoré vytvára táto jednotka (pravidlo migrácií a, výnimka netreba).
- `task_book_plan_insert` a `task_book_plan_update` sú spúšťače na existujúcej tabuľke
  `owner_migration_attempt`, do ktorej ďalej zapisuje zapisovateľ onboardingu predchádzajúceho
  vydania. Povoľuje ich pravidlo migrácií c (spúšťač na existujúcej tabuľke, ktorý zápis
  neodmietne):
  - Ani jeden spúšťač ten zápis odmietnuť nemôže. Oba len volajú `task_plan_mirror_guarded`.
    Ten nastaví savepoint, spustí zrkadlo a pri akejkoľvek chybe SQL v zrkadle (aj pri `SIGNAL`
    knihy úloh) vráti zmeny po savepoint a pridá jeden riadok do `task_mirror_failure`. Chybu
    spotrebuje handler typu exit, takže príkaz onboardingu aj jeho transakcia pokračujú bez
    zmeny.
  - Zápis riadku zlyhania má vlastný handler typu continue. Ak sa nedá zapísať ani ten riadok,
    zápis onboardingu aj tak prejde a `task_plan_reconcile` neskôr nájde chýbajúce alebo
    zaostalé zrkadlo podľa samotného pokusu.
  - Na ceste nie je `START TRANSACTION`, `COMMIT` ani `ROLLBACK` (len `SAVEPOINT`,
    `ROLLBACK TO SAVEPOINT` a `RELEASE SAVEPOINT`), takže hranice transakcie volajúceho sa
    nikdy nemenia.
  - Zvyškové prípady, keď MariaDB vráti chybu bez ohľadu na handler:
    - Deadlock alebo vypršanie čakania na zámok v zrkadle. MariaDB vráti celú transakciu
      (deadlock) alebo príkaz (vypršanie) a handlery v spúšťači pre ne nespustí. Je to
      prijateľné: nič neostane zapísané napoly, ani v knihe, ani v onboardingu. Príkaz
      onboardingu môže dostať tie isté prechodné chyby aj na vlastných zámkoch riadkov
      a zlyhaný zápis už rieši: zlyhané vloženie sa ukáže vlastníkovi a zlyhaná zmena nechá
      pokus v stave `sending`, ktorý sa zmení na neurčitý. Zrkadlo zamyká len riadky toho istého
      plánu, takže taký súboj vyžaduje súbežné dorovnanie práve tohto plánu.
    - Prerušené spojenie alebo zastavenie servera. Server vráti otvorenú transakciu ako celok,
      presne ako bez spúšťača. Nič čiastočné neostane.
  - Dôkaz: kontroly „onboarding: a forced mirror failure keeps the onboarding write …“,
    „onboarding: a failing failure row still keeps the onboarding write and its transaction …“
    a „onboarding: lock wait timeout in the mirror …“ v `tools/test_task_book.py`, režim
    `task-book` skriptu `tools/test-manager-bootstrap.sh`. Jeho režim `fresh` spustí skutočný
    tok onboardingu nad tými istými spúšťačmi.

Keď je výnimka uvedená, offline kontrola pri tejto jednotke spúšťače vôbec neprehľadáva. To, že
spúšťače zápis neodmietnu, preto drží zdôvodnenie vyššie, nie kontrola. Každá zmena spúšťačov
alebo `task_plan_mirror_guarded` potrebuje rovnaké posúdenie.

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
- Plán, ktorého živé zrkadlo zlyhalo, sa neprenáša importom. Dorovnanie vyššie ho založí ako
  bežnú úlohu.

## Skúšky

`tools/test-manager-bootstrap.sh task-book` a `tools/test-manager-bootstrap.sh
task-book-upgrade` spustia `tools/test_task_book.py` nad súkromnou MariaDB, ktorú zostaví
bežec manifestu. Overia každý riadok prechodov, odmietnutý prechod pre každý stav,
idempotenciu, súbežné prevzatie, prenájmy, dôkaz a kontrolu, návrat transakcie, odstup
odosielača, tok od správy po `done` aj s právami, pomenovaných adresátov (obe formy, vlastník
aj jadro, jeden aj dvaja adresáti, opakovanie), prvý plán a vynútené zlyhanie zrkadla s jeho
dorovnaním, cykly závislostí, reťaz hashov a aktualizáciu s adresovanou tieňovou úlohou. Režim
aktualizácie nainštaluje manifest po jednotku pred `m3-task-recipient-scope.sql` a zapíše
historické údaje m3 a prvého plánu (aj prenájom a hlásenie, ktoré by dnešný kontrakt adresátov
odmietol). Potom overí, že bežec neoplotený kontrakt odmietne, aplikuje a zapíše kontrakt ako
náhradu jeho oploteného prechodu a knihu úloh nechá aplikovať bežcom.
