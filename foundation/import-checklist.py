# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Import one reviewed local checklist; never contact an external source or replace existing content."""
import argparse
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


def import_list(cur,thread,scope,doc,expected_project=None):
    validate(doc)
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
    if scope=="system":
        if anchor["project_id"] is not None or (bound and bound["thread_id"]!=thread):
            raise ValueError("different_coordination_thread")
        if not bound:
            cur.execute("INSERT INTO owner_coordination_thread(owner_id,thread_id) VALUES(%s,%s)",(owner,thread))
    elif scope=="thread" and bound and bound["thread_id"]==thread:
        raise ValueError("use_system_scope")
    tid=thread if scope!="project" else None
    pid=anchor["project_id"] if scope=="project" else None
    cur.execute("""SELECT id,title FROM owner_checklist WHERE owner_id=%s AND thread_id<=>%s AND project_id<=>%s
                 AND list_key=%s FOR UPDATE""",(owner,tid,pid,doc["key"]))
    prior=cur.fetchone()
    if prior:
        cur.execute("SELECT item_key AS id,title,state FROM owner_checklist_item WHERE checklist_id=%s ORDER BY position",(prior["id"],))
        if prior["title"]!=doc["title"] or list(cur.fetchall())!=doc["items"]:
            raise ValueError("existing_checklist_differs")
        return "unchanged"
    cur.execute("INSERT INTO owner_checklist(owner_id,thread_id,project_id,list_key,title) VALUES(%s,%s,%s,%s,%s)",
                (owner,tid,pid,doc["key"],doc["title"]))
    ident=cur.lastrowid
    cur.executemany("INSERT INTO owner_checklist_item(checklist_id,item_key,position,title,state) VALUES(%s,%s,%s,%s,%s)",
                    [(ident,row["id"],n,row["title"],row["state"]) for n,row in enumerate(doc["items"])])
    return "imported"


def main():
    import pymysql
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket",type=Path,default=Path("/run/mysqld/mysqld.sock"))
    parser.add_argument("--thread",type=int,required=True)
    parser.add_argument("--scope",choices=["thread","project","system"],required=True)
    parser.add_argument("--m1-item-count",type=int,help="read archived M1 item pages; expected total from project listing")
    parser.add_argument("files",type=Path,nargs="+")
    args=parser.parse_args()
    try:
        if not args.socket.is_absolute() or not args.socket.is_socket():raise ValueError("local_socket_required")
        doc,expected=load_pages(args.files,args.m1_item_count)
        with pymysql.connect(unix_socket=str(args.socket),database="nexus",user="root",charset="utf8mb4",
                             cursorclass=pymysql.cursors.DictCursor) as db:
            with db.cursor() as cur: outcome=import_list(cur,args.thread,args.scope,doc,expected)
            db.commit()
        print(outcome)
    except (OSError,ValueError,TypeError,KeyError,pymysql.MySQLError):
        parser.exit(1,"Checklist import declined. Verify scope, source pages, item states and existing content.\n")


if __name__=="__main__":main()
