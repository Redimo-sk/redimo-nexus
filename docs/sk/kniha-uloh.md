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

## Aktualizácia

`task-book.sql` len pridáva tabuľky, procedúry a spúšťače. Na inštalácii s dátami m3 nechá
tabuľky m3 bez zmeny a raz prenesie každú zadržanú tieňovú úlohu ako `waiting_human` a posledný
pokus prvého plánu pre každé vlákno a poskytovateľa. Tieňové procedúry m3 fungujú ďalej.

## Skúšky

`tools/test-manager-bootstrap.sh task-book` a `tools/test-manager-bootstrap.sh
task-book-upgrade` spustia `tools/test_task_book.py` nad súkromnou MariaDB, ktorá vznikne
z poradia SQL inštalátora. Overia každý riadok prechodov, odmietnutý prechod pre každý stav,
idempotenciu, súbežné prevzatie, prenájmy, dôkaz a kontrolu, návrat transakcie, odstup
odosielača, tok od správy po `done` aj s právami, prvý plán, cykly závislostí, reťaz hashov
a aktualizáciu.
