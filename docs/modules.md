# Modules

*Slovensky: [sk/moduly.md](sk/moduly.md)*

A module adds one area to REDIMO Nexus (for example an online shop) without changing the core
or the console. It has two halves, both optional and both read-only in M1:

| Half | Lives in | Adds |
|---|---|---|
| core module | `core/modules/<name>.py` | GET routes under `/api/v1/<name-with-hyphens>/` |
| console module | `console/modules/<name>/` | views in the left column, texts in SK/CS/EN, its own script and style |

A module is switched on by listing its name in the configuration: `"modules": ["<name>"]` in
`core.json` and in `console.json`. A name is `^[a-z][a-z0-9_]{1,31}$`; in addresses the
underscores become hyphens (`demo_shop` → `/api/v1/demo-shop/…`). A module that breaks a rule
stops the start of the service with a clear message; nothing is loaded halfway.

## Core module

A core module is one file `core/modules/<name>.py` or a package `core/modules/<name>/__init__.py`
(relative imports inside the package work). Its configuration section is
`"module_config": {"<name>": {...}}` in `core.json`; the module reads it as `api.config`.
Optional hooks: `validate_config(section)` returns a list of problems (any problem stops the
start), `start(app)` runs once when the service has its database pool. `api.core` is the core
module itself, for modules that need more than the listed helpers.

```python
# core/modules/demo_shop.py
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md

def routes(api):
    def summary(ctx):
        row = ctx.db.one("SELECT COUNT(*) AS n, MAX(updated_at) AS at FROM shop_order")
        n, at = row["n"], row["at"]
        return {"orders": api.state(n, at, "nexus.shop_order", ctx.interval("live"), ctx.now)}
    return [api.Route("demo_shop.summary", "/demo-shop/summary", summary, "Orders in the shop")]
```

Rules checked by the loader (`load_modules` in `core/nexus_core.py`):

- `routes(api)` returns a list of `api.Route(name, template, fn, summary, params=None, listing=False,
  auth="d1", etag=True, audit=True)`.
- Every `name` starts with `<name>.`; every `template` is `/<name-with-hyphens>` or below it.
- `auth` must stay `"d1"`: every module route needs a valid token with the D1 role.
- A name or template that already exists is refused.
- Path parameters are only `{id}`, `{key}` and `{task_id}`; query parameters are declared in
  `params` the same way as the core does (see `ACTIVE` and `QTEXT` in `api`).
- `obj_arg="id"` names the path parameter written to the audit record as the object;
  `sensitive=True` marks reads of sensitive data in the audit record.

What `api` offers: `Route`, `ApiError(status, code, detail)`, `state(value, measured_at, source,
interval_s, now, reason=None)`, `freshness`, `iso`, `num`, `money`, `flag`, `mask`, `utcnow`,
`ACTIVE`, `QTEXT`, `API_VERSION`. A handler gets the same `ctx` as core handlers: `ctx.db.all(sql, args)` and
`ctx.db.one(sql, args)` (parameterised SQL only), `ctx.params` (checked query parameters),
`ctx.args` (path parameters), `ctx.now` (UTC), `ctx.interval(kind)` (freshness interval: `live`,
`register`, `seat_limit`, `device_seen`, `app_client`, `payment`, `legacy_hub`), `ctx.who` and
`ctx.request_id`. It returns JSON data; the core wraps it
in the usual envelope `{data, page, meta}`, adds the ETag and writes the audit record.

Every state value goes through `api.state()`: a value without a measurement time and a source is
not allowed, and a missing value is `null` with a `reason`, never a guess. Free text that may hold
contacts goes through `api.mask()`.

The module's tables live in the `nexus` database; its migration goes to `db/migrations/` with
the next free number and its own schema test rows. The core's database account needs only
`SELECT` on them.

`nexus_core.py --openapi --module <name>` prints the description with the module; the routes
appear in `core/openapi.json` of an installation that enables the module, and
`info.x-nexus-modules` lists the loaded modules.

## Console module

```
console/modules/demo_shop/
  module.json
  static/demo_shop.js
  static/demo_shop.css        (optional)
  i18n/sk.json  i18n/cs.json  i18n/en.json
```

`module.json`:

```json
{
 "id": "demo_shop",
 "version": "1.0.0",
 "section": "obchod",
 "title_key": "demo_shop.title",
 "scripts": ["demo_shop.js"],
 "styles": ["demo_shop.css"],
 "views": [{"id": "orders", "title_key": "demo_shop.view.orders", "milestone": "M1"}],
 "api_prefixes": ["/api/v1/demo-shop"]
}
```

Rules checked at start (`Assets._load_module` in `console/nexus_console.py`):

- `id` equals the folder name; scripts and styles exist in `static/`.
- The optional `section` places the views under Overview (`prehlad`), Nexus (`nexus`),
  Business (`obchod`), or Email (`email`). The default is Nexus. For compatibility
  with manifests without this field, the console groups the named `prehlad`, `obchod`,
  `sales`, and `email` modules under Overview, Business, Business, and Email respectively.
  Sections appear in the header when an enabled module provides them. Nexus is always
  available, and the left column shows the views of the selected section.
- Every catalogue key starts with `<name>.`, no key collides with the console or another module,
  and the three catalogues have the same keys (the console refuses to start otherwise).
- `api_prefixes` lie under `/api/v1/<name-with-hyphens>`.

Optional `links.home_url`, `links.account_url`, and `links.admin_url` in `console.json`
link to the Redimo ID zone, account, and administration, respectively. Each is an HTTPS
URL with no credentials and at most 300 characters. An omitted URL hides its link.
When the verified Redimo ID profile provides a supported OpenID Connect `locale` claim,
the console uses it for the session language.

The script registers the module once it is loaded:

```js
// console/modules/demo_shop/static/demo_shop.js  (ES module, no inline code: CSP is script-src 'self')
window.NexusConsole.register({
  id: "demo_shop",
  views: {
    orders: {
      async render(box, ctx) {
        const r = await ctx.api("/demo-shop/summary");          // GET through the console proxy
        const o = r.data.orders;
        box.replaceChildren(
          ctx.ui.facts([["demo_shop.orders", ctx.ui.measured(o, (v) => ctx.fmt.num(v))]]));
      },
    },
  },
});
```

`ctx` gives:

| Member | Use |
|---|---|
| `api(path)` | GET `/api/v1` + path; returns `{data, page, meta, etag}`; throws on errors (401 shows the sign-in banner, 503 the core-down banner). |
| `apiAll(path, max)` | follows `page.next_cursor` up to `max` pages. |
| `t(key, vars)`, `has(key)` | texts from the merged catalogue in the user's language. |
| `fmt.time`, `fmt.date`, `fmt.pct`, `fmt.money`, `fmt.num` | formatting in the user's language and the Europe/Bratislava time zone. |
| `h(tag, attrs, ...children)` | builds DOM nodes; text goes in as text, never as HTML. |
| `ui.glyph(level, label)` | state with shape and word: `ok`, `warn`, `crit`, `unknown`, `sleep`, `manual`. |
| `ui.measured(state, render)`, `ui.sourceLine(at, source, freshness)` | a value with its time and source; older than 24 h shows "unverified, value from …". |
| `ui.facts(rows)`, `ui.bar(pct, level)`, `ui.empty(key)`, `ui.timeEl(iso)`, `ui.codeEl(group, code)`, `ui.tabs(det, defs)` | the console's own building blocks, so a module looks like the rest. |
| `openNode(id)` | opens a node of the organisation tree in the detail column. |
| `locale()`, `announce(text)` | current language; a message for screen readers. |

Rules for the page part: no `innerHTML`, no `eval`, no inline script or style, no request other
than GET, texts only from the catalogue, state never by colour alone, touch targets of at least
44 px, keyboard operation for everything a mouse can do. Use the theme tokens (`--rd-*`, mapped
to `--nx-*` in `console/static/console.css`) instead of own colours so the three themes keep
their contrast.

## Themes and languages

- A theme is `console/static/theme/<name>/theme.json` with `styles`, `head_scripts`, `scripts`
  and `fragments` (`brand`, `theme_toggle`). The `redimo` theme is a pinned copy of the production
  design manual (`tools/pin_design.py`, manifest with sha256 of every file; `--verify` proves it is
  unchanged). A module never brings its own theme.
- The console languages are listed in `locales` (default `sk`, `cs`, `en`); a module must ship a
  catalogue for each of them.

## Tests a module brings

- a core unit test in the style of `core/tests/test_modules.py` (routes load, prefix, D1, only GET
  in the OpenAPI text) and schema test rows for its tables;
- a console check: the console starts with the module enabled (`nexus_console.py --check`), the
  catalogue keys used by the script exist, and the script passes `node --check`;
- `tools/check_public.py` stays green: no private addresses, names, keys or e-mails in the module.
