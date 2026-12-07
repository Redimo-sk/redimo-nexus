# SPDX-License-Identifier: AGPL-3.0-only
"""Read the owner HTTP state with the old schema, empty authority and synthetic bindings."""
import os
from pathlib import Path
import pwd
import sys
import tempfile

from test_agent_readiness import run
from test_manager_public_pickup import owner_web, personal_http
from test_qa_workspace import as_peer
from risk_consent import terms, unix_actor

ROOT = Path(__file__).resolve().parents[1]


def exercise(local, socket, env, _manager_thread, _connection):
    def admin(statement):
        return local("root", statement).stdout.strip()

    owner = int(admin("SELECT id FROM person WHERE person_key='foundation-owner'"))
    project = int(admin("SELECT id FROM project WHERE project_key='private'"))
    _, digest = terms(ROOT / "foundation/START.md")
    actor = unix_actor(pwd.getpwnam("nobody").pw_uid)
    admin(f"""INSERT INTO risk_owner_install VALUES (1,UUID(),{owner},'{actor}');
        INSERT INTO risk_owner_terms VALUES ('{digest}','fixture');
        INSERT INTO risk_owner_decision(instance_id,owner_id,digest,accepted)
        SELECT instance_id,owner_id,'{digest}',1 FROM risk_owner_install;
        INSERT INTO owner_thread(thread_key,owner_id,title) VALUES('test-system',{owner},'Test');
        DELETE FROM readiness_selected""")
    thread = int(admin("SELECT id FROM owner_thread WHERE thread_key='test-system'"))
    assert admin("SELECT COUNT(*) FROM manager_pair_scope WHERE thread_id="+str(thread)) == "0"

    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        folder.chmod(0o711)
        with owner_web(folder, socket, env):
            def check(expected):
                def state():
                    os.environ.update({k:v for k,v in env.items() if k.startswith("NEXUS_TEST_OWNER_")})
                    return personal_http()({}, "/state", "GET")
                actual = as_peer("nobody",state)
                chats = [r for r in actual["item"] if r["kind"] == "chat"]
                assert all(isinstance(r["is_system_coordination"], bool) for r in chats)
                assert {r["id"] for r in chats if r["is_system_coordination"]} == expected
                return actual["first"]

            first = check(set())
            admin((ROOT/"tools/pending-migrations/owner-coordination-flag.sql").read_text())
            check(set())
            assert local("nobody","SELECT * FROM owner_canonical_project_thread",False).returncode
            # Stand-in for the installer's private, typed 0061 read contract.
            admin("""CREATE TABLE test_binding AS SELECT * FROM owner_canonical_project_thread;
                CREATE OR REPLACE ALGORITHM=TEMPTABLE SQL SECURITY DEFINER VIEW owner_canonical_project_thread
                AS SELECT * FROM test_binding""")
            def bind(tid, uid):
                admin(f"INSERT INTO test_binding VALUES({tid},{project},{uid},1,UUID())")
            bind(thread,owner + 99)
            check(set())
            admin("DELETE FROM test_binding")
            bind(thread,owner)
            check({thread})
            bind(thread,owner)
            check(set())
            admin("DELETE FROM test_binding")
            bind(first,owner)
            check({first})
            assert first == 1  # The independent QA /state fixture also sees its own thread 1.
            admin("DELETE FROM test_binding")
            check(set())
    print("Owner HTTP /state: pre-projection, empty, owner mismatch, bound without agents, ambiguous and revoked PASS")


if __name__ == "__main__":
    run(Path(sys.argv[1]),personal_thread_check=exercise,registered=True)
