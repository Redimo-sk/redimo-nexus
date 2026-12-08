"""Clean Nexus instances never inherit a named account, role or project from the shipped example."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from most import UloziskoSqlite, nacitaj_povolenia

TEMPLATE = ROOT / "povolenia-navrh-prvy-manazer.json"

class CleanInstance(unittest.TestCase):
    def test_shipped_example_grants_nothing(self):
        template = json.loads(TEMPLATE.read_bytes())
        self.assertEqual(template["roly"], {})
        self.assertEqual(template["povolenia"], [])

    def test_import_neither_changes_local_roles_nor_creates_accounts(self):
        with tempfile.TemporaryDirectory() as d:
            first = UloziskoSqlite(str(Path(d) / "first.sqlite"))
            other = UloziskoSqlite(str(Path(d) / "other.sqlite"))
            empty = other.povolenia()
            first.zapis_rolu("qa-instance-role", ["spravy.citat"])
            expected = first.povolenia()
            self.assertNotEqual(expected, empty)
            for db in (first, other):
                with contextlib.redirect_stdout(io.StringIO()):
                    for dry in (True, False):
                        self.assertEqual(nacitaj_povolenia(db, TEMPLATE, suchy=dry, zname=set()), 0)
                self.assertEqual(db.urovne()["identity"], [])
            self.assertEqual(first.povolenia(), expected)
            self.assertEqual(other.povolenia(), empty)

if __name__ == "__main__":
    unittest.main()
