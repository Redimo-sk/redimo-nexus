# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
"""Unit tests of the core module loader (docs/modules.md). No database: only route registration and the OpenAPI text."""
import importlib
import json
import os
import sys
import tempfile
import textwrap
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))


def fresh_core(modules_dir):
    import nexus_core
    core = importlib.reload(nexus_core)
    core.MODULES_DIR = modules_dir
    return core


GOOD = '''
def routes(api):
    def summary(ctx):
        return {"value": api.state(None, None, "demo", 60, api.utcnow())}
    return [api.Route("demo_shop.summary", "/demo-shop/summary", summary, "Demo summary")]
'''


class ModuleLoaderTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def write(self, name, body):
        with open(os.path.join(self.dir, name + ".py"), "w", encoding="utf-8") as f:
            f.write(textwrap.dedent(body))

    def test_good_module_adds_routes_and_openapi(self):
        self.write("demo_shop", GOOD)
        core = fresh_core(self.dir)
        before = len(core.ROUTES)
        self.assertEqual(core.load_modules(["demo_shop"]), ["demo_shop"])
        self.assertEqual(len(core.ROUTES), before + 1)
        self.assertEqual(core.load_modules(["demo_shop"]), ["demo_shop"], "loading twice is a no-op")
        self.assertEqual(len(core.ROUTES), before + 1)
        spec = core.openapi()
        self.assertEqual(spec["info"]["x-nexus-modules"], ["demo_shop"])
        self.assertTrue(any(p.endswith("/demo-shop/summary") for p in spec["paths"]))
        for p, ops in spec["paths"].items():
            self.assertEqual(set(ops) - {"parameters"}, {"get"}, "only GET in %s" % p)

    def test_route_outside_prefix(self):
        self.write("demo_shop", '''
            def routes(api):
                return [api.Route("demo_shop.x", "/devices/extra", lambda ctx: {}, "x")]
        ''')
        core = fresh_core(self.dir)
        with self.assertRaisesRegex(ValueError, "outside its prefix"):
            core.load_modules(["demo_shop"])

    def test_route_without_d1(self):
        self.write("demo_shop", '''
            def routes(api):
                return [api.Route("demo_shop.x", "/demo-shop/x", lambda ctx: {}, "x", auth="none")]
        ''')
        core = fresh_core(self.dir)
        with self.assertRaisesRegex(ValueError, "D1"):
            core.load_modules(["demo_shop"])

    def test_bad_names_and_missing_files(self):
        core = fresh_core(self.dir)
        with self.assertRaisesRegex(ValueError, "invalid"):
            core.load_modules(["../x"])
        with self.assertRaisesRegex(ValueError, "missing"):
            core.load_modules(["absent_mod"])
        self.write("no_routes", "X = 1\n")
        with self.assertRaisesRegex(ValueError, "no routes"):
            core.load_modules(["no_routes"])

    def test_config_lists_modules(self):
        core = fresh_core(self.dir)
        self.write("demo_shop", GOOD)
        for mods, expect in ((["demo_shop", "demo_shop"], "distinct"), (["Bad-Name"], "not a module name"),
                             (["absent_mod"], "has no file"), (["demo_shop"], None)):
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
                json.dump({"modules": mods}, f)
            try:
                _, problems = core.load_config(f.name)
            finally:
                os.unlink(f.name)
            hits = [p for p in problems if p.startswith("modules")]
            if expect:
                self.assertTrue(any(expect in p for p in hits), (mods, hits))
            else:
                self.assertEqual(hits, [])

    def test_openapi_file_is_current(self):
        core = fresh_core(self.dir)
        with open(os.path.join(os.path.dirname(HERE), "openapi.json"), encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual(saved, json.loads(json.dumps(core.openapi())), "run nexus_core.py --openapi > core/openapi.json")


if __name__ == "__main__":
    unittest.main()
