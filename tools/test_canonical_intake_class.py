# SPDX-License-Identifier: AGPL-3.0-only
"""Isolated registered MariaDB fixture; no web, credentials, provider or outbound effects."""
from pathlib import Path
import os
import subprocess
import sys
import uuid

import test_agent_readiness

ROOT = Path(__file__).resolve().parents[1]
PENDING = ROOT / "tools/pending-migrations"


def check(local, sock, env, personal_thread, old_connection):
    def sql(statement, user="root", ok=True):
        result = local(user, statement, False)
        assert (result.returncode == 0) == ok, (statement[:60], result.stderr[-350:])
        return result.stdout.strip()

    def audit():
        result = subprocess.run([sys.executable, "-IB", str(ROOT/"foundation/nexus_migrate.py"), "classes",
                                 "--socket", str(sock), "--client", str(prefix/"bin/mariadb")],
                                env=env, text=True, capture_output=True)
        return result.returncode, result.stdout.strip().splitlines()

    tid, own = map(int, sql("SELECT id,owner_id FROM owner_thread WHERE thread_key='first'").split())
    project = int(sql("SELECT id FROM project WHERE project_key='private'"))
    # Reuse an existing empty authority table for this synthetic projection: the
    # audit will see exactly one additional physical table, the candidate intake.
    sql(f"""CREATE VIEW owner_canonical_project_thread AS
         SELECT thread_id,{project} AS project_id,owner_id FROM owner_coordination_thread""")
    binding = f"INSERT INTO owner_coordination_thread VALUES({own},{tid})"
    sql(binding)
    sql((PENDING/"canonical-single-codex.sql").read_text().rstrip(";\n"))
    code, missing = audit()
    assert code and {line.split(".")[-1] for line in missing if line.startswith("UNCLASSIFIED ")} == {
        "message_id","connection_id","membership_id"}, missing
    template = (PENDING/"canonical-single-codex-class.sql.in").read_text().rstrip(";\n")
    sql(template, ok=False)
    assert sql("SELECT COUNT(*) FROM data_class WHERE table_name='codex_single_intake'") == "0"
    # Synthetic rendering only, never registered or released as a real unit.
    rendered = template.replace("@UNIT_ID@", "0000")
    sql(rendered)
    sql(rendered)
    assert audit() == (0, ["OK"])
    assert sql("SELECT COUNT(*) FROM data_class WHERE table_name='codex_single_intake' AND class='T3' AND retention_profile='while_active'") == "4"
    sql("UPDATE data_class SET class='T4' WHERE table_name='codex_single_intake' AND column_name='connection_id'")
    sql(rendered, ok=False)
    assert sql("SELECT class FROM data_class WHERE table_name='codex_single_intake' AND column_name='connection_id'") == "T4"
    cid = str(uuid.uuid4())
    sql(f"""CALL readiness_personal_transition('codex','subscription','chatgpt_device','{cid}');
        CALL readiness_local_report('codex','subscription','chatgpt_device','{cid}',UTC_TIMESTAMP(3),1,'ready','official_app',NULL,NULL);
        CALL owner_manager_thread('codex','subscription','chatgpt_device','{cid}',NULL,NULL);
        CALL owner_edit_project_manager({project},'{cid}',0,1)""","nobody")
    sql(f"""INSERT INTO manager_export_policy VALUES({project},'qa',UTC_TIMESTAMP()+INTERVAL 1 HOUR);
        INSERT INTO manager_pair_scope(thread_id,project_id,policy_revision,valid_until)
        VALUES({tid},{project},'qa',UTC_TIMESTAMP()+INTERVAL 1 HOUR)""")
    mid=int(sql(f"""CALL owner_post_addressed({tid},UUID(),'Synthetic lifecycle example','[]','["codex"]','["codex"]')""","nobody"))
    def active():
        return int(sql(f"SELECT COUNT(*) FROM manager_pair_eligible WHERE message={mid}"))
    assert active()==1
    sql(f"DELETE FROM owner_coordination_thread WHERE thread_id={tid}")
    assert active()==0
    sql(binding)
    assert active()==1
    epoch=sql(f"SELECT scope_epoch FROM manager_pair_scope WHERE thread_id={tid}")
    sql(f"UPDATE manager_pair_scope SET scope_epoch=UUID() WHERE thread_id={tid}")
    assert active()==0
    sql(f"UPDATE manager_pair_scope SET scope_epoch='{epoch}' WHERE thread_id={tid}")
    assert active()==1
    revision=int(sql(f"SELECT revision FROM owner_project_manager_choices WHERE project_id={project} AND connection_id='{cid}'"))
    sql(f"CALL owner_edit_project_manager({project},'{cid}',{revision},0)", "nobody")
    assert active()==0
    sql(f"CALL owner_edit_project_manager({project},'{cid}',{revision},1)", "nobody")
    assert active()==0
    assert sql(f"SELECT COUNT(*) FROM manager_pair_effect WHERE message_id={mid}")=="0"
    print("PASS classes 3 missing -> OK; 4 matching T3 rows; rerun and conflict refusal; missing binding=0, identical binding=1, new scope epoch=0, new nomination=0, effects=0")


if __name__=="__main__":
    prefix=Path(sys.argv[1])
    os.environ["NEXUS_QA_REGISTERED"]="1"
    test_agent_readiness.run(prefix, personal_thread_check=check, registered=True)
