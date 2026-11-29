# nexus-core: the read-only Core API

*Slovensky: [sk/jadro.md](sk/jadro.md)*

Python 3.12 with the standard library, PyMySQL, PyJWT and cryptography. One process, a pool of
database connections, no build step.

## What it does

- `GET /api/v1/...`: 28 routes, described in `core/openapi.json` (`nexus_core.py --openapi`
  writes it): organisation tree, summary, people, providers, subscriptions, seats and their
  limits, payments, agents, devices, projects with checklists and tasks, skills, incidents,
  conflicts, history and events. Modules add routes under their own prefix (`docs/modules.md`).
- Methods other than GET and HEAD get 405. A body on GET gets 413. An unknown or repeated
  parameter gets 400.
- Every state value has `value`, `measured_at`, `source` and `freshness` (`fresh`, `stale`,
  `unverified_24h`, `unknown`). A missing value is `null` with a `reason`, never a guess.
- Free text is masked: e-mail addresses, key or token shapes, account and phone numbers. The
  database account has no right to read secrets.
- The only writes go to `nexus.audit_log`: refused attempts and reads of the register. The rows
  form a hash chain; `--verify-audit` checks it. The account has INSERT there, no UPDATE or DELETE.

## Who may call it

An OpenID Connect access token. The core checks the signature with a key from the provider's
JWKS (RS, PS or ES; never `none` or HS), `iss`, `aud` (default `nexus-core`), `exp`, `iat`, `sub`
and `typ` Bearer. The client (`azp`) must be in `allowed_azp`. In M1 only the D1 role
(`d1_role`) gets data; everyone else gets 403. Limits per instance: requests per minute and
failed tokens per address in ten minutes (`limits`).

## Configuration

JSON without secrets (example: `deploy/templates/core.example.json`). A key that looks like a
secret (password, secret, token, private …) stops the start. A listener outside the loopback
interface needs TLS. The TLS key comes in an environment variable (`key_env`, value `base64:` +
PEM) and goes to OpenSSL through an anonymous memory file, never through a disk.

## Running it

- systemd unit template: `deploy/templates/nexus-core.service.in` (own user, strict sandbox).
- Certificates from the small internal CA `deploy/pki/nexus_pki.py`; its key is written only to a
  vault through the command given in `--vault-put` (or `NEXUS_VAULT_PUT`).
- Health: `GET /api/v1/health` on the loopback (database, signing keys, release, register state).

## Tests

- `tools/run_tests.sh`: module loader, OpenAPI file is current, console, public tree.
- `db/tests/run_schema_test.sh`: schema in a throwaway MariaDB container without network.
- `deploy/pki/test_nexus_pki.sh`: the CA tool with a stand-in vault.
