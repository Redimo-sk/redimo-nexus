# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run only via test-manager-bootstrap.sh bridge-capture-history in a disposable Linux namespace."""
import json
import os
from pathlib import Path
import pwd
import socket
import subprocess
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "foundation"))


def web_fixture():
    # Only the vendor status boundary is synthetic. The actual /pair, /change and /state
    # handlers, SQL account, recipient checks, request marker, and MariaDB are exercised.
    import maria_owner
    from test_manual_bridge_owner import web_fixture as run
    real = maria_owner.connected_recipients
    maria_owner.connected_recipients = lambda rows: real([r for r in rows if r["provider_key"] != "grok"]) | {
        r["provider_key"] for r in rows if r["provider_key"] == "grok"}
    run()


def http(mode, tid, rid, label, *recipients):
    from test_manager_public_pickup import personal_http
    call = personal_http()
    if mode == "denied":
        from owner_setup import SetupConflict
        try:
            call(dict(action="message", thread=int(tid), request_id=rid, body=label, recipients=list(recipients)), "/change")
        except SetupConflict as exc:
            assert str(exc) == "recipient_unavailable", exc
        else:
            raise AssertionError("unavailable recipient accepted")
        return
    if mode == "skips":
        # 2000786: what the owner console receives from /state (only the total and the last time).
        print(json.dumps(call({}, "/state", "GET").get("codex_capture_skips")))
        return
    if mode in ("read", "delivery"):
        rows = [r for r in call({}, "/state", "GET")["message"] if r["thread"] == int(tid) and r["body"] == label]
        assert len(rows) == 1 and rows[0]["recipients"] == sorted(recipients), rows
        if mode == "delivery":
            evidence = call(dict(action="team_targets", thread=int(tid), message=rows[0]["id"]))
            assert evidence["delivery_receipts"] == {provider: [] for provider in recipients}, evidence
        print(rows[0]["id"])
        return
    row = call(dict(action="message", thread=int(tid), request_id=rid, body=label, recipients=list(recipients)), "/change")
    assert row["delivery_state"] == "local_receipt" and row["agent_received"] is False and row["recipients"] == sorted(recipients), row
    print(row["message_id"])


def main(prefix, db):
    import test_addressed_message_bridge as peer
    from test_manager_public_pickup import owner_web
    from risk_consent import terms, unix_actor
    assert set(name for _, name in socket.if_nameindex()) == {"lo"}
    peer.prefix, peer.socket = prefix, db
    sql = peer.sql
    owner = lambda query: sql(query, "nobody")
    for forbidden in ("UPDATE reviewed_codex_pair_setting SET capture_enabled=0 WHERE singleton=1",
                      "SELECT COUNT(*) FROM bridge_owner_capture_candidate"):
        sql(forbidden, "nobody", success=False, expected_error="1142")
    sql("SELECT COUNT(*) FROM bridge_capture_skip", "nobody", success=False, expected_error="1142")
    assert owner("SELECT CONCAT_WS(':',skipped,sql_errors,setting_missing) FROM owner_bridge_capture_health") == "0:0:0"
    assert sql("SELECT class FROM data_class WHERE table_name='bridge_capture_skip' AND column_name=''") == "T2"
    assert sql("SELECT DEFINER FROM information_schema.VIEWS WHERE TABLE_SCHEMA='nexus' AND TABLE_NAME='bridge_owner_capture_candidate'") == "root@localhost"
    print("PASS console cannot change capture configuration or read the private provenance source")
    print("PASS 2000786: the console reads only the skip counter (0), the raw skip rows stay private, the candidate view has an explicit DEFINER")
    text, digest = terms(ROOT / "foundation/START.md")
    actor = unix_actor(pwd.getpwnam("nobody").pw_uid)
    sql(f"""SET @o=(SELECT id FROM person WHERE person_key='foundation-owner');
        INSERT INTO risk_owner_install VALUES (1,UUID(),@o,'{actor}');
        INSERT INTO project(project_key,display_name,status,source,owner_person_id,created_by)
         VALUES('capture-fixture','Capture fixture','active','fixture',@o,'fixture')""")
    def consent(choice):
        seq = int(sql("SELECT COALESCE(MAX(seq),0) FROM risk_owner_decision"))
        owner(f"CALL risk_owner_decide('{actor}','{digest}',CONVERT(UNHEX('{text.encode().hex()}') USING utf8mb4),{choice},{seq})")
    consent(1)
    owner("""CALL owner_change_setup_roster(UUID(),0,'managers','3','["codex","claude","grok"]');
          CALL owner_change_setup_roster(UUID(),1,'nodes','1',NULL);
          CALL owner_change_setup_roster(UUID(),2,'path','new',NULL); CALL readiness_bind_selected_managers()""")
    tid = int(sql("SELECT id FROM owner_thread WHERE thread_key='first'"))
    proj = int(sql("SELECT id FROM project WHERE project_key='capture-fixture'"))
    sql(f"""INSERT INTO manager_pair_scope(thread_id,project_id,scope_epoch,policy_revision,valid_until)
             VALUES({tid},{proj},UUID(),'fixture-1',UTC_TIMESTAMP()+INTERVAL 1 HOUR);
          INSERT INTO manager_export_policy VALUES({proj},'fixture-1',UTC_TIMESTAMP()+INTERVAL 1 HOUR)""")
    def connect():
        cid = str(uuid.uuid4())
        owner(f"""CALL readiness_personal_transition('codex','subscription','chatgpt_device','{cid}');
           CALL readiness_local_report('codex','subscription','chatgpt_device','{cid}',UTC_TIMESTAMP(3),1,'ready','official_app',NULL,NULL);
           START TRANSACTION;CALL owner_manager_thread('codex','subscription','chatgpt_device','{cid}',NULL,NULL);COMMIT""")
        revision = owner(f"SELECT revision FROM owner_project_manager_choices WHERE project_id={proj} AND connection_id='{cid}'")
        assert revision, [sql(f"SELECT COUNT(*) FROM {table} WHERE connection_id='{cid}'") for table in ("readiness_selected","readiness_report","manager_thread_epoch","owner_manager_thread_live")]
        rev = int(revision)
        owner(f"CALL owner_edit_project_manager({proj},'{cid}',{rev},1)")
        return cid

    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        path.chmod(0o711)
        env = dict(os.environ)
        with owner_web(path, db, env, fixture_entry=Path(__file__)):
            captures = []
            persisted = {}
            def skips():
                return json.loads(subprocess.check_output(
                    ["runuser", "-u", "nobody", "--", sys.executable, "-B", __file__, "--http", "skips", str(tid), "-", "-"],
                    env=env, text=True, timeout=30).strip())
            assert skips() is None, "no skip, no notice data"
            print("PASS 2000786: /state carries no skip count while nothing was skipped", flush=True)
            def post(case, capture, recipients=("codex", "grok"), skip=None):
                skipped = int(sql("SELECT COUNT(*) FROM bridge_capture_skip"))
                rid = str(uuid.uuid4())
                label = "Public QA " + case
                args = [str(tid), rid, label, *recipients]
                def request(mode):
                    return int(subprocess.check_output(
                        ["runuser", "-u", "nobody", "--", sys.executable, "-B", __file__, "--http", mode, *args],
                        env=env, text=True, timeout=30).strip())
                mid = request("post")
                assert request("post") == request("read") == mid
                assert sql(f"SELECT COUNT(*) FROM owner_message WHERE request_id='{rid}'") == "1"
                assert sql(f"SELECT GROUP_CONCAT(p.provider_key ORDER BY p.provider_key) FROM owner_message_recipient r JOIN provider p ON p.id=r.provider_id WHERE r.message_id={mid}") == ",".join(sorted(recipients))
                actual = sql(f"SELECT connection_id FROM bridge_owner_input WHERE message_id={mid}")
                assert actual == (capture or ""), (case, actual, capture)
                rows = sql(f"SELECT CONCAT_WS(':',reason,COALESCE(error_code,'-'),p.provider_key) FROM bridge_capture_skip s JOIN provider p ON p.id=s.provider_id WHERE s.message_id={mid}")
                expected = f"{skip[0]}:{skip[1] if skip[1] else '-'}:codex" if skip else ""
                assert rows == expected and int(sql("SELECT COUNT(*) FROM bridge_capture_skip")) == skipped + bool(skip), (case, rows, expected)
                health = owner("SELECT CONCAT_WS(':',skipped,sql_errors,setting_missing) FROM owner_bridge_capture_health")
                assert health.split(":")[0] == str(skipped + bool(skip)), (case, health)
                if skip:
                    print(f"PASS 2000786 {case}: message saved, capture skipped and counted ({expected}), owner counter {health}", flush=True)
                if capture:
                    captures.append((mid,capture))
                for table in ("manager_pair_effect", "bridge_manual_delivery", "manager_export_review", "manager_pair_review"):
                    assert sql(f"SELECT COUNT(*) FROM {table} WHERE message_id={mid}") == "0", table
                print(f"PASS {case}: 1 persisted message, {len(recipients)} selected recipients, {int(bool(capture))} captures, zero reviewed exports/decisions/deliveries, replay and fresh /state identical", flush=True)
                persisted[case] = (mid, args)
                return mid

            # Global authorization failures remain failures and cannot be swallowed by a trigger.
            invalid_rid = str(uuid.uuid4())
            subprocess.run(["runuser", "-u", "nobody", "--", sys.executable, "-B", __file__, "--http", "denied", str(tid), invalid_rid, "Public QA unavailable recipient", "claude"], env=env, check=True, timeout=30)
            assert sql(f"SELECT COUNT(*) FROM owner_message WHERE request_id='{invalid_rid}'") == "0"
            print("PASS unavailable recipient rejected before storage", flush=True)
            first = connect()
            post("unique", first)
            current = connect()
            assert sql(f"SELECT COUNT(*) FROM readiness_connection WHERE connection_id IN ('{first}','{current}')") == "2"
            assert sql(f"SELECT connection_id FROM readiness_selected WHERE connection_id IN ('{first}','{current}')") == current
            post("two-issued-one-selected", current)
            consent(0)
            consent(1)
            consent(1)
            assert sql("SELECT COUNT(*) FROM risk_owner_decision WHERE accepted=1") == "2"
            assert sql("SELECT COUNT(*) FROM risk_console_latest WHERE accepted=1") == "1"
            post("repeated-consent", current)

            # Inject cardinalities only at the private optional projection, after normal /change
            # authorization. Both UUIDs came from successful normal connection transitions.
            # Core auth, terms, membership, target binding and approval remain untouched.
            sql("RENAME TABLE bridge_owner_capture_candidate TO qa_original_capture_candidate")
            cols = sql("SELECT GROUP_CONCAT(COLUMN_NAME ORDER BY ORDINAL_POSITION) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA='nexus' AND TABLE_NAME='qa_original_capture_candidate'").split(",")
            projection = ",".join(f"'{first}' AS connection_id" if c == "connection_id" else c for c in cols)
            base = "CREATE OR REPLACE VIEW bridge_owner_capture_candidate AS SELECT * FROM qa_original_capture_candidate"
            sql(base + " UNION ALL SELECT * FROM qa_original_capture_candidate")
            sql("FLUSH TABLES")  # MariaDB caches trigger dependencies across fixture-only view replacement.
            post("duplicate-identical-observation", current)
            sql(base + " UNION ALL SELECT " + projection + " FROM qa_original_capture_candidate")
            assert "connection_id" in cols, cols
            sql("FLUSH TABLES")
            post("two-distinct-candidates", None)
            sql("DROP VIEW bridge_owner_capture_candidate; RENAME TABLE qa_original_capture_candidate TO bridge_owner_capture_candidate")
            sql("FLUSH TABLES")
            post("original-projection-restored", current)
            sql("CREATE TABLE qa_fault_counter(n INT NOT NULL) ENGINE=MEMORY; INSERT INTO qa_fault_counter VALUES(0)")
            sql("""DELIMITER //
CREATE TRIGGER qa_capture_unavailable BEFORE INSERT ON bridge_owner_input FOR EACH ROW
BEGIN UPDATE qa_fault_counter SET n=n+1; SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='fixture_capture_unavailable'; END//
DELIMITER ;""")
            sql("FLUSH TABLES")
            post("optional-write-failed", None, skip=("sql_error", 1644))
            assert sql("SELECT n FROM qa_fault_counter") == "1"
            sql("DROP TRIGGER qa_capture_unavailable; FLUSH TABLES")
            for code, state in ((1370, "42000"), (1142, "42000")):
                sql(f"""DELIMITER //
CREATE TRIGGER qa_capture_denied BEFORE INSERT ON bridge_owner_input FOR EACH ROW
BEGIN UPDATE qa_fault_counter SET n=n+1; SIGNAL SQLSTATE '{state}' SET MYSQL_ERRNO={code}, MESSAGE_TEXT='fixture_capture_denied'; END//
DELIMITER ;""")
                sql("FLUSH TABLES")
                post(f"optional-write-denied-{code}", None, skip=("sql_error", code))
                sql("DROP TRIGGER qa_capture_denied; FLUSH TABLES")
            assert sql("SELECT n FROM qa_fault_counter") == "3"
            # Real 1449: the private candidate view with a DEFINER account that does not exist.
            unit = (ROOT / "foundation/bridge-capture-skip-counter.sql").read_text()
            view = unit[unit.index("CREATE OR REPLACE ALGORITHM=MERGE DEFINER=CURRENT_USER"):]
            view = view[:view.index(";") + 1]
            sql(view.replace("DEFINER=CURRENT_USER", "DEFINER='qa_ghost'@'localhost'"))
            sql("FLUSH TABLES")
            post("candidate-view-definer-missing", None, skip=("sql_error", 1449))
            sql(view)
            sql("FLUSH TABLES")
            post("fault-cleared", current)
            # Add a test-only FK to the optional sink. It accepts all earlier captures. The
            # next local message has no row in this test allow-list, so the real engine raises 1452.
            sql("""CREATE TABLE qa_capture_existing_id(id BIGINT UNSIGNED PRIMARY KEY) ENGINE=InnoDB;
                   INSERT INTO qa_capture_existing_id SELECT DISTINCT message_id FROM bridge_owner_input;
                   ALTER TABLE bridge_owner_input ADD CONSTRAINT qa_capture_fk FOREIGN KEY(message_id) REFERENCES qa_capture_existing_id(id)""")
            fk_mid = post("optional-fk-refusal", None, skip=("sql_error", 1452))
            assert sql(f"SELECT COUNT(*) FROM qa_capture_existing_id WHERE id={fk_mid}") == "0"
            sql(f"""INSERT INTO bridge_owner_input(message_id,provider_id,connection_id,source_sha)
                    SELECT message_id,provider_id,connection_id,source_sha FROM bridge_owner_capture_candidate WHERE message_id={fk_mid}""",
                success=False, expected_error="1452")
            sql("ALTER TABLE bridge_owner_input DROP FOREIGN KEY qa_capture_fk")
            sql("UPDATE reviewed_codex_pair_setting SET capture_enabled=0 WHERE singleton=1")
            post("capture-disabled", None)
            old, args = persisted["unique"]
            read = int(subprocess.check_output(["runuser", "-u", "nobody", "--", sys.executable, "-B", __file__, "--http", "delivery", *args], env=env, text=True, timeout=30))
            assert read == old
            sql("UPDATE reviewed_codex_pair_setting SET capture_enabled=1 WHERE singleton=1")
            post("capture-reenabled", current)
            old, args = persisted["capture-disabled"]
            back = int(subprocess.check_output(["runuser", "-u", "nobody", "--", sys.executable, "-B", __file__, "--http", "post", *args], env=env, text=True, timeout=30))
            assert back == old and sql(f"SELECT COUNT(*) FROM bridge_owner_input WHERE message_id={old}") == "0"
            assert sql(f"SELECT COUNT(*) FROM owner_message_recipient WHERE message_id={old}") == "2"
            print("PASS re-enabled replay of a skipped UUID retains both local receipts without backfill")
            sql("CREATE TABLE qa_setting_copy AS SELECT * FROM reviewed_codex_pair_setting WHERE singleton=1; DELETE FROM reviewed_codex_pair_setting WHERE singleton=1")
            post("setting-row-missing", None, skip=("setting_missing", None))
            sql("INSERT INTO reviewed_codex_pair_setting SELECT * FROM qa_setting_copy; DROP TABLE qa_setting_copy")
            post("setting-row-restored", current)
            assert owner("SELECT CONCAT_WS(':',skipped,sql_errors,setting_missing) FROM owner_bridge_capture_health") == "6:5:1"
            shown = skips()
            last = sql("""SELECT CONCAT(DATE_FORMAT(MAX(occurred_at),'%Y-%m-%dT%H:%i:%s.'),
                LPAD(FLOOR(MICROSECOND(MAX(occurred_at))/1000),3,'0'),'Z') FROM bridge_capture_skip""")
            assert shown == {"skipped": 6, "last_skipped_at": last}, (shown, last)
            print(f"PASS 2000786: /state gives the owner console only the total and the last time {shown}", flush=True)
            sql("""DELIMITER //
CREATE TRIGGER qa_counter_unavailable BEFORE INSERT ON bridge_capture_skip FOR EACH ROW
BEGIN UPDATE qa_fault_counter SET n=n+1; SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='fixture_counter_unavailable'; END//
CREATE TRIGGER qa_capture_unavailable BEFORE INSERT ON bridge_owner_input FOR EACH ROW
BEGIN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='fixture_capture_unavailable'; END//
DELIMITER ;""")
            sql("FLUSH TABLES")
            post("capture-and-counter-failed", None)
            sql("DROP TRIGGER qa_capture_unavailable; FLUSH TABLES")
            sql("CREATE TABLE qa_setting_copy AS SELECT * FROM reviewed_codex_pair_setting WHERE singleton=1; DELETE FROM reviewed_codex_pair_setting WHERE singleton=1")
            post("setting-missing-and-counter-failed", None)
            sql("INSERT INTO reviewed_codex_pair_setting SELECT * FROM qa_setting_copy; DROP TABLE qa_setting_copy")
            sql("DROP TRIGGER qa_counter_unavailable; FLUSH TABLES")
            assert sql("SELECT n FROM qa_fault_counter") == "5"
            print("PASS 2000786: a failing counter write never blocks the owner message (capture fault and missing setting), the counter stays 6", flush=True)
            post("counter-restored", current)
            print("PASS 2000786: owner counter 6 skips = 5 SQL errors (1644, 1370, 1142, 1449, 1452) + 1 missing setting; capture-disabled and no-pair are not counted")
            sql(f"UPDATE manager_pair_scope SET valid_until=UTC_TIMESTAMP()-INTERVAL 1 SECOND WHERE thread_id={tid}")
            unmapped = post("no-pair", None)
            assert sql(f"SELECT COUNT(*) FROM manager_pair_target WHERE message_id={unmapped}") == "0"
            sql(view.replace("DEFINER=CURRENT_USER", "DEFINER='qa_ghost'@'localhost'"))
            sql("FLUSH TABLES")
            unmapped = post("no-pair-with-invalid-candidate-definer", None)
            assert sql(f"SELECT COUNT(*) FROM manager_pair_target WHERE message_id={unmapped}") == "0"
            sql(view)
            sql("FLUSH TABLES")
            assert owner("SELECT CONCAT_WS(':',skipped,sql_errors,setting_missing) FROM owner_bridge_capture_health") == "6:5:1"
            print("PASS 2000786: a message without a reviewed pair target is not counted even with an invalid candidate DEFINER", flush=True)
            for mid, cid in captures:
                assert sql(f"SELECT connection_id FROM bridge_owner_input WHERE message_id={mid}") == cid
            print("PASS earlier provenance retained; no historical capture backfill")


if __name__ == "__main__":
    if sys.argv[1] == "--fixture-web":
        web_fixture()
    elif sys.argv[1] == "--http":
        http(*sys.argv[2:])
    else:
        main(*sys.argv[1:])
