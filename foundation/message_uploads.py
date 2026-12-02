# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Message file validation and SQLite attachment storage."""
import base64
import binascii
import re
import unicodedata
import uuid

MAX_BYTES = 1024 * 1024
MAX_FILES = 3
MAX_REQUEST = 1600000
# Original message tables require some text. The object replacement character
# represents an embedded file. The explicit body_omitted flag preserves a
# user's literal U+FFFC as ordinary text and avoids rewriting old messages.
OBJECT_CHARACTER = "\ufffc"


def filename(value):
    if (not isinstance(value, str) or not 1 <= len(value) <= 180 or
            len(value.encode("utf-8")) > 240 or value != value.strip() or
            value.endswith(".") or any(c in '<>:"/\\|?*' or
            unicodedata.category(c).startswith("C") for c in value) or
            re.match(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", value, re.I)):
        raise ValueError("Neplatný názov prílohy")
    return value


def message_input(data):
    body = data.get("body", "")
    if not isinstance(body, str) or len(body.strip()) > 12000:
        raise ValueError("Neplatná správa")
    body = body.strip()
    files = data.get("attachments", [])
    if not isinstance(files, list) or len(files) > MAX_FILES or not (body or files):
        raise ValueError("Neplatná správa alebo počet príloh")
    total = 0
    decoded = []
    for item in files:
        if not isinstance(item, dict) or set(item) != {"name", "data"}:
            raise ValueError("Neplatná príloha")
        name = filename(item["name"])
        encoded = item["data"]
        if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_BYTES-total+2)//3):
            raise ValueError("Prílohy prekračujú povolenú veľkosť")
        try:
            content = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error):
            raise ValueError("Neplatný obsah prílohy") from None
        total += len(content)
        if not content or total > MAX_BYTES or base64.b64encode(content).decode("ascii") != encoded:
            raise ValueError("Neplatný obsah alebo veľkosť prílohy")
        decoded.append((name, content))
    return body, decoded


def sqlite_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS message_upload (
        id INTEGER PRIMARY KEY, message_id INTEGER NOT NULL REFERENCES message(id),
        position INTEGER NOT NULL CHECK(position BETWEEN 0 AND 2),
        name TEXT NOT NULL, content BLOB NOT NULL CHECK(length(content) BETWEEN 1 AND 1048576),
        body_omitted INTEGER NOT NULL CHECK(body_omitted IN (0,1)),
        UNIQUE(message_id,position))""")
    db.execute("""CREATE TABLE IF NOT EXISTS message_request (
        request_id TEXT PRIMARY KEY NOT NULL, message_id INTEGER UNIQUE NOT NULL REFERENCES message(id))""")


def sqlite_post(db, data, conflict):
    body, files = message_input(data)
    thread = int(data["thread"])
    rid = str(uuid.UUID(data["request_id"])) if "request_id" in data else None
    if files and not rid:
        raise ValueError("Chýba identifikátor požiadavky")
    db.execute("BEGIN IMMEDIATE")
    if not db.execute("SELECT id FROM item WHERE id=? AND kind='chat'", (thread,)).fetchone():
        raise ValueError("Vyber rozhovor")
    if rid:
        prior = db.execute("""SELECT m.id,m.thread,m.body FROM message_request r
                              JOIN message m ON m.id=r.message_id WHERE r.request_id=?""",(rid,)).fetchone()
        if prior:
            stored = db.execute("""SELECT name,content,body_omitted FROM message_upload
                                   WHERE message_id=? ORDER BY position""",(prior["id"],)).fetchall()
            old_body = "" if stored and stored[0]["body_omitted"] else prior["body"]
            if prior["thread"] != thread or old_body != body or [(f["name"], f["content"]) for f in stored] != files:
                raise conflict()
            return thread
    row = db.execute("INSERT INTO message(thread,author,body) VALUES(?,1,?)",
                     (thread,body or OBJECT_CHARACTER)).lastrowid
    db.executemany("INSERT INTO message_upload(message_id,position,name,content,body_omitted) VALUES(?,?,?,?,?)",
                   [(row,i,name,blob,int(i==0 and not body)) for i,(name,blob) in enumerate(files)])
    if rid:
        db.execute("INSERT INTO message_request VALUES(?,?)",(rid,row))
    return thread


def attach_metadata(messages, rows):
    lookup = {msg["id"]: msg for msg in messages}
    for msg in messages:
        msg["attachments"] = []
    for row in rows:
        msg = lookup.get(row["message_id"])
        if msg is not None:
            if row["body_omitted"]:
                msg["body"] = ""
            msg["attachments"].append({key: row[key] for key in ("id","name","size")})


def sqlite_file(db, ident):
    return db.execute("""SELECT u.name,u.content FROM message_upload u
        JOIN message m ON m.id=u.message_id JOIN item t ON t.id=m.thread AND t.kind='chat'
        WHERE u.id=?""",(ident,)).fetchone()