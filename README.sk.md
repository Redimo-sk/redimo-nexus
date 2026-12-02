# REDIMO Nexus

*English: [README.md](README.md)*

REDIMO Nexus je riadiaci systém malej firmy, ktorá pracuje s mnohými agentmi AI. Má jeden
register osôb, agentov, miest, predplatných, zariadení, projektov a skillov, nad ním jedno
rozhranie jadra len na čítanie a jednu webovú konzolu. V konzole majiteľ do troch klikov
vidí limity, platby, zariadenia aj projekty, na počítači aj na telefóne.

**Prvé spustenie na Ubuntu.** V rozbalenom inštalačnom ZIP-e otvor **START.html**.
Vyber si samostatný PC, notebook alebo virtuálny server. Sprievodca ťa privedie až k
spárovaniu prehliadača a k výberu prvého manažéra. Nexus neúčtuje licenčný poplatok.
Poskytovatelia agentov spravujú vlastné predplatné a poplatky za API.

Rozhranie registra v `core/` je vo fáze M1 a podporuje čítanie. Samostatná aplikácia vo
`foundation/` už obsahuje prvý rozhovor, osobné potvrdenia a pripojenie vybraných poskytovateľov.

## Časti

| Priečinok | Čo to je |
|---|---|
| `core/` | `nexus_core.py`, rozhranie jadra `/api/v1/` (Python 3.12, štandardná knižnica, PyMySQL, PyJWT). Len GET. Každý údaj o stave má `measured_at`, `source` a `freshness`. Popis OpenAPI je v `core/openapi.json`. |
| `core/modules/` | Voliteľné moduly jadra: ďalšie trasy len na čítanie pod vlastnou predponou (pozri `docs/sk/moduly.md`). |
| `console/` | `nexus-console`, webová konzola: prihlásenie cez OpenID Connect s PKCE, relácia na serveri, sprostredkovanie volaní jadra, obyčajné HTML, CSS a JavaScript bez zostavovania. Slovensky, česky a anglicky. |
| `console/static/theme/` | Témy. `redimo` je dizajnmanuál REDIMO ako pripnutý balík s manifestom sha256. `neutral` je bez značky. |
| `db/` | Schéma registra pre MariaDB (`migrations/`), referenčné údaje a skúška schémy. |
| `deploy/pki/` | `nexus_pki.py`, malá interná certifikačná autorita pre TLS. Kľúče idú len do trezoru. |
| `deploy/templates/` | Šablóny jednotiek systemd a konfigurácie. |
| `tools/` | `check_public.py` (v strome nie sú súkromné údaje), `pin_design.py`, `run_tests.sh`. |
| `foundation/` | Samostatný inštalátor Ubuntu a prvý rozhovor. V zostavovacom prostredí s Python 3 a `markdown-it-py==4.0.0` vytvoríš overený ZIP z commitu príkazom `python3 tools/build_foundation.py nexus.zip --revision HEAD`. V rozbalenom ZIP-e otvor vlastnícky návod `START.html`. [Zdroj návodu](foundation/START.md). |
| `docs/` | Dokumentácia po anglicky, v `docs/sk/` po slovensky. |

## Ako ho používa inštalácia

Inštalácia má svoje údaje (konfiguráciu, mená hostiteľov, import starých tabuliek,
certifikáty) v súkromnom repozitári. Ten pripne jeden commit tohto repozitára. Inštalátor
rozbalí pripnutý verejný strom, pridá k nemu súkromné súbory (žiadny súbor sa nesmie
prepísať) a spustí služby. Nič súkromné sa sem nikdy nedostane.

## Skúšky

    tools/run_tests.sh            # jednotkové skúšky, katalógy, dizajnový balík, check_public
    db/tests/run_schema_test.sh   # skúška schémy v dočasnom kontajneri MariaDB (Docker)

## Licencia

- Kód: GNU AGPL v3 len vo verzii 3 (`LICENSE`) s dodatočnými podmienkami v
  `ADDITIONAL-TERMS.md`: rozhranie musí ukazovať „Powered by REDIMO Nexus – Ing. Mgr. Milan
  Pleško – REDIMO – Redimo.sk“, aj keď ho prevádzkujete ako online službu.
- Štýly a skripty témy REDIMO sú kód (AGPL-3.0-only). Grafika a dizajnmanuál: CC BY 4.0.
  Písma: SIL OFL 1.1. Licencia každého súboru: hlavička SPDX alebo `REUSE.toml`.
- Mená a logá: pozri `TRADEMARKS.md`.

Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO. Hlásenie bezpečnostných chýb:
`SECURITY.md`. Príspevky: `CONTRIBUTING.md`.
