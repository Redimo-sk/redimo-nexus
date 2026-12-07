# SPDX-License-Identifier: AGPL-3.0-only
"""Standalone SQL consumer experiment. Proposed installer interface exists only inside the disposable database."""
from pathlib import Path
import re
import sys
import uuid

import test_agent_readiness


def check(local, sock, env, manager_thread, connection):
    def sql(statement, user="root"):
        return local(user, statement).stdout.strip()

    owner = int(sql("SELECT owner_id FROM owner_thread WHERE thread_key='first'"))
    project = int(sql("SELECT id FROM project WHERE project_key='private'"))
    sql(f"INSERT INTO owner_thread(thread_key,owner_id,title) VALUES('sample-a',{owner},'Test'),('sample-b',{owner},'Test')")
    thread, other = map(int, sql("SELECT id FROM owner_thread WHERE thread_key IN ('sample-a','sample-b') ORDER BY id").split())
    sql(f"CALL owner_edit_project_manager({project},'{connection}',0,1)", "nobody")
    epoch = str(uuid.uuid4())
    sql(f"INSERT INTO manager_pair_scope(thread_id,project_id,scope_epoch,policy_revision,valid_until) VALUES({thread},{project},'{epoch}','fixture',UTC_TIMESTAMP()+INTERVAL 1 HOUR)")
    # This one-row SELECT stands in for the installer's current trusted relation.
    # No DDL or privilege makes this assertion available to the product or browser.
    row = f"SELECT {thread} thread_id,{project} project_id,{owner} owner_id,1 generation,'{epoch}' scope_epoch"
    def candidates(authority=row):
        return sql(f"""WITH authority AS ({authority})
          SELECT t.id,p.provider_key,p.display_name FROM authority b
          JOIN owner_thread t ON t.id=b.thread_id AND t.project_id IS NULL AND t.owner_id=b.owner_id
          JOIN owner_console_threads visible ON visible.id=t.id
          JOIN project pr ON pr.id=b.project_id AND pr.owner_person_id=t.owner_id
          JOIN manager_pair_scope sc ON sc.thread_id=t.id AND sc.project_id=pr.id AND sc.scope_epoch=b.scope_epoch
          JOIN project_member pm ON pm.project_id=pr.id AND pm.owner_person_id=t.owner_id
          JOIN agent a ON a.id=pm.agent_id AND a.owner_person_id=t.owner_id
          JOIN owner_manager_thread_live live ON live.agent_key=a.agent_key AND BINARY pm.source_ref=live.connection_id
          JOIN owner_manager_identity mi ON mi.agent_id=a.id
          JOIN provider p ON p.id=mi.provider_id AND p.provider_key=live.provider_key AND p.is_active
          JOIN seat s ON s.id=a.seat_id AND s.provider_id=p.id
          WHERE b.generation IS NOT NULL AND t.thread_key<>'first'
          AND NOT EXISTS (SELECT 1 FROM manager_thread_epoch e WHERE e.thread_id=t.id)
          AND (SELECT COUNT(*) FROM authority dup WHERE dup.thread_id=t.id)=1
          AND pm.source='owner-manager-assignment' AND pm.member_role<>'observer'
          AND sc.valid_until>UTC_TIMESTAMP(6)
          AND """ + " AND ".join(f"{n}.is_active AND {n}.valid_from<=CURRENT_TIMESTAMP(6) AND ({n}.valid_to IS NULL OR {n}.valid_to>CURRENT_TIMESTAMP(6))" for n in ("pr","pm","a","s")) +
          " AND pr.status='active' AND a.status='active' AND s.status='active'")

    assert not sql(f"SELECT thread_id FROM owner_console_thread_members WHERE thread_id IN ({thread},{other})", "nobody")
    assert candidates().split("\t")[:2] == [str(thread), "codex"]
    for bad in (row+" WHERE FALSE", row+" UNION ALL "+row, row.replace("1 generation","NULL generation"),
                row.replace(f"{owner} owner_id","0 owner_id"), row.replace(f"{thread} thread_id",f"{other} thread_id"),
                row.replace(epoch,str(uuid.uuid4()))):
        assert candidates(bad) == ""
    # Proposed 0060/0061 interface, restricted to this disposable database.
    interface = "owner_canonical_project_thread"
    assert sql(f"SELECT table_name FROM information_schema.tables WHERE table_schema='nexus' AND table_name='{interface}'")
    # Use typed columns from installed schema, including the exact ASCII epoch
    # collation. The false predicate makes this source empty on every database.
    columns = ("SELECT t.id AS thread_id,pr.id AS project_id,t.owner_id,"
               "pr.id AS generation,s.scope_epoch FROM owner_thread t "
               "JOIN manager_pair_scope s ON s.thread_id=t.id JOIN project pr ON pr.id=s.project_id ")
    empty = f"CREATE ALGORITHM=TEMPTABLE SQL SECURITY DEFINER VIEW IF NOT EXISTS {interface} AS {columns} WHERE FALSE"
    def signature():
        return sql(f"""SELECT column_name,column_type,COALESCE(collation_name,'-') FROM information_schema.columns
                    WHERE table_schema='nexus' AND table_name='{interface}' ORDER BY ordinal_position""")
    before = signature()
    expected = ["thread_id:int:unsigned","project_id:bigint:unsigned","owner_id:bigint:unsigned","generation:bigint:unsigned"]
    actual = [re.sub(r"\(\d+\)", "", r.split("\t")[1]).replace(" ",":") for r in before.splitlines()]
    assert [r.split("\t")[0]+":"+t for r,t in zip(before.splitlines(),actual)][:4] == expected, before
    assert before.splitlines()[-1] == "scope_epoch\tchar(36)\tascii_bin", before
    read_interface = f"SELECT * FROM {interface}"
    # A real dependent view proves MariaDB resolves the new definition on the
    # next read without recreating the consumer or granting base-table access.
    sql(f"CREATE VIEW qa_bound_member AS SELECT thread_id,project_id,owner_id,generation,scope_epoch FROM {interface}")
    via_consumer = "SELECT * FROM qa_bound_member"
    assert not candidates(via_consumer)
    assert local("nobody",read_interface,False).returncode
    sql(f"CREATE OR REPLACE ALGORITHM=TEMPTABLE SQL SECURITY DEFINER VIEW {interface} AS {columns} WHERE t.id={thread} AND t.owner_id={owner} AND pr.id={project}")
    assert before == signature()
    assert sql(f"SELECT provider_key FROM owner_console_thread_members WHERE thread_id={thread}", "nobody") == "codex"
    assert candidates(via_consumer).split("\t")[:2] == [str(thread),"codex"]
    sql(empty)
    assert candidates(via_consumer).split("\t")[:2] == [str(thread),"codex"]
    assert local("nobody",read_interface,False).returncode
    print("PASS registered 0060 empty, simulated 0061 nominated Codex=1; 0060 replay preserves binding, unchanged 5 column types, direct console access denied")
    revision = int(sql(f"SELECT revision FROM owner_project_manager_choices WHERE project_id={project} AND connection_id='{connection}'"))
    sql(f"CALL owner_edit_project_manager({project},'{connection}',{revision},0)", "nobody")
    assert not candidates()
    sql(f"CALL owner_edit_project_manager({project},'{connection}',{revision},1)", "nobody")
    assert candidates()
    sql(f"CALL readiness_personal_transition('codex','subscription','chatgpt','{uuid.uuid4()}')", "nobody")
    assert not candidates()
    print("PASS shipped projection=0; test-only projection=1; absent/ambiguous/unversioned/wrong owner/thread/epoch=0; nomination revoke=0; new connection=0")


if __name__ == "__main__":
    test_agent_readiness.run(Path(sys.argv[1]), personal_thread_check=check, registered=True)
