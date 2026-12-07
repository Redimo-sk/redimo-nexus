# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run by the disposable manager pickup scenario, using separate local socket identities."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import uuid


def verify(local, scalar, project, cid, lease, thread, mid, tid, socket, env, collect):
    pin=hashlib.sha256(b"synthetic policy only").hexdigest()
    safe="Public planning note"
    safe_sha=hashlib.sha256(safe.encode()).hexdigest()
    source=scalar(f"SELECT SHA2(body,256) FROM owner_message WHERE id={mid}")
    generation=scalar(f"SELECT generation FROM readiness_connection WHERE connection_id='{cid}'")
    attempt_no,scope_epoch=scalar(f"SELECT t.attempt_no,b.scope_epoch FROM task t JOIN manager_pair_target b "
                                  f"ON b.message_id=t.message_id AND b.connection_id='{cid}' WHERE t.id={tid}").split()
    authority=str(uuid.uuid4())
    call=f"CALL agent_pickup_ceo_text('{lease}',{tid})"
    def attempt(sql,user="daemon"):
        return local(user,sql,False).returncode
    def report(origin="ceo_own",context="owner_manager_chat",verdict="allow",user="bin",anchor=None,
               output=safe_sha,observed="UTC_TIMESTAMP(6)",policy_hash=pin,expiration="UTC_TIMESTAMP(6)+INTERVAL 5 MINUTE"):
        proc=f"""SET SESSION timestamp=DEFAULT;CALL dlp_assess_ceo_text('{authority}','fixture-policy-1','{policy_hash}',{project},'{cid}',
               {generation},{tid},{attempt_no},'{scope_epoch}',{mid},{thread},'{anchor or source}','{origin}','{context}','{verdict}',
               '{safe}','{output}',{observed},{expiration})"""
        return local(user,proc,False)
    def authorize():
        local("root","SET GLOBAL init_connect=CONCAT('SET SESSION timestamp=',UNIX_TIMESTAMP(NOW(6)))")
        subprocess.run(["runuser","-u","nobody","--",sys.executable,__file__,"--approve",
                        str(thread),str(mid),str(tid),cid],check=True,env=env)
    def grant():
        local("root",f"""INSERT INTO ceo_text_authority VALUES('{authority}',{project},'{cid}','bin',
                 'fixture-policy-1','{pin}',UTC_TIMESTAMP()-INTERVAL 1 MINUTE,UTC_TIMESTAMP()+INTERVAL 1 HOUR,NULL)""")
    assert attempt(call) and report().returncode
    grant()
    assert scalar(f"SELECT COUNT(*) FROM ceo_text_scope WHERE task_id={tid}")=="1"
    assert report(user="daemon").returncode
    assert report(anchor="f"*64).returncode
    assert report(policy_hash="f"*64).returncode
    assert report(observed="UTC_TIMESTAMP()-INTERVAL 6 MINUTE").returncode
    assert report(expiration="UTC_TIMESTAMP(6)-INTERVAL 1 SECOND").returncode
    for origin in ("mixed","client","third_party","unknown"):
        result=report(origin)
        assert result.stdout.strip()=="withheld","expected a withheld assessment"
        assert attempt(call)
    assert report(context="project_chat").stdout.strip()=="withheld"
    assert report(verdict="unknown").stdout.strip()=="withheld"
    assert report(output="0"*64).stdout.strip()=="withheld"
    assert report().stdout.strip()=="eligible" and attempt(call)
    authorize()
    assert report("mixed").stdout.strip()=="withheld" and attempt(call)
    assert report().stdout.strip()=="eligible"
    authorize()
    local("root",f"UPDATE ceo_text_authority SET revoked_at=UTC_TIMESTAMP(6) WHERE id='{authority}'")
    assert attempt(call) and report().returncode
    authority=str(uuid.uuid4())
    grant()
    assert attempt(call)
    assert report().stdout.strip()=="eligible"
    assert attempt(call,"bin")
    if os.environ.get("NEXUS_TEST_CHROME"):
        from test_ceo_dlp_browser import verify_browser
        verify_browser(env,mid,thread,tid,cid,project,safe,collect)
        assert scalar(f"SELECT COUNT(*) FROM manager_pair_effect WHERE message_id={mid}")=="0"
        assert scalar(f"SELECT COUNT(*) FROM manager_public_pickup WHERE message_id={mid}")=="0"
    else:
        authorize()
        receipt=collect(safe)
    if not os.environ.get("NEXUS_TEST_CHROME"):
        reply=f"CALL agent_reply_ceo('{lease}',{tid},'{receipt}',NULL)"
        assert attempt(reply,"bin")
        local("root",f"UPDATE task SET attempt_no=attempt_no+1 WHERE id={tid}")
        assert attempt(reply)
        local("root",f"UPDATE task SET attempt_no=attempt_no-1 WHERE id={tid}")
    assert report().returncode
    assert scalar(f"SELECT COUNT(*) FROM ceo_text_assessment WHERE task_id={tid} AND collected_at IS NOT NULL")=="1"
    assert attempt("SELECT safe_text FROM ceo_text_assessment")
    local("root",f"UPDATE ceo_text_authority SET revoked_at=UTC_TIMESTAMP(6) WHERE id='{authority}'")
    if not os.environ.get("NEXUS_TEST_CHROME"):
        assert attempt(reply)
    subprocess.run(["runuser","-u","nobody","--",sys.executable,str(Path(__file__).with_name("test_manager_public_pickup.py")),
                    "--first",str(socket),str(thread),str(mid),str(tid),cid,"answered","0"],check=True,env=env)

if __name__=="__main__":
    from test_manager_public_pickup import personal_http
    from owner_setup import SetupConflict
    thread,mid,tid=map(int,sys.argv[2:5])
    cid=sys.argv[5]
    call=personal_http()
    rows=call(dict(thread=thread,message=mid,action="team_targets"))["targets"]
    assert any(r["provider"]=="claude" and r["task_id"]==tid and r["state"]=="ceo_review" for r in rows)
    scope=dict(task=tid,target_connection_id=cid)
    preview=call(dict(scope,action="preview_ceo_pickup"))
    assert preview["task_id"]==tid and preview["provider"]=="claude" and preview["connection_id"]==cid
    assert type(preview["project"]) is int and preview["policy_revision"]=="fixture-policy-1"
    assert preview["message"]==mid and preview["thread"]==thread and preview["preview"]=="Public planning note"
    for confirm,digest in ((False,preview["approval"]),(True,"0"*64)):
        try: call(dict(scope,action="approve_ceo_pickup",digest=digest,confirm=confirm))
        except SetupConflict: pass
        else: raise AssertionError("incorrect consent")
    for _ in range(2):
        receipt=call(dict(scope,action="approve_ceo_pickup",digest=preview["approval"],confirm=True))
        assert receipt==dict({k:preview[k] for k in ("project","provider","task_id","thread","message","connection_id","policy_revision")},state="ceo_approved")
