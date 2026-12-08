"""Full published adapter, synthetic receiver processes, two independent Linux profiles."""
from pathlib import Path
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
import hashlib,json,os,sys,time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"foundation"))
import codex_selected as c
def require(t):
    if not t: raise AssertionError
def denied(action):
    try:action()
    except (ValueError,c.Unavailable):return
    raise AssertionError("operation should have stopped")
require(os.geteuid()!=0 and not sys.flags.optimize)
require({x.split(":")[0].strip() for x in Path("/proc/net/dev").read_text().splitlines()[2:]}=={"lo"})
qa=Path("/run/nexus-selected-test"); fixture=Path("/opt/test/native-fixture")
c.native.BINARY=str(fixture);c.native.BINARY_SHA256=hashlib.sha256(fixture.read_bytes()).hexdigest()
c.native.ROOT=qa/"legacy-global-must-remain-unused"
db=c.SelectedAccounts()
def binding(n):
    return c.Binding(str(uuid4()),str(uuid4()),1,n,"subscription","chatgpt_device")
a,b=binding(1),binding(2)
# Enroll each as a deliberate action, retaining separate histories of the receiving processes.
for k,account in ((a,"A"),(b,"B")):
    db.enroll(k)
    with db._profile(k) as p:(qa/(p.root.name+".choice")).write_text(account)
    db.begin_login(k)
for k in (a,b):
    until=time.monotonic()+10
    while db.state(k)=="pending" and time.monotonic()<until:time.sleep(.02)
    require(db.state(k)=="ready")
def review(k,msg):
    return {"connection_id":k.connection,"state":"needs_approval","digest":hashlib.sha256(msg.encode()).hexdigest(),
            "provider":"codex","billable":False,"mode":"subscription","method":"chatgpt_device","preview":msg}
def send(k,msg):
    with db.reserve_reviewed(k,review(k,msg),selected_connection=k.connection) as attempt:return attempt()
def rejected_review(k,rev,selected):
    with db.reserve_reviewed(k,rev,selected_connection=selected) as attempt:attempt()
denied(lambda:rejected_review(b,review(a,"crossed"),b.connection))
denied(lambda:rejected_review(a,review(a,"crossed"),b.connection))
denied(lambda:rejected_review(a,dict(review(a,"paid"),mode="api"),a.connection))
denied(lambda:rejected_review(b,dict(review(b,"unexpected-charge"),billable=True),b.connection))
with ThreadPoolExecutor(2) as ex:
    fa=ex.submit(send,a,"first");fb=ex.submit(send,b,"first")
    require((fa.result(),fb.result())==("QA-A first","QA-B first"))
denied(lambda:send(replace(b,owner=2),"wrong-owner"))
denied(lambda:send(replace(b,generation=a.generation),"wrong-generation"))
denied(lambda:send(replace(b,account=1),"wrong-account"))
denied(lambda:replace(b,mode="api",method="openai_vault_api"))
denied(lambda:db.begin_login(b))
snapshot=review(a,"once")
with db.reserve_reviewed(a,snapshot,selected_connection=a.connection) as one:
    snapshot["preview"]="later-edited"
    require(one()=="QA-A once")
    denied(one)
denied(one)
# Recheck the reported identity of the originally signed-in native profile.
with db._profile(a) as p:
    path=p.root/"home"/"qa-account"; path.write_text("B")
    require(db.state(a)=="unavailable" and db.state(b)=="ready")
    denied(lambda:send(a,"changed-login")); path.write_text("A")
    require(db.state(a)=="ready")
with db.reserve_reviewed(a,review(a,"between-checks"),selected_connection=a.connection) as handle:
    path.write_text("B")
    denied(handle)
    path.write_text("A")
db.disconnect(a);denied(lambda:send(a,"stale-draft"));denied(lambda:db.enroll(a))
require(send(b,"after-A")=="QA-B after-A")
try:send(b,"uncertain")
except RuntimeError:pass
else:raise AssertionError
def rows(name):
    return [json.loads(l) for l in (qa/(name+".jsonl")).read_text().splitlines()]
hist=[[(r["kind"],r["text"]) for r in rows(n)] for n in ("A","B")]
require(hist==[[("login",None),("turn","first"),("turn","once")],[("login",None),("turn","first"),("turn","after-A"),("turn","uncertain")]])
require(len({r["profile"] for n in ("A","B") for r in rows(n)})==2)
require(not any(r["api_env"] for n in ("A","B") for r in rows(n)))
require(not c.native.ROOT.exists())
db.disconnect(b);denied(lambda:send(b,"after-both"))
print(json.dumps({"passed":True,"receiver":"local QA processes","verified_accounts":["A","B"],"native_adapter":"unchanged restricted single_attempt exec","successful_turns":{"A":2,"B":2},"uncertain_attempts":1,"uncertain_retries":0,"after_A_disconnect":{"A":0,"B":1},"stale_draft_calls":0,"api_calls":0,"real_provider_calls":0,"distinct_home_count":2,"legacy_root_created":False}))
