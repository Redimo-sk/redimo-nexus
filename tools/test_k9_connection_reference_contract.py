# SPDX-License-Identifier: AGPL-3.0-only
"""Review-only K9 metadata experiment. No secret store, grant, network, or provider call."""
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
    # Only the disposable issuer fixture inserts the following rows. It is not a
    # production registration endpoint, an OS impersonation, or a token lease.
    sql(f"""INSERT INTO identity(identity_key,agent_id,gateway,trust_level_code,auth_method,secret_ref,state,
        approved_by,approved_at,source,owner_person_id,created_by) VALUES ('k9-probe',{who},'none',
        'D4','vault_helper','{ref}','active','fixture',UTC_TIMESTAMP(3),'fixture',{own},'fixture');
        CREATE TABLE qa_k9_binding(connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
        identity_id BIGINT UNSIGNED NOT NULL REFERENCES identity(id),
        account_uuid CHAR(36) NOT NULL,worker VARCHAR(48) NOT NULL);
        INSERT INTO qa_k9_binding SELECT '{cid}',id,'{account}','{worker}' FROM identity WHERE identity_key='k9-probe'""")

    def admissible(expected_cid=cid, expected_generation=generation, expected_worker=worker, expected_owner=own,
                   expected_account=account):
        # Trusted caller values are fixed synthetic fixtures, never browser inputs.
        rows = sql(f"""SELECT i.secret_ref FROM qa_k9_binding b JOIN identity i ON i.id=b.identity_id
            JOIN readiness_connection c ON c.connection_id=b.connection_id AND c.agent_id=i.agent_id
            JOIN readiness_selected current ON current.agent_id=c.agent_id AND current.connection_id=c.connection_id
            JOIN readiness_personal_slot ps ON ps.app_id=c.app_id AND ps.agent_id=c.agent_id
            JOIN seat s ON s.id=c.seat_id AND s.provider_id=ps.provider_id
            JOIN provider p ON p.id=ps.provider_id AND p.is_active
            JOIN agent a ON a.id=c.agent_id AND a.seat_id=c.seat_id AND a.owner_person_id=i.owner_person_id
            WHERE i.auth_method='vault_helper' AND i.is_active AND i.state='active' AND i.approved_at IS NOT NULL
            AND i.approved_by IS NOT NULL AND i.valid_from<=CURRENT_TIMESTAMP(3)
            AND (i.expires_at IS NULL OR i.expires_at>CURRENT_TIMESTAMP(3))
            AND (i.valid_to IS NULL OR i.valid_to>CURRENT_TIMESTAMP(3))
            AND a.is_active AND s.is_active AND i.owner_person_id={expected_owner}
            AND b.connection_id='{expected_cid}' AND c.generation={expected_generation}
            AND c.app_id={app} AND c.seat_id={seat} AND BINARY b.worker=BINARY '{expected_worker}'
            AND b.account_uuid='{expected_account}' AND BINARY p.provider_key=BINARY 'groq'
            AND c.access_mode='api' AND BINARY c.access_method=BINARY '{method}'""")
        return rows == reference(cluster,expected_worker,"groq",method,expected_account)

    assert not local("nobody", "SELECT secret_ref FROM identity", False).returncode == 0
    assert admissible()
    assert not admissible(expected_worker="nxv-other") and not admissible(expected_owner=own+1000)
    assert not admissible(expected_account=str(uuid.uuid4())) and not admissible(expected_cid=other_connection)
    assert not admissible(expected_generation=generation+1)
    sql("UPDATE identity SET state='disabled' WHERE identity_key='k9-probe'")
    assert not admissible()
    sql("UPDATE identity SET state='active' WHERE identity_key='k9-probe'")
    replacement = str(uuid.uuid4())
    owner(f"CALL readiness_personal_transition('groq','api','{method}','{replacement}')")
    assert not admissible() and not admissible(expected_cid=replacement)
    print("PASS metadata only: exact active binding=1; other worker/owner/account/connection/generation, disabled identity, rotation and unbound successor=0; web cannot read reference")


if __name__ == "__main__":
    test_agent_readiness.run(Path(sys.argv[1]), personal_thread_check=check, registered=True)
