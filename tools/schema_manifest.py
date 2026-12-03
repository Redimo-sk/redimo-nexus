#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Maintain foundation/schema-migrations.json, the only ordered source of the database schema.

  schema_manifest.py add FILE --kind expand|contract --rollback TEXT [--rerunnable]
      append a new unit with the next id and its SHA-256
  schema_manifest.py refresh-baseline
      recompute the SHA-256 of baseline and clean-only units (only before the first public release;
      after it, a change of an existing unit is refused by `nexus_migrate.py check --previous`)
  schema_manifest.py verify
      same as `python3 foundation/nexus_migrate.py check`
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
FOUNDATION = ROOT / "foundation"
MANIFEST = FOUNDATION / "schema-migrations.json"


def digest(name):
    return hashlib.sha256((FOUNDATION / name).read_bytes()).hexdigest()


def write(doc):
    MANIFEST.write_bytes((json.dumps(doc, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("add")
    add.add_argument("file")
    add.add_argument("--kind", choices=("expand", "contract"), required=True)
    add.add_argument("--rollback", required=True)
    add.add_argument("--rerunnable", action="store_true")
    sub.add_parser("refresh-baseline")
    sub.add_parser("verify")
    args = parser.parse_args(argv)
    sys.path.insert(0, str(FOUNDATION))
    import nexus_migrate
    if args.command == "verify":
        return nexus_migrate.main(["check"])
    doc = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if args.command == "add":
        name = Path(args.file).name
        if any(u["file"] == name for u in doc["units"]):
            parser.error("unit already listed")
        unit = {"id": "%04d" % (max(int(u["id"]) for u in doc["units"]) + 1), "file": name, "kind": args.kind,
                "sha256": digest(name), "rollback": args.rollback}
        if args.rerunnable:
            unit["rerunnable"] = True
        doc["units"].append(unit)
    else:
        for unit in doc["units"]:
            if unit["kind"] in ("baseline", "clean_only"):
                unit["sha256"] = digest(unit["file"])
    write(doc)
    return nexus_migrate.main(["check"])


if __name__ == "__main__":
    sys.exit(main())
