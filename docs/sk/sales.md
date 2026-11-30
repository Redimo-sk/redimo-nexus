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
- **Nič sa neukladá.** Každé volanie číta zo zdroja. Pri výstupe záznamov sa zakryjú citlivé údaje: zakázané kľúče (kontakty, čísla účtov, sieťové adresy, telá
  správ, surové dáta, tajomstvá) sa zahodia, kľúč, ktorý nie je obyčajný identifikátor, sa zahodí (nikdy sa nemaskuje a neponechá), každý text sa
  najprv zamaskuje (IPv4, IPv6, masky jadra) a až potom skráti, veľkosť odpovede je ohraničená a riadok si ponechá len kľúče svojej zmluvy
  (`shapes.py`) so skalárnymi hodnotami. Agregát má pevný tvar s počtami, dátumami a kódmi.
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

## Agregát pre Obchod › Prehľad

`GET /api/v1/sales/dashboard` vyžaduje rolu D1. Jediný voliteľný parameter `branch` prijíma jeden kód z konfigurácie. Bez parametra
sa zahrnú všetky nakonfigurované vetvy. Neznámy kód, prázdna hodnota, zoznam oddelený čiarkami alebo opakovaný parameter vrátia
400 `invalid_request`. Odpoveď obsahuje agregované počty a dátumy.

| Kľúč v `data` | Hodnota |
|---|---|
| `status` | Najhorší stav bloku v poradí `waiting` > `partial` > `ok`. |
| `as_of` | Najstarší neprázdny `as_of` blokov v UTC alebo `null`. |
| `branch` | Kód vybranej vetvy alebo `all` pri vynechaní parametra. |
| `blocks` | Presne päť blokov z tabuľky nižšie. Každý má vlastné `status` a `as_of`. |
| `alerts` | Pole objektov s kľúčmi `code`, `severity` a kladným celočíselným `count`. Každý kód sa objaví najviac raz. |

| Blok | Kľúče okrem `status` a `as_of` |
|---|---|
| `pipeline` | `total`, `by_state` (new, qualified, drafted, pitched, negotiation, won, lost, stale), `stale_30d`. |
| `offers` | `total`, `by_state` (draft, in_review, approved, sent, viewed, accepted, declined, expired, withdrawn), `expiring_7d`, `sent_unseen_5d`. |
| `orders` | `total`, `by_state` (pending, confirmed, paid, fulfilled, refunded, expired, cancelled, superseded), `stalled_14d`. |
| `contracts` | `active`, `expiring_30d`, `expiring_60d`, `expiring_90d`. |
| `price_lists` | `count`, `last_change` (`YYYY-MM-DD` alebo `null`). |

Dostupnosť sa zisťuje volaním `stats` existujúceho poskytovateľa. Počty vychádzajú najviac z piatich strán zoznamu na blok.
Použije sa predvolená veľkosť strany obmedzená stropom poskytovateľa. Výber vetiev dostane poskytovateľ a overuje sa aj pri každom
riadku. `by_state` obsahuje všetky známe stavy vrátane nulových počtov. V bloku s `by_state` prispieva riadok s neznámym stavom
len do `total`. Na čítanie platí spoločný 20-sekundový rozpočet na požiadavku a najviac osem súbežných volaní adaptérov.

- `ok` znamená, že živý alebo archívny zdroj odpovedal a zoznam sa prečítal až po koniec.
- `partial` znamená, že počty pokrývajú prečítané riadky. Platí pri ďalšej strane za stropom, nadrozmernej strane, opakovanom
  kurzore alebo ak zdroj ohlási `partial_result`.
- `waiting` označuje chýbajúci, čakajúci alebo nedostupný zdroj a volanie, ktoré sa nezmestilo do rozpočtu. Počty sú nulové a dátumy
  majú hodnotu `null`. Ponuky a objednávky majú tento stav v inštalácii bez pripojených zdrojov.

`as_of` dostupného bloku je najstarší neprázdny `Result.measured_at` zo štatistiky a prečítaných strán. Ak poskytovateľ čas
neudá, hodnota je `null`.

| Kód upozornenia | Závažnosť a počet |
|---|---|
| `opportunities_stale` | `info`, počet starých príležitostí. |
| `offers_expiring_soon` | `warning`, počet ponúk s koncom platnosti do 7 dní. |
| `offers_sent_unseen` | `warning`, počet nezobrazených ponúk odoslaných pred aspoň 5 dňami. |
| `orders_stalled` | `warning`, počet objednávok nevybavených aspoň 14 dní. |
| `contracts_expiring` | `warning`, ak je počet do 30 dní kladný, s týmto počtom. Inak `info` s počtom do 90 dní. |
| `source_waiting` | `info`, počet blokov v stave `waiting`. |
| `source_partial` | `warning`, počet blokov v stave `partial`. |

Upozornenie vznikne pri kladnom počte. Uzavretý zoznam závažností je `info`, `warning`, `critical`. Žiadne súčasné pravidlo
nevracia `critical`.

- `stale_30d` zahŕňa príležitosti v stave `new`, `qualified`, `drafted`, `pitched`, `negotiation` alebo `stale`, ak od
  `updated_at` uplynulo aspoň 30 dní. Pri chýbajúcej hodnote sa použije `discovered_at`. Pravidlo platí aj pre archívne záznamy.
- `expiring_7d` zahŕňa ponuky v stave `sent` alebo `viewed`. `sent_unseen_5d` vyhodnocuje ponuky v stave `sent` podľa `sent_at`.
- `stalled_14d` zahŕňa objednávky v stave `pending`, `confirmed` alebo `paid` podľa veku od `ordered_at`.
- `active` zahŕňa záznamy v stave `signed` alebo `published` bez konca platnosti alebo s dátumom od dneška. Okná konca platnosti
  zahŕňajú deň na hranici okna aj dnešok. Okná zmlúv sa prekrývajú. Vek sa počíta ako uplynutý čas v UTC.
- `last_change` vychádza z najnovšieho dostupného dátumu `valid_from` v zozname cenníkov.

## Adaptér

Adaptér je podtrieda `base.Provider`, ktorá implementuje operácie svojich oblastí (`base.MODULES`), každá vráti `base.Result`. Vyberaj len stĺpce
zmluvy (`shapes.SHAPES`; kľúč mimo nej trasa zahodí), časy vracaj ako `datetime`, `next_pos` odvoď od posledného vráteného riadku (v rovnakom
poradí, v akom filtruješ), `limit` uplatni sám, ohraničuj prácu jednej požiadavky, hľadaj len v zverejnenej projekcii a do metadát nedávaj voľný text.
`shapes.problems(trasa, údaje)` kontroluje odpoveď podľa zmluvy; skúšky každého adaptéra ju majú volať.

## Trasy a skúšky

Trasy sú pod `/api/v1/sales/` (zoznam je v anglickom dokumente), popis rozhrania vypíše `nexus_core.py --openapi --module sales`
(`core/openapi-sales.json`). Stavy zmluvy: `draft`, `sent`, `signed`, `published` (zverejnené podmienky), `expired`, `terminated`, `unknown`. Skúšky: `core/tests/run_sales_test.sh [obraz] [priečinok s pymysql]` (zmluva trás, prístup, stránkovanie a kurzory,
filtre, maskovanie, prehľad, agregát, rozpočet požiadaviek, odmietnuté konfigurácie, logy; jednotkové skúšky, statické kontroly konzoly a dymový test
skriptu stránky `smoke_sales_view.mjs`).
