# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Exercise the quality module through the core loader and route handlers without a server."""
import copy
import datetime as dt
import hashlib
import importlib
import json
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from urllib.parse import urlencode


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "core"))
import nexus_core

NOW = dt.datetime(2026, 11, 30, 12)
TEMPLATE = ROOT / "deploy/templates/core.kvalita.example.json"
PATHS = {
    "/kpis", "/nonconformities", "/risks", "/risks/{key}", "/audits",
    "/reviews", "/rules", "/rules/{key}",
}


def template_config():
    return json.loads(TEMPLATE.read_text(encoding="utf-8"))["module_config"]["kvalita"]


class NoDatabase:
    def all(self, *_):
        raise AssertionError("waiting and synthetic modes must work without a database")

    one = all


class SourceDatabase:
    """Execute the actual SELECTs against equivalent in-memory, read-only fixture tables."""

    def __init__(self, sources, rows):
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        self.connection.create_function("CONCAT", 2, lambda a, b: None if b is None else a + b)
        self.connection.create_function(
            "SHA2", 2, lambda value, _: None if value is None else hashlib.sha256(value.encode()).hexdigest(),
        )
        self.connection.execute("ATTACH DATABASE ':memory:' AS example_quality")
        for dataset, source in sources.items():
            table = ".".join('"%s"' % part for part in source["table"].split("."))
            columns = source["columns"]
            self.connection.execute("CREATE TABLE %s (%s)" % (
                table, ", ".join('"%s"' % column for column in columns.values()),
            ))
            records = [[row.get(key) for key in columns] for row in rows.get(dataset, ())]
            self.connection.executemany(
                "INSERT INTO %s VALUES (%s)" % (table, ", ".join("?" for _ in columns)), records,
            )
        self.connection.execute("PRAGMA query_only = ON")

    def all(self, sql, args=()):
        if not sql.lstrip().upper().startswith(("SELECT ", "WITH ")):
            raise AssertionError("the module may only read from its sources")
        # SQLite text comparisons already use binary collation by default.
        sql = re.sub(r"\bBINARY\s+(?=CAST\(|%s)", "", sql, flags=re.I)
        sql = re.sub(r"\bCHAR\s+CHARACTER SET utf8mb4\b", "TEXT", sql, flags=re.I)
        args = [value.isoformat(sep=" ") if isinstance(value, dt.datetime) else value for value in args]
        rows = [dict(row) for row in self.connection.execute(sql.replace("%s", "?"), args)]
        for row in rows:
            for field, value in row.items():
                if value and field.endswith(("measured_at", "_at")):
                    row[field] = dt.datetime.fromisoformat(value)
        return rows

    def one(self, sql, args=()):
        rows = self.all(sql, args)
        return rows[0] if rows else None

    def close(self):
        self.connection.close()


class KvalitaTest(unittest.TestCase):
    def configure(self, section=None, db=None):
        self.core = importlib.reload(nexus_core)
        self.core.load_modules(["kvalita"], {"kvalita": section} if section is not None else {})
        self.module = self.core.MODULE_OBJECTS["kvalita"]
        self.app = SimpleNamespace(db=db or NoDatabase(), cfg={}, legacy=None, page_max=200)
        self.core.start_modules(self.app)

    def request(self, path, **params):
        for route in self.core.ROUTES:
            match = route.regex.fullmatch("/kvalita" + path)
            if match:
                query = self.core.parse_params(route, urlencode(params), self.app.page_max)
                ctx = self.core.Ctx(self.app, route, query, match.groupdict(), {}, "test")
                ctx.now = NOW
                status, rows, page = route.fn(ctx)
                self.assertEqual(status, 200)
                return rows, page, ctx.meta_extra
        self.fail("route missing for " + path)

    def assert_state(self, state):
        self.assertTrue({"value", "measured_at", "source", "freshness"} <= state.keys(), state)
        self.assertTrue(state["source"])
        self.assertIn(state["freshness"], ("fresh", "stale", "unverified_24h", "unknown"))
        if state["value"] is None:
            self.assertTrue(state["reason"])
        else:
            self.assertTrue(state["measured_at"], state)

    def test_routes_and_openapi(self):
        self.configure()
        routes = [r for r in self.core.ROUTES if r.name.startswith("kvalita.")]
        self.assertEqual({r.template for r in routes}, {"/kvalita" + path for path in PATHS})
        self.assertTrue(all(r.auth == "d1" and not r.audit for r in routes))
        generated = self.core.openapi()
        saved = json.loads((ROOT / "core/openapi-kvalita.json").read_text(encoding="utf-8"))
        self.assertIn("Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md", saved.pop("x-license"))
        self.assertEqual(saved, generated)
        self.assertEqual(generated["info"]["x-nexus-modules"], ["kvalita"])
        for path in PATHS:
            self.assertEqual(set(generated["paths"]["/kvalita" + path]), {"get"})

    def test_template_passes_core_validation_and_rejects_invalid_mappings(self):
        self.configure()
        section = template_config()
        self.assertEqual(self.module.validate_config(section), [])
        config = json.loads((ROOT / "deploy/templates/core.example.json").read_text(encoding="utf-8"))
        config.update(modules=["kvalita"], module_config={"kvalita": section})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "core.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            fresh = importlib.reload(nexus_core)
            self.assertEqual(fresh.main(["--config", str(path), "--check"]), 0)
        for field, value in (("table", "some.table; other"), ("table", "a.b.c"), ("columns", {})):
            invalid = copy.deepcopy(section)
            invalid["sources"]["kpis"][field] = value
            self.assertTrue(self.module.validate_config(invalid), (field, value))
        invalid = copy.deepcopy(section)
        invalid["sources"]["rules"]["columns"]["content"] = "secret_value"
        self.assertTrue(self.module.validate_config(invalid))

    def test_waiting_for_unmapped_sources(self):
        self.configure()
        for path in sorted(p for p in PATHS if "{" not in p):
            with self.subTest(path=path):
                data, page, meta = self.request(path)
                self.assertEqual(data, [])
                self.assertIsNone(page["next_cursor"])
                self.assert_state(meta["kvalita"])
                self.assertIsNone(meta["kvalita"]["value"])
                self.assertEqual(meta["kvalita"]["reason"], "waiting_for_source")
        data, page, meta = self.request("/rules/demo")
        self.assertIsNone(data)
        self.assertIsNone(page)
        self.assertEqual(meta["kvalita"]["reason"], "waiting_for_source")

    def test_configured_source_failure_returns_a_safe_missing_state(self):
        config = template_config()
        error = nexus_core.pymysql.OperationalError(1146, "synthetic technical detail")

        class UnavailableDatabase:
            def all(self, *_):
                raise error

            one = all

        self.configure(config, UnavailableDatabase())
        for path, expected in (("/risks", []), ("/rules/demo", None)):
            data, _, meta = self.request(path)
            self.assertEqual(data, expected)
            self.assertEqual(meta["kvalita"]["reason"], "source_unavailable")
            self.assertNotIn("synthetic technical detail", json.dumps(meta))

    def test_synthetic_sources_and_related_details(self):
        self.configure({"adapter": "synthetic"})
        for path in sorted(p for p in PATHS if "{" not in p):
            with self.subTest(path=path):
                data, _, meta = self.request(path)
                self.assertTrue(data)
                self.assert_state(meta["kvalita"])
                for row in data:
                    for value in row.values():
                        self.assert_state(value)
        rows, _, _ = self.request("/nonconformities")
        for field, path in (("risk_key", "/risks/"), ("rule_key", "/rules/")):
            relation = next(row[field]["value"] for row in rows if row[field]["value"] is not None)
            detail, _, _ = self.request(path + relation)
            self.assertEqual(detail["key"]["value"], relation)
        with self.assertRaises(self.core.ApiError) as caught:
            self.request("/rules/does-not-exist")
        self.assertEqual(caught.exception.status, 404)

    def test_cursor_is_opaque_stable_and_bound_to_the_route(self):
        self.configure({"adapter": "synthetic"})
        data, page, _ = self.request("/kpis", limit=1)
        cursor = page["next_cursor"]
        route_name = "kvalita.kpis"
        self.assertNotIn(data[0]["key"]["value"], self.core.convert("cursor", cursor, "cursor", route_name)[0])
        self.assertEqual(cursor, self.request("/kpis", limit=1)[1]["next_cursor"])
        with self.assertRaises(self.core.ApiError) as caught:
            self.request("/risks", cursor=cursor)
        self.assertEqual(caught.exception.status, 400)

    def test_sql_latest_records_status_owner_and_active_scope(self):
        config = template_config()
        recent = "2026-11-30 11:59:00"
        old = "2026-11-28 11:59:00"
        rows = {
            "kpis": [
                dict(key="a", title="Delivery", target=7, unit="count", measured_at=recent),
                dict(key="b", title="Coverage", target=9, unit="count", measured_at=recent),
                dict(key="c", title="Volume", target=11, unit="count", measured_at=None),
            ],
            "measurements": [
                dict(id=1, kpi_key="a", value=17, measured_at=old),
                dict(id=2, kpi_key="a", value=10, measured_at=recent),
                dict(id=3, kpi_key="a", value=0, measured_at=recent),
                dict(id=4, kpi_key="a", value=81, measured_at=None),
                dict(id=5, kpi_key="c", value=4, measured_at=old),
                dict(id=6, kpi_key="a", value=91, measured_at="2026-11-30 12:01:00"),
            ],
            "nonconformities": [
                dict(key="a", title="Process check", status="open", owner="Fixture role 1", open=1,
                     measured_at=recent, risk_key="a", rule_key="a"),
                dict(key="b", title="Record check", status="in_progress", owner="Fixture role 2", open=1,
                     measured_at=recent),
                dict(key="c", title="Closed check", status="closed", owner="Fixture role 2", open=0,
                     measured_at=recent),
            ],
            "risks": [dict(key="a", title="Continuity", status="open", level="high",
                           owner="Fixture role 1", measured_at=recent)],
            "rules": [
                dict(key="a", title="Policy check", status="active", active=1,
                     effective_date="2026-11-01", content="Record the outcome.", measured_at=recent),
                dict(key="b", title="Previous policy", status="retired", active=0, measured_at=old),
            ],
        }
        db = SourceDatabase(config["sources"], rows)
        self.addCleanup(db.close)
        self.configure(config, db)
        items, first, _ = self.request("/kpis", limit=1)
        self.assertEqual(items[0]["value"]["value"], 0)
        self.assertNotEqual(items[0]["value"]["source"], items[0]["target"]["source"])
        remaining, last, _ = self.request("/kpis", limit=2, cursor=first["next_cursor"])
        self.assertIsNone(last["next_cursor"])
        self.assertIsNone(remaining[0]["value"]["value"])
        self.assertIsNone(remaining[1]["target"]["value"])
        self.assertEqual(remaining[1]["value"]["freshness"], "unverified_24h")
        for key in ("target", "value"):
            self.assert_state(remaining[1][key])
        findings, _, meta = self.request("/nonconformities", filters=1)
        self.assertEqual([r["key"]["value"] for r in findings], ["a", "b"])
        self.assertNotIn("Fixture role", json.dumps(findings))
        criteria = meta["kvalita_filters"]
        self.assertEqual({state["value"] for state in criteria["status"]}, {"open", "in_progress"})
        owner = findings[0]["owner"]["value"]["filter"]
        filtered, _, _ = self.request("/nonconformities", owner=owner, status="open")
        self.assertEqual([r["key"]["value"] for r in filtered], ["a"])
        filtered, _, _ = self.request("/nonconformities", owner=owner, status="in_progress")
        self.assertEqual(filtered, [])
        rule, _, _ = self.request("/rules/" + findings[0]["rule_key"]["value"])
        self.assertEqual(rule["content"]["value"], "Record the outcome.")
        active, _, _ = self.request("/rules")
        self.assertEqual([r["key"]["value"] for r in active], ["a"])
        retired, _, _ = self.request("/rules/b")
        self.assertEqual(retired["status"]["value"], "retired")


if __name__ == "__main__":
    unittest.main()
