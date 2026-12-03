# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""The first START.md blockquote is the sole source of the displayed and approved text."""
import csv
import hashlib
import os
from pathlib import Path
import re
import subprocess
import uuid


class RiskOwnerRequired(Exception):
    pass


class RiskStale(Exception):
    pass


def terms(path):
    return public_terms(path.read_text(encoding="utf-8-sig"))


def public_terms(markdown):
    lines = markdown.splitlines()
    start = next((idx for idx,line in enumerate(lines) if line.startswith(">")), None)
    if start is None or not lines[start].startswith("> **Prvý štart"):
        raise ValueError("missing_risk_terms")
    quoted = []
    for line in lines[start:]:
        if not (line == ">" or line.startswith("> ")):
            break
        quoted.append(line[1:].removeprefix(" ").replace("**", ""))
    text = "\n".join(quoted).strip()
    if not text or len(text.encode("utf-8")) > 16000:
        raise ValueError("invalid_risk_terms")
    return text, hashlib.sha256(text.encode("utf-8")).hexdigest()


def unix_actor(uid):
    import pwd
    try:
        return "unix:"+str(uid)+":"+pwd.getpwuid(uid).pw_name
    except KeyError:
        raise RiskOwnerRequired() from None


def local_actor():
    if os.name != "nt":
        return unix_actor(os.getuid())
    # A Windows SID remains stable when the display name changes.
    exe = Path(os.environ["SystemRoot"])/"System32"/"whoami.exe"
    output = subprocess.check_output([str(exe),"/user","/fo","csv","/nh"], timeout=5)
    row = next(csv.reader([output.decode("ascii",errors="replace").strip()]))
    if len(row) != 2 or not re.fullmatch(r"S-1-(?:[0-9]+-)*[0-9]+",row[1]):
        raise RiskOwnerRequired()
    return "windows:"+row[1]


def sqlite_schema(db, principal):
    db.execute("CREATE TABLE IF NOT EXISTS risk_owner_install(singleton INTEGER PRIMARY KEY CHECK(singleton=1), "
               "instance_id TEXT NOT NULL UNIQUE,principal TEXT NOT NULL)")
    db.execute("INSERT OR IGNORE INTO risk_owner_install VALUES(1,?,?)",(str(uuid.uuid4()),principal))
    db.execute("CREATE TABLE IF NOT EXISTS risk_owner_terms(digest TEXT PRIMARY KEY,statement_text TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS risk_owner_decision(seq INTEGER PRIMARY KEY AUTOINCREMENT,"
               "instance_id TEXT NOT NULL REFERENCES risk_owner_install(instance_id), principal TEXT NOT NULL,"
               "digest TEXT NOT NULL REFERENCES risk_owner_terms(digest), accepted INTEGER NOT NULL CHECK(accepted IN (0,1)),"
               "decided_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")


class Consent:
    def __init__(self, path, store=None, db=None):
        self.path, self.store, self.db = path, store, db

    def snapshot(self, actor):
        if not actor:
            raise RiskOwnerRequired()
        text, digest = terms(self.path)
        if self.store:
            with self.store.cursor() as cur:
                cur.execute("SELECT b.instance_id,d.seq,d.digest,d.accepted FROM risk_console_binding b "
                            "LEFT JOIN risk_console_latest d ON d.principal=b.principal WHERE BINARY b.principal=BINARY %s",(actor,))
                row = cur.fetchone()
        else:
            row = self.db.execute("SELECT b.instance_id,d.seq,d.digest,d.accepted FROM risk_owner_install b LEFT JOIN "
                                  "risk_owner_decision d ON d.seq=(SELECT MAX(seq) FROM risk_owner_decision "
                                  "WHERE instance_id=b.instance_id AND principal=b.principal) WHERE b.principal=?",(actor,)).fetchone()
        if row is None:
            raise RiskOwnerRequired()
        return dict(text=text,version=digest,sequence=row["seq"] or 0,
                    accepted=bool(row["digest"]==digest and row["accepted"]))

    def decide(self, actor, payload):
        if (not isinstance(payload,dict) or set(payload)!={"version","sequence","decision"}
                or type(payload["sequence"]) is not int or not 0<=payload["sequence"]<2**63
                or type(payload["decision"]) is not str or payload["decision"] not in ("accept","decline")):
            raise ValueError("invalid_consent")
        if not actor:
            raise RiskOwnerRequired()
        text, digest = terms(self.path)
        if payload["version"] != digest:
            raise RiskStale()
        chosen = int(payload["decision"]=="accept")
        expected = payload["sequence"]
        if self.store:
            with self.store.cursor() as cur:
                cur.execute("CALL risk_owner_decide(%s,%s,%s,%s,%s)",(actor,digest,text,chosen,expected))
        else:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                binding=self.db.execute("SELECT instance_id FROM risk_owner_install WHERE principal=?",(actor,)).fetchone()
                if not binding:
                    raise RiskOwnerRequired()
                iid=binding[0]
                last=self.db.execute("SELECT seq,digest,accepted FROM risk_owner_decision WHERE instance_id=? "
                                     "AND principal=? ORDER BY seq DESC LIMIT 1",(iid,actor)).fetchone()
                if not last or last["digest"]!=digest or last["accepted"]!=chosen:
                    if (last["seq"] if last else 0)!=expected:
                        raise RiskStale()
                    self.db.execute("INSERT OR IGNORE INTO risk_owner_terms VALUES(?,?)",(digest,text))
                    self.db.execute("INSERT INTO risk_owner_decision(instance_id,principal,digest,accepted) "
                                    "VALUES(?,?,?,?)",(iid,actor,digest,chosen))
                self.db.commit()
            except BaseException:
                self.db.rollback()
                raise
        return self.snapshot(actor)
