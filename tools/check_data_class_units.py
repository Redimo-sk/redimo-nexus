#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Check the classification units of a release against an installed schema.

Unit data-class.sql (tools/gen_data_class.py) classifies the tables it lists and stays byte-identical; tables added
later are classified by team-data-class.sql (tools/gen_team_data_class.py, the rules of gen_data_class.py with its own
table list). Every base table must belong to exactly one of the two lists, and both committed files must equal what
their generator produces from the installed schema. Prints one line, exits 1 on the first difference.

  check_data_class_units.py SOCKET FOUNDATION_DIR   (MariaDB client on PATH, schema nexus installed)
"""
import json
from pathlib import Path
import runpy
import sys

TOOLS = Path(__file__).resolve().parent


def fail(text):
    print(text)
    sys.exit(1)


def main(socket, foundation):
    foundation = Path(foundation)
    base = runpy.run_path(str(TOOLS / "gen_data_class.py"))
    team = runpy.run_path(str(TOOLS / "gen_team_data_class.py"))
    query = base["query"]
    sql = ("SELECT c.TABLE_NAME, c.COLUMN_NAME FROM COLUMNS c JOIN TABLES t USING (TABLE_SCHEMA, TABLE_NAME) "
           "WHERE c.TABLE_SCHEMA = 'nexus' AND t.TABLE_TYPE = 'BASE TABLE' ORDER BY c.TABLE_NAME, c.ORDINAL_POSITION")
    tables = {row[0] for row in query(socket, sql)}
    both = sorted(set(base["TABLES"]) & set(team["TABLES"]))
    if both:
        fail("tables classified by both units: " + ", ".join(both))
    for table in sorted(tables):
        if table not in base["TABLES"] and table not in team["TABLES"]:
            fail("table %s has no data class: add it to TABLES in tools/gen_team_data_class.py" % table)

    # data-class.sql from the tables it lists; the generator itself stays unchanged (gen_team_data_class.py pins it).
    def listed(sock, text):
        return [row for row in query(sock, text) if row[0] not in team["TABLES"]]
    base["generate"].__globals__["query"] = listed
    text, _ = base["generate"](socket)
    if (foundation / "data-class.sql").read_text(encoding="utf-8") != text:
        fail("data-class.sql differs from tools/gen_data_class.py")

    units = json.loads((foundation / "schema-migrations.json").read_text(encoding="utf-8"))["units"]
    unit = [u["id"] for u in units if u["file"] == "team-data-class.sql"]
    if len(unit) != 1:
        fail("team-data-class.sql is not exactly one unit of the manifest")
    try:
        text = team["generate"](TOOLS / "gen_data_class.py", socket).replace("@UNIT_ID@", unit[0])
    except ValueError as err:
        fail("team-data-class.sql: %s" % err)
    if (foundation / "team-data-class.sql").read_text(encoding="utf-8") != text:
        fail("team-data-class.sql differs from tools/gen_team_data_class.py")
    print("data-class.sql and team-data-class.sql (unit %s) match the installed schema, %d tables" % (unit[0], len(tables)))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        fail(__doc__.strip().splitlines()[-1].strip())
    main(sys.argv[1], sys.argv[2])
