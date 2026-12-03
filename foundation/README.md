# REDIMO Nexus · lokálny základ

**Začni otvorením [START.html](START.html) v rozbalenom priečinku.** Vyber si inštaláciu na vlastný počítač alebo na virtuálny server. Návod ťa prevedie prípravou Ubuntu, otvorením Nexusu na notebooku a pripojením prvého manažéra. V rovnakom návode nájde postup aj poverený správca alebo agent.

## Samostatná vývojová ukážka

Vývojová ukážka pre jedného vlastníka. Vyžaduje Linux, Python 3.10+, GNU coreutils a prehliadač. Rozbaľ archív, v priečinku spusti `sh install.sh` a potom `~/.local/bin/redimo-nexus`. Server otvorí na svojej slučkovej adrese konzolu s náhodným prístupom pre dané spustenie. Na serveri bez grafického prostredia použi `--no-browser` a vlastný SSH tunel na rovnaký lokálny port. Prístupový odkaz patrí vlastníkovi.

Pri inštalácii na Ubuntu podľa [sprievodcu](START.html) otvoríš konzolu z notebooku cez súkromné spojenie a spáruješ svoj prehliadač.

V režime služby Ubuntu s MariaDB vedie prvý rozhovor vlastníka cez výber manažérov L0+, počtu uzlov a spôsobu štartu. Po týchto voľbách môže založiť čistý projekt alebo skontrolovať a odoslať zadanie migračného plánu. Dostupné spôsoby pripojenia a ich fakturáciu opisuje [návod pre vlastníka](START.md#5-vyber-manažérov-uzly-a-spôsob-štartu).

V ukážke SQLite prvý rozhovor otvorí lokálny zápisník CEO. V Agenti L0+ vytvor miesta podľa vlastného výberu, napríklad Claude, Codex a Qwen alebo Grok. Nové miesto sa obojsmerne prepojí s CEO, hlavným serverom a prvým rozhovorom. V Projektoch založ projekt a jeho podprojekt. Z detailu projektu prepoj jeho rozhovor, úlohu, schopnosť alebo predplatné. Dátum platby potom nájdeš v kalendári. Každý záznam má jeden identifikátor. Názvy agentov zatiaľ predstavujú evidenčné miesta.

V predvolenom ukážkovom režime sa údaje ukladajú do SQLite v ~/.local/share/nexus-foundation. Schéma SQLite (schema.sql) je len zjednodušená ukážka bez záruky zhody s produkčnou databázou. Jediným zdrojom schémy MariaDB je zoradený zoznam migrácií schema-migrations.json, ktorý pri inštalácii aj aktualizácii spúšťa nexus_migrate.py a eviduje ho v tabuľke schema_migration. Parameter --data zvolí vlastný súkromný priečinok. Celú konzolu vidí jediný lokálny vlastník. Projektové ACL, súbežné účty, konektory poskytovateľov, multimodálny index, obnova celej inštalácie a migrácia z iných systémov patria do cieľovej architektúry. Súkromný import potrebuje tieto hranice ešte pred prvým ostrým použitím.

Balík tvoria iba menované zdrojové súbory a licenčné texty. Zoznam so SHA-256 slúži na kontrolu integrity. Dôveryhodnosť pôvodu vydania si vyžaduje overený distribučný kanál alebo podpis vydávateľa. Právne podmienky tejto pracovnej verzie obsahujú poznámku o stave návrhu. Vydanie na verejnom kanáli podlieha samostatnému rozhodnutiu.

Distribúcia obsahuje foundation-mariadb.sql pre novú prázdnu databázu registra. Vychádza zo schémy 0001, referenčných úrovní dôvery a auditnej schémy 0003. Zachováva nastavenie binárneho logovania inštancie. Pri existujúcej databáze nexus inicializáciu zastaví štandardný dávkový klient MariaDB pri prvej chybe. Po prerušení DDL vyžaduje čiastočne vytvorená databáza kontrolu. Pre register a vlastnícke rozhovory je dostupný aj režim MariaDB.

Na Ubuntu Server 24.04 x86-64 spustí `sh install.sh --check` kontrolu predpokladov lokálnej ukážky bez inštalácie. `sh install.sh --rollback` aktivuje predchádzajúce vydanie s rovnakou schémou; zmena sa uplatní pri ďalšom spustení konzoly. Inštalácia aj návrat sú serializované a skúšajú kandidáta na dočasnej databáze. Manifest zatiaľ overuje integritu, podpis vydavateľa je otvorený.


## Lokálny pracovný priestor vlastníka v MariaDB

Tento režim používa existujúci register projektov a zakladá samostatné vlákno pre každý nový projekt. Predpoklady pre Ubuntu sú lokálna MariaDB 10.11, klient mariadb, balík python3-pymysql dostupný používanému Pythonu a vyhradený neprivilégovaný systémový účet služby s vlastným domovským priečinkom. Prihlásenie k DB využíva Unix socket a zhodu identity procesu. Pre test zvoľ samostatnú prázdnu inštanciu. Zdieľaný účet typu nobody patrí iba do izolovanej skúšky.

1. Z rozbaleného vydania spustí správca lokálnej databázy `sh install.sh --init-owner-db /run/mysqld/mysqld.sock nexus_console`. Systémový účet nexus_console musí existovať. Skript založí schému, rolu a rovnomenný databázový účet. Existujúca schéma alebo kolízia účtu zastaví inicializáciu. Pri zlyhaní počas DDL treba skontrolovať čiastočne vytvorenú inštanciu.
2. Pod vyhradeným systémovým účtom spusti `sh install.sh` a potom `~/.local/bin/redimo-nexus --mariadb-socket /run/mysqld/mysqld.sock`. V prehliadači otvor prvý rozhovor alebo v Projektoch založ projekt a zapíš správu v jeho vlákne. Pri výpadku DB rozhranie ohlási nedostupnosť.
3. Na jednorazovej skúšobnej inštancii spusti pod tým istým účtom `python3 test-owner-http.py /run/mysqld/mysqld.sock`. Test vytvorí vlastný projekt a správu, overí opakovanie požiadavky, konflikt aj reštart.

Účet služby číta pohľady rozhovorov, vykonáva dve uložené procedúry a má vymedzený prístup k poskytovateľom a pokusom o odovzdanie prvého zadania. Profil je určený pre jediného lokálneho vlastníka. Prihlasovanie viacerých ľudí a projektové ACL zostávajú samostatnými etapami. Pripojenie poskytovateľov je dostupné vo vlastníckej konzole spustenej s párovaním cez SSH. SQLite ukážka zostáva dostupná bez parametra --mariadb-socket.

## Kanál aktualizácií jadra

Tento interný základ má pracovnú verziu `0.0.0`. Správca verejného vydania pred zabalením pridelí rastúcu stabilnú verziu `X.Y.Z` v súbore `VERSION`. Do inventára balíka zaradí aj `updates.json` s jediným poľom `feed_url` obsahujúcim konečnú HTTPS adresu súboru s oznámením na serveri vydavateľa a `publisher-ed25519.pem` s verejným kľúčom Ed25519 vo formáte PEM SubjectPublicKeyInfo. Autoritu tohto kľúča určuje dôveryhodná prvotná distribúcia inštalátora. Pri zmene kľúča správca overí nový odtlačok samostatne. Pri inštalácii na Ubuntu sa konfigurácia kanála použije automaticky.

1. Z hotového ZIP priprav presné bajty oznámenia príkazom `python3 -B publish-release.py prepare nexus.zip payload.json`. Nástroj skontroluje inventár a odtlačky, pridelí dobu platnosti 14 dní a zahrnie odtlačok súboru `SHA256SUMS`. Výstupný súbor musí byť nový.
2. Schválený podpisovač vydavateľa podpíše presný obsah `payload.json` pomocou Ed25519 v trezore. Jeho výstupom je surový 64-bajtový podpis `payload.sig`. Podpisovací súkromný kľúč ostáva iba v trezore.
3. Spusti `python3 -B publish-release.py envelope nexus.zip stable.json --payload payload.json --signature payload.sig`. Nástroj opäť overí archív a podpis rovnakým overovačom, aký dostane inštalácia. Až po schválení vydania zverejni hotový súbor atómovou výmenou na nakonfigurovanej HTTPS adrese. Pred uplynutím platnosti sa dá podpis obnoviť pre rovnaké bajty vydania. Zmenenému balíku prideľ nové číslo verzie.

Služba `redimo-nexus-update` číta podpísané oznámenie a zapisuje výsledok do miestnej MariaDB. Samotné aktualizovanie inštalácie prechádza samostatnou bránou zmien a plánom obnovy.

Čistá inštalácia vykoná aj jednotku 0026, ktorá zabráni prevzatiu adresovanej správy pracovníkom s oprávnením iba na vlákno. Aktualizácia staršej inštalácie bez tejto jednotky vyžaduje samostatne schválený postup so zastavením pôvodných zapisovateľov. Toto vydanie taký prechod odmietne pred zmenou evidencie alebo dát.
