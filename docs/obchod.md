# Module `obchod` (business areas, read only)

*Slovensky: [sk/obchod.md](sk/obchod.md)*

`obchod` shows five business areas of an installation without storing any of their data: **accounting**, **service payments**,
**invoices**, **client projects** and **mail** (queue, history, approvals, senders, routes, rules). It is a core module
(`core/modules/obchod/`) plus a console module (`console/modules/obchod/`); see [modules.md](modules.md).

## Switching it on

```json
"modules": ["obchod"],
"module_config": {
  "obchod": {
    "page": {"default": 50, "max": 100},
    "requests_per_minute": 120,
    "areas": {
      "accounting": {"adapter": "synthetic"}, "payments": {"adapter": "synthetic"}, "invoices": {"adapter": "synthetic"},
      "projects": {"adapter": "synthetic"}, "mail": {"adapter": "synthetic"}
    }
  }
}
```

and `"modules": ["obchod"]` in `console.json`. Every area names an **adapter**. This repository ships the `synthetic` adapter with invented data
(example.org, documentation address ranges) so the console can be built and tested without any real source. An installation adds its own
adapters in a folder `core/private/` (outside this repository): its `__init__.py` has `register(adapters)` that adds classes to the dictionary;
an adapter is a subclass of `base.Provider` that implements the operations of its area (`base.MODULES` lists them). A wrong section stops
the start with the first problem named.

## Rules the module keeps

- **GET only, role D1.** No write of any kind; changes to accounting, invoices or mail rules are never made here.
- **Nothing is stored.** Every request reads from the source and the answer is masked on the way out (`masking.py`): keys that must never
  leave (message bodies, recipients, account numbers, IP addresses, tax ids, file paths, secrets) are dropped, every text passes the masks of the
  core, long texts are cut. An adapter should select only the columns it needs; the core is the second line of defence.
- **Lists** use keyset paging with an opaque cursor (default 50, at most 100 rows), `ETag`, and the module has its own request budget
  (`requests_per_minute`, answered with 429 and `Retry-After`).
- **Audit:** detail reads name the object and carry the `sensitive` mark in the audit log; no value from an answer is ever written there.
- **Contract:** `core/modules/obchod/shapes.py` lists the keys each route must carry; the tests of every adapter check it.

## Routes (all under `/api/v1/obchod/`)

| Area | Routes |
|---|---|
| accounting | `accounting/summary`, `accounting/matters`, `accounting/matters/{id}`, `accounting/deadlines`, `accounting/obligations`, `accounting/turnover`, `accounting/parameters`, `accounting/bank-entries`, `accounting/bank-statements` |
| payments | `service-payments`, `service-payments/{id}`, `service-payments/summary`, `paid-services` |
| invoices | `invoices`, `invoices/{key}` |
| projects | `client-projects`, `client-projects/{key}`, `client-projects/{key}/releases` |
| mail | `mail/health`, `mail/queue`, `mail/history`, `mail/drafts/{id}`, `mail/approvals`, `mail/events`, `mail/senders`, `mail/routes`, `mail/policy` |

`nexus_core.py --openapi --module obchod` prints the description (`core/openapi-obchod.json` is the committed copy).

## Tests

`core/tests/run_obchod_test.sh [image] [folder with pymysql]` starts a throwaway MariaDB without network and three instances of the core with the
synthetic adapter (normal, one that leaks forbidden keys on purpose, one with a tight request budget) and checks the contract of every route,
access (401, 403, 405), paging, masking, the request budget and the logs. `tools/run_tests.sh` stays green; the console module is
checked by `nexus_console.py --check` with the module enabled.
