# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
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

    def test_package_module_with_config_and_start(self):
        pkg = os.path.join(self.dir, "demo_pkg")
        os.makedirs(pkg)
        with open(os.path.join(pkg, "helpers.py"), "w", encoding="utf-8") as f:
            f.write("def label(cfg):\n    return cfg.get('label', 'none')\n")
        with open(os.path.join(pkg, "__init__.py"), "w", encoding="utf-8") as f:
            f.write(textwrap.dedent('''
                from . import helpers
                STARTED = []
                def validate_config(section):
                    return [] if isinstance(section.get("label", ""), str) else ["label must be text"]
                def start(app):
                    STARTED.append(app)
                def routes(api):
                    lab = helpers.label(api.config)
                    return [api.Route("demo_pkg.item", "/demo-pkg/items/{id}", lambda ctx: {"label": lab}, "Item",
                                      obj_arg="id", sensitive=True)]
            '''))
        core = fresh_core(self.dir)
        core.load_modules(["demo_pkg"], {"demo_pkg": {"label": "x"}})
        r = [x for x in core.ROUTES if x.name == "demo_pkg.item"][0]
        self.assertEqual((r.obj_arg, r.sensitive), ("id", True))
        self.assertEqual(r.fn(None), {"label": "x"})
        core.start_modules("APP")
        self.assertEqual(core.MODULE_OBJECTS["demo_pkg"].STARTED, ["APP"])
        core = fresh_core(self.dir)
        with self.assertRaisesRegex(ValueError, "label must be text"):
            core.load_modules(["demo_pkg"], {"demo_pkg": {"label": 5}})

    def test_linked_package_folder_is_refused(self):
        outside = tempfile.mkdtemp()
        with open(os.path.join(outside, "__init__.py"), "w", encoding="utf-8") as f:
            f.write(textwrap.dedent(GOOD))
        os.symlink(outside, os.path.join(self.dir, "demo_link"))
        core = fresh_core(self.dir)
        with self.assertRaisesRegex(ValueError, "link or outside"):
            core.load_modules(["demo_link"])

    def test_obj_arg_must_be_a_path_parameter(self):
        self.write("demo_shop", '''
            def routes(api):
                return [api.Route("demo_shop.item", "/demo-shop/items/{id}", lambda ctx: {}, "x", obj_arg="idd")]
        ''')
        core = fresh_core(self.dir)
        with self.assertRaisesRegex(ValueError, "obj_arg"):
            core.load_modules(["demo_shop"])

    def test_module_config_only_for_listed_modules(self):
        core = fresh_core(self.dir)
        self.write("demo_shop", GOOD)
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"modules": ["demo_shop"], "module_config": {"other": {}}}, f)
        try:
            _, problems = core.load_config(f.name)
        finally:
            os.unlink(f.name)
        self.assertTrue(any(p.startswith("module_config") for p in problems))

    def test_openapi_file_is_current(self):
        core = fresh_core(self.dir)
        with open(os.path.join(os.path.dirname(HERE), "openapi.json"), encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual(saved, json.loads(json.dumps(core.openapi())), "run nexus_core.py --openapi > core/openapi.json")


if __name__ == "__main__":
    unittest.main()
