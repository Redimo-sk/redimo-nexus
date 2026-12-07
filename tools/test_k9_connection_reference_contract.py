# SPDX-License-Identifier: AGPL-3.0-only
"""Exercise the pending K9 migration against registered MariaDB when run as a script."""
from pathlib import Path
import sys
import uuid

import test_agent_readiness

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
from local_vault import reference


def check(local, sock, env, thread, other_connection):
    def sql(statement, user="root"):
        return local(user, statement).stdout.strip()

    def owner(statement):
        return sql(statement, "nobody")

    revision = int(sql("SELECT MAX(revision) FROM owner_setup_decision"))
    owner(f"""CALL owner_change_setup_roster(UUID(),{revision},'managers','1','["groq"]');
              CALL readiness_bind_selected_managers()""")
    cluster, account, cid = [str(uuid.uuid4()) for _ in range(3)]
    worker = "nxv-fixture"
    method = "groq_mcp_api"
    ref = reference(cluster, worker, "groq", method, account)
    assert owner(f"CALL readiness_personal_transition('groq','api','{method}','{cid}')") == "1"
    who, generation, seat, app, own = map(int, sql(f"""SELECT c.agent_id,c.generation,c.seat_id,c.app_id,a.owner_person_id
            FROM readiness_connection c JOIN agent a ON a.id=c.agent_id WHERE c.connection_id='{cid}'""").split())
    sql((test_agent_readiness.FOUNDATION.parent / 'tools/pending-migrations/k9-api-key-vault.sql').read_text())
    instance = sql("SELECT instance_uuid FROM instance_identity")
    sql(f"CALL k9_approve('{cid}','{account}','{instance}','groq','{method}','{worker}','{ref}','Fixture',UUID())")
    assert sql(f"SELECT state,kv_version FROM k9_account_binding WHERE account_id='{account}'") == "stored\t0"

    def admissible(expected_cid=cid, expected_generation=generation, expected_worker=worker, expected_owner=own,
                   expected_account=account):
        # Trusted caller values are fixed synthetic fixtures, never browser inputs.
        rows = sql(f"""SELECT b.secret_ref FROM k9_approved_binding b
            JOIN k9_selected_scope s ON s.connection_id=b.connection_id
            WHERE b.connection_id='{expected_cid}' AND b.generation={expected_generation}
            AND s.app_id={app} AND s.seat_id={seat} AND b.owner_id={expected_owner}
            AND b.worker='{expected_worker}' AND b.account_id='{expected_account}'
            AND b.provider='groq' AND b.method='{method}' AND b.instance_uuid='{instance}'""")
        return rows == reference(cluster,expected_worker,"groq",method,expected_account)

    assert not local("nobody", "SELECT secret_ref FROM identity", False).returncode == 0
    assert admissible()
    assert not admissible(expected_worker="nxv-other") and not admissible(expected_owner=own+1000)
    assert not admissible(expected_account=str(uuid.uuid4())) and not admissible(expected_cid=other_connection)
    assert not admissible(expected_generation=generation+1)
    sql("UPDATE identity SET state='disabled' WHERE identity_key=CONCAT('k9:',(SELECT account_id FROM k9_account_binding LIMIT 1))")
    assert not admissible()
    sql("UPDATE identity SET state='active' WHERE identity_key=CONCAT('k9:',(SELECT account_id FROM k9_account_binding LIMIT 1))")
    replacement = str(uuid.uuid4())
    owner(f"CALL readiness_personal_transition('groq','api','{method}','{replacement}')")
    assert not admissible() and not admissible(expected_cid=replacement)
    print("PASS metadata only: exact active binding=1; other worker/owner/account/connection/generation, disabled identity, rotation and unbound successor=0; web cannot read reference")


if __name__ == "__main__":
    test_agent_readiness.run(Path(sys.argv[1]) if len(sys.argv) > 1 else Path('/usr'),
                             personal_thread_check=check, registered=True)
