# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Authenticated owner route. Never accept profile, owner, receipt, argv or account identity from the UI."""
from uuid import UUID
from terminal_workspace import WorkspaceError
import antigravity_control as control
import antigravity_personal as ag

class Denied(Exception):
    pass

def ref(value):
    try:return type(value) is str and str(UUID(value))==value and UUID(value).int!=0
    except (ValueError,TypeError):return False

def query(store,uid,op,gen=None,req=None,profile=None,attempt=None,receipt=None,account=None,instance=None):
    with store.cursor() as cur:
        cur.execute("CALL owner_antigravity_profile(%s,%s,%s,%s,%s,%s,%s,%s,%s)",(op,uid,gen,req,profile,attempt,receipt,account,instance))
        return list(cur.fetchall())

def ticket(uid,row):
    return {"uid":uid,"generation":row["generation"],"profile":row["profile_id"],"connection":row["connection_id"]}

def view(row,live=False):
    withdrawn=bool(row["withdrawn_at"])
    confirmed=bool(row["activated_at"]) and not withdrawn and live
    return {"generation":row["generation"],"profile_id":row["profile_id"],"connection_id":row["connection_id"],
            "account_ref":row["account_ref"] if confirmed else None,"account_verified":False,"external_account_verified":False,
            "enrollment":"withdrawn" if withdrawn else "enrolled","connected":confirmed,
            "native_status":"signed_in_profile_unverified" if confirmed else ("signed_out" if row["signed_out_at"] and not withdrawn else "unverified"),
            "status_label":"Prihlásené v tomto profile, účet neoverený" if confirmed else None,
            "enrolled_at":row["enrolled_at"].isoformat()}

class Host:
    def __init__(self,store,broker=None):
        self.store=store; self.broker=control.request if broker is None else broker

    def current(self,uid,generation):
        rows=query(self.store,uid,"status",generation)
        return rows[0] if rows else None

    def permitted_launch(self,uid,g,p,cmd,attempt,*,existing=False):
        row=self.current(uid,g)
        if not row or row["profile_id"]!=p:return False
        if row["withdrawn_at"] or cmd not in ("login","logout"):return False
        if existing and cmd=="login" and row["activated_at"]:
            obs=self.private_receipt(uid,row)
            return bool(obs and obs.attempt==attempt and obs.receipt_id==row["receipt_id"])
        if cmd=="logout":
            if not row["activated_at"] or row["logout_attempt"]!=attempt:return False
        elif row["activated_at"] or row["attempt"]!=attempt:return False
        return self.broker("arm",**ticket(uid,row),command=cmd,attempt=attempt).get("armed") is True

    def private_receipt(self,uid,row):
        obs=self.broker("proof",**ticket(uid,row))
        if (obs.get("state") not in ("signed_in_profile_unverified","signed_out") or not ref(obs.get("receipt"))
            or (not ref(obs.get("instance")) or obs["instance"]!=row["instance_id"]) or not ref(obs.get("account_ref")) or obs.get("method")!="oauth-personal"
            or obs.get("user_selected") is not True or type(obs.get("terminal_exit")) is not int or obs["terminal_exit"]!=0
            or obs.get("provider_verified") is not (obs["state"]=="signed_in_profile_unverified")
            or not ref(obs.get("attempt")) or any(obs.get(k)!=v for k,v in ticket(uid,row).items())):
            return None
        binding=ag.Binding(obs["instance"],str(uid),row["connection_id"],row["generation"])
        return ag.Receipt(binding,obs["attempt"],obs["account_ref"],obs["method"],obs["terminal_exit"],
                          obs["provider_verified"],obs["user_selected"],obs["state"],obs["receipt"],row["profile_id"])

    def activate_once(self,uid,row,obs):
        if not obs or obs.binding.instance!=row["instance_id"] or not ref(obs.receipt_id) or obs.profile_ref!=row["profile_id"]:return None
        binding=ag.Binding(row["instance_id"],str(uid),row["connection_id"],row["generation"])
        if not ag.valid_login(binding,row["attempt"],obs):return None
        rows=query(self.store,uid,"activate",row["generation"],None,row["profile_id"],obs.attempt,obs.receipt_id,obs.account_ref,obs.binding.instance)
        return rows[0] if rows and rows[0]["activation_won"]==1 and not rows[0]["withdrawn_at"] else None

    def status(self,uid,row,consume=True):
        if row["withdrawn_at"] or not row["instance_id"]:return view(row)
        try:obs=self.private_receipt(uid,row)
        except (OSError,ValueError,control.Unavailable):obs=None
        if consume and obs:
            if obs.native_state=="signed_out" and row["logout_attempt"]==obs.attempt:
                query(self.store,uid,"finish_logout",row["generation"],profile=row["profile_id"],attempt=obs.attempt,instance=obs.binding.instance)
            elif row["attempt"] and not row["activated_at"]:self.activate_once(uid,row,obs)
        row=self.current(uid,row["generation"])
        if not row:return None
        return view(row,bool(obs and obs.native_state=="signed_in_profile_unverified" and row["receipt_id"]==obs.receipt_id))

    def disconnect_one(self,uid,g,workspace):
        rows=query(self.store,uid,"withdraw",g)
        if not rows:return None
        row=rows[0];state=view(row);cleanup=False;windows_closed=False
        try:cleanup=self.broker("withdraw",**ticket(uid,row)).get("withdrawn") is True
        except (OSError,ValueError,control.Unavailable):pass
        if workspace is not None:
            try:workspace.close_agy(uid,g);windows_closed=True
            except (WorkspaceError,OSError):pass
        state["cleanup_pending"]=not (cleanup and windows_closed)
        return state

def route(onboarding,uid,payload,workspace=None,*,host=None):
    if type(uid) is not int or not 1000<=uid<2**32-1:return 403,{"error":"personal_owner_required"}
    shapes={"readiness":{"action"},"list":{"action"},"enroll":{"action","request_id","confirm"},"status":{"action","generation"},
            "launch_login":{"action","generation","request_id","confirm"},"launch_logout":{"action","generation","request_id","confirm"},
            "withdraw":{"action","generation","confirm"}}
    if type(payload) is not dict or type(payload.get("action")) is not str:return 422,{"error":"invalid_action"}
    op=payload["action"]
    if op not in shapes or set(payload)!=shapes[op]:return 422,{"error":"invalid_action"}
    if ("confirm" in payload and payload["confirm"] is not True) or any(k in payload and not ref(payload[k]) for k in ("generation","request_id")):
        return 422,{"error":"invalid_profile_request"}
    h=Host(onboarding.store) if host is None else host;g=payload.get("generation");req=payload.get("request_id")
    try:
        if op=="readiness":
            if not workspace or not workspace.available(uid):
                return 200,{"ready":False,"reason":"personal_terminal_unavailable"}
            try:ready=h.broker("ready")
            except (control.Unavailable,OSError):ready={}
            if ready.get("ready") is not True or not ref(ready.get("instance")):
                return 200,{"ready":False,"reason":"personal_runtime_unavailable"}
            return 200,{"ready":True}
        if op=="list":return 200,{"accounts":[h.status(uid,row,False) or view(row) for row in query(h.store,uid,"list")]}
        if op=="enroll":
            rows=query(h.store,uid,"enroll",req=req)
            return (200,h.status(uid,rows[0],False) or view(rows[0])) if rows else (404,{"error":"personal_profile_unknown"})
        if op=="withdraw":
            state=h.disconnect_one(uid,g,workspace)
            if state is None:return 404,{"error":"personal_profile_unknown"}
            return (503 if state["cleanup_pending"] else 200),state
        row=h.current(uid,g)
        if not row:return 404,{"error":"personal_profile_unknown"}
        if op=="status":return 200,h.status(uid,row) or view(row)
        cmd="logout" if op=="launch_logout" else "login"
        if row["withdrawn_at"] or bool(row["activated_at"])!=(cmd=="logout"):return 409,{"error":"personal_profile_not_pending"}
        if not workspace or not workspace.available(uid):return 503,{"error":"personal_terminal_unavailable"}
        ready=h.broker("ready")
        if ready.get("ready") is not True or not ref(ready.get("instance")):return 503,{"error":"personal_runtime_unavailable"}
        rows=query(h.store,uid,"begin_"+cmd,g,req,instance=ready["instance"])
        af="attempt" if cmd=="login" else "logout_attempt"
        if not rows or rows[0]["withdrawn_at"] or rows[0]["instance_id"]!=ready["instance"] or not rows[0][af] or rows[0][cmd+"_request"]!=req:
            return 409,{"error":"personal_attempt_conflict"}
        row=rows[0]
        state=h.status(uid,row,False) if cmd=="logout" else view(row)
        if state is None:return 404,{"error":"personal_profile_unknown"}
        return 200,{**state,**workspace.prepare_agy(uid,g,row["profile_id"],cmd,req,row[af])}
    except WorkspaceError as e:return e.status,{"error":e.code}
    except (control.Unavailable,OSError):return 503,{"error":"personal_runtime_unavailable"}
    except Exception as e:
        if e.args and e.args[0] in (1305,1370,1146):return 503,{"error":"personal_enrollment_unavailable"}
        if e.args and e.args[0]==1644:return 403,{"error":"personal_scope_required"}
        raise

def owner_http(handler,onboarding,access,workspace,payload,*,resume_scope=None):
    # Called only after Nexus has applied the same host and owner-session checks as the Codex route.
    if not access or not onboarding:return handler.respond(403,b"{}")
    import json
    code,result=route(onboarding,handler.owner_uid(),payload,workspace)
    if code == 200 and resume_scope is not None and payload.get("action") == "list":
        result["resume_scope"] = resume_scope
    return handler.respond(code,json.dumps(result).encode())
