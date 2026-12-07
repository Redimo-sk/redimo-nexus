# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Read only local checklists bound to the current owner's exact thread or project."""
import re
from urllib.parse import parse_qs

from maria_owner import DatabaseUnavailable, InactiveOwner, require_active_owner


def read(cur, thread, scope):
    require_active_owner(cur)
    cur.execute("SELECT system_scope,project_key FROM owner_console_checklist_scopes WHERE thread_id=%s", (thread,))
    anchor = cur.fetchone()
    if not anchor or (scope == "project" and anchor["project_key"] is None):
        raise LookupError()
    cur.execute("""SELECT list_key,list_title,item_key,item_title,state FROM owner_console_checklists
                   WHERE thread_id=%s AND scope=%s ORDER BY list_key,position""", (thread,scope))
    groups = {}
    for row in cur.fetchall():
        group = groups.setdefault(row["list_key"], {"key":row["list_key"],"title":row["list_title"],"items":[]})
        if row["item_key"] is not None:
            group["items"].append({"id":row["item_key"],"title":row["item_title"],"state":row["state"]})
    return {"thread":thread,"project_key":anchor["project_key"],
            "scope":"system" if scope=="thread" and anchor["system_scope"] else scope,
            "source_state":"available","checklists":list(groups.values())}


def response(store, query):
    try:
        args=parse_qs(query,strict_parsing=True,keep_blank_values=True,max_num_fields=2)
        if set(args)-{"thread","scope"} or len(args.get("thread",[]))!=1 or len(args.get("scope",["thread"]))!=1:
            raise ValueError()
        val=args["thread"][0]
        scope=args.get("scope",["thread"])[0]
        if not re.fullmatch(r"[1-9][0-9]{0,9}",val) or int(val)>4294967295 or scope not in ("thread","project"):
            raise ValueError()
        with store.cursor() as cur:
            result=read(cur,int(val),scope)
        return 200,result
    except ValueError:
        return 400,{"error":"invalid_checklist_scope"}
    except LookupError:
        return 404,{"error":"checklist_scope_not_found"}
    except InactiveOwner:
        return 403,{}
    except DatabaseUnavailable:
        return 503,{"error":"checklists_unavailable"}
