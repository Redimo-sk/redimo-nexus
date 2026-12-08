# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""An owner-managed Codex account reference; does not grant model execution."""
from uuid import UUID
from terminal_workspace import ControllerClient, WorkspaceError

def reference(value):
    try:
        return isinstance(value,str) and UUID(value).int != 0 and str(UUID(value)) == value
    except (ValueError,TypeError):
        return False

def matching(rows, generation):
    return (len(rows)==1 and rows[0]["generation"]==generation and reference(generation)
            and reference(rows[0]["profile_id"]))

def view(row):
    return {"generation":row["generation"],"profile_id":row["profile_id"],
            "enrollment":"withdrawn" if row["withdrawn_at"] else "enrolled",
            "enrolled_at":row["enrolled_at"].isoformat(),"native_status":"unverified"}

def permitted_launch(store,uid,generation,profile,command):
    with store.cursor() as cur:
        cur.execute("CALL owner_codex_profile('status',%s,%s)",(uid,generation))
        rows=cur.fetchall()
    return bool(command in ("login","logout") and matching(rows,generation) and rows[0]["profile_id"]==profile
                and (rows[0]["withdrawn_at"] is None or command=="logout"))

def route(onboarding, uid, payload, workspace=None):
    if type(uid) is not int or not 1000 <= uid < 2**32-1:
        return 403, {"error":"personal_owner_required"}
    action=payload.get("action")
    shapes={"list":{"action"}, "enroll":{"action","request_id","confirm"},
            "status":{"action","generation"}, "withdraw":{"action","generation","confirm"},
            "open_login":{"action","generation","confirm"}, "open_logout":{"action","generation","confirm"}}
    for operation in ("launch_login","launch_logout"):
        shapes[operation]={"action","generation","request_id","confirm"}
    if not isinstance(action,str) or action not in shapes or set(payload)!=shapes[action]:
        return 422, {"error":"invalid_action"}
    if "confirm" in payload and payload["confirm"] is not True:
        return 422, {"error":"confirmation_required"}
    ref=payload.get("request_id") if action=="enroll" else payload.get("generation")
    if ((action!="list" and not reference(ref))
            or (action.startswith("launch_") and not reference(payload["request_id"]))):
        return 422,{"error":"invalid_profile_reference"}
    def read(operation):
        with onboarding.store.cursor() as cur:
            cur.execute("CALL owner_codex_profile(%s,%s,%s)",(operation,uid,ref))
            return cur.fetchall()
    try:
        rows=read("status" if action.startswith(("open_","launch_")) else action)
    except Exception as exc:
        if exc.args and exc.args[0] in (1305,1370):
            return 503, {"error":"personal_enrollment_unavailable"}
        if exc.args and exc.args[0]==1644:
            return 403, {"error":"personal_scope_required"}
        raise
    if action=="list":
        return 200, {"accounts":[view(row) for row in rows]}
    if not rows:
        return 404, {"error":"personal_profile_unknown"}
    if not matching(rows,rows[0]["generation"] if action=="enroll" else ref):
        return 409,{"error":"personal_identity_unverified","native_status":"unverified"}
    state=view(rows[0])
    if action.startswith("launch_"):
        if workspace is None:
            return 503,{"error":"personal_terminal_unavailable"}
        if action=="launch_login" and state["enrollment"]!="enrolled":
            return 409,{"error":"personal_profile_withdrawn"}
        command=action.split("_",1)[1]
        try:
            return 200,workspace.prepare_codex(uid,ref,state["profile_id"],command,payload["request_id"])
        except WorkspaceError as denied:
            return denied.status,{"error":denied.code}
    if action.startswith("open_"):
        if action=="open_login" and state["enrollment"]!="enrolled":
            return 409,{"error":"personal_profile_withdrawn"}
        command="login" if action=="open_login" else "logout"
        # Both arguments are generated server-side UUIDs. The interface can copy the
        # complete instruction into the clipboard and open the ordinary Ubuntu terminal.
        state["terminal_command"]="bash /opt/redimo-nexus/current/codex-personal.sh %s %s %s" % (
            command,state["generation"],state["profile_id"])
    if action=="status" and state["enrollment"]=="enrolled":
        try:
            observation=ControllerClient().request(uid,"codex-profile-status",generation=ref,profile=state["profile_id"])
        except (OSError,WorkspaceError):
            return 200,state
        if isinstance(observation,dict) and observation=={"ok":True,"state":"signed_in"}:
            current=read("status")
            if current:
                if not matching(current, ref):
                    return 409,{"error":"personal_identity_unverified","native_status":"unverified"}
                state=view(current[0])
                if state["enrollment"]=="enrolled" and state["profile_id"]==rows[0]["profile_id"]:
                    state["native_status"]="signed_in"
            else:
                return 404,{"error":"personal_profile_unknown"}
    return 200,state
