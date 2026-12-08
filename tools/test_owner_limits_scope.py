# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run with tools/test-manager-bootstrap.sh owner-limits-scope."""
from collections import Counter
from pathlib import Path
import re
import subprocess
import sys
import uuid


def main(prefix, socket):
    client = [prefix + "/bin/mariadb", "--no-defaults", "--protocol=socket", "--socket=" + socket,
              "--batch", "--skip-column-names"]
    root_client = [*client, "--user=root", "nexus"]
    owner_client = ["runuser", "-u", "nobody", "--", *client, "--user=nobody", "nexus"]

    def sql(statement, owner=False):
        return subprocess.check_output(owner_client if owner else root_client, input=statement,
                                       text=True).splitlines()

    def privileges():
        queries = {
            "TABLE_PRIVILEGES": "SELECT * FROM information_schema.TABLE_PRIVILEGES WHERE TABLE_SCHEMA='nexus'",
            "SCHEMA_PRIVILEGES": "SELECT * FROM information_schema.SCHEMA_PRIVILEGES WHERE TABLE_SCHEMA='nexus'",
            "COLUMN_PRIVILEGES": "SELECT * FROM information_schema.COLUMN_PRIVILEGES WHERE TABLE_SCHEMA='nexus'",
            "USER_PRIVILEGES": "SELECT * FROM information_schema.USER_PRIVILEGES",
            "ROUTINE_PRIVILEGES": "SELECT * FROM mysql.procs_priv WHERE Db='nexus'",
            "ROLE_GRANTS": "SELECT * FROM mysql.roles_mapping",
        }
        return Counter((table, row) for table, query in queries.items() for row in sql(query))

    assert sql("""SELECT COUNT(*) FROM information_schema.TABLES
                  WHERE TABLE_SCHEMA='nexus' AND TABLE_NAME='owner_limits_scope'""") == ["0"]
    before = privileges()
    grant = ("TABLE_PRIVILEGES", "'nexus_owner_console'@''\tdef\tnexus\towner_limits_scope\tSELECT\tNO")
    migration = Path(__file__).resolve().parents[1] / "foundation" / "owner-limits-scope.sql"
    body = migration.read_text(encoding="utf-8")
    for application in (1, 2):
        sql(body)
        after = privileges()
        added, removed = after - before, before - after
        assert added == Counter({grant: 1}) and not removed, (application, added, removed)
        print(f"PASS 0081 application {application} adds only the owner-console SELECT grant")

    connection = uuid.uuid4()
    project_thread = uuid.uuid4()
    sql(f"""CALL owner_change_setup_roster(UUID(),0,'managers','1','["codex"]');
            CALL owner_change_setup_roster(UUID(),1,'nodes','1',NULL);
            CALL owner_change_setup_roster(UUID(),2,'path','migration',NULL);
            CALL readiness_bind_selected_managers();
            CALL readiness_personal_transition('codex','subscription','chatgpt_device','{connection}');
            CALL owner_create_project('{project_thread}','Synthetic limits project');
            INSERT INTO project_member(project_id,agent_id,member_role,source,created_by)
            SELECT t.project_id,c.agent_id,'lead','test','test'
            FROM owner_thread t JOIN readiness_connection c ON c.connection_id='{connection}'
            WHERE t.thread_key='{project_thread}';""")
    read_scope = "SELECT * FROM nexus.owner_limits_scope"
    columns = sql("""SELECT COLUMN_NAME FROM information_schema.COLUMNS
                      WHERE TABLE_SCHEMA='nexus' AND TABLE_NAME='owner_limits_scope'
                      ORDER BY ORDINAL_POSITION""")
    assert columns == ["provider_key", "seat_id", "connection_id", "generation"], columns
    expected = sql(f"""SELECT 'codex',seat_id,connection_id,generation
                        FROM readiness_connection WHERE connection_id='{connection}'""")
    assert len(expected) == 1, expected
    assert sql("SELECT CURRENT_ROLE()", owner=True) == ["nexus_owner_console"]
    actual = sql(read_scope, owner=True)
    assert actual == expected, (actual, expected)

    # Keep first visible but give it an empty project so that the selected
    # connection is now scoped only to the other project in the upstream view.
    sql("""INSERT INTO project(project_key,display_name,status,owner_person_id,source,created_by)
           SELECT 'empty-scope-fixture','Empty synthetic project','active',owner_id,'test','test'
           FROM owner_thread WHERE thread_key='first';
           UPDATE owner_thread SET project_id=LAST_INSERT_ID() WHERE thread_key='first';""")
    assert sql("SELECT thread_key FROM owner_console_threads WHERE thread_key='first'",
               owner=True) == ["first"]
    upstream = sql(f"""SELECT t.thread_key,s.connection_id
                        FROM owner_readiness_scope s JOIN owner_console_threads t ON t.id=s.thread_id
                        WHERE s.connection_id='{connection}'""", owner=True)
    assert upstream == [f"{project_thread}\t{connection}"], upstream
    actual = sql(read_scope, owner=True)
    assert not actual, actual
    print("PASS exact projection and first-thread row only, even with a selected project connection")

    assert sql("SET ROLE NONE; SELECT CURRENT_USER(),CURRENT_ROLE()", owner=True) == ["nobody@localhost\tNULL"]
    denied = subprocess.run(owner_client, input=f"SET ROLE NONE; {read_scope};", text=True,
                            capture_output=True)
    assert denied.returncode != 0 and re.search(r"^ERROR 1142\b", denied.stderr, re.MULTILINE), denied
    print("PASS console account with no active role is denied SELECT")


if __name__ == "__main__":
    main(*sys.argv[1:])
