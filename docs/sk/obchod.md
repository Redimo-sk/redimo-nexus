# Modul `obchod` (obchodné oblasti, len na čítanie)

*English: [../obchod.md](../obchod.md)*

`obchod` ukazuje päť obchodných oblastí inštalácie bez toho, aby ukladal ich údaje: **ekonomiku**, **platby služieb**, **faktúry**,
**projekty klientov** a **e-maily** (fronta, história, schválenia, odosielatelia, cesty, pravidlá). Je to modul jadra
(`core/modules/obchod/`) a modul konzoly (`console/modules/obchod/`); pozri [moduly.md](moduly.md).

## Zapnutie

V `core.json`: `"modules": ["obchod"]` a sekcia `"module_config": {"obchod": {...}}` (príklad je v anglickom dokumente), v `console.json`:
`"modules": ["obchod"]`. Každá oblasť (`areas`) pomenúva **adaptér**. Tento repozitár dodáva adaptér `synthetic` s vymyslenými údajmi, takže
konzolu možno vyvíjať a skúšať bez skutočného zdroja. Inštalácia pridáva vlastné adaptéry v priečinku `core/private/` (mimo tohto
repozitára). Chybná sekcia zastaví štart a pomenuje prvý problém.

## Pravidlá modulu

- **Len GET, rola D1.** Nič sa tu nezapisuje; zmeny ekonomiky, faktúr a pravidiel pošty sa tu nikdy nerobia.
- **Nič sa neukladá.** Každé volanie číta zo zdroja a odpoveď sa pri odchode zakryje: telá správ, príjemcovia, čísla účtov, IP adresy, daňové
  čísla, cesty k súborom a tajomstvá sa zahodia, každý text prejde maskami jadra, dlhé texty sa skrátia.
- **Zoznamy** majú kľúčové stránkovanie (štandardne 50, najviac 100 riadkov), `ETag` a vlastný rozpočet požiadaviek (429 s `Retry-After`).
- **Audit:** čítanie detailu zapíše objekt a značku `sensitive`; hodnoty z odpovedí sa do auditu nikdy nezapisujú.
- **Zmluva:** `core/modules/obchod/shapes.py` určuje kľúče každej trasy; testy každého adaptéra ju kontrolujú.

Trasy sú pod `/api/v1/obchod/` (zoznam je v anglickom dokumente), popis rozhrania vypíše `nexus_core.py --openapi --module obchod`.
Skúšky: `core/tests/run_obchod_test.sh`.
