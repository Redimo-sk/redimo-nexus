# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Authorized local project uploads. The calling store is the paired owner's DB role."""
import hashlib
from vector_client import send
from maria_owner import InactiveOwner, require_active_owner


class VectorUnavailable(Exception):
    pass


def gateway(msg):
    try:
        reply = send("/run/redimo-nexus-vector.sock", msg)
    except (OSError, ValueError):
        raise VectorUnavailable() from None
    if not reply.get("ok"):
        if reply.get("error") in {"section_too_long", "invalid_text"}:
            raise ValueError(reply["error"])
        raise VectorUnavailable()
    return reply["result"]


def route(store, data):
    op = data.get("op")
    args = {"summary": set(), "status": {"thread"}, "search": {"thread", "text"},
            "grant": {"thread","doc"}, "index": {"thread","doc"}, "revoke": {"thread","doc"}}
    if not isinstance(op,str) or op not in args or set(data) != args[op] | {"op"}:
        raise ValueError("invalid_request")
    for key in ("thread","doc"):
        if key in data and (type(data[key]) is not int or not 1 <= data[key] <= 2147483647):
            raise ValueError("invalid_reference")
    if op == "search" and (not isinstance(data["text"], str) or not data["text"].strip() or len(data["text"].encode())>8192):
        raise ValueError("invalid_text")
    tid, doc = data.get("thread"), data.get("doc")
    # Persist revocation before physical cleanup, including when the index is offline.
    if op in ("grant", "revoke"):
        with store.cursor() as cur:
            require_active_owner(cur)
            lock_document(cur,tid,doc)
            mark(cur,tid,doc,op)
        if op == "grant":
            return {"state":"approved"}
    with store.cursor() as cur:
        require_active_owner(cur)
        if op == "summary":
            cur.execute("SELECT COUNT(*) AS approved FROM owner_vector_documents WHERE approved_sha IS NOT NULL AND BINARY current_sha=BINARY approved_sha")
            return cur.fetchone()
        cur.execute("SELECT project FROM owner_vector_projects WHERE thread=%s LOCK IN SHARE MODE",(tid,))
        scope = cur.fetchone()
        if not scope:
            raise InactiveOwner()
        project = scope["project"]
        if op == "status":
            cur.execute("SELECT doc,name,current_sha,approved_sha,indexed_sha,cleanup_pending FROM owner_vector_documents WHERE thread=%s ORDER BY doc",(tid,))
            return {"documents":[{"id":r["doc"],"name":r["name"],"state":state(r)} for r in cur.fetchall()]}
        if op == "search":
            # Qdrant receives an allow-list before ranking. Result hashes must also match DB.
            cur.execute("SELECT doc,name,approved_sha FROM owner_vector_documents WHERE thread=%s AND approved_sha IS NOT NULL AND indexed_sha=approved_sha AND BINARY current_sha=BINARY approved_sha ORDER BY doc LOCK IN SHARE MODE",(tid,))
            permitted = {str(r["doc"]):r for r in cur.fetchall()}
            refs = list(permitted)
            hits = []
            for start in range(0,len(refs),128):
                batch = refs[start:start+128]
                found = gateway({"op":"search","project":project,"text":data["text"],"sources":batch})
                for hit in found:
                    ref = hit["source"]
                    if ref not in batch or hit["sha256"] != permitted[ref]["approved_sha"]:
                        continue
                    hits.append({"doc":int(ref),"name":permitted[ref]["name"],"score":hit["score"]})
            return {"hits":sorted(hits,key=lambda r:(-r["score"],r["doc"]))[:5]}
        row = lock_document(cur,tid,doc)
        msg = {"project":project,"source":str(doc),"section":"full"}
        if op == "revoke":
            if row["approved_sha"] is not None:
                return {"state":state(row)}
            try:
                gateway(msg | {"op":"remove"})
            except VectorUnavailable:
                return {"state":"revoked_cleanup_pending"}
            mark(cur,tid,doc,"cleaned")
            return {"state":"unapproved"}
        if not row["approved_sha"]:
            raise InactiveOwner()
        cur.execute("SELECT content FROM owner_console_download WHERE id=%s LOCK IN SHARE MODE",(doc,))
        original = cur.fetchone()
        if not original or hashlib.sha256(original["content"]).hexdigest() != row["approved_sha"]:
            raise InactiveOwner()
        raw = original["content"].decode("utf-8")
        if any(ord(c)<32 and c not in "\r\n\t" for c in raw):
            raise ValueError("invalid_text")
        saved = gateway(msg | {"op":"put","text":raw})
        if saved.get("sha256") != row["approved_sha"]:
            raise VectorUnavailable()
        mark(cur,tid,doc,"indexed",row["approved_sha"])
        return {"state":"indexed"}


def state(row):
    if not row["approved_sha"]:
        return "revoked_cleanup_pending" if row["cleanup_pending"] else "unapproved"
    if row.get("current_sha",row["approved_sha"]) != row["approved_sha"]:
        return "changed"
    return "indexed" if row["indexed_sha"] == row["approved_sha"] else "approved"


def lock_document(cur,thread,doc):
    cur.execute("SELECT approved_sha,indexed_sha,cleanup_pending FROM owner_vector_documents WHERE thread=%s AND doc=%s FOR UPDATE",(thread,doc))
    row = cur.fetchone()
    if row is None:
        raise InactiveOwner()
    return row


def mark(cur,thread,doc,action,digest=None):
    cur.execute("CALL owner_vector_permission(%s,%s,%s,%s)",(thread,doc,action,digest))
