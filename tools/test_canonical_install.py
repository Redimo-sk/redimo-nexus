# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Exercise install-canonical-thread.sh and the system checklist import on a private, freshly migrated MariaDB.

Usage: test_canonical_install.py SOCKET [CLIENT]. Synthetic data only. Refuses a database that already
carries a canonical binding or a coordination thread."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STEP = ROOT / "foundation" / "install-canonical-thread.sh"
IMPORT = ROOT / "foundation" / "import-checklist.py"


def main():
    if len(sys.argv) not in (2, 3):
        sys.exit("Usage: test_canonical_install.py SOCKET [CLIENT]")
    sock = sys.argv[1]
    client = sys.argv[2] if len(sys.argv) == 3 else "mariadb"

    def sql(query):
        done = subprocess.run([client, "--no-defaults", "--default-character-set=utf8mb4", "--protocol=socket",
                               "--socket=" + sock, "--batch", "--skip-column-names", "nexus", "-e", query],
                              capture_output=True, text=True, timeout=60)
        assert done.returncode == 0, (query, done.stderr)
        return done.stdout.strip()

    def step(state, *more):
        return subprocess.run(["sh", str(STEP), sock, str(state), *more], capture_output=True, text=True, timeout=120)

    def load(thread, doc, tmp):
        path = Path(tmp) / "source.json"
        path.write_text(json.dumps(doc), encoding="utf-8")
        done = subprocess.run([sys.executable, "-B", str(IMPORT), "--socket", sock, "--thread", str(thread),
                               "--scope", "system", str(path)], capture_output=True, text=True, timeout=60)
        return done.returncode, done.stdout.strip()

    def snapshot():
        return sql("""SELECT CONCAT_WS('|',(SELECT COUNT(*) FROM project),(SELECT COUNT(*) FROM owner_thread),
            (SELECT COUNT(*) FROM owner_coordination_thread),(SELECT COUNT(*) FROM owner_canonical_project_thread_binding),
            (SELECT COUNT(*) FROM owner_canonical_project_thread_generation),(SELECT COUNT(*) FROM owner_checklist),
            IFNULL((SELECT CONCAT_WS(',',thread_id,project_id,owner_id,generation,scope_epoch)
                    FROM owner_canonical_project_thread),'-'))""")

    assert sql("SELECT (SELECT COUNT(*) FROM owner_canonical_project_thread_binding)"
               "+(SELECT COUNT(*) FROM owner_coordination_thread)") == "0", "use a freshly migrated database"
    owner, first = sql("SELECT CONCAT(t.owner_id,' ',t.id) FROM owner_thread t JOIN person o ON o.id=t.owner_id "
                       "WHERE t.thread_key='first' AND o.person_key='foundation-owner'").split()
    doc = {"key": "fixture-system", "title": "Fixture system list",
           "items": [{"id": "check", "title": "Fixture item", "state": "done"}]}
    with tempfile.TemporaryDirectory() as tmp:
        state = Path(tmp) / "state"
        state.mkdir()
        base = snapshot()
        assert load(first, doc, tmp)[0] != 0 and snapshot() == base
        print("PASS without the binding: the system import refuses and claims no coordination thread")

        sql(f"INSERT INTO owner_coordination_thread(owner_id,thread_id) VALUES({owner},{first})")
        held = snapshot()
        done = step(state)
        assert done.returncode == 1 and snapshot() == held and not any(state.iterdir()), (done.returncode, done.stderr)
        sql(f"DELETE FROM owner_coordination_thread WHERE owner_id={owner}")
        assert snapshot() == base
        print("PASS an existing coordination thread stops the step before the first write; nothing deleted or bound")

        assert step(state, "no such lead").returncode == 2 and snapshot() == base and not any(state.iterdir())
        rid = "00000000-0000-4000-8000-000000000b61"
        (state / "first-project").write_text(rid + "\n", encoding="ascii")
        sql(f"CALL owner_create_project('{rid}','REDIMO Nexus')")
        done = step(state)
        assert done.returncode == 0, done.stderr
        row = sql("""SELECT CONCAT_WS('|',p.project_key,p.display_name,p.owner_person_id,t.owner_id,
            IFNULL(t.project_id,'NULL'),t.thread_key,pr.provider_key,c.thread_id=v.thread_id,
            (SELECT COUNT(*) FROM project WHERE display_name='REDIMO Nexus'),t.title)
            FROM owner_canonical_project_thread v JOIN project p ON p.id=v.project_id
            JOIN owner_thread t ON t.id=v.thread_id
            JOIN owner_canonical_project_thread_generation g ON g.generation=v.generation
            JOIN provider pr ON pr.id=g.lead_provider_id
            JOIN owner_coordination_thread c ON c.owner_id=v.owner_id""")
        key = "sys-" + (state / "system-thread").read_text(encoding="ascii").strip()
        assert row == f"owner-{rid}|REDIMO Nexus|{owner}|{owner}|NULL|{key}|claude|1|1|Koordinácia", row
        bound = snapshot()
        print("PASS interrupted run continued: the saved project, one system thread outside the first conversation, "
              "binding with lead claude, coordination thread equal to the bound thread")

        assert step(state).returncode == 0 and snapshot() == bound
        sql(f"UPDATE project SET display_name='Renamed by the owner' WHERE project_key='owner-{rid}'")
        empty = Path(tmp) / "empty"
        empty.mkdir()
        assert step(state).returncode == 0 and step(empty).returncode == 0 and snapshot() == bound
        assert not any(empty.iterdir())
        assert sql(f"SELECT display_name FROM project WHERE project_key='owner-{rid}'") == "Renamed by the owner"
        print("PASS repeated runs, also without the saved requests, change nothing; the owner's rename stays")

        thread = int(sql("SELECT thread_id FROM owner_canonical_project_thread"))
        assert load(first, doc, tmp)[0] != 0 and snapshot() == bound
        assert load(thread, doc, tmp) == (0, "imported")
        assert load(thread, doc, tmp) == (0, "unchanged")
        sql(f"INSERT INTO owner_thread(thread_key,owner_id,title) SELECT 'fixture-twin',owner_id,title "
            f"FROM owner_thread WHERE id={thread}")
        twin = int(sql("SELECT id FROM owner_thread WHERE thread_key='fixture-twin'"))
        after = snapshot()
        assert load(twin, dict(doc, key="fixture-other"), tmp)[0] != 0 and snapshot() == after
        assert sql(f"SELECT CONCAT(COUNT(*),'|',MIN(thread_id)) FROM owner_checklist WHERE owner_id={owner}") == f"1|{thread}"
        print("PASS system import: first conversation and an identically titled thread refused, "
              "bound thread imported once, identical replay unchanged")
    print("RESULT PASS")


if __name__ == "__main__":
    main()
