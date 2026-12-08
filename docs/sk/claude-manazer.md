# Manažér Claude v oficiálnej aplikácii

*English: [../claude-manager.md](../claude-manager.md)*

`foundation/claude-manager.sh` otvorí pripnutú, nezmenenú aplikáciu Claude Code pre používateľa
Ubuntu, ktorý je prihlásený v termináli. Aplikácia dostane vlastný profil pre hlavné vlákno
manažéra. `foundation/claude_manager.py` drží rozloženie profilu, záznam o vlákne, hlásenie pre
webovú službu a funkcie, ktoré webová služba volá. Na tejto ceste Nexus do aplikácie nič
neposiela.

## Tri oddelené značky

| Značka | Kto ju nastaví | Odkiaľ pochádza |
|---|---|---|
| aplikácia pripravená | webová služba | `claude_native.installed()`: pripnutý odtlačok a cesta vlastnená rootom |
| osobné prihlásenie | vlastník, v aplikácii | `claude auth status`, zmerané v relácii vlastníka a odovzdané hlásením |
| pripojený manažér L0+ | len základ | živé spojenie s Nexusom a potvrdená úloha v správnom vlákne |

Tento modul tretiu značku nikdy nenastaví a nemá pre ňu pole. `automatic_calls` je vždy
`false`: automatické volania vyžadujú samostatné, výslovné rozhodnutie vlastníka. Predplatné Claude otvorí aplikáciu v osobnom termináli vlastníka.

## Čo robí spúšťač

- Spustí `/opt/redimo-nexus-claude/claude`, len keď ju vydanie overilo.
- Spúšťa ju ako prihlásený používateľ Ubuntu v popredí toho istého terminálu. Roota odmietne
  a nikdy nebeží pod účtom webovej služby `nexus-console`.
- Používa trvalý profil `<domov>/.local/state/redimo-nexus/nexus-claude-manager` s priečinkami
  `config/` (`CLAUDE_CONFIG_DIR`), `work/` (prázdny pracovný priečinok) a `tmp/`, všetky
  s právami `0700`. `<domov>` je domovský priečinok z databázy účtov (`pwd`, `getent passwd`),
  nikdy `HOME` ani `XDG_*`. Odmietne roota, symbolický odkaz na ktorejkoľvek úrovni od `<domov>`
  po profil, cudzieho vlastníka, zápis pre skupinu alebo ostatných na `<domov>`, `.local`
  a `.local/state`, akékoľvek práva skupiny alebo ostatných od `redimo-nexus` nižšie a iný
  súborový systém než trvalý lokálny disk (`ext2/ext3`, `xfs`, `btrfs`, `zfs`; `tmpfs`, `ramfs`,
  sieťové, FUSE aj overlay odmietne). Typ súborového systému overí na každej úrovni vrátane
  samotného `config/`: samostatne pripojený `config/`, `work/` alebo `tmp/` na `tmpfs`, sieťovom
  alebo FUSE súborovom systéme odmietne, samostatné pripojenie na niektorom z povolených
  lokálnych súborových systémov touto kontrolou prejde.
- Prostredie procesu zostaví od nuly: `HOME`, `CLAUDE_CONFIG_DIR`, `TMPDIR`, `PATH`, `LANG`,
  `TERM` a `DISABLE_UPDATES=1`. Do aplikácie sa z volajúceho shellu nedostane kľúč API, token,
  voľba cloudového poskytovateľa ani adresa služby. Jediným poverením je teda jej vlastné
  prihlásenie.
- Drží jeden rozhovor a jeden proces: pri prvom spustení odovzdá `--session-id`, pri ďalších
  `--resume`. Druhý spúšťač nad tým istým profilom odmietne.

Profil je oddelený od webovej služby, od profilu `claude-personal.sh`
(`<domov>/.local/state/redimo-nexus/claude-personal`, rovnaké kontroly, po skončení ostáva;
každé spustenie dostane vlastný `tmp/run.XXXXXXXX` ako `TMPDIR`, ktorý sa na jeho konci zmaže,
takže súbežná relácia si dočasné súbory ponechá) aj od domovských priečinkov ostatných manažérov.

Nečíta, nekopíruje ani nepresúva súbor s prihlásením aplikácie a nečíta výstup prihlásenia ani
kód. Nepoužíva tlačový režim (`print`), režim `bare` ani obchádzanie povolení.

## Výzva na prihlásenie a zrušenie

Web nikdy nezobrazuje prihlasovací odkaz ani kód. Zobrazí jeden krok „otvor oficiálnu aplikáciu
a prihlás sa v nej“ a stav z hlásenia. Pozorované s Claude Code 2.1.331 v čerstvom profile:

- Pri prvom spustení postupuj podľa výziev aplikácie. V už nastavenom profile zadaj `/login`.
- Samotné prihlásenie vypíše `Opening browser to sign in…`, odkaz na `claude.ai`, ktorý sa
  otvorí v prehliadači na ľubovoľnom zariadení, a výzvu `Paste code here if prompted >`. Kód
  patrí do tejto výzvy aplikácie, nikdy do Nexusu.
- Odchod: `Esc` pri výzve na kód nič neurobí. `Ctrl+C` ukončí `claude auth login`
  s návratovým kódom 130; interaktívna aplikácia sa opýta `Press Ctrl-C again to exit`. Po
  zrušenom prihlásení `claude auth status` hlási neprihlásený stav a súbor s prihlásením
  nevznikne.

Zrušenie teda nič nezmení: `begin()` nedrží žiadny stav, hlásenie znova hovorí `idle`
a vlastník je na tom istom kroku ako predtým.

## Funkcie pre webovú službu

| Funkcia | Použitie |
|---|---|
| `begin()` | vráti `{'flow': 'official_terminal', 'command': 'bash /opt/redimo-nexus/current/claude-manager.sh', 'profile': 'persistent'}`; bez `url` a `code`; nič nespúšťa a neukladá |
| `status(uid)` | značky pre uid vlastníka v Ubuntu, prečítané z hlásenia |
| `read_report(uid)` | overené hlásenie s poľami `age_seconds` a `fresh`, alebo `None` |

`status(uid)` vracia:

| Pole | Hodnoty |
|---|---|
| `application` | `true` alebo `false` |
| `login_state` | `idle` neprihlásený alebo zatiaľ bez hlásenia · `ready` prihlásený účtom Claude · `expired` · `unverified` prihlásený inou metódou, napríklad Console · `unknown` hlásenie staršie ako 60 sekúnd alebo chýba spoločný priečinok · `unavailable` aplikácia nie je nainštalovaná |
| `login_expires_at` | koniec uloženého prihlásenia, ako ho hlási aplikácia, alebo `null` |
| `session_running` | proces aplikácie je otvorený v termináli vlastníka |
| `automatic_calls` | vždy `false` |
| `thread` | `exists`, `started`, `resets`; nikdy nie identifikátor relácie |
| `reported_at` | čas hlásenia alebo `null` |

## Hlásenie od spúšťača

Webová služba beží ako `nexus-console` s `ProtectHome=yes` a profil vlastníka neprečíta. Spúšťač
preto atómovo zapisuje `/run/redimo-nexus/manager-status/claude.<uid>.json` (`REPORTS`
v module) s právami `0644`: verziu, čas, `application`, `login_state`, `login_expires_at`,
`automatic_calls` (`false`), `session_running` a značky vlákna. Nenesie e-mail, organizáciu,
plán, identifikátor relácie ani nič z prihlasovacích údajov. Kým je aplikácia otvorená, spúšťač
sa každých 15 sekúnd opýta `claude auth status` a hlásenie prepíše. Prihlásenie alebo odhlásenie
v aplikácii sa tak prejaví krátko po tom, čo nastane. Po skončení aplikácie zapíše
`session_running: false`. `claude-manager.sh status` vypíše vlastné meranie vlastníka ako jeden
riadok JSON.

`read_report(uid)` prijme len jeden obyčajný súbor vlastnený týmto uid, najviac 1024 bajtov,
nezapisovateľný pre skupinu a ostatných, presne so známymi poľami a s časom, ktorý nie je
v budúcnosti. Hlásenie staršie ako 60 sekúnd vráti ako nie čerstvé.

Priečinok vytvára sama aplikácia webovej služby pri každom štarte, skôr než otvorí akýkoľvek
socket (`prepare_manager_reports` v `nexus.py`, beží pod neprivilegovaným účtom služby).
Vzniká vnútri `RuntimeDirectory` služby (`/run/redimo-nexus`, tmpfs, práva `0750`), ktorý
pripraví systemd; jednotka na to nemá žiadny ďalší príkaz pri štarte. Výsledok: vlastník
`nexus-console`, skupina `nexus-owners`, práva `1730`. Existujúci priečinok sa prijme len na tom
istom tmpfs, s tým istým vlastníkom a právami `1730`; prázdny priečinok s právami `0700`
po prerušenom štarte sa dokončí, čokoľvek iné štart zastaví.
Vlastník obsah priečinka nevypíše a cudzí súbor neprepíše ani nezmaže (bit `t`). Člen skupiny
však môže vytvoriť súbor s ešte neobsadeným názvom, teda aj s názvom hlásenia iného UID. Nexus
také hlásenie neprijme, lebo kontroluje jeho vlastníka. Kým tam leží, oprávnený vlastník svoje
hlásenie nezapíše a Nexus jeho stav prihlásenia neukáže; pomôže zastavenie a nové spustenie služby (`stop` a `start` dá čerstvý tmpfs, `restart` priečinok zachová).
Bez hlásenia spúšťač aplikáciu otvorí a jednou vetou povie, že Nexus stav prihlásenia neukáže.

## Uloženie prihlásenia a reštart

Na Ubuntu aplikácia ukladá prihlásenie do obyčajného súboru s právami `0600`
v `CLAUDE_CONFIG_DIR`. Uloženie do systémového trezora kľúčov na Linuxe nemá. Podľa rozhodnutia
er 121 si ho oficiálna aplikácia uloží do súkromného trvalého profilu vlastníka:

- zatvorenie aplikácie, terminálu ani reštart počítača prihlásenie ani rozhovor nezrušia.
  Vlastník sa znova neprihlasuje;
- Nexus priečinok `config/` len vytvorí, overí jeho vlastníka a práva a odovzdá ho
  v `CLAUDE_CONFIG_DIR`. Nič v ňom neotvára, nevypisuje, nehashuje, nekopíruje, nezálohuje,
  nepresúva ani nemaže;
- zálohy počítača sú len šifrované a mesačný súpis obsahuje len metadáta (oboje mimo tohto
  kódu). Kľúče API sa takto nikdy neukladajú (pravidlo 52);
- po reštarte alebo aktualizácii počítača (iné `/proc/sys/kernel/random/boot_id`) väzba
  manažéra pokračuje sama, ak živý `auth status` potvrdí ten istý účet (pin) a rozsah z DB tú
  istú generáciu ako posledné potvrdenie vlastníka. Vlastník nič nepotvrdzuje ani sa znova
  neprihlasuje; spúšťač zapíše nový štart. Iný účet, iná generácia, chyba overenia alebo
  chýbajúci údaj (žiadne boot_id, chýbajúce alebo poškodené potvrdenie) znamená `unverified`.
  Až vtedy spúšťač požiada vlastníka o potvrdenie (`YES` alebo `claude-manager.sh
  confirm-account GENERÁCIA`); tichý návrat nie je. Potvrdenie je v `binding.json` (práva
  `0600`) so štartom posledného overenia, generáciou a odtlačkom pinu účtu. Hlásenie v `/run/redimo-nexus`
  ostáva len v pamäti.

## Vlákno

- `claude-manager.sh` pokračuje v aktuálnom rozhovore.
- `claude-manager.sh new` začne nový rozhovor. Starší prepis ostáva tam, kam ho aplikácia
  zapísala.
- `claude-manager.sh open VLÁKNO` a `claude-manager.sh new VLÁKNO` prijmú nepriehľadný kľúč
  vlákna (`[A-Za-z0-9_.:-]`, najviac 80 znakov), napríklad spojenie a epochu vlákna manažéra
  v základe. Jeden kľúč znamená jednu reláciu. Iný kľúč začne novú reláciu. Prvý kľúč prevezme
  rozhovor, ktorý je už otvorený. Zdrojom pravdy ostáva obnova vlákien manažérov v základe;
  kľúč je len miesto, kde sa na ňu spúšťač napája.

## Kde to základ zapojí

- `provider-access.json`: metóda `claude_subscription` používa `official_terminal` a
  `nexus_mode: "subscription"`. Tlačidlo „Otvoriť Claude Code“ spustí `claude-manager.sh sign-in`
  vo vlastnom termináli používateľa s jeho trvalým profilom. Metóda `claude_manager_terminal`
  sprístupňuje terminál manažéra aj s väzbou na projekt.
- Hlásenie prihlásenia používa príznak a prípadnú platnosť z `claude auth status`. Limity
  zobrazuje priamo Claude Code, ak ich poskytuje. V Nexuse sa zobrazí „nedostupné“.
- `terminal_access.py`: účel `claude_manager` sa ponúkne, len keď je aktívne vydanie
  `/opt/redimo-nexus/releases/<sha256>`, všetky priečinky nad ním patria rootovi a nie sú
  zapisovateľné pre skupinu ani ostatných, `claude-manager.sh` a `claude_manager.py` majú
  SHA-256 pripnutý v `MANAGER_FILES` a platí `claude_native.installed()`. Terminál ho spustí ako
  `/usr/bin/bash claude-manager.sh open` v osobnej relácii PAM vlastníka; súbory vydania majú
  práva `0644` a nikdy sa nespúšťajú priamo. `/terminal/status` pridá `login_state`
  a `reported_at` vlastníka z `claude_manager.status(uid)`.
- `onboarding.js`: metóda zobrazí „Otvoriť Claude Code“ a každých 15 sekúnd sa pýta
  `/terminal/status`.
- `nexus.py`: `prepare_manager_reports` vytvorí spoločný priečinok uvedený vyššie pri štarte
  služby; `redimo-nexus.service` poskytuje len jeho `RuntimeDirectory`.

Zmena ktoréhokoľvek súboru spúšťača potrebuje posúdenú úpravu `MANAGER_FILES`;
`tools/test_terminal_access.py` zlyhá, kým odtlačok nesedí s dodanými bajtmi.

## Skúšky

`python3 -B tools/test_claude_manager.py` používa náhradnú aplikáciu. Nepotrebuje binárku
výrobcu, sieť, prihlásenie ani roota.
