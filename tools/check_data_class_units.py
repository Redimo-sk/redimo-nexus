#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Check the classification units of a release against the schema installed from the whole chain of units.

The register data_class is cumulative. Unit data-class.sql (tools/gen_data_class.py) classifies the tables it lists
and stays byte-identical; team-data-class.sql (tools/gen_team_data_class.py, the rules of gen_data_class.py with its
own table list) classifies the tables added up to it. A later unit classifies its own new tables and columns, so a
table in neither list must have its table row in data_class from a unit other than those two. Both committed files
must equal what their generator produces. Column coverage is checked by `nexus_migrate.py classes`.
Prints one line, exits 1 on the first difference.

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
    units = json.loads((foundation / "schema-migrations.json").read_text(encoding="utf-8"))["units"]
    files = [u["file"] for u in units]
    own = {u["file"]: u["id"] for u in units}
    if files.count("data-class.sql") != 1 or files.count("team-data-class.sql") != 1:
        fail("data-class.sql and team-data-class.sql must each be one unit of the manifest")
    generated = (own["data-class.sql"], own["team-data-class.sql"])
    registered = dict(query(socket, "SELECT table_name, unit_id FROM nexus.data_class WHERE column_name = ''"))
    later = 0
    for table in sorted(tables):
        if table in base["TABLES"] or table in team["TABLES"]:
            continue
        if registered.get(table) in (None,) + generated:
            fail("table %s has no data class: the unit that adds it must classify it" % table)
        later += 1

    # data-class.sql from the tables it lists; the generator itself stays unchanged (gen_team_data_class.py pins it).
    def listed(sock, text):
        return [row for row in query(sock, text) if row[0] in base["TABLES"]]
    base["generate"].__globals__["query"] = listed
    text, _ = base["generate"](socket)
    if (foundation / "data-class.sql").read_text(encoding="utf-8") != text:
        fail("data-class.sql differs from tools/gen_data_class.py")

    try:
        text = team["generate"](TOOLS / "gen_data_class.py", socket).replace("@UNIT_ID@", generated[1])
    except ValueError as err:
        fail("team-data-class.sql: %s" % err)
    if (foundation / "team-data-class.sql").read_text(encoding="utf-8") != text:
        fail("team-data-class.sql differs from tools/gen_team_data_class.py")
    print("data-class.sql (unit %s) and team-data-class.sql (unit %s) match the installed schema; %d tables, %d "
          "classified by later units" % (generated[0], generated[1], len(tables), later))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        fail(__doc__.strip().splitlines()[-1].strip())
    main(sys.argv[1], sys.argv[2])
