# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Import a reviewed local checklist or update one existing item using its expected state."""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}")
STATES = {"pending", "in_progress", "done", "blocked", "skipped"}


def validate(doc):
    def title(value):
        return isinstance(value,str) and 0<len(value)<=255 and bool(value.strip()) and all(ord(c)>=32 for c in value)
    def key(value):
        return isinstance(value,str) and KEY.fullmatch(value)
    if not isinstance(doc,dict) or set(doc)!={"key","title","items"} or not key(doc["key"]) or not title(doc["title"]):
        raise ValueError("invalid_checklist")
    if not isinstance(doc["items"],list) or len(doc["items"])>2000:
        raise ValueError("invalid_items")
    seen=set()
    for item in doc["items"]:
        if (not isinstance(item,dict) or set(item)!={"id","title","state"} or not key(item["id"]) or
            item["id"] in seen or not title(item["title"]) or not isinstance(item["state"],str) or item["state"] not in STATES):
            raise ValueError("invalid_item")
        seen.add(item["id"])
    return doc


def load_pages(files, m1):
    docs=[]
    for path in files:
        with path.open("rb") as stream:
            raw=stream.read(2*1024*1024+1)
        if len(raw)>2*1024*1024:
            raise ValueError("file_too_large")
        docs.append(json.loads(raw))
    if m1 is None:
        if len(docs)!=1: raise ValueError("one_local_document_required")
        return validate(docs[0]),None
    # Already-authorized M1 response pages, in retrieval order, for one checklist.
    # Require the caller's independent expected item count from the project listing.
    rows=[];head=None
    for i,doc in enumerate(docs):
        current=doc["data"]["checklist"]
        if head is None: head=current
        if current!=head or "next_cursor" not in doc["page"] or bool(doc["page"]["next_cursor"])!=(i+1<len(docs)):
            raise ValueError("inconsistent_m1_pages")
        rows.extend({"id":r["item_key"],"title":r["title"],"state":r["work_state"]["value"]} for r in doc["data"]["items"])
    if len(rows)!=m1: raise ValueError("unexpected_m1_item_count")
    proj=head["project"]["project_key"]
    if not isinstance(proj,str) or not proj: raise ValueError("missing_project")
    return validate({"key":head["checklist_key"],"title":head["name"],"items":rows}),proj


def scope_ids(cur,thread,scope,expected_project):
    if scope not in ("system","thread","project"):raise ValueError("invalid_scope")
    cur.execute("""SELECT t.owner_id,t.project_id,s.project_key FROM owner_console_threads s
                 JOIN owner_thread t ON t.id=s.id WHERE t.id=%s FOR UPDATE""",(thread,))
    anchor=cur.fetchone()
    if not anchor: raise ValueError("scope_not_found")
    if scope=="project" and anchor["project_id"] is None: raise ValueError("scope_not_found")
    if expected_project is not None and (scope!="project" or expected_project!=anchor["project_key"]):
        raise ValueError("project_mismatch")
    owner=anchor["owner_id"]
    cur.execute("SELECT thread_id FROM owner_coordination_thread WHERE owner_id=%s FOR UPDATE",(owner,))
    bound=cur.fetchone()
    # The checklist reader uses unit 0056. The chat flags the canonical thread through 0065.
    # An import cannot create either binding. Require both projections to agree for this thread.
    system_project=None
    if scope in ("system","thread"):
        cur.execute("""SELECT c.project_id FROM owner_canonical_project_thread c
                       JOIN owner_console_coordination_threads f ON f.thread_id=c.thread_id
                       JOIN project p ON p.id=c.project_id AND p.owner_person_id=c.owner_id
                       WHERE c.owner_id=%s AND c.thread_id=%s FOR UPDATE""",(owner,thread))
        canonical=list(cur.fetchall())
        local_system=bool(bound and bound["thread_id"]==thread)
        if len(canonical)>1 or bool(canonical)!=local_system:
            raise ValueError("different_coordination_thread")
        if scope=="system":
            if anchor["project_id"] is not None or not local_system:
                raise ValueError("different_coordination_thread")
            system_project=canonical[0]["project_id"]
        elif local_system:
            raise ValueError("use_system_scope")
    tid=thread if scope!="project" else None
    pid=anchor["project_id"] if scope=="project" else None
    return (owner,tid,pid),system_project


def stored_list(cur,ids,key):
    cur.execute("""SELECT id,title FROM owner_checklist WHERE owner_id=%s AND thread_id<=>%s AND project_id<=>%s
                   AND list_key=%s FOR UPDATE""", (*ids,key))
    row=cur.fetchone()
    if not row:
        return None,None
    cur.execute("""SELECT item_key AS id,title,state FROM owner_checklist_item
                   WHERE checklist_id=%s ORDER BY position FOR UPDATE""",(row["id"],))
    return row["id"],{"key":key,"title":row["title"],"items":list(cur.fetchall())}


def fingerprint(thread,scope,ids,list_id,doc,system_project=None):
    payload=["nexus-checklist-v1",thread,scope,ids,list_id,doc]
    if scope=="system":
        if system_project is None: raise ValueError("different_coordination_thread")
        payload=["nexus-system-checklist-v2",thread,scope,ids,system_project,list_id,doc]
    canonical=json.dumps(payload,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


class RefreshDeclined(ValueError):
    """Safe operator diagnostic without any checklist content."""


def import_list(cur,thread,scope,doc,expected_project=None,expected_sha256=None):
    validate(doc)
    ids,system_project=scope_ids(cur,thread,scope,expected_project)
    ident,prior=stored_list(cur,ids,doc["key"])
    if expected_sha256 is not None and (prior is None or expected_sha256!=fingerprint(thread,scope,ids,ident,prior,system_project)):
        raise RefreshDeclined("Previous fingerprint does not match the stored checklist in this scope.")
    if prior==doc:
        return "unchanged"
    insert="INSERT INTO owner_checklist_item(checklist_id,item_key,position,title,state) VALUES(%s,%s,%s,%s,%s)"
    if prior is None:
        cur.execute("INSERT INTO owner_checklist(owner_id,thread_id,project_id,list_key,title) VALUES(%s,%s,%s,%s,%s)",
                    (*ids,doc["key"],doc["title"]))
        ident=cur.lastrowid
    else:
        if expected_sha256 is None:
            raise ValueError("existing_checklist_differs")
        previous_ids={item["id"] for item in prior["items"]}
        missing=previous_ids.difference(item["id"] for item in doc["items"])
        if missing:
            raise RefreshDeclined(f"Incomplete checklist: {len(missing)} existing item(s) missing.")
        cur.execute("UPDATE owner_checklist SET title=%s WHERE id=%s",(doc["title"],ident))
        # Free the target positions before reordering existing rows or inserting a new ID.
        cur.execute("""UPDATE owner_checklist_item SET position=position+%s
                       WHERE checklist_id=%s ORDER BY position DESC""",(len(doc["items"]),ident))
        insert+=" ON DUPLICATE KEY UPDATE position=VALUES(position),title=VALUES(title),state=VALUES(state)"
    cur.executemany(insert,[(ident,row["id"],n,row["title"],row["state"]) for n,row in enumerate(doc["items"])])
    return "imported" if prior is None else "updated"


def update_state(cur, thread, scope, change):
    """Compare and set one existing item using a current locking read."""
    scope_ids(cur,thread,scope,None)
    checklist, item, expected, target = change
    if not KEY.fullmatch(checklist) or not KEY.fullmatch(item) or expected not in STATES or target not in STATES:
        raise ValueError("invalid_change")
    cur.execute("""
        SELECT i.checklist_id, i.item_key, i.state
        FROM owner_console_checklist_scopes s
        JOIN owner_thread t ON t.id=s.thread_id
        JOIN owner_checklist c ON c.owner_id=t.owner_id AND c.list_key=%s
        JOIN owner_checklist_item i ON i.checklist_id=c.id AND i.item_key=%s
        WHERE t.id=%s AND (
              (%s='project' AND c.project_id=t.project_id)
           OR (%s='thread' AND s.system_scope=0 AND c.thread_id=t.id)
           OR (%s='system' AND s.system_scope=1 AND c.thread_id=t.id))
        FOR UPDATE
    """, (checklist, item, thread, scope, scope, scope))
    row = cur.fetchone()
    if row is None:
        raise ValueError("scope_or_item_not_found")
    if row["state"] == target:
        return "unchanged"
    if row["state"] != expected:
        raise ValueError("state_conflict")
    cur.execute("""UPDATE owner_checklist_item SET state=%s
                   WHERE checklist_id=%s AND item_key=%s AND state=%s""",
                (target, row["checklist_id"], row["item_key"], expected))
    if cur.rowcount != 1:
        raise ValueError("state_conflict")
    return "updated"


def main():
    import pymysql
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket",type=Path,default=Path("/run/mysqld/mysqld.sock"))
    parser.add_argument("--thread",type=int,required=True)
    parser.add_argument("--scope",choices=["thread","project","system"],required=True)
    parser.add_argument("--m1-item-count",type=int,help="read archived M1 item pages; expected total from project listing")
    operation=parser.add_mutually_exclusive_group()
    operation.add_argument("--fingerprint",metavar="LIST",help="SHA-256 of the current list in the exact local scope")
    operation.add_argument("--replace-if-sha256",metavar="SHA256",help="refresh a complete existing list matching the prior fingerprint")
    operation.add_argument("--set-state", nargs=4, metavar=("LIST", "ITEM", "EXPECTED", "TARGET"),
                        help="update one existing item using its expected current state")
    parser.add_argument("files",type=Path,nargs="*")
    args=parser.parse_args()
    try:
        if not args.socket.is_absolute() or not args.socket.is_socket():raise ValueError("local_socket_required")
        if args.set_state or args.fingerprint is not None:
            if args.files or args.m1_item_count is not None:
                parser.error("this operation cannot be combined with import files or --m1-item-count")
            if args.fingerprint is not None and not KEY.fullmatch(args.fingerprint):
                parser.error("invalid checklist key")
        else:
            if not args.files:
                parser.error("an import requires at least one source file")
            if args.replace_if_sha256 is not None and not re.fullmatch(r"[a-f0-9]{64}",args.replace_if_sha256):
                parser.error("expected a lowercase SHA-256 fingerprint")
            doc,expected=load_pages(args.files,args.m1_item_count)
        with pymysql.connect(unix_socket=str(args.socket),database="nexus",user="root",charset="utf8mb4",
                             cursorclass=pymysql.cursors.DictCursor) as db:
            with db.cursor() as cur:
                if args.set_state:
                    outcome = update_state(cur, args.thread, args.scope, args.set_state)
                elif args.fingerprint is not None:
                    ids,system_project=scope_ids(cur,args.thread,args.scope,None)
                    ident,prior=stored_list(cur,ids,args.fingerprint)
                    if prior is None:
                        raise RefreshDeclined("Checklist not found in this scope.")
                    outcome=fingerprint(args.thread,args.scope,ids,ident,prior,system_project)
                else:
                    outcome = import_list(cur,args.thread,args.scope,doc,expected,args.replace_if_sha256)
            db.commit()
        print(outcome)
    except RefreshDeclined as error:
        parser.exit(1,f"{error}\n")
    except (OSError,ValueError,TypeError,KeyError,pymysql.MySQLError):
        if args.set_state:
            parser.exit(1,"Checklist update declined. Check the owner, scope, item and current state.\n")
        parser.exit(1,"Checklist import declined. Verify scope, source pages, item states and existing content.\n")


if __name__=="__main__":main()
