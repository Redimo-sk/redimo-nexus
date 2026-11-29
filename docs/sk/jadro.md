# nexus-core: Core API len na čítanie

*English: [../core.md](../core.md)*

Python 3.12 so štandardnou knižnicou, PyMySQL, PyJWT a cryptography. Jeden proces, skupina
spojení do databázy, bez zostavovania.

## Čo robí

- `GET /api/v1/...`: 28 trás, popis v `core/openapi.json` (zapíše ho `nexus_core.py --openapi`):
  strom organizácie, súhrn, osoby, poskytovatelia, predplatné, miesta a ich limity, platby,
  agenti, zariadenia, projekty s checklistami a úlohami, schopnosti, incidenty, rozpory,
  história a udalosti. Moduly pridávajú trasy pod vlastnou predponou (`docs/sk/moduly.md`).
- Iné metódy ako GET a HEAD dostanú 405. Telo pri GET dostane 413. Neznámy alebo opakovaný
  parameter dostane 400.
- Každá stavová hodnota má `value`, `measured_at`, `source` a `freshness` (`fresh`, `stale`,
  `unverified_24h`, `unknown`). Chýbajúca hodnota je `null` s dôvodom (`reason`), nikdy odhad.
- Voľný text sa maskuje: e-mailové adresy, tvar kľúča alebo tokenu, čísla účtov a telefónov.
  Účet databázy nemá právo čítať tajomstvá.
- Zapisuje len do `nexus.audit_log`: odmietnuté pokusy a čítania registra. Záznamy tvoria
  hash reťaz, `--verify-audit` ju overí. Účet tam má INSERT, nie UPDATE ani DELETE.

## Kto ho smie volať

Prístupový token OpenID Connect. Jadro overí podpis kľúčom z JWKS poskytovateľa (RS, PS alebo ES;
nikdy `none` ani HS), `iss`, `aud` (predvolene `nexus-core`), `exp`, `iat`, `sub` a `typ` Bearer.
Klient (`azp`) musí byť v `allowed_azp`. V M1 dostane dáta len rola D1 (`d1_role`), ostatní 403.
Limity na inštanciu: požiadavky za minútu a zlé tokeny z jednej adresy za desať minút (`limits`).

## Konfigurácia

JSON bez tajomstiev (príklad `deploy/templates/core.example.json`). Kľúč, ktorý vyzerá ako
tajomstvo (password, secret, token, private …), zastaví štart. Počúvanie mimo loopback potrebuje
TLS. Kľúč TLS prichádza v premennej prostredia (`key_env`, hodnota `base64:` + PEM) a do OpenSSL
ide cez anonymný pamäťový súbor, nikdy cez disk.

## Prevádzka

- Šablóna jednotky systemd: `deploy/templates/nexus-core.service.in` (vlastný používateľ,
  prísny sandbox).
- Certifikáty z malej internej CA `deploy/pki/nexus_pki.py`. Jej kľúč sa zapíše len do úložiska tajomstiev
  príkazom z `--vault-put` (alebo `NEXUS_VAULT_PUT`).
- Zdravie: `GET /api/v1/health` na loopbacku (databáza, podpisové kľúče, vydanie, stav registra).

## Skúšky

- `tools/run_tests.sh`: zavádzač modulov, aktuálnosť súboru OpenAPI, konzola, verejný strom.
- `db/tests/run_schema_test.sh`: schéma v jednorazovom kontajneri MariaDB bez siete.
- `deploy/pki/test_nexus_pki.sh`: nástroj CA so zástupným trezorom.
