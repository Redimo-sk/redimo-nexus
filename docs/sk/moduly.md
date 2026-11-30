# Moduly

*English: [../modules.md](../modules.md)*

Modul pridáva do REDIMO Nexus jednu oblasť (napríklad e-shop) bez zmeny jadra a konzoly. Má dve
polovice. Obe sú voliteľné a v M1 obe len na čítanie:

| Polovica | Kde je | Čo pridáva |
|---|---|---|
| modul jadra | `core/modules/<meno>.py` | trasy GET pod `/api/v1/<meno-s-pomlckami>/` |
| modul konzoly | `console/modules/<meno>/` | pohľady v ľavom stĺpci, texty SK/CS/EN, vlastný skript a štýl |

Modul sa zapne menom v konfigurácii: `"modules": ["<meno>"]` v `core.json` aj v `console.json`.
Meno spĺňa `^[a-z][a-z0-9_]{1,31}$`. V adresách sa podčiarkovníky menia na pomlčky
(`demo_shop` → `/api/v1/demo-shop/…`). Modul, ktorý poruší pravidlo, zastaví štart služby
s jasnou správou. Nič sa nenačíta len napoly.

## Modul jadra

Modul jadra je jeden súbor `core/modules/<meno>.py` alebo balík `core/modules/<meno>/__init__.py`
(relatívne importy v balíku fungujú). Jeho sekcia konfigurácie je `"module_config": {"<meno>": {...}}`
v `core.json` a modul ju číta ako `api.config`. Voliteľné háčiky: `validate_config(sekcia)` vráti
zoznam problémov (každý zastaví štart), `start(app)` sa spustí raz, keď má služba spojenia do
databázy. `api.core` je samotné jadro pre moduly, ktorým nestačia uvedené pomôcky.

Príklad kódu je v [../modules.md](../modules.md#core-module). Zavádzač (`load_modules`
v `core/nexus_core.py`) overí:

- `routes(api)` vráti zoznam `api.Route(name, template, fn, summary, params=None, listing=False,
  auth="d1", etag=True, audit=True)`;
- každé `name` začína `<meno>.` a každá `template` je `/<meno-s-pomlckami>` alebo pod ňou;
- `auth` ostáva `"d1"`: každá trasa modulu potrebuje platný token s rolou D1;
- meno ani šablóna, ktorá už existuje, neprejde;
- parametre cesty sú len `{id}`, `{key}` a `{task_id}`, parametre dotazu sa deklarujú v `params`
  rovnako ako v jadre;
- `obj_arg="id"` určí parameter cesty, ktorý sa zapíše do auditu ako objekt, a `sensitive=True`
  označí v audite čítanie citlivých údajov.

`api` ponúka `Route`, `ApiError(status, code, detail)`, `state(value, measured_at, source,
interval_s, now, reason=None)`, `freshness`, `iso`, `num`, `money`, `flag`, `mask`, `utcnow`,
`ACTIVE`, `QTEXT` a `API_VERSION`. Obsluha dostane rovnaký `ctx` ako trasy jadra:

- `ctx.db.all(sql, args)` a `ctx.db.one(sql, args)`, len parametrizované SQL;
- `ctx.params` (overené parametre dotazu), `ctx.args` (parametre cesty);
- `ctx.now` (UTC) a `ctx.interval(druh)`, teda interval čerstvosti: `live`, `register`,
  `seat_limit`, `device_seen`, `app_client`, `payment`, `legacy_hub`;
- `ctx.who` a `ctx.request_id`.

Vráti dáta JSON. Jadro ich zabalí do obálky `{data, page, meta}`, pridá ETag a zapíše audit.

Každá stavová hodnota ide cez `api.state()`. Hodnota bez času merania a zdroja nie je dovolená.
Chýbajúca hodnota je `null` s dôvodom (`reason`), nikdy odhad. Voľný text, v ktorom môžu byť
kontakty, ide cez `api.mask()`.

Tabuľky modulu sú v databáze `nexus`. Migrácia ide do `db/migrations/` s ďalším voľným číslom
a s vlastnými riadkami skúšky schémy. Účet jadra na ne potrebuje len `SELECT`.

`nexus_core.py --openapi --module <meno>` vypíše popis aj s modulom. Pole
`info.x-nexus-modules` uvádza načítané moduly.

## Modul konzoly

Štruktúra priečinka, `module.json` a príklad skriptu sú v [../modules.md](../modules.md#console-module).
Pri štarte sa overí (`Assets._load_module` v `console/nexus_console.py`):

- `id` sa rovná menu priečinka, skripty a štýly sú v `static/`;
- voliteľné pole `section` zaradí pohľady pod Prehľad (`prehlad`), Nexus (`nexus`),
  Obchod (`obchod`) alebo E-maily (`email`). Predvolená časť je Nexus. Kvôli
  kompatibilite konzola zaradí moduly `prehlad` a `email` bez tohto poľa pod Prehľad
  a E-maily a moduly `obchod` a `sales` pod Obchod.
  Časť je v hlavičke, ak ju poskytuje zapnutý modul. Nexus je dostupný vždy a ľavý
  stĺpec zobrazuje pohľady zvolenej časti;
- každý kľúč katalógu začína `<meno>.`, žiadny kľúč nekoliduje s konzolou ani iným modulom
  a tri katalógy majú rovnaké kľúče (inak konzola nenaštartuje);
- `api_prefixes` sú pod `/api/v1/<meno-s-pomlckami>`.

Voliteľné kľúče `links.home_url`, `links.account_url` a `links.admin_url` v `console.json`
odkazujú na zónu, účet a správu v Redimo ID. Každá adresa je HTTPS URL bez prihlasovacích
údajov a má najviac 300 znakov. Ak adresa chýba, jej odkaz sa nezobrazí.
Ak overený profil Redimo ID poskytne podporovanú hodnotu `locale` z OpenID Connect,
konzola ju použije ako jazyk prihláseného používateľa.

Skript sa po načítaní zaregistruje cez `window.NexusConsole.register({id, views: {<pohľad>: {render(box, ctx)}}})`.
`ctx` dáva:

| Člen | Na čo |
|---|---|
| `api(cesta)` | GET `/api/v1` + cesta, vráti `{data, page, meta, etag}`; pri chybe vyhodí výnimku (401 ukáže pás prihlásenia, 503 pás nedostupného jadra) |
| `apiAll(cesta, max)` | prejde `page.next_cursor` najviac `max` strán |
| `t(kľúč, premenné)`, `has(kľúč)` | texty zo zlúčeného katalógu v jazyku používateľa |
| `fmt.time`, `fmt.date`, `fmt.pct`, `fmt.money`, `fmt.num` | formát podľa jazyka, časové pásmo Europe/Bratislava |
| `h(tag, atribúty, ...deti)` | stavia uzly DOM; text ide ako text, nikdy ako HTML |
| `ui.glyph(úroveň, slovo)` | stav tvarom a slovom: `ok`, `warn`, `crit`, `unknown`, `sleep`, `manual` |
| `ui.measured(stav, render)`, `ui.sourceLine(čas, zdroj, čerstvosť)` | hodnota s časom a zdrojom; staršia ako 24 h ukáže „neoverené, údaj z …“ |
| `ui.facts`, `ui.bar`, `ui.empty`, `ui.timeEl`, `ui.codeEl`, `ui.tabs` | stavebné prvky konzoly, aby modul vyzeral ako zvyšok |
| `openNode(id)` | otvorí uzol stromu organizácie v strednom stĺpci |
| `locale()`, `announce(text)` | aktuálny jazyk; správa pre čítačky obrazovky |

Pravidlá pre časť v prehliadači:

- žiadne `innerHTML`, `eval` ani vložený skript či štýl, len požiadavky GET;
- texty len z katalógu, stav nikdy len farbou;
- dotykové ciele aspoň 44 px, všetko sa dá ovládať aj klávesnicou;
- farby len z tokenov témy (`--rd-*`, v `console/static/console.css` mapované na `--nx-*`), aby
  tri vzhľady zachovali kontrast.

## Témy a jazyky

- Téma je `console/static/theme/<meno>/theme.json` so `styles`, `head_scripts`, `scripts`
  a `fragments` (`brand`, `theme_toggle`). Téma `redimo` je pripnutá kópia produkčného
  dizajnmanuálu (`tools/pin_design.py`, manifest so sha256 každého súboru; `--verify` dokáže,
  že sa nezmenila). Modul nikdy neprináša vlastnú tému.
- Jazyky konzoly sú v `locales` (predvolene `sk`, `cs`, `en`). Modul musí mať katalóg pre každý.

## Skúšky, ktoré modul prinesie

- jednotkovú skúšku jadra v štýle `core/tests/test_modules.py` (trasy sa načítajú, predpona,
  D1, v popise OpenAPI len GET) a riadky skúšky schémy pre svoje tabuľky;
- kontrolu konzoly: konzola so zapnutým modulom naštartuje (`nexus_console.py --check`),
  kľúče katalógu použité v skripte existujú a skript prejde `node --check`;
- `tools/check_public.py` ostane zelený: v module nie sú súkromné adresy, mená, kľúče ani e-maily.
