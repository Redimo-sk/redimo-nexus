# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""One owner-confirmed, atomic project tree per UTF-8 JSON document, revertible while unused."""
import hashlib
import json
import re
import sqlite3

from design_catalog import unique_keys
from maria_owner import DatabaseUnavailable, RequestConflict


def checked(ok):
    if not ok:
        raise ValueError("invalid_project_tree")


def normalized(doc):
    checked(isinstance(doc, dict) and set(doc) == {"schema", "projects"}
            and type(doc["schema"]) is int and doc["schema"] == 1)
    rows = doc["projects"]
    checked(isinstance(rows, list) and 1 <= len(rows) <= 100)
    by_id, siblings = {}, set()
    for row in rows:
        checked(isinstance(row, dict) and set(row) == {"id", "name", "parent"})
        key, name, parent = row["id"], row["name"], row["parent"]
        checked(isinstance(key, str) and re.fullmatch("[a-z][a-z0-9-]{0,47}", key) and key not in by_id)
        checked(isinstance(name, str) and name == name.strip() and 1 <= len(name) <= 160
                and all(c.isprintable() for c in name))
        checked(parent is None or isinstance(parent, str))
        checked((parent, name.casefold()) not in siblings)
        siblings.add((parent, name.casefold()))
        by_id[key] = row
    roots = [r for r in rows if r["parent"] is None]
    checked(len(roots) == 1)
    ordered = roots.copy()
    for row in ordered:
        ordered.extend(sorted((r for r in rows if r["parent"] == row["id"]), key=lambda r: r["id"]))
    checked(len(ordered) == len(rows))
    return {"schema": 1, "projects": ordered}


def digest(doc):
    raw = json.dumps(doc, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def sqlite_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS owner_imported_project(
        source_id TEXT PRIMARY KEY, item_id INTEGER UNIQUE NOT NULL REFERENCES item(id),
        accepted_digest TEXT NOT NULL, accepted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")


def records(q, maria):
    sql = "SELECT source_id,name,parent,digest FROM owner_console_project_import" if maria else """
        SELECT m.source_id,i.name,CASE WHEN i.parent IS NULL THEN NULL ELSE COALESCE(p.source_id,'_unmapped') END AS parent,
               m.accepted_digest AS digest
        FROM item i LEFT JOIN owner_imported_project m ON m.item_id=i.id
        LEFT JOIN owner_imported_project p ON p.item_id=i.parent WHERE i.kind='project'"""
    return [dict(row) for row in q(sql).fetchall()]


def check_target(doc, fingerprint, existing):
    rows = doc["projects"]
    ids = {r["id"] for r in rows}
    matched = [r for r in existing if r["source_id"] in ids]
    if any(r["digest"] == fingerprint and r["source_id"] not in ids for r in existing):
        raise RequestConflict()
    if matched:
        if len(matched) != len(rows) or any(r["digest"] != fingerprint for r in matched):
            raise RequestConflict()
        saved = normalized({"schema": 1, "projects": [
            {"id": r["source_id"], "name": r["name"], "parent": r["parent"]} for r in matched]})
        if digest(saved) != fingerprint:
            raise RequestConflict()
        return saved
    names = {(r["parent"], r["name"].casefold()) for r in existing}
    if any((r["parent"], r["name"].casefold()) in names for r in rows):
        raise RequestConflict()
    return None


def revert(tx, maria, data):
    # Undo exactly one accepted import run while none of its projects is in use.
    checked(set(data) == {"op","confirmed","sha256"} and data["confirmed"] is True
            and isinstance(data["sha256"], str) and re.fullmatch("[a-f0-9]{64}", data["sha256"]))
    fingerprint = data["sha256"]
    with tx.transaction(True) as q:
        if maria:
            q("CALL owner_lock_project_import()")
        present = [r for r in records(q, maria) if r["digest"] == fingerprint]
        if present:
            if maria:
                q("CALL owner_revert_project_import(?)", (fingerprint,))
            else:
                items = [r["item_id"] for r in q("SELECT item_id FROM owner_imported_project WHERE accepted_digest=?",
                                                 (fingerprint,)).fetchall()]
                q("DELETE FROM owner_imported_project WHERE accepted_digest=?", (fingerprint,))
                q("DELETE FROM item WHERE kind='project' AND id IN (%s)" % ",".join("?"*len(items)), items)
            if any(r["digest"] == fingerprint for r in records(q, maria)):
                raise RequestConflict()
        return {"sha256": fingerprint, "reverted": len(present), "already_absent": not present}


def execute(tx, maria, data):
    checked(isinstance(data, dict))
    if data.get("op") == "revert":
        return revert(tx, maria, data)
    apply = data.get("op") == "import"
    checked(apply or data.get("op") == "preview")
    checked(set(data) == ({"op","document","confirmed","sha256"} if apply else {"op","document"}))
    source = data["document"]
    if isinstance(source, str):
        checked(len(source.encode("utf-8")) <= 65536)
        source = json.loads(source,object_pairs_hook=unique_keys)
    else:
        checked(len(json.dumps(source,ensure_ascii=False,separators=(",",":")).encode()) <= 65536)
    doc = normalized(source)
    fingerprint = digest(doc)
    if apply:
        checked(data["confirmed"] is True and data["sha256"] == fingerprint)
    with tx.transaction(apply) as q:
        if apply and maria:
            q("CALL owner_lock_project_import()")
        saved = check_target(doc, fingerprint, records(q, maria))
        replay = saved is not None
        if apply and not replay:
            local_ids = {}
            for row in doc["projects"]:
                key, name, parent = row["id"], row["name"], row["parent"]
                if maria:
                    q("CALL owner_import_project_row(?,?,?,?)", (key,name,parent,fingerprint))
                else:
                    cur = q("INSERT INTO item(kind,name,parent) VALUES('project',?,?)", (name,local_ids.get(parent)))
                    local_ids[key] = cur.lastrowid
                    q("INSERT INTO owner_imported_project(source_id,item_id,accepted_digest) VALUES(?,?,?)",
                      (key,cur.lastrowid,fingerprint))
            saved = check_target(doc, fingerprint, records(q, maria))
            if saved is None:
                raise RequestConflict()
        return {"sha256": fingerprint, "document": saved or doc, "already_present": replay,
                "verified_in_db": saved is not None, "links": len(doc["projects"])-1}


def handle(handler, tx):
    try:
        sizes = handler.headers.get_all("Content-Length", [])
        checked("Transfer-Encoding" not in handler.headers and len(sizes)==1 and sizes[0].isdecimal()
                and 0 < int(sizes[0]) <= 393728 and handler.headers.get_content_type()=="application/json")
        data = json.loads(handler.rfile.read(int(sizes[0])).decode("utf-8"), object_pairs_hook=unique_keys)
        result = execute(tx, bool(tx.store), data)
    except (RequestConflict, sqlite3.IntegrityError):
        return handler.respond(409,b'{"error":"project_import_conflict"}')
    except (ValueError,TypeError,KeyError,RecursionError):
        return handler.respond(400,b'{"error":"invalid_project_tree"}')
    except (sqlite3.Error,DatabaseUnavailable):
        return handler.respond(503,b'{"error":"project_import_unavailable"}')
    return handler.respond(200,json.dumps(result).encode())
