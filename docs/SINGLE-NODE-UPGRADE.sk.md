# Aktualizácia jedného uzla

Samostatný nástroj `tools/upgrade-single-node.py` podporuje vydanie `e70539c` a presný cieľ `4e6c624` s príručkou prvého manažéra. Je určený pre jednočlennú inštaláciu Ubuntu s pôvodnou službou systemd, lokálnou MariaDB a prihláseným vlastníkom. Prvú inštaláciu na čistý server naďalej zabezpečuje `setup-ubuntu.sh`.

| Overovaná položka | SHA-256 |
| --- | --- |
| Manifest pôvodnej inštalácie | `5054fad5b996bf401a4a81ff610e31cd70279cb0e9dda8b66cb43b979831d262` |
| Cieľový ZIP | `84df52f5427f9c5ef645d122b147a9f1f726989cc0ef8f31b93e8560667a4c8e` |
| Manifest cieľovej inštalácie | `e25c0b6c2cd95511d61a3abac45c60e1d82d9e1e029bfa6f039ed3fa9a6e24e2` |

1. Získaj nástroj z overeného zdrojového vydania. Samostatne over jeho odtlačok podľa distribučného kanála, ktorému dôveruješ. Nástroj má oprávnenie meniť systém.
2. Vlastník uzatvorí rozpracované prihlásenia, dokončí alebo odloží úlohy a pozastaví nové požiadavky i prípravu aplikácií. Počas prepnutia nechá otvorený pôvodný tunel SSH. Relácia prehliadača má pôvodnú platnosť viazanú na ten istý proces SSH. Účtované pripojenia držané iba v pamäti aplikácie reštart ukončí. Ak ich treba zachovať, aktualizáciu odlož.
3. Na serveri sa prihlás ako pôvodný vlastník. Spusti nasledujúci príkaz so skutočnou cestou k získanému ZIP-u.

```sh
sudo /usr/bin/python3 -I ./tools/upgrade-single-node.py apply \
  --archive ./nexus-foundation-4e6c6247cd33.zip \
  --approve-manifest e25c0b6c2cd95511d61a3abac45c60e1d82d9e1e029bfa6f039ed3fa9a6e24e2 \
  --owner-confirms-idle
```

Brána preverí bajty vydania v samostatnom adresári, vlastníka, topológiu, aktívne HTTP požiadavky, zámky a bežiace zadania. Na krátky čas pozastaví konzolu, aplikuje konkrétnu aditívnu migráciu, prepne vydanie a reštartuje službu. Pred potvrdením skontroluje zdrojový archív z bežiacej konzoly, vlastnícky socket, ochranu dátovej trasy a očakávanú podmienku prijatia zadania. Po úspechu obnov pôvodnú kartu. Databáza aj história zdieľajú pôvodné úložisko.

Ak zlyhá kontrola kandidáta po prepnutí, brána sa pokúsi obnoviť pôvodnú aplikáciu a preveriť ju. Pre samostatne schválený návrat použi `rollback`. Po výpadku počas nedokončenej zmeny použi `recover`. Oba príkazy požadujú odtlačok pôvodného manifestu a rovnaké pokojové okno.

```sh
sudo /usr/bin/python3 -I ./tools/upgrade-single-node.py rollback \
  --approve-manifest 5054fad5b996bf401a4a81ff610e31cd70279cb0e9dda8b66cb43b979831d262 \
  --owner-confirms-idle
```

Návrat odstráni overenú novú podmienku na vkladanie migračných zadaní, obnoví starý aplikačný slot a skontroluje jeho manifest. Pridaná tabuľka, odkaz na revíziu príručky a všetky medzitým potvrdené pracovné zápisy zostávajú v MariaDB. Pri zlyhaní samotného návratu sa stav uchová na kontrolu a opakovanie cez `recover`. Po reštarte celého hostiteľa sa vlastník opätovne spáruje cez SSH, keďže pamäťové súborové úložisko systému sa vytvorí odznova.
