# Aktualizácia jedného uzla

Samostatný nástroj `tools/upgrade-single-node.py` podporuje vydanie `e70539c` a presný cieľ `4e6c624` s príručkou prvého manažéra. Je určený pre jednočlennú inštaláciu Ubuntu s pôvodnou službou systemd, lokálnou MariaDB a prihláseným vlastníkom. Prvú inštaláciu na čistý server naďalej zabezpečuje `setup-ubuntu.sh`.

## Ako overiť obnoviteľnosť dát

Voľba jedného, dvoch alebo troch uzlov v sprievodcovi zaznamenáva plán. Počet overených uzlov sa vedie zvlášť. Pred spoliehaním sa na druhé zariadenie si vyžiadaj skúšku, ktorá po odpojení prvého uzla prečíta poslednú potvrdenú správu na druhom a bezpečne povolí ďalší zápis. V tomto vydaní je dostupná samostatná skúška obnovy databázy zo zálohy.

1. Dohodni so správcom okamih zastavenia zápisov, povolenú stratu zmien od poslednej zálohy a cieľ obnovy. Na chránenom úložisku mimo pôvodného zariadenia ulož zálohu, jej čas, verziu služby a overiteľný odtlačok. Pri studenej kópii dátového adresára sa musí MariaDB najprv riadne zastaviť. Správca overí aj prípadné externé tabuľkové priestory, kľúče šifrovania, konfiguráciu a samostatné súbory.
2. Obnov najprv na oddelený prázdny cieľ s rovnakou verziou. Skontroluj konkrétny rozhovor, jeho prílohu a oprávnenia. Vyskúšaj nový zápis. Pred obnovením prevádzky porovnaj aj zmeny oprávnení od času zálohy. Pri možnej strate už potvrdených údajov rozhoduje vlastník po vyčíslení dopadu.
3. V zdrojovom repozitári môže správca na izolovanom Ubuntu použiť `sudo bash tools/test-manager-bootstrap.sh cold-recovery`. Vytvorí vlastnú MariaDB a skúšobné údaje. Zaznamená plány pre 1, 2 a 3 uzly, urobí studenú zálohu, po ďalšom zápise ukončí testovací databázový proces a obnoví dáta do prázdneho priečinka. Overí pôvodné ID, obsah prílohy, čítanie a nový zápis s pôvodnou databázovou rolou. Zároveň preukáže, že neskorší potvrdený zápis v staršej kópii chýba. Skúška používa jediný hostiteľ a dve dátové umiestnenia.

Pre obnovu celého Nexusu treba zosúladiť aj stav trezoru, súborov a indexu a vyskúšať vstup z notebooku. Ochranu pri výpadku zariadenia dokladá až samostatná skúška živých uzlov.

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

## Vetva rc.7 s voliteľným dizajnovým katalógom

Východiskom je jednouzlová inštalácia z vydania `95dbac7103cc` a jej manifest `c3a0f81ac26b34dcc051d0d4171e1d9988f92b5bb1d463e9f244ef9ccd20694d`. Cieľom je `904442cf6d0ecc6b69f825eac543967fab799d6e`. Archív ZIP má SHA-256 `655cea88090f6f2c32b20be5b8fd5b229ff32fdc031f3212fc1b16ec2b9045d5` a jeho manifest má SHA-256 `7971e8e32082fee84f4c9fdd07d85cdc45745f810b663c242cc567a86b9e8c7a`. Pred spustením over samostatný nástroj brány aj archív podľa schváleného vydania.

1. Pôvodný osobný vlastník sa prihlási svojou obvyklou SSH cestou. Pred zmenou si cez `id -u` a `cat /proc/self/loginuid` overí, že ide o jeho osobnú reláciu s rovnakým nenulovým UID. Zaznamená aktívnu revíziu, overí obnoviteľnosť aktuálnej zálohy, ukončí rozpracované zápisy/prihlasovania a upozorní používateľov na krátky výpadok konzoly. Tunel môže zostať otvorený. Overí, že nepotrebuje žiadne poverenie poskytovateľa uchované iba v pamäti procesu. Po reštarte treba také konto znovu pripojiť. Počas zmeny nespúšťa ďalšie inštalátory.
2. Zo zdroja správcom overenej brány vykoná:

```sh
sudo /usr/bin/python3 -I ./tools/upgrade-single-node.py apply \
  --archive ./nexus-foundation-904442cf6d0e.zip \
  --approve-manifest 7971e8e32082fee84f4c9fdd07d85cdc45745f810b663c242cc567a86b9e8c7a \
  --owner-confirms-idle
```

3. Brána porovná oba kompletné manifesty a odtlačok ZIP, skontroluje inventár a pôvodnú jednotku, zapíše transakčný záznam, pripraví iba dve nové tabuľky, prázdny výber a potrebné práva. Odtlačok `design-catalog.sql` je `a055985b0bbc6386241d868973b3d66532ee5f54e18791a89c2011ade8b75048`. Prepne aplikačný slot, reštartuje konzolu a overí celý export `/source`, dostupnosť párovania a odmietnutie anonymného čítania. Osobné odomknutie alebo súhlas vykonáva výhradne vlastník. Pred ďalšou prácou otvorí svoju konzolu, overí svoje vlákna, nastavenia, stav účtov a prázdny katalóg pri prvom prechode. Nový notebookový spúšťač pochádza z toho istého schváleného archívu.
4. Pri neúspešnej kontrole kandidáta sa brána pokúsi obnoviť pôvodný aplikačný slot. Na neskorší schválený návrat použi príkaz nižšie. Pri rozpracovanej zmene po páde použi na rovnakom príkaze `recover` namiesto `rollback`. Výber plánu určuje zapísaná dvojica manifestov. Brána pri tomto návrate ponechá MariaDB, všetky skoršie triggery aj po prepnutí vytvorené údaje. Tabuľky, ich práva a prípadný už importovaný katalóg zostanú uložené a pri opakovaní prechodu sa ich obsah zachová.

```sh
sudo /usr/bin/python3 -I ./tools/upgrade-single-node.py rollback \
  --approve-manifest c3a0f81ac26b34dcc051d0d4171e1d9988f92b5bb1d463e9f244ef9ccd20694d \
  --owner-confirms-idle
```
