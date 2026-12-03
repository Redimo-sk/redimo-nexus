# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Only this release's public DB seed can enter an external preview."""
import hashlib
from owner_setup import SetupConflict

REVISION=1
DIGEST="0fede21970b822506b9a72aecf000abd7141dfbb903f7e60c2bdccdd370122fa"

def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

def is_public_brief(text):
    return isinstance(text,str) and digest(text)==DIGEST

def read(cur):
    cur.execute("SELECT guide,migration_task,brief_sha256 FROM owner_public_handbook WHERE revision=%s",(REVISION,))
    row=cur.fetchone()
    if row:
        text=row["guide"]+"\n\n"+row["migration_task"]
        if row["brief_sha256"]==DIGEST and is_public_brief(text):
            return {"revision":REVISION,"guide":row["guide"],"brief":text,"digest":DIGEST}
    raise SetupConflict("public_handbook_unverified")

def bind_authenticated(cur, provider, mode, method, connection_id):
    """Call after the local, current, official app has reported success in this transaction."""
    cur.execute("CALL owner_manager_thread(%s,%s,%s,%s,NULL,NULL)", (provider,mode,method,connection_id))
    return cur.fetchone()["thread_id"]


def require_current(cur, thread_id, provider, mode, method, connection_id):
    cur.execute("""SELECT thread_id FROM owner_manager_thread_live WHERE thread_id=%s AND provider_key=%s
                   AND access_mode=%s AND access_method=%s AND connection_id=%s FOR UPDATE""",
                (thread_id,provider,mode,method,connection_id))
    if not cur.fetchone():
        raise SetupConflict("manager_thread_changed")


def threads(store, payload=None):
    from maria_owner import require_active_owner
    from uuid import UUID
    if payload is None:
        with store.cursor() as cur:
            require_active_owner(cur)
            cur.execute("SELECT agent_key,thread_id,epoch FROM owner_manager_thread_live ORDER BY thread_id")
            return {"threads":list(cur.fetchall())}
    if set(payload)!={"agent","provider","thread","request_id","confirm"} or payload["confirm"] is not True:
        raise ValueError("invalid_manager_thread")
    agent,provider,thread=payload["agent"],payload["provider"],payload["thread"]
    if not all(isinstance(s,str) for s in (agent,provider,payload["request_id"])) or type(thread) is not int or thread<1:
        raise ValueError("invalid_manager_thread")
    rid=str(UUID(payload["request_id"]))
    if not provider.isascii() or not provider.isalnum() or len(provider)>16:
        raise ValueError("invalid_manager_thread")
    with store.provider_lock(provider), store.cursor() as cur:
        require_active_owner(cur)
        cur.execute("""SELECT access_mode,access_method,connection_id FROM owner_manager_thread_live
                       WHERE agent_key=%s AND provider_key=%s FOR UPDATE""",(agent,provider))
        row=cur.fetchone()
        if not row:
            raise SetupConflict("manager_connection_inactive")
        cur.execute("CALL owner_manager_thread(%s,%s,%s,%s,%s,%s)",
                    (provider,row["access_mode"],row["access_method"],row["connection_id"],thread,rid))
        return {"thread_id":cur.fetchone()["thread_id"]}
