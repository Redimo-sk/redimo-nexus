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
`false`: automatické volania vyžadujú samostatné, výslovné rozhodnutie vlastníka. `claude` nie
je v `SUBSCRIPTION_APPS` a žiadna metóda prístupu nedostáva `nexus_mode: "subscription"`. Nič tu
nečíta ani nemení uloženú zostavu manažérov ani databázu.

## Čo robí spúšťač

- Spustí `/opt/redimo-nexus-claude/claude`, len keď ju vydanie overilo.
- Spúšťa ju ako prihlásený používateľ Ubuntu v popredí toho istého terminálu. Roota odmietne
  a nikdy nebeží pod účtom webovej služby `nexus-console`.
- Používa profil `/run/user/<uid>/nexus-claude-manager` s priečinkami `config/`
  (`CLAUDE_CONFIG_DIR`), `work/` (prázdny pracovný priečinok) a `tmp/`, všetky s právami `0700`.
  Odmietne symbolický odkaz, cudzieho vlastníka, širšie práva aj priestor, ktorý nie je
  súkromný `tmpfs`.
- Prostredie procesu zostaví od nuly: `HOME`, `CLAUDE_CONFIG_DIR`, `TMPDIR`, `PATH`, `LANG`,
  `TERM` a `DISABLE_UPDATES=1`. Do aplikácie sa z volajúceho shellu nedostane kľúč API, token,
  voľba cloudového poskytovateľa ani adresa služby. Jediným poverením je teda jej vlastné
  prihlásenie.
- Drží jeden rozhovor a jeden proces: pri prvom spustení odovzdá `--session-id`, pri ďalších
  `--resume`. Druhý spúšťač nad tým istým profilom odmietne.

Profil je oddelený od webovej služby, od jednorazového profilu `claude-personal.sh`
(`/run/user/<uid>/nexus-claude.XXXXXXXX`, po skončení sa maže) aj od domovských priečinkov
ostatných manažérov.

Nečíta, nekopíruje ani nepresúva súbor s prihlásením aplikácie a nečíta výstup prihlásenia ani
kód. Nepoužíva tlačový režim (`print`), režim `bare` ani obchádzanie povolení.

## Výzva na prihlásenie a zrušenie

Web nikdy nezobrazuje prihlasovací odkaz ani kód. Zobrazí jeden krok „otvor oficiálnu aplikáciu
a prihlás sa v nej“ a stav z hlásenia. Pozorované s Claude Code 2.1.331 v čerstvom profile:

- Pri prvom spustení sa aplikácia opýta na štýl textu a potom zobrazí `Select login method`
  s tromi možnosťami: účet Claude s predplatným (osobný, Team alebo Enterprise), účet Anthropic
  Console alebo platforma tretej strany. V už nastavenom profile vlastník zadá `/login`.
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
| `begin()` | vráti `{'flow': 'official_terminal', 'command': 'bash /opt/redimo-nexus/current/claude-manager.sh', 'profile': 'memory'}`; bez `url` a `code`; nič nespúšťa a neukladá |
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

Priečinok musí vytvoriť inštalátor: vlastník `root`, skupina `nexus-owners`, práva `1770`. Bez
neho spúšťač aplikáciu otvorí a jednou vetou povie, že Nexus stav prihlásenia neukáže.

## Uloženie prihlásenia a reštart

Na Ubuntu aplikácia ukladá prihlásenie do obyčajného súboru s právami `0600`
v `CLAUDE_CONFIG_DIR`. Uloženie do systémového trezora kľúčov na Linuxe nemá. Profil je preto
len v pamäti:

- zatvorenie aplikácie alebo terminálu prihlásenie ani rozhovor nezruší;
- po reštarte počítača alebo po skončení poslednej relácie používateľa v Ubuntu (ak pre neho
  nie je zapnuté zotrvanie, `linger`) profil zanikne. Spusti spúšťač, prihlás sa znova cez
  `/login` a začne sa nový rozhovor. Aj hlásenie je len v pamäti.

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

Tento modul nemení tieto súbory:

- `provider-access.json`, metóda `claude_personal`: nasmeruj `command` na `claude-manager.sh`
  alebo pridaj metódu s vlastnou hodnotou `flow` `official_terminal`. `nexus_mode` nechaj
  `null`, kým sa nerozhodne o automatických volaniach.
- `l0_catalog.application()`: pre `claude` nechaj `SUBSCRIPTION_APPS` bez zmeny; metóda
  potrebuje len `claude_native.installed()`, ako dnes `claude_personal`.
- `onboarding.py`, `Onboarding.invoke()`: vetvy `status` a `login` berú každé predplatné ako kód
  zariadenia (`SUBSCRIPTION_APPS[name].status()` a `.begin()`). Pre tento postup zavolaj
  `claude_manager.status(uid_vlastníka)` a `claude_manager.begin()`.
- `onboarding.js`: `deviceMethod()` a tlačidlo prihlásenia vykresľujú `auth.url` a `auth.code`.
  Pre `official_terminal` zobraz akciu „Otvoriť Claude Code“ do terminálu vlastníka
  s `auth.command`, ako to robí vetva `claude_personal`, a sleduj `status`.
- Inštalátor: spoločný priečinok uvedený vyššie.

## Skúšky

`python3 -B tools/test_claude_manager.py` používa náhradnú aplikáciu. Nepotrebuje binárku
výrobcu, sieť, prihlásenie ani roota.
