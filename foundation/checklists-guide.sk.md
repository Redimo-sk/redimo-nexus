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

Povolené stavy sú `pending`, `in_progress`, `done`, `blocked` a `skipped`. Pre celý projekt vyberte `--scope project` a jeho rozhovor. Pre hlavný systémový zoznam vyberte `--scope system`. Nová inštalácia uloží identitu prvého koordinačného rozhovoru pri založení. Pri aktualizácii staršej inštalácie správca prvým systémovým importom výslovne určí vlastný neprojektový rozhovor. Systém odmietne pokus zmeniť už uloženú väzbu na iné vlákno.

## Import z existujúceho M1

Z oprávneného rozhrania M1 uložte výstup všetkých strán `GET /checklists/{key}/items` v poradí kurzora. V zozname `GET /projects/{id}/checklists` vyhľadajte ten istý checklist a spočítajte `items_by_state`. Zadajte skutočný celkový počet položiek a cieľový projektový rozhovor. Príklad pre dve stránky so 17 položkami:

```sh
sudo /usr/bin/python3 -B import-checklist.py --thread 12 --scope project --m1-item-count 17 strana1.json strana2.json
```

Import preberá kľúč, názov, poradie a stav položiek. Overí projektový kľúč a počet položiek. Zoznam uloží v jednej transakcii. Zhodné opakovanie potvrdí ako `unchanged`. Ak sa pod rovnakým kľúčom obsah líši, správca dostane odmietnutie. Ide o jednorazový miestny import. Živú synchronizáciu a editovanie stavov tento postup neposkytuje.
