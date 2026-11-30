<!--
SPDX-License-Identifier: AGPL-3.0-only
Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-->
# Pamäť a znalosti

Pridaj `znalosti` do zoznamu `modules` v konfigurácii jadra aj konzoly. Konzola zobrazí pohľad
Pamäť a znalosti s vyhľadávaním, detailom záznamu a prehľadom podľa štítkov a dátumu.
Všetky trasy prijímajú iba GET s rolou D1. Pre úspešné čítania je vypnutý databázový audit trás.

| Trasa | Výsledok |
| --- | --- |
| `/api/v1/znalosti/records` | Vyhľadávanie `q` (QTEXT, najviac 80 znakov) v nadpise a obsahu. Voliteľné filtre `tag`, `from`, `to`. Poradie od najvyššieho ID, najviac 50 výsledkov na stranu. Ďalšia strana preberá `page.next_cursor` ako `cursor` spolu s pôvodnými filtrami. |
| `/api/v1/znalosti/records/{id}` | Nadpis, štítky, dátum, kód agenta a maskovaný obsah schváleného záznamu. |
| `/api/v1/znalosti/overview` | Počty záznamov za štítok a za deň, najviac 50 skupín každého typu. Pri obmedzení rozsahu sa zobrazí oznam a prehľad možno zúžiť filtrami `tag`, `from`, `to`. |

Dátum je kalendárny deň vo formáte `YYYY-MM-DD`. Hranice filtra sa započítavajú. Prehľad po
filtrovaní štítkom zahŕňa aj ostatné štítky príslušných záznamov. Štítky sú zoradené podľa kódu
a dni od najnovšieho. Záznam bez dátumu sa nezapočíta do skupiny za deň.

## Konfigurácia zdroja

Príklad je v [deploy/templates/znalosti.core.example.json](../../deploy/templates/znalosti.core.example.json).
Názvy zdrojových tabuliek a stĺpcov sú súčasťou `module_config.znalosti`.

| Kľúč | Význam |
| --- | --- |
| `adapter` | `database` číta živý zdroj, `synthetic` používa vymyslené záznamy, `waiting` oznamuje chýbajúci zdroj. Predvolený je `waiting`. |
| `schema` | Voliteľná schéma oboch tabuliek. Inak sa použije databáza pripojenia jadra. |
| `records_table` | Zdrojová tabuľka so schválenými záznamami. |
| `tags_table` | Vzťah schválený záznam – štítok. Podporuje aj schválený živý pohľad. |
| `columns` | Mapa `id`, `title`, `content`, `date`, `author`, `verified_at`. |
| `tag_columns` | Mapa `record_id`, `tag`. |

Zdroje spravuje vlastník pamäte. Účet jadra potrebuje SELECT iba na schválenú projekciu.
Vlastník dodá nadpis a obsah po odstránení osobných údajov, interných odkazov a tajomstiev,
plus schválené nesúkromné kódy agenta a štítkov. Ochranné maskovanie v module zachytáva ešte
rozpoznateľné zvyšky. Modul číta iba uvedené stĺpce a vyhľadáva iba v schválenom nadpise a obsahu.

MariaDB adaptér používa natívny `MATCH … AGAINST`. Tabuľka záznamov vyžaduje spoločný index
`FULLTEXT` nad mapovanými stĺpcami `title` a `content` v tomto poradí. Číselné `id` je
jedinečné a kladné (najviac 18 číslic), `date` je `DATE` a `verified_at` UTC čas overenia
záznamu v `DATETIME` alebo `TIMESTAMP`. Vzťah štítkov vyžaduje jedinečnú dvojicu
(`record_id`, `tag`) a index s `tag` na prvom mieste pre filtrovanie. Kódy sú malými
písmenami ASCII s číslicami, podčiarkovníkom alebo spojovníkom, začínajú písmenom a majú
najviac 64 znakov. Vzťah štítkov používa porovnanie kódov citlivé na veľkosť písmen.

Overenie jednotlivých polí vychádza z `verified_at`. Pri chýbajúcom čase overenia sa hodnota
potlačí s dôvodom. Počty skupín majú čas živého prečítania. Pri `waiting` má hľadanie
`meta.znalosti.records.value: null` s dôvodom `no_source` a prehľad má rovnaký dôvod
pri všetkých skupinách. Zapojenie zdroja nevyžaduje migráciu databázy Nexus.

## Hľadanie podľa významu

Zdroj najprv musí sprístupniť schválené vektorové reprezentácie odvodené z rovnakého bezpečného
textu a čítacie rozhranie na zoradenie podľa podobnosti. Až potom sa dá doplniť voliteľné
vyhľadávanie s overeným pôvodom a aktuálnosťou výsledku.
