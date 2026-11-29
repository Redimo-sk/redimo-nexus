#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
"""Unit tests of the module sales without a database: masking of keys and values, positions, configuration rules, the overview of the areas."""
import importlib.util
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.dirname(HERE)
sys.path.insert(0, CORE)

AREAS = ("clients", "opportunities", "offers", "orders", "contracts", "prices")
BRANCHES = [{"key": "redimo", "label": "Redimo"}, {"key": "arealis"}]


def load():
    spec = importlib.util.spec_from_file_location("nc_units_sales", os.path.join(CORE, "nexus_core.py"))
    nc = importlib.util.module_from_spec(spec)
    sys.modules["nc_units_sales"] = nc
    spec.loader.exec_module(nc)
    section = {"branches": BRANCHES, "areas": {a: {"adapter": "synthetic"} for a in AREAS}}
    nc.load_modules(["sales"], {"sales": section})
    return nc, sys.modules["nexus_module_sales"]


NC, PKG = load()
M = PKG.masking
R = sys.modules[PKG.__name__ + ".routes"]  # the package function routes() hides the submodule attribute


class Ctx:
    def __init__(self):
        self.now = NC.utcnow()
        self.meta_extra = {}


class MaskingTest(unittest.TestCase):
    def scrub(self, o):
        st = {"dropped_keys": 0, "masked_values": 0}
        return M.scrub(NC, o, st), st

    def test_forbidden_keys_are_dropped(self):
        out, st = self.scrub({"key": "cl-1", "email": "x", "contact_email": "y", "phone": "z", "raw_payload": "p", "Token": "t", "nested": {"iban": "q", "ok": 1}})
        self.assertEqual(out, {"key": "cl-1", "nested": {"ok": 1}})
        self.assertEqual(st["dropped_keys"], 6)

    def test_values_are_masked(self):
        out, _ = self.scrub({"a": "write to someone@example.org from 192.0.2.77 and 2001:db8::7 at SK3112000000198742637541"})
        for bad in ("someone@example.org", "192.0.2.77", "2001:db8::7", "SK3112000000198742637541"):
            self.assertNotIn(bad, out["a"])

    def test_times_and_versions_are_not_taken_for_addresses(self):
        out, _ = self.scrub({"t": "2026-11-29T18:00:00.000Z", "d": "18:00:00", "v": "1.2.3", "pl": "pc1-99f8e798335ef548"})
        self.assertEqual(out, {"t": "2026-11-29T18:00:00.000Z", "d": "18:00:00", "v": "1.2.3", "pl": "pc1-99f8e798335ef548"})

    def test_depth_is_limited(self):
        deep = cur = {}
        for _ in range(20):
            cur["x"] = {}
            cur = cur["x"]
        with self.assertRaises(M.Refused):
            self.scrub(deep)


class PositionTest(unittest.TestCase):
    def test_clean_positions(self):
        self.assertEqual(R._clean_pos([5]), [5])
        self.assertEqual(R._clean_pos(["k" * 80]), ["k" * 80])
        for bad in ([True], ["k" * 81], ["192.0.2.77"], ["2001:db8::7"], [1, 2, 3], [-1], [10 ** 18], ["a b"], ["x\n"], [None], "5", [{"a": 1}]):
            with self.assertRaises(RuntimeError, msg=repr(bad)):
                R._clean_pos(bad)

    def test_int_pos(self):
        self.assertEqual(PKG.base.int_pos([7]), 7)
        self.assertIsNone(PKG.base.int_pos(None))
        for bad in ([True], [-1], ["1"], [1, 2], "x"):
            with self.assertRaises(ValueError):
                PKG.base.int_pos(bad)


class ConfigTest(unittest.TestCase):
    good = {"branches": BRANCHES, "areas": {"clients": {"adapter": "synthetic"}}}

    def test_good_and_bad_sections(self):
        self.assertEqual(PKG.validate_config(self.good), [])
        self.assertEqual(PKG.validate_config({}), [], "an empty section loads (OpenAPI text); the start refuses it")
        bad_sections = [
            {"branches": BRANCHES, "areas": {}},
            {"branches": BRANCHES, "areas": {"nonsense": {"adapter": "synthetic"}}},
            {"branches": BRANCHES, "areas": {"orders": {"adapter": "nonsense"}}},
            {"areas": self.good["areas"]},
            {"branches": [], "areas": self.good["areas"]},
            {"branches": [{"key": "Bad Key"}], "areas": self.good["areas"]},
            {"branches": [{"key": "redimo"}, {"key": "redimo"}], "areas": self.good["areas"]},
            {"branches": [{"key": "redimo", "label": "<b>x</b>"}], "areas": self.good["areas"]},
            {"branches": BRANCHES, "page": None, "areas": self.good["areas"]},
            {"branches": BRANCHES, "page": {"max": 5000}, "areas": self.good["areas"]},
            {"branches": BRANCHES, "requests_per_minute": 0, "areas": self.good["areas"]},
            {"branches": BRANCHES, "requests_per_minute": True, "areas": self.good["areas"]},
            "text", {"branches": BRANCHES, "areas": "x"},
            {"branches": BRANCHES, "areas": self.good["areas"], "page_size": 5},
            {"branches": BRANCHES, "areas": {"clients": {"adapter": ["synthetic"]}}},
            {"branches": BRANCHES, "areas": {"clients": {"adapter": "synthetic", "leak_test": "yes"}}},
            {"branches": BRANCHES, "areas": {"clients": {"adapter": "waiting", "extra": 1}}},
            {"branches": BRANCHES, "page": {"default": 80, "max": 50}, "areas": self.good["areas"]},
            {"branches": [{"key": 7}], "areas": self.good["areas"]},
            {"branches": [{"key": "redimo", "color": "red"}], "areas": self.good["areas"]},
            {"branches": [{"key": "b%02d" % i} for i in range(25)], "areas": self.good["areas"]},
        ]
        for bad in bad_sections:
            self.assertTrue(PKG.validate_config(bad), repr(bad))

    def test_start_refuses_an_empty_section(self):
        api = type("Api", (), {"config": {}, "core": NC})
        PKG._STATE["api"] = api
        with self.assertRaises(ValueError):
            PKG.start(object())


class OverviewTest(unittest.TestCase):
    def build(self, areas):
        cfg = {"branches": BRANCHES, "areas": areas}
        return PKG.Sales(NC, None, cfg)

    def test_every_area_is_listed_in_the_fixed_order(self):
        s = self.build({"clients": {"adapter": "synthetic"}, "orders": {"adapter": "waiting"}})
        ov = s.overview(Ctx())
        self.assertEqual([a["area"] for a in ov["areas"]], list(AREAS))
        by = {a["area"]: a for a in ov["areas"]}
        self.assertEqual(by["clients"]["state"], "live")
        self.assertEqual(by["clients"]["total"], 6)
        self.assertEqual(by["orders"]["state"], "waiting")
        self.assertEqual(by["offers"]["state"], "unconfigured")
        self.assertEqual([b["key"] for b in ov["branches"]], ["redimo", "arealis"])

    def test_a_broken_adapter_does_not_take_the_overview_down(self):
        class Broken(PKG.base.Provider):
            def stats(self, args):
                raise RuntimeError("boom")

        PKG.ADAPTERS["broken_test"] = Broken
        try:
            s = self.build({"clients": {"adapter": "broken_test"}, "orders": {"adapter": "synthetic"}})
            by = {a["area"]: a for a in s.overview(Ctx())["areas"]}
            self.assertEqual((by["clients"]["state"], by["clients"]["reason"]), ("unavailable", "adapter_error"))
            self.assertEqual(by["orders"]["state"], "live")
        finally:
            PKG.ADAPTERS.pop("broken_test", None)

    def test_hostile_stats_are_cleaned(self):
        class Hostile(PKG.base.Provider):
            def stats(self, args):
                return PKG.base.Result({"state": "live", "total": "9", "by_status": {"a b": 1, "ok": True, "fine": 3, "192.0.2.5": 2}, "by_branch": "x",
                                        "activity_at": None}, None, NC.utcnow(), "192.0.2.5")

        PKG.ADAPTERS["hostile_test"] = Hostile
        try:
            s = self.build({"clients": {"adapter": "hostile_test"}})
            e = {a["area"]: a for a in s.overview(Ctx())["areas"]}["clients"]
            self.assertEqual((e["state"], e["total"], e["by_status"], e["by_branch"], e["source"]), ("live", None, {"other": 3}, {}, "hostile_test"))
        finally:
            PKG.ADAPTERS.pop("hostile_test", None)


class WaitingTest(unittest.TestCase):
    def test_waiting_adapter(self):
        prov = PKG.waiting.WaitingProvider(NC, None, {})
        res = prov.orders({}, 50, None)
        self.assertEqual((res.data, res.next_pos, res.reason), ([], None, "waiting_for_source"))
        with self.assertRaises(PKG.base.NotFound):
            prov.order("or-1")
        self.assertEqual(prov.stats({}).data["state"], "waiting")


class SyntheticTest(unittest.TestCase):
    def test_every_row_keeps_the_contract(self):
        S = PKG.shapes
        prov = PKG.synthetic.SyntheticProvider(NC, None, {"area": "clients"})
        for name, op in (("sales.clients", "clients"), ("sales.opportunities", "opportunities"), ("sales.offers", "offers"), ("sales.orders", "orders"),
                         ("sales.contracts", "contracts"), ("sales.price_lists", "price_lists"), ("sales.templates", "templates")):
            res = getattr(prov, op)({}, 100, None)
            self.assertTrue(res.data, name)
            self.assertEqual(S.problems(name, res.data), [], name)

    def test_paging_is_complete_and_stable(self):
        prov = PKG.synthetic.SyntheticProvider(NC, None, {"area": "orders"})
        seen, pos = [], None
        for _ in range(10):
            res = prov.orders({}, 4, pos)
            seen += [r["key"] for r in res.data]
            pos = res.next_pos
            if not pos:
                break
        self.assertEqual(seen, sorted(set(seen), reverse=True))
        self.assertEqual(len(seen), 6)


class HardeningTest(unittest.TestCase):
    def scrub(self, o):
        st = {"dropped_keys": 0, "masked_values": 0}
        return M.scrub(NC, o, st), st

    def test_keys_are_dropped_never_masked_and_kept(self):
        keys = {"192.0.2.77": 1, "192.0.2.78": 2, "someone@example.org": 3, "2001:db8::7": 4, "has space": 5, "x" * 81: 6, 7: 8, "": 9, "ok_key-1.2:3": 10}
        out, st = self.scrub(keys)
        self.assertEqual(out, {"ok_key-1.2:3": 10})
        self.assertEqual(st["dropped_keys"], 8)

    def test_ipv6_forms_are_masked(self):
        for text, needle in (("2001:db8::7", "db8"), ("fe80::1", "fe80"), ("::1", "::1"), ("2001:db8:0:0:0:0:0:7", "2001"), ("::ffff:192.0.2.1", "192.0.2.1"),
                             ("2001:db8::", "db8"), ("see 2001:db8::7.", "db8")):
            out, _ = self.scrub({"a": text})
            self.assertNotIn(needle, out["a"], text)

    def test_a_value_on_the_cut_is_masked_before_the_cut(self):
        out, _ = self.scrub({"a": "x" * (M.MAX_TEXT - 6) + " 192.0.2.77 and more text", "b": "x" * (M.MAX_TEXT - 8) + " someone@example.org tail"})
        self.assertNotIn("192", out["a"])
        self.assertNotIn("someone", out["b"])
        self.assertLessEqual(len(out["a"]), M.MAX_TEXT + 1)

    def test_the_size_of_an_answer_is_bounded(self):
        for big in (list(range(M.MAX_ITEMS + 1)), [[0] * 200 for _ in range(250)], {"a": object()}):
            with self.assertRaises(M.Refused):
                self.scrub(big)
        out, _ = self.scrub({"a": float("nan"), "b": 1.5})
        self.assertEqual(out, {"a": None, "b": 1.5})

    def test_conform_keeps_the_contract_only(self):
        st = {"dropped_keys": 0, "masked_values": 0}
        row = M.conform({"key": "a", "title": "t", "assigned_agent": "x", "summary": "s", "nested": {"a": 1}, "skills": ["x"]}, PKG.shapes.allowed("sales.opportunities"), st)
        self.assertEqual(row, {"key": "a", "title": "t"})
        self.assertEqual(st["dropped_keys"], 4)
        with self.assertRaises(M.Refused):
            M.conform("text", frozenset(), st)


class RouteHelpersTest(unittest.TestCase):
    def test_a_cursor_is_bound_to_the_list(self):
        bind = R._bind("sales.orders", {"branch": ["arealis"]})
        self.assertNotEqual(bind, R._bind("sales.orders", {"branch": ["redimo"]}))
        self.assertNotEqual(bind, R._bind("sales.contracts", {"branch": ["arealis"]}))
        self.assertEqual(R._read_pos(NC, [4, bind], bind), [4])
        self.assertEqual(R._read_pos(NC, ["k", 3, bind], bind), ["k", 3])
        self.assertIsNone(R._read_pos(NC, None, bind))
        for bad in ([4], [4, "b.other"], [bind], [4, 5, 6, bind], "x", [{"a": 1}, bind], [True, bind], ["192.0.2.77", bind]):
            with self.assertRaises(NC.ApiError, msg=repr(bad)):
                R._read_pos(NC, bad, bind)

    def test_metadata_come_from_closed_lists(self):
        def res(reason):
            return PKG.base.Result([], None, NC.utcnow(), "192.0.2.77", reason)

        self.assertEqual(R._reason(res("waiting_for_source")), "waiting_for_source")
        self.assertEqual(R._reason(res("peer 192.0.2.77")), "unspecified")
        self.assertEqual(R._reason(res(["x"])), "unspecified")
        self.assertIsNone(R._reason(res(None)))
        import datetime as dt
        self.assertIsNone(R._when("2026-11-29T10:00:00"))
        aware = dt.datetime(2026, 11, 29, 12, 0, tzinfo=dt.timezone(dt.timedelta(hours=1)))
        self.assertEqual(R._when(aware), dt.datetime(2026, 11, 29, 11, 0))

    def test_the_states_of_the_filters_are_the_closed_lists_of_the_overview(self):
        self.assertEqual(R.STATUS_OF["opportunities"][0], "new")
        self.assertIn("won", R.STATUS_OF["opportunities"])
        self.assertNotIn("prices", R.STATUS_OF)


class ArchiveTest(unittest.TestCase):
    def test_archive_state_and_stopped_date(self):
        s = PKG.Sales(NC, None, {"branches": BRANCHES, "areas": {"opportunities": {"adapter": "synthetic"}, "clients": {"adapter": "synthetic"}}})
        by = {a["area"]: a for a in s.overview(Ctx())["areas"]}
        self.assertEqual((by["opportunities"]["state"], by["opportunities"]["stopped_at"]), ("archive", "2026-11-22"))
        self.assertEqual((by["clients"]["state"], by["clients"]["stopped_at"]), ("live", None))
        self.assertIsNone(by["offers"]["stopped_at"])

    def test_only_a_real_date_is_taken_over(self):
        import datetime as dt

        class Stopped(PKG.base.Provider):
            value = None

            def stats(self, args):
                return PKG.base.Result({"state": "archive", "stopped_at": type(self).value, "total": 1}, None, NC.utcnow(), "x")

        PKG.ADAPTERS["stopped_test"] = Stopped
        try:
            s = PKG.Sales(NC, None, {"branches": BRANCHES, "areas": {"opportunities": {"adapter": "stopped_test"}}})
            for val, want in (("2026-11-22", "2026-11-22"), (dt.date(2026, 11, 22), "2026-11-22"), ("2026-13-45", None), ("20261122", None), ("2026-11-22T10:00", None),
                              ("2026-11-2", None), ("x", None), (5, None), (None, None), (dt.datetime(2026, 11, 22, 1), None)):
                Stopped.value = val
                e = {a["area"]: a for a in s.overview(Ctx())["areas"]}["opportunities"]
                self.assertEqual((e["state"], e["stopped_at"]), ("archive", want), repr(val))
        finally:
            PKG.ADAPTERS.pop("stopped_test", None)

    def test_an_unknown_state_is_unavailable(self):
        class Weird(PKG.base.Provider):
            def stats(self, args):
                return PKG.base.Result({"state": "weird", "total": 5}, None, NC.utcnow(), "x")

        PKG.ADAPTERS["weird_test"] = Weird
        try:
            s = PKG.Sales(NC, None, {"branches": BRANCHES, "areas": {"clients": {"adapter": "weird_test"}}})
            e = {a["area"]: a for a in s.overview(Ctx())["areas"]}["clients"]
            self.assertEqual((e["state"], e["reason"], e["total"]), ("unavailable", "adapter_error", None))
        finally:
            PKG.ADAPTERS.pop("weird_test", None)


class OpportunityContractTest(unittest.TestCase):
    def test_opportunities_carry_skills_and_no_agent(self):
        prov = PKG.synthetic.SyntheticProvider(NC, None, {"area": "opportunities"})
        rows = prov.opportunities({}, 100, None).data
        self.assertTrue(rows)
        for r in rows:
            self.assertTrue(r["skills"])
            for never in ("assigned_agent", "summary", "raw_payload", "external_id"):
                self.assertNotIn(never, r)
        self.assertNotIn("assigned_agent", PKG.shapes.SHAPES["sales.opportunities"] + PKG.shapes.SHAPES["sales.opportunity"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
