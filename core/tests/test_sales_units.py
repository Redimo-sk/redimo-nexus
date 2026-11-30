#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Unit tests of the module sales without a database."""
import datetime as dt
import importlib.util
import os
import sys
import unittest
from types import SimpleNamespace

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

    def test_a_partial_statistic_names_its_reason(self):
        class Partial(PKG.base.Provider):
            reason = "partial_result"

            def stats(self, args):
                return PKG.base.Result({"state": "live", "total": 5001, "partial": True}, None, NC.utcnow(), "x", reason=self.reason)

        PKG.ADAPTERS["partial_test"] = Partial
        try:
            s = PKG.Sales(NC, None, {"branches": BRANCHES, "areas": {"clients": {"adapter": "partial_test"}}})
            e = {a["area"]: a for a in s.overview(Ctx())["areas"]}["clients"]
            self.assertEqual((e["state"], e["reason"], e["total"]), ("live", "partial_result", 5001))
            self.assertIn("partial_result", PKG.base.REASONS)
            Partial.reason = "a_free_text_of_an_adapter"  # a reason outside the closed list is never passed on
            e = {a["area"]: a for a in s.overview(Ctx())["areas"]}["clients"]
            self.assertEqual((e["state"], e["reason"], e["total"]), ("live", "unspecified", 5001))
        finally:
            PKG.ADAPTERS.pop("partial_test", None)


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


import contextlib
import io


class Ipv6Test(unittest.TestCase):
    def masked(self, v):
        return M.scrub(NC, {"a": v}, {"dropped_keys": 0, "masked_values": 0})["a"]

    def test_every_form_of_an_address_is_masked(self):
        for text, want in (("::", "[ip]"), ("::1", "[ip]"), ("1::", "[ip]"), ("fe80::1", "[ip]"), ("2001:db8::7", "[ip]"), ("::ffff:192.0.2.1", "[ip]"),
                           ("2001:db8:0:0:0:0:0:7", "[ip]"), ("address 2001:db8::7.", "address [ip]."), ("from :: to ::1", "from [ip] to [ip]"), ("(::)", "([ip])"),
                           ("192.0.2.77:8080", "[ip]:8080"), ("2001:db8::7.example", "[ip].example"), ("fe80::1.local", "[ip].local"),
                           ("::ffff:192.0.2.1.example", "[ip].example"), ("see 2001:db8::7.example.org now", "see [ip].example.org now"), ("2001:db8::7.5", "[ip].5")):
            self.assertEqual(self.masked(text), want, text)

    def test_times_versions_and_text_are_left_alone(self):
        for text in ("12:30:00", "18:00:00.000", "1.2.3", "v1.2.3-4", "aa:bb:cc:dd:ee:ff", "std::string", "Namespace::Name", "2026-11-29T18:00:00.000Z",
                     "pc1-99f8e798335ef548", "Example: web", "10:5", "a:b", "Ratio 3:2 of 4:1"):
            self.assertEqual(self.masked(text), text, text)

    def test_a_long_run_is_left_alone(self):
        self.assertNotIn("[ip]", self.masked("ab." * 700 + ":x"))

    def test_has_address(self):
        for yes in ("::", "192.0.2.77", "2001:db8::7", "x 1:: y"):
            self.assertTrue(M.has_address(yes), yes)
        for no in ("12:30:00", "std::string", "1.2.3", ""):
            self.assertFalse(M.has_address(no), no)


class BranchLabelTest(unittest.TestCase):
    area = {"clients": {"adapter": "synthetic"}}

    def test_labels_are_plain_names(self):
        for good in ("Redimo", "Main portal", "Ľudové noviny (SK)", "Arealis / CS", "A&B s.r.o.", "O'Neil-1"):
            self.assertEqual(PKG.validate_config({"branches": [{"key": "redimo", "label": good}], "areas": self.area}), [], good)
        for bad in ("someone@example.org", "http://example.org", "Branch 123456", "192.0.2.77", "<b>x</b>", "x" * 61, "", "a\nb", "a_b", "a:b", "a+b", 5):
            self.assertTrue(PKG.validate_config({"branches": [{"key": "redimo", "label": bad}], "areas": self.area}), repr(bad))

    def test_a_label_that_the_masks_change_is_changed_and_counted_in_both_outputs(self):
        s = PKG.Sales(NC, None, {"branches": [{"key": "redimo", "label": "Write to someone@example.org"}, {"key": "arealis"}], "areas": self.area})
        c1, c2 = Ctx(), Ctx()
        b1 = s.branches_doc(c1)["branches"]
        b2 = s.overview(c2)["branches"]
        for b, c in ((b1, c1), (b2, c2)):
            self.assertNotIn("someone@example.org", str(b))
            self.assertIn("[email]", b[0]["label"])
            self.assertEqual(b[1]["label"], "arealis")
            self.assertGreaterEqual(c.meta_extra["business"]["masking"]["masked_values"], 1)
        self.assertEqual(b1, b2)


class HandlerErrorTest(unittest.TestCase):
    class HCtx:
        def __init__(self, sales):
            self.app = type("App", (), {"sales": sales})()
            self.params, self.args = {}, {}
            self.now = NC.utcnow()
            self.meta_extra = {}

    def run_clients(self, exc):
        class Raiser(PKG.base.Provider):
            def clients(self, args, limit, pos):
                raise type(self).exc

        Raiser.exc = exc
        PKG.ADAPTERS["raiser_test"] = Raiser
        try:
            s = PKG.Sales(NC, None, {"branches": BRANCHES, "areas": {"clients": {"adapter": "raiser_test"}}})
            spec = [sp for sp in R.SPEC if sp[0] == "sales.clients"][0]
            return R.make_handler(NC, spec)(self.HCtx(s))
        finally:
            PKG.ADAPTERS.pop("raiser_test", None)

    def test_only_the_mapped_errors_keep_their_meaning(self):
        for exc, status in ((PKG.base.NotFound(), 404), (PKG.base.Unsupported("x"), 404), (ValueError("bad cursor"), 400)):
            with self.assertRaises(NC.ApiError) as cm:
                self.run_clients(exc)
            self.assertEqual(cm.exception.status, status)

    def test_every_other_error_is_one_fixed_answer(self):
        for exc in (NC.ApiError(418, "teapot", "SECRET BODY"), NC.DependencyDown("SECRET BODY"), PKG.base.ProviderError("SECRET BODY"), RuntimeError("SECRET BODY"),
                    KeyError("SECRET BODY"), PKG.masking.Refused("SECRET BODY")):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), self.assertRaises(NC.DependencyDown) as cm:
                self.run_clients(exc)
            self.assertNotIn("SECRET BODY", str(cm.exception), repr(exc))
            self.assertNotIn("SECRET BODY", buf.getvalue(), repr(exc))
            self.assertIn(type(exc).__name__, buf.getvalue())


class InitFailureTest(unittest.TestCase):
    def test_an_adapter_that_cannot_be_created_does_not_stop_the_others(self):
        class Bad(PKG.base.Provider):
            def __init__(self, core, app, cfg):
                raise RuntimeError("SECRET BODY")

        PKG.ADAPTERS["bad_init_test"] = Bad
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                s = PKG.Sales(NC, None, {"branches": BRANCHES, "areas": {"clients": {"adapter": "bad_init_test"}, "orders": {"adapter": "synthetic"}}})
                by = {a["area"]: a for a in s.overview(Ctx())["areas"]}
            self.assertEqual((by["clients"]["state"], by["clients"]["reason"]), ("unavailable", "adapter_error"))
            self.assertEqual(by["orders"]["state"], "live")
            with self.assertRaises(PKG.base.ProviderError):
                s.provider("clients").clients({}, 10, None)
            self.assertIn("RuntimeError", buf.getvalue())
            self.assertNotIn("SECRET BODY", buf.getvalue())
        finally:
            PKG.ADAPTERS.pop("bad_init_test", None)


class SlowAdapterTest(unittest.TestCase):
    def test_a_slow_adapter_does_not_hold_the_overview(self):
        import time

        class Slow(PKG.base.Provider):
            def stats(self, args):
                time.sleep(1.5)
                return PKG.base.Result({"state": "live", "total": 1}, None, NC.utcnow(), "x")

        PKG.ADAPTERS["slow_test"] = Slow
        old = PKG.OVERVIEW_BUDGET_S
        PKG.OVERVIEW_BUDGET_S = 0.3
        try:
            s = PKG.Sales(NC, None, {"branches": BRANCHES, "areas": {"clients": {"adapter": "synthetic"}, "orders": {"adapter": "slow_test"}, "contracts": {"adapter": "synthetic"}}})
            t0 = time.monotonic()
            by = {a["area"]: a for a in s.overview(Ctx())["areas"]}
            self.assertLess(time.monotonic() - t0, 1.0)
            self.assertEqual(by["clients"]["state"], "live")
            self.assertEqual((by["orders"]["state"], by["orders"]["reason"]), ("unavailable", "time_budget"))
            self.assertEqual((by["contracts"]["state"], by["contracts"]["reason"]), ("unavailable", "time_budget"))
            self.assertEqual(PKG._STUCK["n"], 1)
            time.sleep(1.6)
            self.assertEqual(PKG._STUCK["n"], 0)
        finally:
            PKG.OVERVIEW_BUDGET_S = old
            PKG.ADAPTERS.pop("slow_test", None)

    def test_call_within(self):
        import time
        self.assertEqual(PKG.call_within(lambda: 7, 1), ("ok", 7))
        kind, exc = PKG.call_within(lambda: 1 / 0, 1)
        self.assertEqual(kind, "err")
        self.assertIsInstance(exc, ZeroDivisionError)
        old = PKG.STUCK_MAX
        PKG.STUCK_MAX = 0
        try:
            self.assertEqual(PKG.call_within(lambda: 7, 1), ("busy", None))
        finally:
            PKG.STUCK_MAX = old
        self.assertEqual(PKG.call_within(lambda: time.sleep(0.5), 0.05), ("late", None))
        self.assertEqual(PKG._STUCK["n"], 1)
        time.sleep(0.7)
        self.assertEqual(PKG._STUCK["n"], 0)


class ConcurrentCallsTest(unittest.TestCase):
    def test_at_most_eight_calls_run_at_once_and_the_places_come_back(self):
        import threading
        import time
        self.assertEqual(PKG._STUCK["n"], 0)
        gate = threading.Event()
        lock = threading.Lock()
        seen = {"started": 0, "running": 0, "peak": 0}
        results = []

        def blocking():
            with lock:
                seen["started"] += 1
                seen["running"] += 1
                seen["peak"] = max(seen["peak"], seen["running"])
            gate.wait(10)
            with lock:
                seen["running"] -= 1
            return "done"

        def caller():
            r = PKG.call_within(blocking, 0.5)
            with lock:
                results.append(r[0])

        callers = [threading.Thread(target=caller) for _ in range(20)]
        for c in callers:
            c.start()
        for c in callers:
            c.join(5)
        try:
            self.assertEqual(len(results), 20)
            self.assertEqual((results.count("late"), results.count("busy")), (8, 12))
            self.assertEqual(seen["started"], 8)
            self.assertLessEqual(seen["peak"], 8)
            self.assertEqual(PKG._STUCK["n"], 8)
        finally:
            gate.set()
        for _ in range(100):
            if PKG._STUCK["n"] == 0:
                break
            time.sleep(0.05)
        self.assertEqual(PKG._STUCK["n"], 0)
        self.assertEqual(PKG.call_within(lambda: 5, 1), ("ok", 5))

    def test_a_thread_that_cannot_start_gives_its_place_back(self):
        import threading
        from unittest import mock
        with mock.patch.object(threading.Thread, "start", side_effect=RuntimeError("no thread")):
            self.assertEqual(PKG.call_within(lambda: 1, 1), ("busy", None))
        self.assertEqual(PKG._STUCK["n"], 0)


class StopReasonTest(unittest.TestCase):
    def test_the_reason_of_a_stop_is_one_of_the_closed_list(self):
        class Stopped(PKG.base.Provider):
            value = None

            def stats(self, args):
                return PKG.base.Result({"state": "archive", "stopped_at": "2026-11-22", "stop_reason": type(self).value, "total": 1}, None, NC.utcnow(), "x")

        PKG.ADAPTERS["stopreason_test"] = Stopped
        try:
            s = PKG.Sales(NC, None, {"branches": BRANCHES, "areas": {"opportunities": {"adapter": "stopreason_test"}}})
            for val, want in (("ceo_decision", "ceo_decision"), ("source_stopped", "source_stopped"), ("the CEO said so", None), ("", None), (["ceo_decision"], None), (5, None), (None, None)):
                Stopped.value = val
                e = {a["area"]: a for a in s.overview(Ctx())["areas"]}["opportunities"]
                self.assertEqual((e["state"], e["stop_reason"]), ("archive", want), repr(val))
        finally:
            PKG.ADAPTERS.pop("stopreason_test", None)

    def test_the_synthetic_archive_names_the_decision_of_the_ceo(self):
        s = PKG.Sales(NC, None, {"branches": BRANCHES, "areas": {"opportunities": {"adapter": "synthetic"}}})
        e = {a["area"]: a for a in s.overview(Ctx())["areas"]}["opportunities"]
        self.assertEqual((e["stopped_at"], e["stop_reason"]), ("2026-11-22", "ceo_decision"))


class ContractStateTest(unittest.TestCase):
    def test_published_terms(self):
        self.assertIn("published", R.STATUS_OF["contracts"])
        rows = PKG.synthetic.SyntheticProvider(NC, None, {"area": "contracts"}).contracts({"status": ["published"]}, 50, None).data
        self.assertEqual([(r["key"], r["kind"]) for r in rows], [("ct-0001", "terms")])


class DashboardTest(unittest.TestCase):
    now = dt.datetime(2026, 11, 30, 12)
    route = next(route for route in NC.ROUTES if route.name == "sales.dashboard")

    def build(self, adapter="synthetic", **config):
        areas = {area: {"adapter": adapter} for area in AREAS}
        return PKG.Sales(NC, None, dict({"branches": BRANCHES, "areas": areas}, **config))

    def request(self, sales, query=""):
        ctx = Ctx()
        ctx.now = self.now
        ctx.app = SimpleNamespace(sales=sales)
        ctx.params = NC.parse_params(self.route, query, 200)
        status, data, page = self.route.fn(ctx)
        self.assertEqual((status, page), (200, None))
        self.assertEqual(PKG.shapes.problems(self.route.name, data), [])
        self.assertEqual(ctx.meta_extra["business"]["measured_at"], data["as_of"])
        return data

    def test_synthetic_shape_closed_lists_and_metrics(self):
        self.assertEqual(self.route.auth, "d1")
        self.assertEqual(set(self.route.params), {"branch"})
        doc = self.request(self.build())
        self.assertEqual((doc["status"], doc["branch"]), ("ok", "all"))
        self.assertIsNotNone(doc["as_of"])
        blocks = doc["blocks"]
        for name, states in (
            ("pipeline", "new qualified drafted pitched negotiation won lost stale"),
            ("offers", "draft in_review approved sent viewed accepted declined expired withdrawn"),
            ("orders", "pending confirmed paid fulfilled refunded expired cancelled superseded"),
        ):
            self.assertEqual(set(blocks[name]["by_state"]), set(states.split()))
            self.assertEqual(blocks[name]["total"], sum(blocks[name]["by_state"].values()))
        self.assertEqual([blocks[k]["total"] for k in ("pipeline", "offers", "orders")], [8, 4, 6])
        self.assertEqual(blocks["pipeline"]["stale_30d"], 2)
        self.assertEqual(blocks["offers"]["expiring_7d"], 1)
        self.assertEqual(blocks["offers"]["sent_unseen_5d"], 1)
        self.assertEqual(blocks["orders"]["stalled_14d"], 3)
        self.assertEqual(blocks["price_lists"]["last_change"], "2026-11-15")
        self.assertEqual(doc["alerts"], [
            {"code": "opportunities_stale", "severity": "info", "count": 2},
            {"code": "offers_expiring_soon", "severity": "warning", "count": 1},
            {"code": "offers_sent_unseen", "severity": "warning", "count": 1},
            {"code": "orders_stalled", "severity": "warning", "count": 3},
        ])

    def test_branch_and_invalid_parameters(self):
        sales = self.build()
        doc = self.request(sales, "branch=arealis")
        self.assertEqual(doc["branch"], "arealis")
        self.assertEqual([doc["blocks"][k]["total"] for k in ("pipeline", "offers", "orders")], [1, 1, 4])
        self.assertEqual(doc["blocks"]["price_lists"]["count"], 1)
        for query in ("branch=unknown", "branch=", "branch=redimo,arealis", "branch=redimo,",
                      "branch=redimo&branch=arealis", "limit=1", "cursor=x"):
            with self.subTest(query=query), self.assertRaises(NC.ApiError) as caught:
                self.request(sales, query)
            self.assertEqual(caught.exception.status, 400)

    def test_all_sources_wait(self):
        doc = self.request(self.build("waiting"))
        self.assertEqual((doc["status"], doc["as_of"]), ("waiting", None))
        for block in doc["blocks"].values():
            self.assertEqual((block["status"], block["as_of"]), ("waiting", None))
        self.assertEqual(doc["blocks"]["offers"]["total"], 0)
        self.assertEqual(doc["blocks"]["orders"]["total"], 0)
        self.assertEqual(doc["alerts"], [{"code": "source_waiting", "severity": "info", "count": 5}])

    def test_page_cap_and_status_precedence(self):
        sales = self.build(page={"default": 1})
        sales.providers["orders"] = PKG.waiting.WaitingProvider(NC, None, {})
        doc = self.request(sales)
        self.assertEqual(doc["status"], "waiting")
        self.assertEqual((doc["blocks"]["pipeline"]["status"], doc["blocks"]["pipeline"]["total"]), ("partial", 5))
        self.assertEqual((doc["blocks"]["offers"]["status"], doc["blocks"]["offers"]["total"]), ("ok", 4))
        self.assertIn({"code": "source_partial", "severity": "warning", "count": 1}, doc["alerts"])
        self.assertIn({"code": "source_waiting", "severity": "info", "count": 1}, doc["alerts"])

    def test_source_times_and_local_scope(self):
        class Records(PKG.base.Provider):
            def stats(self, args):
                return PKG.base.Result({"state": "archive", "total": 100}, measured_at=dt.datetime(2026, 11, 27), reason="partial_result")

            def opportunities(self, args, limit, pos):
                row = {"branch": "redimo", "status": "unknown_state"}
                if pos is None:
                    return PKG.base.Result([row, dict(row, branch="outside")], next_pos=[1], measured_at=dt.datetime(2026, 11, 29))
                return PKG.base.Result([], measured_at=dt.datetime(2026, 11, 23, 1, tzinfo=dt.timezone(dt.timedelta(hours=1))))

        sales = self.build("waiting")
        sales.providers["opportunities"] = Records(NC, None, {})
        doc = self.request(sales)
        pipeline = doc["blocks"]["pipeline"]
        self.assertEqual((pipeline["status"], pipeline["total"], sum(pipeline["by_state"].values())), ("partial", 1, 0))
        self.assertEqual(pipeline["as_of"], "2026-11-23T00:00:00.000Z")
        self.assertEqual(doc["as_of"], pipeline["as_of"])

    def test_contract_expiry_windows_and_alert(self):
        class Contracts(PKG.base.Provider):
            expires_in = (0, 30, 60, 90, 91, -1)

            def stats(self, args):
                return PKG.base.Result({"state": "live"})

            def contracts(self, args, limit, pos):
                return PKG.base.Result([{"branch": "redimo", "status": "signed", "valid_until": DashboardTest.now.date() + dt.timedelta(days=days)}
                                        for days in self.expires_in])

        sales = self.build("waiting")
        contracts = Contracts(NC, None, {})
        sales.providers["contracts"] = contracts
        fields = ("active", "expiring_30d", "expiring_60d", "expiring_90d")
        doc = self.request(sales)
        self.assertEqual([doc["blocks"]["contracts"][k] for k in fields], [5, 2, 3, 4])
        self.assertIn({"code": "contracts_expiring", "severity": "warning", "count": 2}, doc["alerts"])
        contracts.expires_in = (31, 60, 90, 91)
        doc = self.request(sales)
        self.assertIn({"code": "contracts_expiring", "severity": "info", "count": 3}, doc["alerts"])


class DocsTest(unittest.TestCase):
    def test_the_sample_configuration_is_valid_and_uses_the_branches_of_the_synthetic_data(self):
        import json
        import re
        with open(os.path.join(os.path.dirname(CORE), "docs", "sales.md"), encoding="utf-8") as f:
            text = f.read()
        m = re.search(r'```json\n("modules".*?)\n```', text, re.S)
        self.assertTrue(m)
        section = json.loads("{" + m.group(1) + "}")["module_config"]["sales"]
        self.assertEqual(PKG.validate_config(section), [])
        self.assertEqual({b["key"] for b in section["branches"]}, set(PKG.synthetic.BRANCHES))


if __name__ == "__main__":
    unittest.main(verbosity=1)
