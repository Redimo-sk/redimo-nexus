# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Exercise registered route handlers with synthetic data and an offline SQL recorder."""
import datetime as dt
import importlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from urllib.parse import urlencode

CORE = Path(__file__).resolve().parents[1]
ROOT = CORE.parent
sys.path.insert(0, str(CORE))
import nexus_core

SOURCE = "znalosti.records"
PREFIX = "/znalosti"
NOW = dt.datetime(2026, 1, 15, 8, 0, 30)
MODULE_CONFIG = json.loads((ROOT / "deploy/templates/znalosti.core.example.json").read_text())
DB_CONFIG = MODULE_CONFIG["module_config"]["znalosti"]


class Recorder:
    def __init__(self, rows=None, problem=None):
        self.rows = [] if rows is None else rows
        self.problem = problem
        self.calls = []

    def all(self, sql, args):
        self.calls.append((" ".join(sql.split()), args))
        if self.problem is not None:
            raise self.problem
        return self.rows


class KnowledgeTest(unittest.TestCase):
    def load(self, section=None):
        self.core = importlib.reload(nexus_core)
        self.core.load_modules(["znalosti"], {"znalosti": {} if section is None else section})
        self.expected_source = "znalosti.synthetic" if (section or {}).get("adapter") == "synthetic" else SOURCE
        return self.core.MODULE_OBJECTS["znalosti"]

    def setUp(self):
        self.load({"adapter": "synthetic"})

    def request(self, path, params=None, db=None, page_max=200):
        app = SimpleNamespace(db=db, page_max=page_max, cfg={}, legacy=None)
        for route in self.core.ROUTES:
            if route.template.startswith(PREFIX) and (match := route.regex.fullmatch(PREFIX + path)):
                parsed = self.core.parse_params(route, urlencode(params or {}), app.page_max)
                ctx = self.core.Ctx(app, route, parsed, match.groupdict(), {"trust": "D1"}, "test-read")
                ctx.now = NOW
                status, data, page = route.fn(ctx)
                self.assertEqual(status, 200)
                return data, page, ctx.meta_extra
        self.fail("module has no matching route")

    def assert_state(self, state, value, freshness="fresh", reason=None):
        self.assertEqual(state["value"], value)
        self.assertEqual(state["source"], self.expected_source)
        self.assertEqual(state["freshness"], freshness)
        self.assertEqual(state.get("reason"), reason)
        self.assertEqual(set(state), {"value", "source", "freshness", "measured_at"} | ({"reason"} if reason else set()))
        if freshness == "unknown":
            self.assertIsNone(state["measured_at"])
        else:
            self.assertTrue(state["measured_at"].endswith("Z"))

    def test_registered_routes_openapi_is_current(self):
        self.load()
        routes = [route for route in self.core.ROUTES if route.name.startswith("znalosti.")]
        self.assertEqual({route.template for route in routes},
                         {PREFIX + path for path in ("/records", "/records/{id}", "/overview")})
        self.assertTrue(all(route.auth == "d1" and route.sensitive and not route.audit for route in routes))
        records = next(route for route in routes if route.name == SOURCE)
        self.assertEqual(records.params["q"][0], self.core.QTEXT[0])
        self.assertEqual(records.params["limit"][0], "int:1:50")
        published = json.loads((CORE / "openapi-znalosti.json").read_text())
        published.pop("x-license")
        self.assertEqual(published, self.core.openapi())
        self.assertTrue(all(set(ops) == {"get"} for ops in published["paths"].values()))

    def test_example_config_uses_normal_core_configuration(self):
        cfg = json.loads((ROOT / "deploy/templates/core.example.json").read_text())
        cfg.update(MODULE_CONFIG)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "core.json"
            path.write_text(json.dumps(cfg))
            checked, problems = self.core.load_config(path)
        self.assertEqual(problems, [])
        self.load(checked["module_config"]["znalosti"])

    def test_config_refuses_malformed_mappings(self):
        for section in ([], {"adapter": []}, {"adapter": "synthetic", "columns": {}},
                        {**DB_CONFIG, "records_table": "two.parts"}, {**DB_CONFIG, "schema": None},
                        {**DB_CONFIG, "tags_table": DB_CONFIG["records_table"].upper()},
                        {**DB_CONFIG, "columns": {"id": "record_no"}},
                        {**DB_CONFIG, "columns": {**DB_CONFIG["columns"], "id": "record_no`"}},
                        {**DB_CONFIG, "columns": {**DB_CONFIG["columns"], "id": "APPROVED_TITLE"}},
                        {**DB_CONFIG, "unknown_key": "example"}):
            with self.subTest(section=section), self.assertRaisesRegex(ValueError, "module znalosti configuration"):
                self.load(section)

    def test_search_is_capped_and_keyset_pages_have_no_duplicate(self):
        rows, page, meta = self.request("/records")
        self.assertEqual(len(rows), 50)
        self.assertEqual(page["limit"], 50)
        self.assert_state(meta["znalosti"]["records"], True)
        self.assertNotIn("content", rows[0])
        tail, end, _ = self.request("/records", {"cursor": page["next_cursor"]})
        self.assertIsNone(end["next_cursor"])
        self.assertEqual([int(row["id"]["value"]) for row in rows + tail], list(range(61, 0, -1)))
        limited, page, _ = self.request("/records", {"limit": 50}, page_max=8)
        self.assertEqual((len(limited), page["limit"]), (8, 8))

    def test_fulltext_matches_body_and_filters_combine(self):
        rows, _, _ = self.request("/records", {"q": "mAInTEnAncE", "tag": "guide",
                                               "from": "2026-01-03", "to": "2026-01-03"})
        self.assertEqual([row["id"]["value"] for row in rows], ["48", "33", "18", "3"])
        self.assertTrue(all(row["date"]["value"] == "2026-01-03" for row in rows))
        rows, page, meta = self.request("/records", {"q": "unmatched"})
        self.assertEqual(rows, [])
        self.assertIsNone(page["next_cursor"])
        self.assert_state(meta["znalosti"]["records"], True)

    def test_invalid_filters_and_cursor(self):
        invalid = ({"q": "x" * 81}, {"limit": 51}, {"from": "2026-02-30"}, {"from": "20260101"},
                   {"from": "2026-01-02", "to": "2026-01-01"}, {"tag": "two tags"},
                   {"cursor": self.core.enc_cursor(SOURCE, [True])},
                   {"cursor": self.core.enc_cursor(SOURCE, [0])},
                   {"cursor": self.core.enc_cursor(SOURCE, [1, 2])},
                   {"cursor": self.core.enc_cursor("another.list", [1])})
        for params in invalid:
            with self.subTest(params=params), self.assertRaises(self.core.ApiError) as raised:
                self.request("/records", params)
            self.assertEqual(raised.exception.status, 400)

    def test_detail_has_verified_masked_values_and_distinguishes_missing(self):
        row, page, _ = self.request("/records/15")
        self.assertIsNone(page)
        self.assert_state(row["title"], "Sample knowledge record 15")
        self.assert_state(row["tags"], ["guide", "operations"])
        self.assert_state(row["date"], "2026-01-15")
        self.assert_state(row["author"], "reviewer")
        self.assert_state(row["content"], "An invented note about maintenance.")
        past, _, _ = self.request("/records/1")
        self.assert_state(past["content"], "An invented note about observations.", "unverified_24h")
        with self.assertRaises(self.core.ApiError) as raised:
            self.request("/records/999")
        self.assertEqual(raised.exception.status, 404)

    def test_overview_uses_actual_counts_and_empty_groups(self):
        data, page, _ = self.request("/overview", {"tag": "guide", "from": "2026-01-03", "to": "2026-01-03"})
        self.assertIsNone(page)
        for item, tag in zip(data["tags"]["value"], ("guide", "operations"), strict=True):
            self.assert_state(item["tag"], tag)
            self.assert_state(item["count"], 4)
        self.assert_state(data["dates"]["value"][0]["date"], "2026-01-03")
        self.assert_state(data["dates"]["value"][0]["count"], 4)
        self.assert_state(data["tags_truncated"], False)
        empty, _, _ = self.request("/overview", {"tag": "unmatched"})
        self.assert_state(empty["tags"], [])
        self.assert_state(empty["dates"], [])

    def test_waiting_distinguishes_an_absent_source_from_an_empty_result(self):
        self.load()
        data, page, meta = self.request("/records")
        self.assertEqual(data, [])
        self.assertIsNone(page["next_cursor"])
        self.assert_state(meta["znalosti"]["records"], None, "unknown", "no_source")
        overview, _, _ = self.request("/overview")
        for key in ("tags", "dates", "tags_truncated", "dates_truncated"):
            self.assert_state(overview[key], None, "unknown", "no_source")
        with self.assertRaises(self.core.ApiError) as raised:
            self.request("/records/1")
        self.assertEqual(raised.exception.status, 503)

    def test_database_search_binds_values_and_excludes_content_from_list(self):
        self.load(DB_CONFIG)
        db = Recorder()
        q = "punctuation ' % and _"
        cursor = self.core.enc_cursor(SOURCE, [17])
        self.request("/records", {"q": q, "tag": "guide", "from": "2026-01-03", "to": "2026-01-03",
                                  "cursor": cursor, "limit": 5}, db)
        [(sql, args)] = db.calls
        self.assertTrue(sql.startswith("SELECT "))
        self.assertIn("FROM `example_source`.`record_source` r", sql)
        self.assertIn("EXISTS (SELECT 1 FROM `example_source`.`tag_source`", sql)
        self.assertIn("MATCH (r.`approved_title`, r.`approved_text`) AGAINST (%s IN NATURAL LANGUAGE MODE)", sql)
        self.assertIn("r.`record_no` < %s ORDER BY r.`record_no` DESC LIMIT %s", sql)
        self.assertNotIn("r.`approved_text`", sql.split(" WHERE EXISTS")[0])
        self.assertNotIn(q, sql)
        self.assertEqual(args, ["guide", dt.date(2026, 1, 3), dt.date(2026, 1, 3), q, 17, 6])

    def test_database_detail_preserves_wide_id_and_masks_or_withholds_fields(self):
        self.load(DB_CONFIG)
        wide_id = 9007199254740993
        db = Recorder([{"id": wide_id, "title": "Invented note", "date": None,
                        "verified_at": NOW - dt.timedelta(minutes=5), "tags": '["guide"]', "author": "assistant",
                        "content": "Start of a sample note.\nName: Sample Placeholder", "ignored": "unused"}])
        data, _, _ = self.request("/records/" + str(wide_id), db=db)
        [(sql, args)] = db.calls
        self.assertIn("r.`approved_text` AS `content`", sql)
        self.assertIn("r.`record_no` = %s", sql)
        self.assertEqual(args, [wide_id])
        self.assert_state(data["id"], str(wide_id))
        self.assert_state(data["content"], "Start of a sample note.\n[…]", "stale")
        self.assert_state(data["date"], None, "stale", "not_available")
        self.assertNotIn("ignored", data)
        db.rows[0].update(content="Password: text withheld", tags="[]")
        data, _, _ = self.request("/records/" + str(wide_id), db=db)
        self.assert_state(data["content"], None, "stale", "protected")
        self.assert_state(data["tags"], [], "stale")
        db.rows[0]["verified_at"] = None
        data, _, _ = self.request("/records/" + str(wide_id), db=db)
        self.assert_state(data["title"], None, "unknown", "not_verified")
        self.assert_state(data["date"], None, "unknown", "not_available")

    def test_database_overview_is_bounded_and_one_statement(self):
        self.load(DB_CONFIG)
        db = Recorder([{"kind": "tag", "bucket": f"sample-{n:02}", "count": 1} for n in range(51)] +
                      [{"kind": "date", "bucket": "2026-01-03", "count": 2}])
        data, _, _ = self.request("/overview", {"to": "2026-01-05", "tag": "guide"}, db)
        [(sql, args)] = db.calls
        self.assertTrue(sql.startswith("WITH matching AS ( SELECT "))
        self.assertIn("GROUP BY t.`approved_tag`", sql)
        self.assertIn("GROUP BY record_date", sql)
        self.assertEqual(args, ["guide", dt.date(2026, 1, 5), 51, 51])
        self.assertEqual(len(data["tags"]["value"]), 50)
        self.assert_state(data["tags_truncated"], True)
        self.assert_state(data["dates_truncated"], False)

    def test_database_dependency_failure_has_no_source_detail(self):
        self.load(DB_CONFIG)
        db = Recorder(problem=self.core.pymysql.err.ProgrammingError("local configuration detail"))
        with self.assertRaises(self.core.ApiError) as raised:
            self.request("/records", db=db)
        err = raised.exception
        self.assertEqual((err.status, err.code, err.retryable), (503, "dependency_down", True))
        self.assertNotIn("local configuration detail", err.detail)


if __name__ == "__main__":
    unittest.main()
