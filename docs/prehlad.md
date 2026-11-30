<!--
SPDX-License-Identifier: AGPL-3.0-only
Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-->

# Prehľad

Pridaj `prehlad` do zoznamu `modules` v konfigurácii jadra aj konzoly. Modul ponúka hlavný prehľad, čakajúce rozhodnutia a schválenia, termíny do 48 hodín vrátane termínov po splatnosti a otvorené incidenty a nezhody. Počty pre hlavičku poskytuje `GET /api/v1/prehlad/counts`. Trasy `GET /api/v1/prehlad/waiting`, `/api/v1/prehlad/deadlines` a `/api/v1/prehlad/incidents` vracajú merané položky, celkový meraný počet a prípadný `page.next_cursor`. Všetky trasy vyžadujú rolu D1.

## Zdroje termínov a incidentov

Neutrálne mapovanie je v `deploy/templates/prehlad.example.json`. Jeho časti `modules` a `module_config.prehlad` vlož do existujúcej konfigurácie. Sekcie `deadlines` a `incidents` sa konfigurujú nezávisle.

| Kľúč sekcie | Význam |
| --- | --- |
| `adapter` | `sql` číta schválený SQL pohľad, `synthetic` používa testovacie údaje a `waiting` označuje chýbajúci zdroj. Vynechaná sekcia má stav `waiting`. |
| `table` | Názov zdrojového pohľadu, prípadne v tvare `schema.table`. |
| `columns` | Mapuje `kind`, `status`, `target`, `measured_at` a pri termínoch aj `due_at` na stĺpce pohľadu. Dátumy s časom musia byť v UTC. `target` je jednoznačná hash trasa s nepriehľadným číselným alebo UUID identifikátorom záznamu. |
| `open_statuses` | Hodnoty stavov, ktoré zdroj považuje za otvorené. |
| `route_prefixes` | Povolené cieľové pohľady v tvare `#/modul/pohlad`. |
| `verification.table`, `verification.measured_at` | Pohľad a stĺpec s časom úspešného overenia úplnosti zdroja. Použije sa najnovšie zaznamenané overenie vrátane zdroja s overeným prázdnym zoznamom. |

Zdrojové pohľady sprístupnia iba kódy, časy a bezpečné odkazy. Kategórie sú `deadline`, `incident` a `nonconformity`. Neznáme kategórie sa zobrazia ako „iný údaj“. Ak má zdrojový kód tvar `kind_` a najviac šesť číslic, konzola ho použije v atribúte `title`. Chýbajúci odkaz, stav alebo čas potrebný na zaradenie položky spôsobí, že sekcia oznámi neúplné údaje. Počet nesie najstarší čas z overenia zdroja a položiek, z ktorých vznikol. Interval čerstvosti je `freshness_s.live` z konfigurácie jadra.

## Čaká na teba

Prehľad zistí zapnuté moduly z registra jadra. Modul môže pridať balíkový hook `waiting_items(ctx)`, ktorý pre aktuálneho používateľa naživo a iba na čítanie vráti slovník s `items` a `measured_at`. `items` je zoznam aktuálne čakajúcich položiek, prázdny zoznam pri overenej absencii alebo `None` pri nedostupnom čítaní. Pri úspešnom čítaní je `measured_at` čas overenia úplnosti v UTC typu `datetime`.

Položka má `kind` (`decision` alebo `approval`), `measured_at` typu `datetime` v UTC a jedinečný `target` vo formáte `#/modul/pohlad/id`. Identifikátor nesie iba odkaz na záznam. Hook zodpovedá za výber položiek používateľa a sprístupní iba polia z tejto zmluvy. Ak niektorý zapnutý modul hook ešte nemá alebo sa zdroj nepodarí načítať, Prehľad ukáže dostupné výsledky aj pokrytie. Celkový počet vtedy ostane neznámy.

V konzole sú pohľady dostupné na `#/prehlad/dashboard`, `#/prehlad/waiting`, `#/prehlad/deadlines` a `#/prehlad/incidents`. Otvorenie detailu v inom module vyžaduje, aby konzola spracovala cieľovú hash trasu a príslušný modul otvoril záznam podľa identifikátora.
