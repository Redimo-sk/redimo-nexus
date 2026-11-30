# Modul `sales` (obchodná agenda, len na čítanie)

*English: [../sales.md](../sales.md)*

`sales` ukazuje obchodnú agendu inštalácie bez toho, aby ukladal jej údaje: **klientov**, **príležitosti**, **ponuky**, **objednávky**, **zmluvy**
a **cenníky so šablónami**. Každý záznam patrí do **vetvy** (portálu inštalácie). Je to modul jadra (`core/modules/sales/`) a modul konzoly
(`console/modules/sales/`, v konzole „Obchod“: prehľad, klienti, príležitosti, ponuky, objednávky a zmluvy, cenníky a šablóny); pozri
[moduly.md](moduly.md).

## Zapnutie

V `core.json`: `"modules": ["sales"]` a sekcia `"module_config": {"sales": {...}}` (príklad je v anglickom dokumente), v `console.json`:
`"modules": ["sales"]`. **Vetvy sú číselník v konfigurácii (kľúč a názov): nová vetva je ďalší riadok v konfigurácii, kód sa nemení.** Názov vetvy: písmená (aj s diakritikou), číslice, medzera a znaky `. , ( ) & / ' -`, najviac 60 znakov, bez dlhých čísel a adries; pri výstupe prejde aj
maskami jadra. Prvá vetva
je predvolená. Každá oblasť (`areas`) pomenúva **adaptér**. Repozitár dodáva `synthetic` (vymyslené údaje v skutočnom tvare všetkých trás) a
`waiting` (oblasť, ktorej zdroj ešte nie je pripojený: prázdne zoznamy s udaným dôvodom, konzola ukáže „čaká na zdroj“). Inštalácia pridáva vlastné
adaptéry v priečinku `core/private/sales/` (mimo tohto repozitára). Chybná sekcia zastaví štart a pomenuje problémy: neznáme kľúče, zlý typ,
zdvojený alebo chybný kľúč vetvy, neznáma oblasť či adaptér aj nastavenia, ktoré adaptér odmietne, sú chyby.

## Pravidlá modulu

- **Len GET, rola D1.** Nič sa tu nezapisuje, neodosiela ani neschvaľuje.
- **Nič sa neukladá.** Každé volanie číta zo zdroja a odpoveď sa pri odchode zakryje: zakázané kľúče (kontakty, čísla účtov, sieťové adresy, telá
  správ, surové dáta, tajomstvá) sa zahodia, kľúč, ktorý nie je obyčajný identifikátor, sa zahodí (nikdy sa nemaskuje a neponechá), každý text sa
  najprv zamaskuje (IPv4, IPv6, masky jadra) a až potom skráti, veľkosť odpovede je ohraničená a riadok si ponechá len kľúče svojej zmluvy
  (`shapes.py`) so skalárnymi hodnotami.
- **Metadáta len z uzavretých zoznamov:** zdroj je názov adaptéra z konfigurácie, dôvod je jeden z `base.REASONS`, chyba adaptéra sa odpovie pevným
  textom (503), do logu ide len trieda chyby. Adaptér, ktorého štatistika prezrela len najnovšie záznamy (zdroj je väčší než jeho strop), dá dôvod
  `partial_result`: prehľad ho prenesie (počet je potom dolná hranica) a konzola ho ukáže pri počte živej oblasti; archívna oblasť si v konzole nechá
  poznámku archívu, dôvod ostáva v prehľade.
- **Zoznamy** majú kľúčové stránkovanie (štandardne 50, najviac 100 riadkov), `ETag` a vlastný rozpočet požiadaviek (429 s `Retry-After`). Kurzor je
  **viazaný na trasu, argument cesty a filtre**, pre ktoré vznikol; iný zoznam alebo iné filtre ho odmietnu (400). Hľadanie (`q`) sa odmietne, ak
  by text zmenili masky (adresa, tajomstvo).
- **Prehľad** (`/sales/overview`) pýta oblasti postupne, oblasť, ktorá zlyhá, ostatné nezastaví; po 20 sekundách sa zvyšok ohlási ako nedostupný. Každé volanie beží vo vlastnom daemon vlákne a naraz ich beží najviac 8; ďalšie sa nespustí a oblasť dostane dôvod `time_budget`.
  Počty podľa stavu a vetvy sú z uzavretých zoznamov (ostatné pod `other`).
- **Audit:** čítanie detailu zapíše objekt a značku `sensitive`; hodnoty z odpovedí sa do auditu nikdy nezapisujú.

## Stavy oblasti

`live` (zdroj odpovedá), `waiting` (zdroj ešte nie je), `archive` (zdroj sa už nezbiera, ale čo zozbieral, sa číta), `unavailable`, `unsupported`,
`unconfigured`. Adaptér ohlási stav vo `stats`: `{"state": "archive", "stopped_at": "RRRR-MM-DD", ...}`. Prehľad prevezme `stopped_at` len ak je to
skutočný dátum v tomto tvare, inak `null`; dátum poznámky konzola berie len z tohto poľa. Adaptér môže pridať aj `"stop_reason"` z uzavretého zoznamu `base.STOP_REASONS` (`ceo_decision`, `source_stopped`); prehľad prenesie len hodnotu zo zoznamu
(inak `null`) a `stop_reason` určuje, či poznámka spomenie rozhodnutie CEO: len `ceo_decision` ho spomenie, inak je to všeobecná poznámka s dátumom. Živá oblasť bez aktivity viac ako 30 dní sa v konzole označí
upozornením, archív nikdy.

## Adaptér

Adaptér je podtrieda `base.Provider`, ktorá implementuje operácie svojich oblastí (`base.MODULES`), každá vráti `base.Result`. Vyberaj len stĺpce
zmluvy (`shapes.SHAPES`; kľúč mimo nej trasa zahodí), časy vracaj ako `datetime`, `next_pos` odvoď od posledného vráteného riadku (v rovnakom
poradí, v akom filtruješ), `limit` uplatni sám, ohraničuj prácu jednej požiadavky, hľadaj len v zverejnenej projekcii a do metadát nedávaj voľný text.
`shapes.problems(trasa, údaje)` kontroluje odpoveď podľa zmluvy; skúšky každého adaptéra ju majú volať.

## Trasy a skúšky

Trasy sú pod `/api/v1/sales/` (zoznam je v anglickom dokumente), popis rozhrania vypíše `nexus_core.py --openapi --module sales`
(`core/openapi-sales.json`). Stavy zmluvy: `draft`, `sent`, `signed`, `published` (zverejnené podmienky), `expired`, `terminated`, `unknown`. Skúšky: `core/tests/run_sales_test.sh [obraz] [priečinok s pymysql]` (zmluva trás, prístup, stránkovanie a kurzory,
filtre, maskovanie, prehľad, rozpočet požiadaviek, odmietnuté konfigurácie, logy; jednotkové skúšky, statické kontroly konzoly a dymový test
skriptu stránky `smoke_sales_view.mjs`).
