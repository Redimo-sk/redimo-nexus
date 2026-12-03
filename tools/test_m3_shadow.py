#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Run only inside tools/test-manager-bootstrap.sh m3, against its private Unix socket."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import subprocess
import sys
import uuid

prefix, socket = sys.argv[1:3]
def db(statement, user="root", error=None):
    cmd=[prefix+"/bin/mariadb","--no-defaults","--protocol=socket","--socket="+socket,
         "--user="+user,"--batch","--skip-column-names","nexus"]
    if user!="root":
        cmd=["runuser","-u",user,"--","env","LD_LIBRARY_PATH="+os.environ["LD_LIBRARY_PATH"],*cmd]
    result=subprocess.run(cmd,input=statement,text=True,capture_output=True,timeout=20)
    if error:
        assert result.returncode and error in result.stderr, (error,result.stderr)
    else:
        assert result.returncode==0,result.stderr
    return result.stdout.strip()

def uid():
    return str(uuid.uuid4())

def attempts_count():
    return db("SELECT CONCAT((SELECT COUNT(*) FROM m3_task),':',(SELECT COUNT(*) FROM m3_task_event),':',(SELECT COUNT(*) FROM m3_outbox))")

thread=int(db("SELECT id FROM owner_thread WHERE thread_key='first'"))
msg=int(db("SELECT MIN(id) FROM owner_message"))
request=uid()
call=f"CALL owner_shadow_task_create('{request}',{thread},{msg})"
with ThreadPoolExecutor(max_workers=2) as pool:
    ids=list(pool.map(lambda _:db(call,"nobody"),range(2)))
assert ids[0]==ids[1] and attempts_count()=="1:1:1"
task=int(ids[0])
db(f"CALL owner_post_files({thread},UUID(),'second',JSON_ARRAY())","nobody")
second=db("SELECT MAX(id) FROM owner_message")
db(f"CALL owner_shadow_task_create('{request}',{thread},{second})","nobody","request_conflict")
db("INSERT INTO person(person_key,display_name,kind,source,created_by) VALUES ('private-fixture','Private','external','synthetic','test')")
db("INSERT INTO owner_thread(thread_key,owner_id,title) SELECT 'private-fixture',id,'Private' FROM person WHERE person_key='private-fixture'")
foreign=int(db("SELECT id FROM owner_thread WHERE thread_key='private-fixture'"))
db(f"INSERT INTO owner_message(thread_id,request_id,body) VALUES({foreign},UUID(),'private')")
foreign_msg=db("SELECT MAX(id) FROM owner_message")
for scoped in (thread, foreign):
    db(f"CALL owner_shadow_task_create(UUID(),{scoped},{foreign_msg})","nobody","scope_unavailable")
assert attempts_count()=="1:1:1"
db("CREATE USER 'www-data'@'localhost' IDENTIFIED VIA unix_socket; GRANT EXECUTE ON PROCEDURE nexus.m3_shadow_step TO 'www-data'@'localhost'")
db("CREATE USER 'daemon'@'localhost' IDENTIFIED VIA unix_socket; GRANT EXECUTE ON PROCEDURE nexus.m3_shadow_step TO 'daemon'@'localhost'")
s1,s2=uid(),uid()
def step(worker,sid,epoch,command,evidence="NULL",error=None):
    return db(f"CALL m3_shadow_step({task},'{sid}',{epoch},'{command}',{evidence})",worker,error)
step("daemon",s2,0,"claim",error="scope_unavailable")
db(f"INSERT INTO m3_shadow_worker_scope VALUES('www-data',{thread}),('daemon',{thread})")
# Thread-only leases cannot stand in for delivery to a named provider. Cover both
# the current recipient relation and pre-multiselect messages with a draft target.
for target_type in ("named_recipient","legacy_draft"):
    db(f"CALL owner_post_files({thread},UUID(),'synthetic addressed note',JSON_ARRAY())","nobody")
    mid=int(db("SELECT MAX(id) FROM owner_message"))
    provider_id=int(db("SELECT id FROM provider WHERE provider_key='codex'"))
    if target_type=="named_recipient":
        db(f"INSERT INTO owner_message_recipient VALUES({mid},{provider_id})")
    else:
        db(f"UPDATE owner_message SET draft_provider_id={provider_id} WHERE id={mid}")
    targeted=int(db(f"CALL owner_shadow_task_create(UUID(),{thread},{mid})","nobody"))
    db(f"CALL m3_shadow_step({targeted},'{s1}',0,'claim',NULL)","www-data","scope_unavailable")
    assert db(f"SELECT CONCAT(state,':',revision,':',lease_epoch) FROM m3_task WHERE id={targeted}")=="queued:1:0"
# Existing installations can have a lease obtained prior to the expand migration.
# Preserve the record and reject both a new effect and an unsupported claim of completion.
db("DROP TRIGGER m3_shadow_recipient_scope")
assert db(f"CALL m3_shadow_step({targeted},'{s1}',0,'claim',NULL)","www-data")=="1"
expand=(Path(__file__).resolve().parents[1]/"foundation/m3-task-recipient-scope.sql").read_text()
db(expand)
db(expand)
for command,digest in (("heartbeat","NULL"),("begin_effect","NULL"),("report","REPEAT('b',64)")):
    db(f"CALL m3_shadow_step({targeted},'{s1}',1,'{command}',{digest})","www-data","scope_unavailable")
assert db(f"SELECT CONCAT(state,':',revision,':',lease_epoch) FROM m3_task WHERE id={targeted}")=="leased:2:1"

def claim(pair):
    try:
        return step(*pair,0,"claim")
    except AssertionError as error:
        assert "lease_lost" in str(error),str(error)
        return ""
with ThreadPoolExecutor(max_workers=2) as pool:
    outcomes=list(pool.map(claim,[("www-data",s1),("daemon",s2)]))
assert sorted(outcomes)==["","1"]
first,other=(("www-data",s1),("daemon",s2)) if outcomes[0] else (("daemon",s2),("www-data",s1))
step(*other,1,"heartbeat",error="lease_lost")
step(*first,1,"heartbeat")
db(f"UPDATE m3_task SET lease_expires_at=UTC_TIMESTAMP(6)-INTERVAL 1 SECOND WHERE id={task}")
assert step(*other,1,"claim")=="2"
step(*first,1,"report","REPEAT('a',64)",error="lease_lost")
step(*other,2,"begin_effect")
db(f"UPDATE m3_task SET lease_expires_at=UTC_TIMESTAMP(6)-INTERVAL 1 SECOND WHERE id={task}")
assert db(f"SELECT state FROM owner_console_task_ledger WHERE task_id={task}","nobody")=="uncertain"
step(*first,2,"claim",error="effect_uncertain")
step(*other,2,"claim",error="lease_lost")
for relation in ("m3_task","m3_outbox","owner_message"):
    db("SELECT * FROM "+relation,"www-data","denied")
db("UPDATE m3_task_event SET actor_ref='forbidden'","nobody","denied")

# Interrupt after creating the task and event but before the held outbox insert can commit.
db("CREATE TRIGGER test_interrupt BEFORE INSERT ON m3_outbox FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='interrupted'")
pre=attempts_count()
db(f"CALL owner_shadow_task_create(UUID(),{thread},{second})","nobody","interrupted")
assert attempts_count()==pre
db("DROP TRIGGER test_interrupt")
task=int(db(f"CALL owner_shadow_task_create(UUID(),{thread},{second})","nobody"))
step(*first,0,"claim")
step(*first,1,"report","REPEAT('b',64)")
assert db(f"SELECT CONCAT(state,':',evidence_sha256) FROM owner_console_task_ledger WHERE task_id={task}","nobody")=="reported:"+("b"*64)
# Actual legacy transport statuses are mirrored transactionally, with no second sender.
for key,val in (("managers",1),("nodes",1),("path","'migration'")):
    db(f"CALL owner_change_setup(UUID(),(SELECT revision FROM owner_console_setup),'{key}',{val})")
rid=uid()
db(f"""INSERT INTO owner_migration_attempt
(request_id,thread_id,provider_id,attempt_no,run_id,status,handbook_revision,runtime_app)
SELECT '{rid}',{thread},id,1,UUID(),'sending',1,'synthetic' FROM provider WHERE provider_key='codex'""")
task=int(db(f"SELECT task_id FROM owner_console_task_ledger WHERE plan_request_id='{rid}'","nobody"))
step(*first,0,"claim",error="scope_unavailable")
db(f"UPDATE owner_migration_attempt SET status='answered',reply='synthetic answer' WHERE request_id='{rid}'")
assert db(f"SELECT state='reported' AND evidence_sha256=SHA2('synthetic answer',256) FROM owner_console_task_ledger WHERE task_id={task}","nobody")=="1"
assert db("SELECT COUNT(*) FROM m3_outbox WHERE mode<>'held'")=="0"
schema=(Path(__file__).resolve().parents[1]/"foundation/m3-task-ledger.sql").read_text()
# Model a pre-ledger plan on upgrade; the stored result remains exclusively in its original row.
db("DROP TRIGGER m3_plan_insert")
historical=uid()
db(f"""INSERT INTO owner_migration_attempt
(request_id,thread_id,provider_id,attempt_no,run_id,status,reply,handbook_revision,runtime_app)
SELECT '{historical}',{thread},id,2,UUID(),'answered','old synthetic reply',1,'synthetic' FROM provider WHERE provider_key='codex'""")
assert db(f"SELECT COUNT(*) FROM m3_task WHERE plan_request_id='{historical}'")=="0"
db(schema)
assert db(f"SELECT COUNT(*) FROM owner_console_task_ledger WHERE plan_request_id='{historical}' AND state='reported' AND evidence_sha256=SHA2('old synthetic reply',256)","nobody")=="1"
pre=attempts_count()
db(schema)
assert attempts_count()==pre
assert db("""SELECT COUNT(*) FROM m3_task_event e LEFT JOIN m3_task_event p ON p.task_id=e.task_id AND p.seq=e.seq-1
WHERE NOT(e.previous_hash<=>p.event_hash) OR BINARY e.event_hash<>BINARY m3_event_digest(e.task_id,e.seq,e.old_state,e.new_state,e.lease_epoch,e.actor_ref,e.occurred_at,e.evidence_sha256,e.previous_hash)""")=="0"
print("PASS shadow create/replay/abort, foreign thread denial, 2 claimants, stale epoch, uncertain effect, reported evidence, first plan, chained events, held outbox and reapply.")
