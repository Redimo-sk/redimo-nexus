# Kontrolné zoznamy v Nexuse

Otvorte príslušný rozhovor. Hlavný koordinačný rozhovor má svoj systémový checklist. Projektový rozhovor môže mať vlastný checklist vlákna aj samostatný spoločný checklist projektu. Pri čistej inštalácii sú zoznamy prázdne. Prístup v prehliadači vyžaduje overenie vlastníka a jeho osobný súhlas.

## Pridanie miestneho zoznamu

Správca najskôr overí obsah a číslo cieľového rozhovoru. Číslo vráti vlastníkovi rozhranie rozhovoru. Z rozbaleného vydania spustí v Ubuntu napríklad tento miestny import. Číslo 12 treba nahradiť skutočným ID.

```sh
sudo /usr/bin/python3 -B import-checklist.py --thread 12 --scope thread zoznam.json
```

Súbor UTF-8 obsahuje napríklad túto jednu položku.

```json
{"key":"skuska","title":"Skúška obnovy","items":[{"id":"overit","title":"Overiť výsledok obnovy","state":"pending"}]}
```

Povolené stavy sú `pending`, `in_progress`, `done`, `blocked` a `skipped`. Pre celý projekt vyberte `--scope project` a jeho rozhovor. Pre hlavný systémový zoznam vyberte `--scope system`. Inštalácia založí projekt REDIMO Nexus a jeho systémové vlákno Koordinácia a natrvalo ich zviaže. Systémový zoznam prijme len toto vlákno. Import do iného rozhovoru, aj do prvého, systém odmietne. Odmietne ho aj inštalácia, ktorá túto väzbu ešte nemá.

## Zmena stavu položky

Správca môže lokálne označiť jednu položku existujúceho zoznamu. Zadajte číslo rozhovoru, rozsah, kľúč zoznamu a položky, stav zobrazený v Nexuse a požadovaný nový stav. Príklad označí položku `overit` za dokončenú.

```sh
sudo /usr/bin/python3 -B import-checklist.py --thread 12 --scope thread --set-state skuska overit pending done
```

Po odpovedi `updated` znovu otvorte checklist. Ak položka už má požadovaný stav, príkaz vráti `unchanged`. Ak sa stav medzitým zmenil na tretí stav, príkaz zmenu odmietne. V takom prípade si najprv skontrolujte aktuálny stav v rozhovore. Rovnaký príkaz funguje pre `system` a `project` pri uvedení príslušného rozhovoru. Porovnáva aktuálny stav položky. Dve zmeny, ktoré ju medzičasom vrátia do pôvodného stavu, týmto porovnaním nemožno rozlíšiť.

## Obnovenie celého miestneho zoznamu

Ak sa zmení názov, stav či poradie alebo pribudne položka, správca overí samostatne schválený úplný export a jeho odtlačok. Na aktualizáciu použije export s rovnakým kľúčom zoznamu a so všetkými doterajšími ID. V príklade nahraďte ID vlákna a kľúč údajmi schváleného cieľa. Pre systémový rozsah musí inštalácia potvrdiť ten istý koordinačný rozhovor v chate aj v paneli checklistov a jeho väzbu na projekt vlastníka.

```sh
sudo /usr/bin/python3 -B import-checklist.py --thread 12 --scope system --fingerprint KLUC_ZOZNAMU
sudo /usr/bin/python3 -B import-checklist.py --thread 12 --scope system --replace-if-sha256 PREDCHADZAJUCI_ODTLACOK uplny-export.json
```

Prvý príkaz vráti 64-miestny odtlačok aktuálne uloženej verzie. Správca overí, že ide o očakávanú východiskovú verziu, a tento odtlačok dosadí do druhého príkazu. Pri systémovom zozname odtlačok zahŕňa aj ID kanonického projektu. Miestny odtlačok sa počíta z kontextu, názvu zoznamu a zo všetkých položiek v poradí vrátane ich ID, názvov a stavov. Pri zastaranom odtlačku treba porovnať novú miestnu verziu s exportom. Automatické prevzatie nového odtlačku by mohlo prepísať medzitým vykonanú úpravu.

Výsledok `updated` znamená, že celá zmena bola uložená v jednej transakcii. Pri zhodnom obsahu a platnom odtlačku príkaz vráti `unchanged`. Ak sa po výpadku stratí potvrdenie, pôvodný bežný import rovnakého súboru vráti `unchanged`, keď už bol obsah uložený. Pri chýbajúcich ID príkaz oznámi ich počet a ponechá pôvodný zoznam. Aktualizované názvy a stavy sa načítajú pri opätovnom otvorení panela alebo pri návrate k vláknu.

## Import z existujúceho M1

Z oprávneného rozhrania M1 uložte výstup všetkých strán `GET /checklists/{key}/items` v poradí kurzora. V zozname `GET /projects/{id}/checklists` vyhľadajte ten istý checklist a spočítajte `items_by_state`. Zadajte skutočný celkový počet položiek a cieľový projektový rozhovor. Príklad pre dve stránky so 17 položkami:

```sh
sudo /usr/bin/python3 -B import-checklist.py --thread 12 --scope project --m1-item-count 17 strana1.json strana2.json
```

Import preberá kľúč, názov, poradie a stav položiek. Overí projektový kľúč a počet položiek. Zoznam uloží v jednej transakcii. Zhodné opakovanie potvrdí ako `unchanged`. Ak sa pod rovnakým kľúčom obsah líši, správca dostane odmietnutie. Ide o jednorazový miestny import. Neskoršie zmeny stavov v miestnom zozname vykoná správca príkazom z predchádzajúcej časti.
