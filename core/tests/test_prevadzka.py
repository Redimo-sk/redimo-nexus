# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Exercise the Prevadzka module through registered routes without a database server."""

import copy
import datetime as dt
import json
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "core"))
import nexus_core as core

NOW = dt.datetime(2026, 1, 20, 12)
TEMPLATE = json.loads((ROOT / "deploy/templates/prevadzka.example.json").read_text(encoding="utf-8"))
LIVE = TEMPLATE["module_config"]["prevadzka"]
FEEDS = {
    "operations": ("backups", "probes", "services", "maintenance"),
    "security": ("vault", "gates", "privacy"),
}
FIELDS = {
    "backups": ("device", "last_success_at", "age_seconds", "compliance", "target_verified_at", "target_status",
                "restore_test_at", "restore_status"),
    "probes": ("name", "status"),
    "services": ("name", "status"),
    "maintenance": ("name", "starts_at", "ends_at", "result"),
    "vault": ("name", "status", "owner", "rotated_at"),
    "gates": ("kind", "blocked_at"),
    "privacy": ("kind", "count", "period_start", "period_end"),
}


class FixtureDB:
    def __init__(self, rows=(), error=None):
        self.rows, self.error = rows, error
        self.queries = []

    def all(self, sql, args=()):
        self.queries.append((sql, args))
        if self.error is not None:
            raise self.error
        return self.rows


class Prevadzka(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        core.load_modules(["prevadzka"], TEMPLATE["module_config"])
        cls.module = core.MODULE_OBJECTS["prevadzka"]

    def call(self, view, cfg=None, db=None, now=NOW):
        section = {} if cfg is None else cfg
        self.assertEqual(self.module.validate_config(section), [])
        api = type("FixtureApi", (core.ModuleApi,), {"config": section, "core": core})
        route = next(r for r in self.module.routes(api) if r.name == "prevadzka." + view)
        ctx = SimpleNamespace(db=db, now=now, interval=lambda _: 3600)
        status, data, page = route.fn(ctx)
        self.assertEqual(status, 200)
        self.assertIsNone(page)
        self.assertEqual(sys.modules[self.module.__name__ + ".shapes"].problems(route.name, data), [])
        return data

    def live(self, feed):
        return {"sources": {feed: copy.deepcopy(LIVE["sources"][feed])}}

    def assert_state(self, data, source):
        keys = {"value", "measured_at", "source", "freshness"}
        if data["value"] is None:
            keys.add("reason")
            self.assertTrue(data["reason"])
        else:
            self.assertTrue(data["measured_at"])
        self.assertEqual(set(data), keys)
        self.assertEqual(data["source"], source)

    def test_route_registration_and_openapi(self):
        routes = {r.name: r for r in core.ROUTES if r.name.startswith("prevadzka.")}
        self.assertEqual(set(routes), {"prevadzka." + name for name in FEEDS})
        spec = json.loads((ROOT / "core/openapi-prevadzka.json").read_text(encoding="utf-8"))
        self.assertEqual(spec["info"]["x-nexus-modules"], ["prevadzka"])
        self.assertEqual(spec["servers"], [{"url": "/api/v1"}])
        self.assertEqual({k: v for k, v in spec.items() if k != "x-license"}, core.openapi())
        for view in FEEDS:
            path = "/prevadzka/" + view
            route = routes["prevadzka." + view]
            self.assertEqual((route.template, route.auth, route.audit), (path, "d1", False))
            self.assertEqual(set(spec["paths"][path]), {"get"})
            self.assertEqual(spec["paths"][path]["get"]["security"], [{"bearer": []}])
        self.assertTrue(routes["prevadzka.security"].sensitive)

    def test_config_rejects_non_identifiers_and_foreign_projections(self):
        self.assertEqual(self.module.validate_config(LIVE), [])
        for field, value in (("relation", "a.b.c"), ("relation", "table_name`"), ("interval_s", True),
                             ("interval_s", 0), ("columns", [])):
            with self.subTest(field=field, value=value):
                cfg = self.live("vault")
                cfg["sources"]["vault"][field] = value
                self.assertTrue(self.module.validate_config(cfg))
        for changes in ({"value": "unread_field"}, {"name": "value"}, {"name": "field, another"},
                        {"name": "entry_state"}):
            with self.subTest(changes=changes):
                cfg = self.live("vault")
                cfg["sources"]["vault"]["columns"].update(changes)
                self.assertTrue(self.module.validate_config(cfg))
        for cfg in ([], {"mode": "other"}, {"sources": {"other": {}}}, {"mode": "synthetic", **self.live("vault")}):
            with self.subTest(cfg=cfg):
                self.assertTrue(self.module.validate_config(cfg))

    def test_synthetic_shapes_freshness_and_missing_values(self):
        for view, feeds in FEEDS.items():
            data = self.call(view, {"mode": "synthetic"})
            self.assertEqual(set(data), set(feeds))
            for feed, state in data.items():
                self.assert_state(state, "prevadzka.synthetic")
                self.assertTrue(state["value"])
                for row in state["value"]:
                    self.assertEqual(set(row), set(FIELDS[feed]))
                    for item in row.values():
                        self.assert_state(item, "prevadzka.synthetic")

        rows = self.call("operations", {"mode": "synthetic"})["backups"]["value"]
        backups = {r["device"]["value"]: r for r in rows}
        self.assertEqual(backups["Demo A"]["age_seconds"]["value"], 6 * 3600)
        self.assertEqual(backups["Demo B"]["compliance"]["value"], "unmet")
        self.assertEqual(backups["Demo B"]["last_success_at"]["freshness"], "unverified_24h")
        self.assertIsNone(backups["Demo C"]["age_seconds"]["value"])
        self.assertEqual(backups["Demo C"]["age_seconds"]["reason"], "not_recorded")

        security = self.call("security", {"mode": "synthetic"})
        counts = {r["kind"]["value"]: r["count"]["value"] for r in security["privacy"]["value"]}
        self.assertEqual(counts["blocked"], 0)
        self.assertNotIn("Example owner label", core.dumps(security))

    def test_backup_threshold_is_strictly_greater_than_26_hours(self):
        for offset, compliance in ((dt.timedelta(hours=26), "met"),
                                   (dt.timedelta(hours=26, milliseconds=1), "unmet")):
            with self.subTest(offset=offset):
                db = FixtureDB([{"device": "Demo device", "measured_at": NOW,
                                 "last_success_at": NOW - offset}])
                backup = self.call("operations", self.live("backups"), db)["backups"]["value"][0]
                self.assertEqual(backup["compliance"]["value"], compliance)
                self.assertEqual(backup["compliance"]["measured_at"], core.iso(NOW))

    def test_unconfigured_empty_and_unavailable_sources(self):
        db = FixtureDB()
        for state in self.call("security", db=db).values():
            self.assertIsNone(state["value"])
            self.assertEqual(state["reason"], "waiting_for_source")
        self.assertEqual(db.queries, [])
        gates = self.call("security", self.live("gates"), db)["gates"]
        self.assertIsNone(gates["value"])
        self.assertEqual(gates["reason"], "no_records")
        db = FixtureDB(error=core.DependencyDown("unpublished source detail"))
        gates = self.call("security", self.live("gates"), db)["gates"]
        self.assertEqual(gates["reason"], "source_unavailable")
        self.assertNotIn("unpublished", core.dumps(gates))

    def test_missing_measurement_suppresses_unverifiable_values(self):
        db = FixtureDB([{"name": "Example unobserved label", "status": "ok", "measured_at": None}])
        probes = self.call("operations", self.live("probes"), db)["probes"]
        self.assertNotIn("Example unobserved label", core.dumps(probes))
        self.assertIsNone(probes["value"])
        self.assertEqual(probes["reason"], "not_measured")
        self.assert_state(probes, "prevadzka.probes")

    def test_sensitive_labels_and_codes_are_omitted(self):
        db = FixtureDB([{"name": "example/fixture", "status": "sample@contact", "measured_at": NOW}])
        row = self.call("operations", self.live("probes"), db)["probes"]["value"][0]
        for item in row.values():
            self.assertIsNone(item["value"])
            self.assertEqual(item["reason"], "masked")

    def test_unrecognised_nonsensitive_code_remains_available_for_title(self):
        db = FixtureDB([{"kind": "example_extra", "blocked_at": NOW, "measured_at": NOW}])
        gates = self.call("security", self.live("gates"), db)["gates"]["value"]
        self.assertEqual(gates[0]["kind"]["value"], "example_extra")

    def test_vault_query_respects_column_level_read_boundaries(self):
        # The fixture authorizer catches every attempt to read an unapproved column or change the database.
        con = sqlite3.connect(":memory:")
        self.addCleanup(con.close)
        con.row_factory = sqlite3.Row
        con.executescript("""
            CREATE TABLE entry_fixture (
                entry_name TEXT, entry_state TEXT, role_name TEXT, changed_at TEXT, observed_at TEXT, value TEXT
            );
            CREATE VIEW entry_metadata AS
                SELECT entry_name, entry_state, role_name, changed_at, observed_at FROM entry_fixture;
        """)
        con.execute("INSERT INTO entry_fixture VALUES (?, ?, ?, ?, ?, ?)",
                    ("demo-key", "active", "Example owner", "2026-01-19", core.iso(NOW), "UNREAD_FIXTURE"))

        allowed = set(LIVE["sources"]["vault"]["columns"].values())
        reads, blocked = set(), []

        def authorize(action, relation, field, database, source):
            if action == sqlite3.SQLITE_SELECT:
                return sqlite3.SQLITE_OK
            if action == sqlite3.SQLITE_READ and relation in {"entry_fixture", "entry_metadata"} and field in allowed:
                reads.add((relation, field))
                return sqlite3.SQLITE_OK
            blocked.append((action, relation, field))
            return sqlite3.SQLITE_DENY

        con.set_authorizer(authorize)
        with self.assertRaises(sqlite3.DatabaseError):
            con.execute("SELECT value FROM entry_fixture")
        self.assertEqual(blocked, [(sqlite3.SQLITE_READ, "entry_fixture", "value")])
        blocked.clear()

        def all_rows(sql, args=()):
            self.assertNotIn("*", sql)
            result = [dict(row) for row in con.execute(sql, args)]
            for row in result:
                row["measured_at"] = dt.datetime.fromisoformat(row["measured_at"])
                row["rotated_at"] = dt.date.fromisoformat(row["rotated_at"])
            return result

        cfg = self.live("vault")
        cfg["sources"]["vault"]["relation"] = "entry_metadata"
        vault = self.call("security", cfg, SimpleNamespace(all=all_rows))["vault"]["value"]
        self.assertEqual(blocked, [])
        self.assertEqual({field for relation, field in reads if relation == "entry_fixture"}, allowed)
        self.assertEqual({field for relation, field in reads if relation == "entry_metadata"}, allowed)
        self.assertEqual(vault[0]["name"]["value"], "demo-key")
        self.assertEqual(vault[0]["owner"]["value"], "owner_masked")
        self.assertEqual(vault[0]["rotated_at"]["value"], "2026-01-19")
        self.assertNotIn("UNREAD_FIXTURE", core.dumps(vault))


if __name__ == "__main__":
    unittest.main(verbosity=2)
