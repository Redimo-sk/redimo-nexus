# Služba jadra knihy úloh

*English: [../task-core-service.md](../task-core-service.md)*

Kniha úloh ([kniha-uloh.md](kniha-uloh.md)) má jediný proces, ktorý koná sám: službu jadra
`foundation/task_core_service.py`, jednotku `redimo-nexus-task-core.service`. Spúšťa spracovateľa
prvého plánu, vykonávateľa výstupného radu a kontrolu prenájmov. Nikto iný ich nevolá.

## Identita

- OS účet a skupina `nexus-task-core`, žiadna iná skupina (ani `nexus-owners` konzoly).
- Login MariaDB `'nexus-task-core'@'localhost' IDENTIFIED VIA unix_socket` s rolou
  `nexus_task_core` ako jediným právom a predvolenou rolou. Heslo, kľúč ani token neexistuje.
- Služba odmietne beh pod UID 0. Jednotka nemá `EnvironmentFile`.
- Jednotka beží na sokete, ktorý overil inštalátor: inštalátor zapíše `ExecStart` s týmto soketom,
  prijme len cestu z písmen, číslic, `.`, `_`, `/` a `-` a potom skontroluje `ExecStart` bežiacej
  jednotky.
- `Requires=mariadb.service` zastaví jadro pri zastavení MariaDB cez systemd a `Restart=on-failure`
  sa na také zastavenie nevzťahuje. `WantedBy=mariadb.service` (odkaz `mariadb.service.wants`,
  ktorý vytvorí `systemctl enable`) jadro spustí znova pri každom ďalšom spustení MariaDB, aj po
  údržbe, pri ktorej sa spustila len MariaDB. Inštalátor používa `systemctl reenable`, takže odkaz
  dostane aj staršia inštalácia. Overuje to `tools/test-task-core-unit.sh` so systemd ako PID 1
  v jednorazovom kontajneri.
- `foundation/install-task-core.sh SOCKET` založí účet, login a jednotku a spustí ju. Je
  idempotentný a odmietne existujúci login s iným právom alebo spôsobom prihlásenia. Už
  existujúci účet musí mať nenulové UID, len vlastnú skupinu (nikdy `sudo`, `adm` ani `wheel`),
  shell `/usr/sbin/nologin` alebo `/bin/false`, zamknuté heslo (`passwd -S` hlási `L`)
  a domovský priečinok, ktorý neexistuje alebo patrí rootovi a účet doň nemôže zapisovať. Práva
  existujúceho loginu sa najprv prečítajú celé; ak čítanie zlyhá alebo je prázdne, krok skončí
  pred akýmkoľvek `GRANT`. Pri každom odmietnutí sa nič nezmení.
  `setup-ubuntu.sh` ho volá, keď je databáza a schéma hotová.

## Takt

Každých 5 s a pri plnom batchi 20 riadkov hneď znova. Každý krok je samostatné volanie procedúry
a transakcia. Chyba kroku sa zapíše do logu a ďalší krok sa aj tak vykoná.

1. `CoreTasks.reconcile_plans()` (`task_plan_reconcile`): spracuje rad onboardingu a dorovná
   všetky prvé plány.
2. `Dispatcher.run_once()`: `task_outbox_claim` (prenájom riadku 60 s), budenie cez adaptér kanála
   riadku, `task_outbox_report`. Je to jediný externý účinok knihy úloh.
3. `Dispatcher.sweep()` (`task_core_sweep`): vypršané prenájmy úloh.

## Adaptéry budenia

`foundation/task_wake_adapters.py` je jediné miesto registrácie, `ADAPTERS` (kanál → `WakeAdapter`).
V tomto vydaní je prázdne. Riadok pre kanál bez adaptéra sa zapíše ako `error/no_adapter`
a opakovanie riadi databáza. Väzba bez `wake_channel` nebudí nič: agent si úlohu vezme zo svojej
schránky. Adaptér musí byť idempotentný podľa `idempotency_key`, nesmie čítať obsah úlohy, vráti
`delivered` až po potvrdení cieľa a musí skončiť s rezervou v rámci prenájmu riadku (45 s).

## Beh, zastavenie, výpadky

- Jedna inštancia: `SELECT GET_LOCK('nexus_task_core',0)` na vlastnom spojení. Bez zámku proces
  zapíše `already_running` a skončí s kódom 0. Zámok uvoľní server pri odpojení, aj po páde.
- SIGTERM: rozbehnutá dvojica budenie → hlásenie sa dokončí, ďalšie budenie sa nezačne a proces
  skončí s kódom 0. Riadky batchu, ktoré boli prenajaté, ale nezobudené, sa zapíšu ako
  `error/shutdown_not_sent` a ďalší pokus naplánuje databáza. `TimeoutStopSec=75` pokrýva prenájom
  60 s aj limit adaptéra 45 s. Zabitý proces nechá riadky, ktoré sa vrátia cez `lock_expired` →
  `unknown` → jedno opakovanie s tým istým kľúčom.
- Strata spojenia s databázou: obe spojenia sa zatvoria a služba skúša znova po 1, 2, 4 … 60 s.
- `--once` vykoná jeden takt (skúšky). `--socket` je predvolene `/run/mysqld/mysqld.sock`.
- Log obsahuje len pevné kódy a počty, napríklad
  `task_core cycle plans=1 woken=1 delivered=1 unsent=0 sweep=0`. Nikdy nie text úlohy ani správy,
  údaje účtu ani text chyby databázy.

## Aktualizácie

`redimo-nexus-update` len overí a zapíše podpísané oznámenie vydania. Neprepína
`/opt/redimo-nexus/current` ani nereštartuje služby, takže túto službu neovplyvní. Budúce
prepnutie vydania musí reštartovať aj `redimo-nexus-task-core.service`.

## Skúšky

`tools/test-manager-bootstrap.sh task-core` (`tools/test_task_core.py`) spustí `ExecStart` jednotky
bez systemd pod účtom služby. Overí inštaláciu, cestu prvého plánu aj úlohy z rozhovoru do knihy
a k agentovi bez ručného kroku, idempotenciu, druhú inštanciu, SIGTERM počas batchu, reštart
databázy, práva loginov jadra a konzoly a direktívy jednotky. Náhradný adaptér registruje len
skúšobný obal `tools/task_core_fake_wake.py`.
