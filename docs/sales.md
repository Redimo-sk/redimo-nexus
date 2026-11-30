# Module `sales` (the business agenda, read only)

*Slovensky: [sk/sales.md](sk/sales.md)*

`sales` shows the business agenda of an installation without storing any of its data: **clients**, **opportunities**, **offers**, **orders**,
**contracts**, and **price lists with templates**. Every record belongs to a **branch** (a portal of the installation). It is a core module
(`core/modules/sales/`) plus a console module (`console/modules/sales/`, shown as "Sales" with the views overview, clients, opportunities, offers,
orders and contracts, prices and templates); see [modules.md](modules.md).

## Switching it on

```json
"modules": ["sales"],
"module_config": {
  "sales": {
    "page": {"default": 50, "max": 100},
    "requests_per_minute": 120,
    "branches": [{"key": "redimo", "label": "Redimo"}, {"key": "arealis", "label": "Arealis"}],
    "areas": {
      "clients": {"adapter": "synthetic"}, "opportunities": {"adapter": "synthetic"}, "offers": {"adapter": "synthetic"},
      "orders": {"adapter": "synthetic"}, "contracts": {"adapter": "synthetic"}, "prices": {"adapter": "synthetic"}
    }
  }
}
```

and `"modules": ["sales"]` in `console.json`. The `label` of a branch is the name the console shows: letters (with diacritics), digits, spaces and the signs `. , ( ) & / ' -`, 1..60 characters, no long numbers and no
addresses; it passes the masks of the core on its way out like any other text. **The branches are a table of the
configuration (key and name): a new branch is one more line there, no change of code.** The first branch is the default. Every area names an
**adapter**. This repository ships two: `synthetic` (invented data in the real shape of every route, so the console can be built and tested without
a source) and `waiting` (an area whose source is not connected yet: empty lists that say why, the console shows "waiting for the source"). An
installation adds adapters in a folder `core/private/sales/` outside this repository: its `__init__.py` has `register(adapters)` that adds classes to
the dictionary. A wrong section stops the start with the first problems named: unknown keys, a wrong type, a duplicate or malformed branch key,
an unknown area or adapter, and the settings an adapter refuses (`validate(cfg)` of the adapter class) are all errors.

## Rules the module keeps

- **GET only, role D1.** Nothing is written, sent or approved here.
- **Nothing is stored.** Every request reads from the source and the answer is masked on the way out (`masking.py`): forbidden keys (contact data,
  account numbers, network addresses, message bodies, raw payloads, secrets) are dropped; a key that is not a plain identifier is dropped, never
  masked and kept; every text is masked first and cut afterwards (IPv4, IPv6, the masks of the core); the size of an answer is bounded; a row keeps
  only the keys of its contract (`shapes.py`) with scalar values.
- **Metadata come from closed lists.** The source shown is the name of the adapter in the configuration, the reason is one of `base.REASONS`
  (anything else is reported as `unspecified`), times are checked as times. An error of an adapter is answered with a fixed text (503
  `dependency_down`); only the class of the error goes to the log. An adapter whose statistic looked at the newest records only (the source is bigger than its
  cap) gives the reason `partial_result`: the overview passes it on (the count is then a lower bound) and the console shows it next to the count of a live area;
  an archive area keeps its archive note in the console, the overview still carries the reason.
- **Lists** use keyset paging with an opaque cursor (default 50, at most 100 rows), `ETag`, and the module has its own request budget
  (`requests_per_minute`, answered with 429 and `Retry-After`). A position in a cursor is one or two integers or short plain texts. A cursor is
  **bound to the route, the path argument and the filters** it was made for; another list or other filters refuse it (400).
- **Search** (`q`) is refused (400) when the masks would change the search text (an address, a secret): the answer would hide the match, the set of
  records would still give it away. An adapter must search in the same projection it publishes.
- **Overview.** `GET /sales/overview` asks the areas one after another (an area that fails does not stop the others; each call runs in a daemon thread and waits for what is left of 20 seconds, at most 8 calls run at once, a call that
  would be the ninth is not started, and the area is reported as unavailable with the reason `time_budget`). It reports per area the state, the number of records, the counts by state and by branch
  (closed lists: the states of the area, the branches of the configuration, the rest under `other`), the last activity, the adapter, `stopped_at` and `stop_reason`.
- **Audit:** detail reads name the object and carry the `sensitive` mark in the audit log; no value from an answer is ever written there.

## States of an area

`live` (the source answers), `waiting` (no source yet), `archive` (the source no longer collects, what it collected can still be read),
`unavailable`, `unsupported`, and `unconfigured` (the area has no adapter). An adapter reports its state in `stats`:
`{"state": "archive", "stopped_at": "YYYY-MM-DD", "total": 12, "by_status": {...}, "by_branch": {...}, "activity_at": <datetime>}`. The overview takes
`stopped_at` only when it is a real date in this form, otherwise `null`; the console takes the date of its note from that field and from nothing else. An adapter may add `"stop_reason"`, one of the closed list `base.STOP_REASONS` (`ceo_decision`,
`source_stopped`); the overview passes on nothing else (`null`), and `stop_reason` decides whether the note names the decision of the CEO: only `ceo_decision` does, anything else gives the general note with the date. An
unknown state makes the area `unavailable`. A live area without activity for more than 30 days is flagged in the console; an archive never is.

## Writing an adapter

An adapter is a subclass of `base.Provider` that implements the operations of its areas (`base.MODULES` lists them: for example `clients(args, limit,
pos)`, `client(key)`, `stats(args)`). Each returns `base.Result(data, next_pos, measured_at, source, reason)`; `base.NotFound` gives 404,
`base.Unsupported` 404, `base.ProviderError` 503. Rules for adapters: select only the columns of the contract (`shapes.SHAPES` is the list; a key
outside it is dropped by the route), return times as `datetime` (naive UTC or aware), build `next_pos` from the last row you returned (ordered the
same way you filter), apply the page `limit` yourself and bound the work of one request, search only in the published projection, and keep free
text and error messages out of metadata. `shapes.problems(route, data)` checks an answer against the contract; the tests of every adapter should
call it.

## Routes (all under `/api/v1/sales/`)

| Area | Routes |
|---|---|
| module | `overview`, `branches` |
| clients | `clients`, `clients/{key}` |
| opportunities | `opportunities`, `opportunities/{key}` (a row carries `skills`, the detail the host of the source; never a summary or a raw payload) |
| offers | `offers`, `offers/{key}`, `offers/{key}/versions` |
| orders | `orders`, `orders/{key}` |
| contracts | `contracts`, `contracts/{key}` |
| prices | `price-lists`, `price-lists/{key}/items`, `templates` |

Lists take `branch` (keys, comma separated), `status` (states, comma separated) and where the route says so `kind`, `source`, `client`, `q`.
`nexus_core.py --openapi --module sales` prints the description (`core/openapi-sales.json` is the committed copy). States of a contract: `draft`, `sent`, `signed`, `published` (published terms), `expired`, `terminated`, `unknown`.

## Console

Views: **overview** (a table of the areas with state, number, last activity, adapter and a count per branch; warnings about a source quiet for more than
30 days; the archive note), **clients**, **opportunities** (with the archive note when the area is an archive), **offers** (a note that nothing is
created or sent here), **orders** with the tabs orders and contracts, **prices** with the tabs price lists and templates. Every list has the filters
of the branch ("All branches" first) and of the state, loads further pages on request and shows the time and source of every page; a record opens
its detail. Errors and the waiting state are announced in words, state is never shown by colour alone, and an answer that arrives late never
overwrites a newer one.

## Tests

`core/tests/run_sales_test.sh [image] [folder with pymysql]` starts a throwaway MariaDB without network and five instances of the core (normal, one
that leaks forbidden keys and values on purpose, one with a tight request budget, one whose orders wait for the source, one that pages by one record). It checks the contract of every
route, access (401, 403, 405), paging and cursors, filters, masking, the overview, the request budget, the refused configurations (exit code 2) and
the logs, then runs the unit tests (`test_sales_units.py`), the static checks of the console module (`check_sales_console.py`) and a smoke test of the
page script with a fake DOM against the running instances (`smoke_sales_view.mjs`, needs node). `tools/run_tests.sh` stays green; the console module
is checked by `nexus_console.py --check` with the module enabled.
