# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Overview routes, database projection, masking and waiting provider contract. Offline fixtures only."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch


CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))
import nexus_core as core
from modules.prehlad import routes, validate_config


NOW = datetime(2026, 1, 20, 10, 0)
EXAMPLE = json.loads((CORE.parent / "deploy/templates/prehlad.example.json").read_text(encoding="utf-8"))["module_config"]["prehlad"]
SYNTHETIC = {area: {"adapter": "synthetic"} for area in ("deadlines", "incidents")}


class NoDatabase:
    def all(self, sql, args):
        raise AssertionError("this fixture has no SQL source")


class FixtureDatabase:
    """Execute the portable SELECT against neutral in-memory rows without running a server."""

    def __init__(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE example_deadline_view (category_code, state_code, console_path, deadline_at, verified_at);
            CREATE TABLE example_deadline_verification (completed_at);
            CREATE TABLE example_incident_view (category_code, state_code, console_path, verified_at);
            CREATE TABLE example_incident_verification (completed_at);
        """)

    def all(self, sql, args):
        if not sql.startswith("SELECT "):
            raise AssertionError("only SELECT is supported")
        self.last = sql, args
        bound = [arg.isoformat() if isinstance(arg, datetime) else arg for arg in args]
        result = [dict(row) for row in self.db.execute(sql.replace("%s", "?"), bound)]
        for row in result:
            for key in ("verified_at", "due_at", "measured_at"):
                if row.get(key) is not None:
                    row[key] = datetime.fromisoformat(row[key])
        return result


def context(db=None, **params):
    return SimpleNamespace(now=NOW, interval=lambda _: 60, db=db or NoDatabase(), cfg={},
                           app=SimpleNamespace(page_max=200), params=params, who={"sub": "fixture"})


def route(area, config=None):
    api = type("OverviewTestApi", (core.ModuleApi,), {"core": core, "name": "prehlad", "config": config or {}})
    return next(r for r in routes(api) if r.name == f"prehlad.{area}")


def data(area, config=None, ctx=None):
    status, payload, _ = route(area, config).fn(ctx or context())
    if status != 200:
        raise AssertionError(status)
    return payload


def provider(rows, at=NOW):
    return SimpleNamespace(waiting_items=lambda ctx: {"items": rows, "measured_at": at})


def pending(record=1, **changes):
    return {"kind": "approval", "target": f"#/example/approvals/{record}", "measured_at": NOW, **changes}


class OverviewTest(unittest.TestCase):
    def test_loader_openapi_and_no_module_audit_write(self):
        core.load_modules(["prehlad"], {"prehlad": {}})
        spec = core.openapi()
        saved = json.loads((CORE / "openapi-prehlad.json").read_text(encoding="utf-8"))
        license_info = saved.pop("x-license")
        self.assertEqual(license_info["spdx"], "SPDX-License-Identifier: AGPL-3.0-only")
        self.assertEqual(saved, json.loads(json.dumps(spec)))
        self.assertEqual(spec["info"]["x-nexus-modules"], ["prehlad"])
        found = [r for r in core.ROUTES if r.name.startswith("prehlad.")]
        self.assertEqual({r.template for r in found}, {f"/prehlad/{area}" for area in ("counts", "waiting", "deadlines", "incidents")})
        for r in found:
            self.assertEqual((r.auth, r.audit), ("d1", False))
            self.assertEqual(set(spec["paths"][r.template]), {"get"})

    def test_template_and_bad_configuration(self):
        self.assertEqual(validate_config(EXAMPLE), [])
        self.assertEqual(validate_config({}), [])
        self.assertEqual(validate_config(SYNTHETIC), [])
        for field, bad in (("table", "source; SELECT 1"), ("columns", {"kind": "value"}),
                           ("open_statuses", [True]), ("open_statuses", [1, "open"]),
                           ("route_prefixes", ["#/example/deadlines/1"]), ("verification", {"table": "proof"})):
            with self.subTest(field=field, bad=bad):
                broken = deepcopy(EXAMPLE)
                broken["deadlines"][field] = bad
                self.assertTrue(validate_config(broken))
        self.assertTrue(validate_config({"deadlines": {"adapter": "waiting", "table": "unused"}}))
        self.assertTrue(validate_config({"unknown": {}}))
        self.assertTrue(validate_config([]))

    def test_synthetic_deadline_window_freshness_and_open_incidents(self):
        result = data("deadlines", SYNTHETIC)
        self.assertEqual(result["count"]["value"], 3)
        self.assertEqual(result["count"]["freshness"], "unverified_24h")
        rows = result["items"]["value"]
        self.assertEqual([row["target"]["value"].rsplit("/", 1)[-1] for row in rows], ["1", "2", "3"])
        self.assertEqual([row["status"]["value"] for row in rows], ["overdue", "due_soon", "due_soon"])
        self.assertEqual(rows[1]["kind"]["value"], "kind_99")
        for field in rows[0].values():
            self.assertEqual(field["freshness"], "unverified_24h")
            self.assertEqual(field["source"], "synthetic")
        self.assertEqual(rows[-1]["due_at"]["value"], core.iso(NOW + timedelta(hours=48)))
        incidents = data("incidents", SYNTHETIC)
        self.assertEqual(incidents["count"]["value"], 2)
        self.assertEqual([item["kind"]["value"] for item in incidents["items"]["value"]], ["incident", "nonconformity"])

    def test_sql_projection_empty_unknown_and_live(self):
        db = FixtureDatabase()
        self.addCleanup(db.db.close)
        ctx = context(db)
        self.assertEqual(data("deadlines", EXAMPLE, ctx)["count"]["reason"], "source_unverified")
        verified = NOW - timedelta(minutes=1)
        for area in ("deadline", "incident"):
            db.db.execute(f"INSERT INTO example_{area}_verification VALUES (?)", (verified.isoformat(),))
        self.assertEqual(data("deadlines", EXAMPLE, ctx)["count"]["value"], 0)
        for number, status, hours in ((1, "open", -1), (2, "open", 48), (3, "open", 49), (4, "closed", 2)):
            db.db.execute("INSERT INTO example_deadline_view VALUES (?, ?, ?, ?, ?)",
                          ("deadline", status, f"#/example/deadlines/{number}", (NOW + timedelta(hours=hours)).isoformat(), verified.isoformat()))
        result = data("deadlines", EXAMPLE, ctx)
        self.assertEqual(result["count"]["value"], 2)
        self.assertEqual(result["count"]["measured_at"], core.iso(verified))
        self.assertEqual(db.last[1], ("open", NOW + timedelta(hours=48)))
        self.assertNotIn("'open'", db.last[0])
        db.db.executemany("INSERT INTO example_incident_view VALUES (?, ?, ?, ?)",
                          [("incident", status, f"#/example/incidents/{i}", verified.isoformat())
                           for i, status in enumerate(("open", "investigating", "closed"), 1)])
        self.assertEqual(data("incidents", EXAMPLE, ctx)["count"]["value"], 2)
        db.db.execute("INSERT INTO example_incident_view VALUES (?, NULL, ?, ?)",
                      ("incident", "#/example/incidents/9", verified.isoformat()))
        self.assertEqual(data("incidents", EXAMPLE, ctx)["count"]["reason"], "invalid_source_data")

    def test_missing_sources_and_independent_failure(self):
        with patch.dict(core.MODULE_OBJECTS, {}, clear=True):
            result = data("counts")
        self.assertEqual(result["waiting"]["reason"], "no_waiting_providers")
        for area in ("deadlines", "incidents"):
            self.assertIsNone(result[area]["value"])
            self.assertEqual(result[area]["reason"], "source_not_configured")

        class Unavailable:
            def all(self, sql, args):
                raise core.DependencyDown("fixture")

        result = data("counts", {"deadlines": EXAMPLE["deadlines"], "incidents": SYNTHETIC["incidents"]}, context(Unavailable()))
        self.assertIsNone(result["deadlines"]["value"])
        self.assertEqual(result["deadlines"]["reason"], "source_unavailable")
        self.assertEqual(result["incidents"]["value"], 2)

    def test_waiting_live_providers_and_partial_counts(self):
        seen = []

        def read(ctx):
            seen.append(ctx.who["sub"])
            return {"items": [pending(7, measured_at=NOW.replace(tzinfo=timezone.utc))], "measured_at": NOW}

        with patch.dict(core.MODULE_OBJECTS, {"example": SimpleNamespace(waiting_items=read), "other": object()}, clear=True):
            result = data("waiting")
            self.assertEqual(data("counts")["waiting"]["reason"], "waiting_incomplete")
        self.assertEqual(seen, ["fixture", "fixture"])
        self.assertEqual(result["items"]["value"][0]["kind"]["source"], "example")
        self.assertEqual(result["items"]["value"][0]["kind"]["measured_at"], core.iso(NOW))
        self.assertIsNone(result["count"]["value"])
        self.assertEqual(result["coverage"][1]["reason"], "waiting_interface_missing")
        with patch.dict(core.MODULE_OBJECTS, {"example": provider([])}, clear=True):
            empty = data("waiting")
        self.assertEqual(empty["count"]["value"], 0)
        self.assertEqual(empty["items"]["value"], [])

    def test_no_text_leaks_and_kind_missing_has_reason(self):
        rows = [pending(1, kind="Unscreened Text", private_detail="Fixture body"), pending(2, kind=None)]
        with patch.dict(core.MODULE_OBJECTS, {"example": provider(rows)}, clear=True):
            result = data("waiting")
        self.assertNotIn("Unscreened Text", core.dumps(result))
        self.assertNotIn("Fixture body", core.dumps(result))
        self.assertEqual(result["items"]["value"][0]["kind"]["value"], "other")
        self.assertEqual(result["items"]["value"][1]["kind"]["reason"], "kind_not_measured")
        with patch.dict(core.MODULE_OBJECTS, {"example": provider([pending(target="//example.org/")])}, clear=True):
            result = data("waiting")
        self.assertIsNone(result["items"]["value"])
        self.assertEqual(result["coverage"][0]["reason"], "invalid_source_data")

    def test_pagination_uses_stable_keys_and_count_is_total(self):
        listing = route("deadlines", SYNTHETIC)
        _, first, page = listing.fn(context(limit=2))
        params = core.parse_params(listing, f"limit=2&cursor={page['next_cursor']}", 200)
        _, second, page = listing.fn(context(**params))
        self.assertEqual(first["count"]["value"], 3)
        self.assertEqual(second["count"]["value"], 3)
        self.assertEqual(len(first["items"]["value"]), 2)
        self.assertEqual(len(second["items"]["value"]), 1)
        self.assertIsNone(page["next_cursor"])
        with self.assertRaises(core.ApiError):
            listing.fn(context(cursor=[9]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
