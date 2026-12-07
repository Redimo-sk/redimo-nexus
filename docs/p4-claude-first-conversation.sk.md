# P4: osobná odpoveď Claudea v prvom rozhovore

Posúdená revízia je `8bb16685d1353b2ee92559dbb8fe8696d1ee4fe6`. Tento návrh nemení balík ani oprávnenia.

## Čo používateľ urobí

V prvom rozhovore vlastník uloží novú textovú správu a výslovne vyberie svojho manažéra Claude. Ak jeho existujúca pracovná relácia má jednu platnú väzbu na tento rozhovor a úlohu a dôveryhodný vydavateľ DLP vyhodnotil presné znenie, pri správe uvidí prenášaný text a osobne potvrdí dané pridelenie. Výber projektu, zadávanie jeho cesty a opisovanie identifikátorov sú zbytočné. Ak chýba platná pracovná relácia, oprávnenie alebo posúdenie, správa zostane uložená lokálne. Podmienka sa vyhodnotí pre každý výslovne vybraný účet samostatne.

## Využiteľné časti

* Osobný spúšťač Claude Code a lokálny štandardný vstup/výstup MCP už overujú účet, používateľa OS, vybranú metódu predplatného, generáciu a epochu. Vlastník pracuje v oficiálnej aplikácii. Vstup do nej sám nevytvára potvrdenku k správe.
* Vydanie podporuje prvý rozhovor bez viditeľného projektu pre pevný verejný podklad prostredníctvom oprávnenia `manager_first_pickup_lease`. `agent_public_pickup` zapíše prevzatie a `agent_reply_public` viaže výsledok na rovnaký task a skutočného čitateľa. Pri obnove stránky vlastník dostane uloženú odpoveď.
* `tools/pending-migrations/ceo-text-dlp.sql` a jeho existujúci kontrakt pri `/manager-message` riešia vlastný text pre jeden presný Claude účet. Overujú prvý rozhovor, osobné schválenie, rozhodnutie oprávneného vydavateľa, čas a rozsah. Zvyšní adresáti týmto úkonom nič nezískajú. Jednotka je v posudzovanom strome mimo inštalačného registra.
* Vetva s úpravou `dc649c4` rieši bežné párové správy pre Codex. Pre Claude z nej nevyplýva žiadna autorizácia.

## Najmenšia zmena

1. Posúdiť a zaregistrovať existujúcu V3 jednotku v bežnom migračnom poradí. Inštalácia nezaeviduje vydavateľa, člena projektu ani osobné schválenie. Server smie vybrať iba jedno už oprávnené pridelenie na presný účet. Ak existuje viac oprávnených kontextov pre tú istú správu alebo sa väzba zmení, správa ostane lokálna až do jednoznačného schválenia.
2. V pôvodnej transakcii `agent_pickup_ceo_text` zapísať jedinečnú potvrdenku pre konkrétny task, message/thread, agent, lease, connection, account generation, assignment attempt, scope epoch a digest schválenia. Text a poverenia sa v potvrdenke neopakujú. Doručiť iba schválený bezpečný výstup. Zachovať doterajšie odmietnutie opakovaného vydania po prerušení.
3. Doplniť úzko zamerané MCP `reply_ceo(task_id,reply)` s lokálnou operáciou pod tou istou stále oprávnenou pracovnou reláciou. V transakcii zamknúť lease a potvrdenku, overiť aktuálny účet, generáciu, členstvo, task a odvolanie oprávnenia. Projekciu pred prevzatím nemožno použiť bez úpravy, pretože filtruje `collected_at IS NULL`. Výsledok musí skončiť výlučne pri pôvodnej správe. Pri opakovaní rovnakého textu vrátiť pôvodnú potvrdenku, pri inom texte konflikt. Po zmene relácie opätovný zápis odmietnuť.
4. Existujúci `team_targets` pri čítaní vlastníkovi vráti `ceo_approved`, `ceo_picked_up` alebo `answered` s textom. Historický výsledok sprístupniť cez viditeľnú vlastníkovu správu aj po skončení pracovnej relácie. Nikdy automaticky neposielať odpoveď ďalšiemu poskytovateľovi.
5. Preveriť odvodené piny pre zmenený `nexus_mcp.py` a hodnotenie vydania podľa jeho skutočného obsahu. SQL zmena je aditívna, bez prepisu existujúcej histórie. Nasadenie rozhodne integrátor samostatne.

## Akceptácia

Čistá a aktualizovaná MariaDB, osobné syntetické identity, lokálny stdio MCP. Jeden aj traja výslovní adresáti. Chýbajúci alebo nejednoznačný grant, expirovaná politika, nesprávny účet, príloha, zmiešaný obsah, súbeh a zmena generácie musia skončiť bez vývozu. Jeden úspešný podpis rozhodnutia má vydať presne jeden schválený text a sprístupniť jednu idempotentnú odpoveď pri tej istej správe po opätovnom otvorení. Nová neautorizovaná inštalácia ukáže konkrétny chýbajúci predpoklad.
