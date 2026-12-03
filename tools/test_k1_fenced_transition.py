# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Test-only transition. Run inside test-manager-bootstrap.sh k1-schema-transition."""
import hashlib
from pathlib import Path
import sys
import time

FOUNDATION = Path(__file__).resolve().parents[1] / "foundation"
sys.path.insert(0, str(FOUNDATION))
import nexus_migrate as migrations


def main(prefix, socket, phase):
    for ns in ("mnt", "net"):
        assert Path("/proc/self/ns", ns).stat().st_ino != Path("/proc/1/ns", ns).stat().st_ino
    directory = Path(socket).parent
    assert (directory / "registered-task-book-release").is_dir()
    db = migrations.Database(socket, prefix + "/bin/mariadb")
    assert db.value("SELECT @@skip_networking") == "1"
    assert Path(db.value("SELECT @@datadir")).resolve() == directory / "data"
    assert db.value("SELECT COUNT(*) FROM nexus.device WHERE device_key='synthetic-test-device'") == "1"
    release = hashlib.sha256((FOUNDATION / "SHA256SUMS").read_bytes()).hexdigest()
    units = migrations.load_manifest()[0]["units"]
    old_data = """SELECT SHA2(CONCAT_WS(':',t.id,m.id,u.id,SHA2(m.body,256),SHA2(u.content,256)),256)
                  FROM nexus.owner_thread t JOIN nexus.owner_message m ON m.thread_id=t.id
                  JOIN nexus.owner_message_upload u ON u.message_id=m.id WHERE t.thread_key='first'"""
    proof = directory / "before-k1.sha256"
    if phase == "apply":
        assert list(migrations.register(db)) == [u["id"] for u in units[:32]]
        before = db.value(old_data)
        assert before and len(before) == 64
        proof.write_text(before)
        try:
            migrations.apply(db, release=release)
        except migrations.Refused as error:
            assert "unit 0033 requires a separately approved fenced upgrade" in str(error)
        else:
            raise AssertionError("Running predecessor writers must be fenced first")
        assert len(migrations.register(db)) == 32
        # The fixture has no running application or worker. Record the exact unit only after real execution.
        unit = units[32]
        assert unit["id"] == "0033" and unit["requires_fenced_upgrade"]
        started = time.time()
        migrations.record(db, unit, "running", release, started)
        db.apply_file(FOUNDATION / unit["file"])
        migrations.record(db, unit, "applied", release, started, time.time())
        # Unit 0034 is a contract unit as well: refused while unfenced, then recorded the same way.
        try:
            migrations.apply(db, release=release)
        except migrations.Refused as error:
            assert "unit 0034 requires a separately approved fenced upgrade" in str(error)
        else:
            raise AssertionError("Unit 0034 must be fenced as well")
        unit = units[33]
        assert unit["id"] == "0034" and unit["requires_fenced_upgrade"]
        started = time.time()
        migrations.record(db, unit, "running", release, started)
        db.apply_file(FOUNDATION / unit["file"])
        migrations.record(db, unit, "applied", release, started, time.time())
        for unit in units[32:34]:
            db.apply_file(FOUNDATION / unit["file"])
    # After the two fenced contract units the runner applies the later units itself, once. Later fenced
    # contract units are refused before anything runs until the operator fences the writers.
    fenced = False
    later = [u for u in units[34:] if u.get("requires_fenced_upgrade")]
    if phase == "apply" and later:
        try:
            migrations.apply(db, release=release)
        except migrations.Refused as error:
            assert "unit %s requires a separately approved fenced upgrade" % later[0]["id"] in str(error)
        else:
            raise AssertionError("Unit %s must be fenced as well" % later[0]["id"])
        assert len(migrations.register(db)) == 34
        fenced = True
    assert migrations.apply(db, release=release, fenced=fenced) == ([u["id"] for u in units[34:]] if phase == "apply" else [])
    actual = migrations.register(db)
    assert all(actual[u["id"]]["sha256"] == u["sha256"] and actual[u["id"]]["state"]=="applied" for u in units)
    assert db.value(old_data) == proof.read_text()
    assert db.value("SELECT COUNT(*) FROM nexus.task_outbox") == "0"
    assert db.value("""SELECT COUNT(*) FROM mysql.procs_priv WHERE Db='nexus' AND
                      Routine_name='owner_prepare_first_team' AND User='nexus_owner_console'
                      AND FIND_IN_SET('Execute',Proc_priv)""") == "1"
    print("PASS", phase, "%d registered hashes, historical chat and attachment preserved, owner EXECUTE, zero queued effects" % len(units))


if __name__ == "__main__":
    main(*sys.argv[1:])
