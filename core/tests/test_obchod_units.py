#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Unit tests of the module obchod without a database: masking of keys and values, positions and metadata of the answers, configuration rules."""
import importlib.util
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.dirname(HERE)
sys.path.insert(0, CORE)


def load():
    spec = importlib.util.spec_from_file_location("nc_units", os.path.join(CORE, "nexus_core.py"))
    nc = importlib.util.module_from_spec(spec)
    sys.modules["nc_units"] = nc
    spec.loader.exec_module(nc)
    section = {"areas": {m: {"adapter": "synthetic"} for m in ("accounting", "payments", "invoices", "projects", "mail")}}
    nc.load_modules(["obchod"], {"obchod": section})
    return nc, sys.modules["nexus_module_obchod"]


NC, PKG = load()
M = PKG.masking
R = sys.modules[PKG.__name__ + ".routes"]  # the package function routes() hides the submodule attribute


class MaskingTest(unittest.TestCase):
    def scrub(self, o):
        st = {"dropped_keys": 0, "masked_values": 0}
        return M.scrub(NC, o, st), st

    def test_forbidden_keys_are_dropped(self):
        out, st = self.scrub({"id": 1, "body_text": "x", "to_json": "y", "account": "z", "Token": "t", "nested": {"iban": "q", "ok": 1}})
        self.assertEqual(out, {"id": 1, "nested": {"ok": 1}})
        self.assertEqual(st["dropped_keys"], 5)

    def test_values_are_masked(self):
        out, _ = self.scrub({"a": "write to someone@example.org from 192.0.2.77 and 2001:db8::7 at SK3112000000198742637541"})
        text = out["a"]
        for bad in ("someone@example.org", "192.0.2.77", "2001:db8::7", "SK3112000000198742637541"):
            self.assertNotIn(bad, text)

    def test_times_and_versions_are_not_taken_for_addresses(self):
        out, _ = self.scrub({"t": "2026-11-29T18:00:00.000Z", "d": "18:00:00", "v": "1.2.3"})
        self.assertEqual(out, {"t": "2026-11-29T18:00:00.000Z", "d": "18:00:00", "v": "1.2.3"})

    def test_keys_are_masked_before_they_are_cut(self):
        key = "x" * 70 + " user@example.org"
        out, _ = self.scrub({key: 1})
        k = list(out)[0]
        self.assertNotIn("@", k)
        self.assertNotIn("example", k)
        self.assertLessEqual(len(k), M.MAX_KEY)

    def test_ip_keys_do_not_overwrite_each_other(self):
        out, _ = self.scrub({"192.0.2.77": "a", "192.0.2.78": "b", "2001:db8::7": "c"})
        self.assertEqual(sorted(out.values()), ["a", "b", "c"])
        self.assertFalse([k for k in out if "192.0.2" in k or "2001" in k])

    def test_keep_survives_only_as_plain_text(self):
        out, _ = self.scrub({"mailbox": M.Keep("own@example.org"), "other": "own@example.org"})
        self.assertEqual(out["mailbox"], "own@example.org")
        self.assertNotIn("@", out["other"])

    def test_depth_is_limited(self):
        deep = cur = {}
        for _ in range(20):
            cur["x"] = {}
            cur = cur["x"]
        with self.assertRaises(ValueError):
            self.scrub(deep)


class MetadataTest(unittest.TestCase):
    def test_positions(self):
        self.assertEqual(R._clean_pos([5]), [5])
        self.assertEqual(R._clean_pos(["2026-11-29", 7]), ["2026-11-29", 7])
        self.assertEqual(R._clean_pos(["k" * 80]), ["k" * 80])
        for bad in ([True], ["k" * 81], ["192.0.2.77"], ["2001:db8::7"], [1, 2, 3], [-1], [10 ** 18], ["a b"], ["x\n"], [None], "5", [{"a": 1}]):
            with self.assertRaises(RuntimeError, msg=repr(bad)):
                R._clean_pos(bad)

    def test_plain_texts(self):
        self.assertTrue(R._plain("ecosystem_db.ekon"))
        for bad in ("192.0.2.77", "peer 192.0.2.77", "2001:db8::7", "x\n", "", None, 5, "a" * 81):
            self.assertFalse(R._plain(bad), repr(bad))

    def test_dates(self):
        self.assertTrue(R.DATE_RX.fullmatch("2026-11-29"))
        self.assertFalse(R.DATE_RX.fullmatch("2026-11-29\n"))


class ConfigTest(unittest.TestCase):
    def test_good_and_bad_sections(self):
        good = {"areas": {"accounting": {"adapter": "synthetic"}}}
        self.assertEqual(PKG.validate_config(good), [])
        self.assertEqual(PKG.validate_config({}), [], "an empty section loads (OpenAPI text); the start refuses it")
        for bad in ({"areas": {}}, {"areas": {"nonsense": {"adapter": "synthetic"}}}, {"areas": {"mail": {"adapter": "nonsense"}}}, {"page": None, "areas": good["areas"]},
                    {"page": {"max": 5000}, "areas": good["areas"]}, {"requests_per_minute": 0, "areas": good["areas"]}, "text", {"areas": "x"}):
            self.assertTrue(PKG.validate_config(bad), repr(bad))

    def test_start_refuses_an_empty_section(self):
        api = type("Api", (), {"config": {}, "core": NC})
        PKG._STATE["api"] = api
        with self.assertRaises(ValueError):
            PKG.start(object())


class WaitingTest(unittest.TestCase):
    def test_waiting_adapter(self):
        prov = PKG.waiting.WaitingProvider(NC, None, {})
        res = prov.invoices({}, 50, None)
        self.assertEqual((res.data, res.next_pos, res.reason), ([], None, "waiting_for_source"))
        with self.assertRaises(PKG.base.NotFound):
            prov.invoice("peppol:1")


if __name__ == "__main__":
    unittest.main(verbosity=1)
