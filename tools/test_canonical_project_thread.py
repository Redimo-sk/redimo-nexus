# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Unit 0061 on a DISPOSABLE MariaDB whose schema was just installed by nexus_migrate.py.

Usage: test_canonical_project_thread.py SOCKET [CLIENT]. Synthetic data only; never point it at a real installation:
it refuses a database that already holds a canonical binding or an owner message."""
import subprocess
import sys
import uuid

sock = sys.argv[1]
client = sys.argv[2] if len(sys.argv) > 2 else "/usr/bin/mariadb"


def sql(statement, ok=True):
    done = subprocess.run([client, "--no-defaults", "--protocol=socket", "--socket=" + sock, "-N", "-B", "nexus"],
                          input=statement, capture_output=True, text=True)
    assert (done.returncode == 0) == ok, (statement[:90], done.stderr[-300:])
    return done.stdout.strip() if ok else done.stderr


def refused(statement, reason):
    assert reason in sql(statement, ok=False), (statement[:90], reason)


def state():
    return sql("""SELECT 'b',owner_id,thread_id,project_id FROM owner_canonical_project_thread_binding
                  UNION ALL SELECT 'g',generation,scope_epoch,IFNULL(closed_at,'open') FROM owner_canonical_project_thread_generation
                  ORDER BY 1,2""")


READ = "SELECT thread_id,project_id,owner_id,generation,scope_epoch FROM owner_canonical_project_thread"
assert sql("SELECT COUNT(*) FROM owner_canonical_project_thread_binding") == "0" and sql("SELECT COUNT(*) FROM owner_message") == "0"
assert sql(READ) == ""
owner = sql("SELECT id FROM person WHERE person_key='foundation-owner' AND is_active=1")
first = sql("SELECT id FROM owner_thread WHERE thread_key='first' AND project_id IS NULL")
assert owner.isdecimal() and first.isdecimal()
rid, rid2 = str(uuid.uuid4()), str(uuid.uuid4())
sql(f"CALL owner_create_project('{rid}','Synthetic installation project'); CALL owner_create_project('{rid2}','Synthetic other project')")
project = sql(f"SELECT id FROM project WHERE project_key='owner-{rid}'")
other_project = sql(f"SELECT id FROM project WHERE project_key='owner-{rid2}'")
project_thread = sql(f"SELECT id FROM owner_thread WHERE project_id={project}")
sql(f"INSERT INTO owner_thread(thread_key,owner_id,title) VALUES('synthetic-system',{owner},'Synthetic system thread'),('synthetic-twin',{owner},'Synthetic system thread')")
system = sql("SELECT id FROM owner_thread WHERE thread_key='synthetic-system'")
twin = sql("SELECT id FROM owner_thread WHERE thread_key='synthetic-twin'")
sql("""INSERT INTO person(person_key,display_name,kind,source,created_by) SELECT 'synthetic-stranger','Synthetic stranger',kind,source,created_by
       FROM person WHERE person_key='foundation-owner'""")
stranger = sql("SELECT id FROM person WHERE person_key='synthetic-stranger'")
sql(f"""INSERT INTO project(project_key,display_name,status,owner_person_id,source,created_by)
        VALUES('synthetic-foreign','Synthetic foreign project','active',{stranger},'foundation','test')""")
foreign = sql("SELECT id FROM project WHERE project_key='synthetic-foreign'")

# 1. Refusals come first and leave nothing behind.
for thread, proj, lead, reason in ((first, project, "claude", "invalid_canonical_binding"),
                                   (project_thread, project, "claude", "invalid_canonical_binding"),
                                   (system, foreign, "claude", "invalid_canonical_binding"),
                                   (system, project, "synthetic-absent", "invalid_request"),
                                   ("NULL", project, "claude", "invalid_request")):
    refused(f"CALL owner_canonical_project_thread_bind({thread},{proj},'{lead}')", reason)
refused(f"INSERT INTO owner_canonical_project_thread_binding(owner_id,thread_id,project_id) VALUES({stranger},{system},{project})",
        "invalid_canonical_binding")
assert state() == "" and sql(READ) == ""
print("PASS before the binding: first thread, project thread, foreign project, unknown lead and missing thread refused; nothing stored; read is empty")

# 2. One binding, one generation; a repeated call returns the same identifiers. An export scope that already
# exists for the same thread and project takes the epoch of the first generation.
SIGNATURE = """SELECT column_name,column_type,COALESCE(collation_name,'-') FROM information_schema.columns
               WHERE table_schema='nexus' AND table_name='owner_canonical_project_thread' ORDER BY ordinal_position"""
empty_signature = sql(SIGNATURE)
sql(f"""INSERT INTO manager_pair_scope(thread_id,project_id,scope_epoch,policy_revision,valid_until)
        VALUES({system},{project},'{uuid.uuid4()}','synthetic',UTC_TIMESTAMP()+INTERVAL 1 HOUR)""")
sql(f"CALL owner_canonical_project_thread_bind({system},{project},'claude')")
row = sql(READ).split("\t")
assert row[:3] == [system, project, owner] and row[3].isdecimal() and int(row[3]) > 0 and len(row[4]) == 36
gen1, epoch1 = row[3], row[4]
assert sql(f"SELECT scope_epoch FROM manager_pair_scope WHERE thread_id={system}") == epoch1
names = [line.split("\t")[0] for line in sql(SIGNATURE).splitlines()]
assert names == ["thread_id", "project_id", "owner_id", "generation", "scope_epoch"], names
assert sql(SIGNATURE).splitlines()[-1] == "scope_epoch\tchar(36)\tascii_bin"
assert sql(SIGNATURE) == empty_signature, "the view keeps the column types of the empty view it replaces"
before = state()
sql(f"CALL owner_canonical_project_thread_bind({system},{project},'claude')")
assert state() == before and sql(READ).split("\t") == row
for thread, proj in ((twin, project), (system, other_project)):
    refused(f"CALL owner_canonical_project_thread_bind({thread},{proj},'claude')", "binding_conflict")
assert state() == before
assert sql(f"SELECT COUNT(*) FROM owner_canonical_project_thread chk WHERE chk.thread_id={system}") == "1"
assert sql(f"SELECT COUNT(*) FROM owner_canonical_project_thread chk WHERE chk.thread_id IN ({twin},{first},{project_thread})") == "0"
print("PASS binding: five typed columns in the agreed order, existing export scope aligned, one row, repeated call unchanged, another thread or project refused, identically titled thread not bound")

# 3. The triple and closed generations cannot be changed or removed by ordinary statements.
for statement, reason in (
        (f"UPDATE owner_canonical_project_thread_binding SET thread_id={twin}", "immutable_binding"),
        (f"UPDATE owner_canonical_project_thread_binding SET project_id={other_project}", "immutable_binding"),
        ("DELETE FROM owner_canonical_project_thread_binding", "immutable_binding"),
        ("DELETE FROM owner_canonical_project_thread_generation", "immutable_generation"),
        (f"UPDATE owner_canonical_project_thread_generation SET scope_epoch='{uuid.uuid4()}'", "immutable_generation"),
        ("UPDATE owner_canonical_project_thread_generation SET opened_at=opened_at+INTERVAL 1 SECOND", "immutable_generation"),
        (f"INSERT INTO owner_canonical_project_thread_generation(owner_id,scope_epoch,lead_provider_id,closed_at) "
         f"SELECT owner_id,'{uuid.uuid4()}',lead_provider_id,UTC_TIMESTAMP(6) FROM owner_canonical_project_thread_generation", "immutable_generation"),
        (f"INSERT INTO owner_canonical_project_thread_generation(owner_id,scope_epoch,lead_provider_id) "
         f"SELECT owner_id,'{uuid.uuid4()}',lead_provider_id FROM owner_canonical_project_thread_generation", "one_open_generation")):
    refused(statement, reason)
assert state() == before
print("PASS immutability: update and delete of the binding, delete and rewrite of a generation, a second open generation all refused")

# 4. Rotation: a stale expectation is refused; a correct one closes, opens and moves the export scope in one step.
sql(f"""INSERT INTO manager_pair_scope(thread_id,project_id,scope_epoch,policy_revision,valid_until)
        VALUES({twin},{project},'{uuid.uuid4()}','synthetic',UTC_TIMESTAMP()+INTERVAL 1 HOUR)""")
twin_epoch = sql(f"SELECT scope_epoch FROM manager_pair_scope WHERE thread_id={twin}")
for expected in ("NULL", "0", str(int(gen1) + 1)):
    refused(f"CALL owner_canonical_project_thread_rotate({expected},NULL)", "generation_conflict")
refused(f"CALL owner_canonical_project_thread_rotate({gen1},'synthetic-absent')", "invalid_request")
assert state() == before and sql(f"SELECT scope_epoch FROM manager_pair_scope WHERE thread_id={system}") == epoch1
sql(f"CALL owner_canonical_project_thread_rotate({gen1},NULL)")
row2 = sql(READ).split("\t")
gen2, epoch2 = row2[3], row2[4]
assert row2[:3] == row[:3] and int(gen2) > int(gen1) and epoch2 != epoch1 and len(epoch2) == 36
assert sql("SELECT COUNT(*),SUM(closed_at IS NULL) FROM owner_canonical_project_thread_generation") == "2\t1"
assert sql(f"SELECT closed_at IS NOT NULL FROM owner_canonical_project_thread_generation WHERE generation={gen1}") == "1"
assert sql(f"SELECT scope_epoch FROM manager_pair_scope WHERE thread_id={system}") == epoch2
assert sql(f"SELECT scope_epoch FROM manager_pair_scope WHERE thread_id={twin}") == twin_epoch
refused(f"CALL owner_canonical_project_thread_rotate({gen1},NULL)", "generation_conflict")
refused(f"UPDATE owner_canonical_project_thread_generation SET closed_at=NULL WHERE generation={gen1}", "immutable_generation")
refused(f"INSERT INTO owner_canonical_project_thread_generation(owner_id,scope_epoch,lead_provider_id) "
        f"SELECT owner_id,'{epoch1}',lead_provider_id FROM owner_canonical_project_thread_generation WHERE generation={gen1}", "Duplicate")
assert sql(READ).split("\t") == row2
# The lead may change only with a new generation.
sql(f"CALL owner_canonical_project_thread_rotate({gen2},'codex')")
row3 = sql(READ).split("\t")
assert int(row3[3]) > int(gen2) and row3[4] not in (epoch1, epoch2)
assert sql(f"""SELECT p.provider_key FROM owner_canonical_project_thread_generation g JOIN provider p ON p.id=g.lead_provider_id
               WHERE g.generation={row3[3]}""") == "codex"
assert sql(f"SELECT scope_epoch FROM manager_pair_scope WHERE thread_id={system}") == row3[4]
print("PASS rotation: stale or missing expectation refused, new permanent generation and epoch, old epoch never reopened, export scope of the same thread follows, other scope untouched")

# 5. No grant: the owner console role cannot read or call any of it.
grants = sql("SELECT COUNT(*) FROM mysql.tables_priv WHERE Db='nexus' AND Table_name LIKE 'owner_canonical_project_thread%'")
routines = sql("SELECT COUNT(*) FROM mysql.procs_priv WHERE Db='nexus' AND Routine_name LIKE 'owner_canonical_project_thread%'")
assert grants == "0" and routines == "0", (grants, routines)
print("PASS no table, view or routine privilege was granted")
print("RESULT PASS")
