#!/usr/bin/python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Apply the schema migrations listed in schema-migrations.json and keep their register in MariaDB.

One ordered manifest is the only source of the database schema. A clean installation and every later
upgrade run the same units through this runner. Each unit is recorded in nexus.schema_migration with
its SHA-256, so a unit is never applied twice and a changed file under an existing id stops the run.

Commands (run as root on the database host, through the local socket):
  status   --socket S                      show the register next to the manifest
  apply    --socket S [--clean] [--release REV]
                                           apply missing units; --clean only on a new, empty instance
  adopt    --socket S --installed DIR [--release REV]
                                           record an installation made before the register existed
  check    [--previous MANIFEST]           offline: manifest, files, unit rules, release compatibility
  fingerprint --socket S                   print a digest of the schema (tables, columns, keys, routines,
                                           triggers, views, roles and grants) and of the reference rows
Exit codes: 0 ok, 1 refused or failed, 2 usage.
"""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
MANIFEST = "schema-migrations.json"
REGISTER = "schema-register.sql"
SCHEMA = "nexus"
LOCK = "/run/lock/redimo-nexus-migrate.lock"
KINDS = ("baseline", "clean_only", "expand", "contract")
UNIT_ID = re.compile(r"[0-9]{4}")
FILE_NAME = re.compile(r"[a-z0-9][a-z0-9-]*\.sql")
HEX64 = re.compile(r"[0-9a-f]{64}")
# Tables owned by this runner. They are left out of the fingerprint so that an installation made
# with the runner and one made before it can be compared byte for byte.
OWN_TABLES = ("schema_migration", "schema_release", "data_class")


class Refused(RuntimeError):
    """The runner stops without changing anything further."""


def sha256(data):
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------- manifest and offline rules

def previous_allowances(unit_id, allow):
    """Read the allowances of a manifest that was already released. Releases before the rule-and-reason form list a
    rule name ("blocking trigger") or an object with a rule and a short or missing reason. They are normalised for
    the comparison only; nothing is run with them. Any other form stops the check."""
    out = []
    for a in allow if isinstance(allow, list) else [None]:
        if isinstance(a, str) and a:
            a = {"rule": a}
        if not (isinstance(a, dict) and set(a) <= {"rule", "reason"} and isinstance(a.get("rule"), str) and a["rule"]
                and isinstance(a.get("reason", ""), str)):
            raise Refused("previous manifest: unit %s: unknown form of an allowance" % unit_id)
        out.append({"rule": a["rule"], "reason": a.get("reason", "")})
    return out


def load_manifest(directory=HERE, name=MANIFEST, previous=False):
    """Load and validate a manifest. The candidate is always strict; previous=True reads the manifest of the
    running release for check --previous and accepts its allowances in their old form."""
    raw = (Path(directory) / name).read_bytes()
    doc = json.loads(raw.decode("utf-8"))
    if doc.get("format") != 1 or doc.get("schema") != SCHEMA or not isinstance(doc.get("units"), list):
        raise Refused("manifest: unsupported format")
    seen_ids, seen_files = set(), set()
    for seq, unit in enumerate(doc["units"], 1):
        if set(unit) - {"id", "file", "kind", "sha256", "rerunnable", "rollback", "allow", "requires_fenced_upgrade"}:
            raise Refused("manifest: unknown field in unit %s" % unit.get("id"))
        if not (UNIT_ID.fullmatch(str(unit.get("id"))) and FILE_NAME.fullmatch(str(unit.get("file")))
                and unit.get("kind") in KINDS and HEX64.fullmatch(str(unit.get("sha256")))):
            raise Refused("manifest: invalid unit at position %d" % seq)
        if "requires_fenced_upgrade" in unit and (unit["kind"] != "contract" or unit["requires_fenced_upgrade"] is not True):
            raise Refused("manifest: fenced upgrade requires a contract unit")
        if unit["id"] in seen_ids or unit["file"] in seen_files:
            raise Refused("manifest: duplicate unit %s" % unit["id"])
        if unit["kind"] in ("expand", "contract") and not unit.get("rollback"):
            raise Refused("manifest: unit %s has no rollback note" % unit["id"])
        allow = unit.get("allow", [])
        if previous:
            unit["allow"] = previous_allowances(unit["id"], allow)
        elif not isinstance(allow, list) or not all(
                isinstance(a, dict) and set(a) == {"rule", "reason"} and isinstance(a["rule"], str) and a["rule"]
                and isinstance(a["reason"], str) and len(a["reason"].split()) >= 5 for a in allow):
            raise Refused("manifest: unit %s: every allowance needs a rule and a reason" % unit["id"])
        seen_ids.add(unit["id"])
        seen_files.add(unit["file"])
        unit["seq"] = seq
    for unit_id in doc.get("announced_contracts", []):
        if not UNIT_ID.fullmatch(str(unit_id)):
            raise Refused("manifest: invalid announced contract")
    return doc, sha256(raw)


def check_files(doc, directory=HERE):
    problems = []
    for unit in doc["units"]:
        path = Path(directory) / unit["file"]
        if not path.is_file():
            problems.append("%s: file missing" % unit["file"])
        elif sha256(path.read_bytes()) != unit["sha256"]:
            problems.append("%s: SHA-256 differs from the manifest" % unit["file"])
    return problems


def strip_sql(text):
    """Remove comments and quoted literals, so that rules look at statements only."""
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    text = re.sub(r"(?m)(--|#)[^\n]*", " ", text)
    text = re.sub(r"'(?:[^'\\]|\\.|'')*'", "''", text, flags=re.S)
    text = re.sub(r'"(?:[^"\\]|\\.)*"', '""', text, flags=re.S)
    return text


# Every rule: (name, pattern that must not appear). An expand unit only adds; it never removes,
# renames, narrows or blocks the writers of the previous release (ARCHITEKTURA.md, single change gate).
EXPAND_FORBIDDEN = (
    ("drop table or column", r"\bDROP\s+(TABLE|COLUMN|DATABASE|SCHEMA|INDEX|KEY|PRIMARY|FOREIGN|CONSTRAINT|ROLE|USER)\b"),
    ("rename", r"\bRENAME\b"),
    ("change of an existing column", r"\b(MODIFY|CHANGE)\s+(COLUMN\s+)?`?\w"),
    ("data removal", r"\b(TRUNCATE|DELETE\s+FROM)\b"),  # checked per top-level statement, see TOP_LEVEL
    ("binary log switched off", r"\bsql_log_bin\b"),
    ("revoke", r"\bREVOKE\b"),
)
REPEATABLE = (
    ("CREATE TABLE without IF NOT EXISTS", r"\bCREATE\s+(TEMPORARY\s+)?TABLE\s+(?!IF\s+NOT\s+EXISTS)"),
    ("CREATE ROLE without IF NOT EXISTS", r"\bCREATE\s+ROLE\s+(?!IF\s+NOT\s+EXISTS)"),
    ("CREATE USER without IF NOT EXISTS", r"\bCREATE\s+USER\s+(?!IF\s+NOT\s+EXISTS)"),
    ("CREATE INDEX without IF NOT EXISTS", r"\bCREATE\s+(UNIQUE\s+)?INDEX\s+(?!IF\s+NOT\s+EXISTS)"),
    ("ADD COLUMN without IF NOT EXISTS", r"\bADD\s+COLUMN\s+(?!IF\s+NOT\s+EXISTS)"),
    ("routine, view or trigger without OR REPLACE",
     r"\bCREATE\s+(?!OR\s+REPLACE)(DEFINER\s*=\s*\S+\s+)?(SQL\s+SECURITY\s+\w+\s+)?(PROCEDURE|FUNCTION|VIEW|TRIGGER|EVENT)\b"),
)
# Statement-level rules (top-level statements only; routine and trigger bodies run later, not during the upgrade).
TOP_LEVEL = (
    ("data removal", re.compile(r"(DELETE|TRUNCATE|REPLACE)\b", re.I)),
    ("update of existing rows", re.compile(r"UPDATE\b", re.I)),
    ("routine call during the upgrade", re.compile(r"CALL\b", re.I)),
)
UPSERT = re.compile(r"\bON\s+DUPLICATE\s+KEY\s+UPDATE\b", re.I)
TRIGGER = re.compile(r"CREATE\s+(?:OR\s+REPLACE\s+)?(?:DEFINER\s*=\s*\S+\s+)?TRIGGER\s+(?:IF\s+NOT\s+EXISTS\s+)?"
                     r"[`\w.]+\s+(?:BEFORE|AFTER)\s+(?:INSERT|UPDATE|DELETE)\s+ON\s+(?:`?\w+`?\s*\.\s*)?`?(\w+)`?", re.I)
CREATED_TABLE = re.compile(r"\bCREATE\s+(?:TEMPORARY\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:`?\w+`?\s*\.\s*)?`?(\w+)`?",
                           re.I)
# SIGNAL raises a new refusal; RESIGNAL only passes on an error that already ended the write.
REFUSES = re.compile(r"\bSIGNAL\b", re.I)
CATCHES_ALL = re.compile(r"\bDECLARE\s+(CONTINUE|EXIT)\s+HANDLER\s+FOR\s+SQLEXCEPTION\b", re.I)


def statements(sql):
    """Split SQL (comments and literals already stripped) into statements, honouring DELIMITER lines."""
    out, delimiter, buf = [], ";", ""
    for line in sql.splitlines(keepends=True):
        m = re.match(r"\s*DELIMITER\s+(\S+)\s*$", line, re.I)
        if m:
            if buf.strip():
                out.append(buf.strip())
            buf, delimiter = "", m.group(1)
            continue
        buf += line
        while delimiter in buf:
            head, buf = buf.split(delimiter, 1)
            if head.strip():
                out.append(head.strip())
    if buf.strip():
        out.append(buf.strip())
    return out


def trigger_findings(unit, stmts):
    """(a) A trigger on a table the unit creates is additive. (b) A trigger on an existing table that can refuse a
    write (SIGNAL) belongs to a contract unit with a fenced upgrade. (c) One that raises no SIGNAL stays an expand
    unit only with an allowance whose reason says when the original write can still fail. With an error handler the
    original write passes on an ordinary SQL error; deadlock, lock-wait, interruption and rolled-back-transaction
    errors may be returned to the caller (RESIGNAL). Without a handler the finding names the missing handler, and the
    reason must say which errors of the trigger end the write and why that is acceptable."""
    created = {m.group(1).lower() for s in stmts for m in [CREATED_TABLE.match(s)] if m}
    found = []
    for s in stmts:
        m = TRIGGER.match(s)
        if not m or m.group(1).lower() in created:
            continue
        if REFUSES.search(s):
            if not (unit["kind"] == "contract" and unit.get("requires_fenced_upgrade")):
                found.append("blocking trigger")
        elif unit["kind"] == "expand":
            found.append("trigger on an existing table" if CATCHES_ALL.search(s)
                         else "trigger on an existing table without an error handler")
    return found


def lint_unit(unit, text):
    """Rules for one unit. Baseline units are frozen history and are only checked for sql_log_bin."""
    sql = strip_sql(text)
    found = []
    if re.search(r"\bsql_log_bin\b", sql, re.I):
        found.append("binary log switched off")
    if unit["kind"] in ("baseline", "clean_only"):
        return found
    stmts = statements(sql)
    candidates = trigger_findings(unit, stmts)
    if unit["kind"] == "expand":
        for name, pattern in EXPAND_FORBIDDEN + REPEATABLE:
            if name != "data removal" and re.search(pattern, sql, re.I):
                candidates.append(name)
        for s in stmts:
            for name, pattern in TOP_LEVEL:
                if pattern.match(s):
                    candidates.append(name)
            if UPSERT.search(s) and not TRIGGER.match(s) and not re.match(r"CREATE\b", s, re.I):
                candidates.append("update of existing rows")
    allow = {a["rule"] for a in unit.get("allow", []) if isinstance(a, dict)}
    for name in candidates:
        # a blocking trigger is never allowed in an expand unit: it needs a fenced contract
        if (name not in allow or name == "blocking trigger") and name not in found:
            found.append(name)
    return found


def compatibility(previous, candidate, allow_prerelease=False):
    """A candidate release keeps every unit of the previous one, unchanged and in the same order.
    New units are expand units. A contract unit needs the previous release to have announced it,
    so its removal ships one release after the code that stopped using the object."""
    problems = []
    old_units, new_units = previous["units"], candidate["units"]
    if len(new_units) < len(old_units):
        problems.append("candidate drops units of the running release")
    for old, new in zip(old_units, new_units):
        if (old["id"], old["file"], old["kind"]) != (new["id"], new["file"], new["kind"]):
            problems.append("unit %s changed its id, file or kind" % old["id"])
        elif old["sha256"] != new["sha256"]:
            if not (allow_prerelease and old["kind"] in ("baseline", "clean_only")):
                problems.append("unit %s changed its content" % old["id"])
    announced = set(previous.get("announced_contracts", []))
    for new in new_units[len(old_units):]:
        if new["kind"] in ("baseline", "clean_only"):
            problems.append("unit %s: baseline units cannot be added by an upgrade" % new["id"])
        if new["kind"] == "contract" and new["id"] not in announced:
            problems.append("unit %s: contract unit was not announced by the previous release" % new["id"])
    return problems


def offline_check(directory=HERE, previous=None, allow_prerelease=False):
    doc, _ = load_manifest(directory)
    problems = check_files(doc, directory)
    for unit in doc["units"]:
        path = Path(directory) / unit["file"]
        if path.is_file():
            for rule in lint_unit(unit, path.read_text(encoding="utf-8")):
                problems.append("%s: %s" % (unit["file"], rule))
    if previous is not None:
        prev_doc, _ = load_manifest(Path(previous).parent, Path(previous).name, previous=True)
        problems += compatibility(prev_doc, doc, allow_prerelease)
    return problems


# ---------------------------------------------------------------- database access

class Database:
    """The administrator's local MariaDB client. Values passed to SQL are validated hex, ids and names.
    The client is invoked exactly like init-owner-db.sh always did (no character set option), so a unit
    behaves the same through the runner as it did before the runner existed."""

    def __init__(self, socket, client="/usr/bin/mariadb"):
        self.base = [client, "--no-defaults", "--protocol=socket", "--socket=" + socket,
                     "--batch", "--raw", "--skip-column-names", "--default-character-set=utf8mb4",
                     "--init-command=SET NAMES utf8mb4 COLLATE utf8mb4_unicode_ci"]

    def run(self, sql, database=None):
        argv = self.base + ([database] if database else [])
        done = subprocess.run(argv, input=sql.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              check=False)
        if done.returncode != 0:
            lines = done.stderr.decode("utf-8", "replace").splitlines()
            code = next((re.match(r"ERROR (\d+) \(([A-Z0-9]{5})\)", line) for line in reversed(lines) if line.startswith("ERROR ")), None)
            raise Refused("database: MariaDB error " + (code.group(1) + " (" + code.group(2) + ")" if code else "unavailable"))
        return done.stdout.decode("utf-8")

    def rows(self, sql, database=None):
        return [line.split("\t") for line in self.run(sql, database).splitlines()]

    def value(self, sql):
        rows = self.rows(sql)
        return rows[0][0] if rows else None

    def apply_file(self, path):
        self.run(Path(path).read_text(encoding="utf-8"))

    def schema_exists(self):
        return self.value("SELECT COUNT(*) FROM information_schema.SCHEMATA WHERE SCHEMA_NAME='%s'" % SCHEMA) == "1"

    def register_exists(self):
        return self.value("SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA='%s' "
                          "AND TABLE_NAME='schema_migration'" % SCHEMA) == "1"


def register(db):
    rows = db.rows("SELECT unit_id, seq, file_name, sha256, kind, state FROM %s.schema_migration ORDER BY seq" % SCHEMA)
    return {r[0]: {"seq": int(r[1]), "file": r[2], "sha256": r[3], "kind": r[4], "state": r[5]} for r in rows}


def record(db, unit, state, release, started, finished=None):
    def q(v):
        return "NULL" if v is None else "'" + v + "'"
    db.run("INSERT INTO %s.schema_migration (unit_id, seq, file_name, sha256, kind, state, release_rev, started_at, "
           "finished_at, applied_by) VALUES (%s, %d, %s, %s, %s, %s, %s, FROM_UNIXTIME(%.3f), %s, 'nexus_migrate') "
           "ON DUPLICATE KEY UPDATE state=VALUES(state), finished_at=VALUES(finished_at), release_rev=VALUES(release_rev)"
           % (SCHEMA, q(unit["id"]), unit["seq"], q(unit["file"]), q(unit["sha256"]), q(unit["kind"]), q(state),
              q(release), started, "NULL" if finished is None else "FROM_UNIXTIME(%.3f)" % finished))


def record_release(db, release, manifest_sha):
    if release:
        db.run("INSERT INTO %s.schema_release (rev, manifest_sha256, first_seen_at) VALUES ('%s', '%s', UTC_TIMESTAMP(3)) "
               "ON DUPLICATE KEY UPDATE manifest_sha256=VALUES(manifest_sha256)" % (SCHEMA, release, manifest_sha))


def compare(doc, reg):
    """Return (missing units, problems). A problem stops every write until it is resolved."""
    problems, missing = [], []
    by_id = {u["id"]: u for u in doc["units"]}
    for unit_id, row in reg.items():
        unit = by_id.get(unit_id)
        if row["state"] in ("running", "failed"):
            problems.append("unit %s is %s: restore the backup taken before the change" % (unit_id, row["state"]))
        elif unit is None:
            if row["kind"] == "contract":
                problems.append("unit %s is a contract unit unknown to this release" % unit_id)
        elif (row["file"], row["sha256"], row["seq"]) != (unit["file"], unit["sha256"], unit["seq"]):
            problems.append("unit %s differs from the recorded one" % unit_id)
    for unit in doc["units"]:
        if unit["id"] not in reg:
            missing.append(unit)
    return missing, problems


def schema_state(db, doc=None):
    """For the service: 'ok', 'upgrade_pending' or 'incompatible' with reasons. Units of a newer
    release that only expand the schema are compatible; the older application keeps working."""
    doc = doc or load_manifest()[0]
    if not db.register_exists():
        return {"state": "unregistered", "reasons": ["schema register missing"]}
    missing, problems = compare(doc, register(db))
    if problems:
        return {"state": "incompatible", "reasons": problems}
    if missing:
        return {"state": "upgrade_pending", "reasons": ["missing unit " + u["id"] for u in missing]}
    return {"state": "ok", "reasons": []}


# ---------------------------------------------------------------- commands

def ensure_register(db):
    db.apply_file(HERE / REGISTER)


def apply(db, clean=False, release=None, fenced=False):
    doc, manifest_sha = load_manifest()
    problems = check_files(doc)
    if problems:
        raise Refused("; ".join(problems))
    if clean:
        if db.schema_exists():
            raise Refused("a clean installation needs an instance without schema %s" % SCHEMA)
        reg = {}
    else:
        if not db.schema_exists() or not db.register_exists():
            raise Refused("no registered installation: use --clean or adopt")
        reg = register(db)
        require_upgrade_path(doc, reg, fenced)
        missing, problems = compare(doc, reg)
        if problems:
            raise Refused("; ".join(problems))
        ensure_register(db)
    pending = []  # units applied before the register existed (the first unit creates the schema)
    applied = []
    for unit in doc["units"]:
        if unit["id"] in reg:
            continue
        if unit["kind"] == "clean_only" and not clean:
            if db.register_exists():
                now = time.time()
                record(db, unit, "skipped", release, now, now)
            continue
        if unit["kind"] in ("baseline",) and not clean:
            raise Refused("unit %s is a baseline unit and runs only on a clean installation" % unit["id"])
        started = time.time()
        if db.register_exists():
            record(db, unit, "running", release, started)
        try:
            db.apply_file(HERE / unit["file"])
        except Refused:
            if db.register_exists():
                record(db, unit, "failed", release, started, time.time())
            raise
        finished = time.time()
        if db.register_exists():
            record(db, unit, "applied", release, started, finished)
        else:
            pending.append((unit, started, finished))
            if db.schema_exists():
                ensure_register(db)
                for p_unit, p_start, p_end in pending:
                    record(db, p_unit, "applied", release, p_start, p_end)
                pending = []
        applied.append(unit["id"])
    if pending:
        raise Refused("the manifest never created schema %s" % SCHEMA)
    record_release(db, release, manifest_sha)
    return applied


FENCE = "/run/lock/redimo-nexus-migrate.fence"
ADMIN = ("root", "mysql", "mariadb.sys", "")


def application_accounts(db):
    """Login accounts other than the administrator: the services and agents that may write."""
    # JSON_VALUE renders a JSON true as 1 (the PUBLIC role has is_role 1), older records may hold 'true'
    rows = db.rows("SELECT User, Host, IF(COALESCE(JSON_VALUE(Priv, '$.account_locked'), 'false') IN ('true', '1'), "
                   "'true', 'false') FROM mysql.global_priv WHERE User NOT IN (%s) "
                   "AND COALESCE(JSON_VALUE(Priv, '$.is_role'), 'false') NOT IN ('true', '1') ORDER BY 1, 2"
                   % ",".join("'%s'" % a for a in ADMIN))
    for user, host, _ in rows:
        if not (re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", user) and re.fullmatch(r"[A-Za-z0-9_.%:-]{1,255}", host)):
            raise Refused("unexpected account name")
    return rows


def fence(db):
    """A fenced upgrade runs only while no application account can write: their logins are locked for its
    duration and none of their sessions may still be open (the services were stopped). The locked accounts are
    listed in FENCE until unfence() unlocks them, also after an interruption ('nexus_migrate.py unfence')."""
    if os.path.exists(FENCE):
        raise Refused("a previous fenced run left accounts locked: run unfence first")
    if db.value("SELECT @@event_scheduler") == "ON" and db.value(
            "SELECT COUNT(*) FROM information_schema.EVENTS WHERE EVENT_SCHEMA='%s'" % SCHEMA) != "0":
        raise Refused("scheduled events of the schema may write: stop the event scheduler first")
    accounts = [(u, h) for u, h, locked in application_accounts(db) if locked != "true"]
    with open(FENCE, "x", encoding="ascii") as out:
        json.dump(accounts, out)
    for user, host in accounts:
        db.run("ALTER USER '%s'@'%s' ACCOUNT LOCK" % (user, host))
    users = {u for u, _, _ in application_accounts(db)}
    sessions = [r for r in db.rows("SELECT USER FROM information_schema.PROCESSLIST WHERE ID <> CONNECTION_ID()")
                if r and r[0] in users]
    if sessions:
        unfence(db)
        raise Refused("%d sessions of application accounts are still open: stop the services before a fenced "
                      "upgrade" % len(sessions))
    return accounts


def unfence(db):
    if not os.path.exists(FENCE):
        return []
    with open(FENCE, encoding="ascii") as f:
        accounts = json.load(f)
    known = {(u, h) for u, h, _ in application_accounts(db)}
    for user, host in accounts:
        if (user, host) in known:
            db.run("ALTER USER '%s'@'%s' ACCOUNT UNLOCK" % (user, host))
    os.unlink(FENCE)
    return accounts


def require_upgrade_path(doc, reg, fenced=False):
    if fenced:
        return  # the caller stopped the writers and fence() locked their accounts
    for unit in doc["units"]:
        if unit["id"] not in reg and unit.get("requires_fenced_upgrade"):
            raise Refused("unit %s requires a separately approved fenced upgrade; existing writers must be stopped before installing its contract" % unit["id"])


def adopt(db, installed, release=None, fenced=False):
    """An installation made before the register existed. A unit is adopted only when the installed
    release carries the same bytes; a rerunnable unit with other bytes is applied again; anything
    else needs a reviewed migration and stops here."""
    doc, manifest_sha = load_manifest()
    if check_files(doc):
        raise Refused("; ".join(check_files(doc)))
    if not db.schema_exists():
        raise Refused("no installation to adopt")
    if db.register_exists() and register(db):
        raise Refused("the installation already has a register")
    require_upgrade_path(doc, {}, fenced)
    now = time.time()
    result = {"adopted": [], "applied": [], "skipped": []}
    plan = []
    for unit in doc["units"]:
        old = Path(installed) / unit["file"]
        same = old.is_file() and sha256(old.read_bytes()) == unit["sha256"]
        if unit["kind"] == "clean_only":
            plan.append((unit, "skipped"))
        elif unit["kind"] == "expand" and unit.get("rerunnable"):
            # A staged SQL file does not establish that the database executed it.
            plan.append((unit, "apply"))
        elif same and unit["kind"] in ("expand","contract"):
            raise Refused("unit %s has no execution record and cannot be safely replayed" % unit["id"])
        elif same:
            plan.append((unit, "adopted"))
        elif fenced and unit.get("requires_fenced_upgrade"):
            # the writers are stopped and locked out (fence()), which is what installing this contract requires
            plan.append((unit, "apply"))
        elif unit.get("rerunnable") or unit["kind"] == "expand":
            plan.append((unit, "apply"))
        else:
            raise Refused("unit %s differs from the installed release and is not rerunnable" % unit["id"])
    ensure_register(db)
    for unit, action in plan:
        if action == "apply":
            started = time.time()
            record(db, unit, "running", release, started)
            try:
                db.apply_file(HERE / unit["file"])
            except Refused:
                record(db, unit, "failed", release, started, time.time())
                raise
            record(db, unit, "applied", release, started, time.time())
            result["applied"].append(unit["id"])
        else:
            record(db, unit, action, release, now, now)
            result[action].append(unit["id"])
    record_release(db, release, manifest_sha)
    return result


FINGERPRINT_QUERIES = (
    ("tables", "SELECT TABLE_NAME, TABLE_TYPE, ENGINE, TABLE_COLLATION FROM information_schema.TABLES "
               "WHERE TABLE_SCHEMA='{s}' AND TABLE_NAME NOT IN ({own}) ORDER BY 1"),
    ("columns", "SELECT TABLE_NAME, COLUMN_NAME, ORDINAL_POSITION, COLUMN_TYPE, IS_NULLABLE, COALESCE(COLUMN_DEFAULT,'~'), "
                "EXTRA, COALESCE(COLLATION_NAME,'~'), COLUMN_COMMENT FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA='{s}' AND TABLE_NAME NOT IN ({own}) ORDER BY 1, 3"),
    ("indexes", "SELECT TABLE_NAME, INDEX_NAME, NON_UNIQUE, SEQ_IN_INDEX, COLUMN_NAME, COALESCE(SUB_PART,0) "
                "FROM information_schema.STATISTICS WHERE TABLE_SCHEMA='{s}' AND TABLE_NAME NOT IN ({own}) ORDER BY 1, 2, 4"),
    ("constraints", "SELECT TABLE_NAME, CONSTRAINT_NAME, CONSTRAINT_TYPE FROM information_schema.TABLE_CONSTRAINTS "
                    "WHERE CONSTRAINT_SCHEMA='{s}' AND TABLE_NAME NOT IN ({own}) ORDER BY 1, 2"),
    ("checks", "SELECT TABLE_NAME, CONSTRAINT_NAME, SHA2(CHECK_CLAUSE,256) FROM information_schema.CHECK_CONSTRAINTS "
               "WHERE CONSTRAINT_SCHEMA='{s}' AND TABLE_NAME NOT IN ({own}) ORDER BY 1, 2"),
    ("foreign_keys", "SELECT TABLE_NAME, CONSTRAINT_NAME, COLUMN_NAME, REFERENCED_TABLE_NAME, REFERENCED_COLUMN_NAME "
                     "FROM information_schema.KEY_COLUMN_USAGE WHERE CONSTRAINT_SCHEMA='{s}' "
                     "AND REFERENCED_TABLE_NAME IS NOT NULL ORDER BY 1, 2, 3"),
    ("routines", "SELECT ROUTINE_TYPE, ROUTINE_NAME, SECURITY_TYPE, DEFINER, SHA2(ROUTINE_DEFINITION,256) "
                 "FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA='{s}' ORDER BY 1, 2"),
    ("triggers", "SELECT TRIGGER_NAME, EVENT_MANIPULATION, ACTION_TIMING, EVENT_OBJECT_TABLE, ACTION_ORDER, "
                 "SHA2(ACTION_STATEMENT,256) FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA='{s}' ORDER BY 4, 3, 2, 5"),
    ("views", "SELECT TABLE_NAME, SECURITY_TYPE, DEFINER, SHA2(VIEW_DEFINITION,256) FROM information_schema.VIEWS "
              "WHERE TABLE_SCHEMA='{s}' ORDER BY 1"),
    ("roles", "SELECT User, Host, is_role FROM mysql.user WHERE is_role='Y' OR User LIKE 'nexus%' ORDER BY 1, 2"),
    ("role_grants", "SELECT User, Host, Role, Admin_option FROM mysql.roles_mapping ORDER BY 1, 2, 3"),
    ("schema_privileges", "SELECT GRANTEE, PRIVILEGE_TYPE FROM information_schema.SCHEMA_PRIVILEGES "
                          "WHERE TABLE_SCHEMA='{s}' ORDER BY 1, 2"),
    ("table_privileges", "SELECT GRANTEE, TABLE_NAME, PRIVILEGE_TYPE FROM information_schema.TABLE_PRIVILEGES "
                         "WHERE TABLE_SCHEMA='{s}' AND TABLE_NAME NOT IN ({own}) ORDER BY 1, 2, 3"),
    ("column_privileges", "SELECT GRANTEE, TABLE_NAME, COLUMN_NAME, PRIVILEGE_TYPE FROM information_schema.COLUMN_PRIVILEGES "
                          "WHERE TABLE_SCHEMA='{s}' ORDER BY 1, 2, 3, 4"),
    ("routine_privileges", "SELECT User, Host, Routine_name, Routine_type, Proc_priv FROM mysql.procs_priv "
                           "WHERE Db='{s}' ORDER BY 1, 2, 3, 4"),
)


def fingerprint(db):
    own = ",".join("'%s'" % t for t in OWN_TABLES)
    parts = {}
    for name, query in FINGERPRINT_QUERIES:
        out = db.run(query.format(s=SCHEMA, own=own))
        parts[name] = {"rows": out.count("\n"), "sha256": sha256(out.encode("utf-8"))}
    tables = [r[0] for r in db.rows("SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA='%s' "
                                    "AND TABLE_TYPE='BASE TABLE' AND TABLE_NAME NOT IN (%s) ORDER BY 1" % (SCHEMA, own))]
    data = []
    for table in tables:
        if not re.fullmatch(r"[A-Za-z0-9_]+", table):
            raise Refused("unexpected table name")
        data.append(table + "\t" + db.value("SELECT COUNT(*) FROM %s.`%s`" % (SCHEMA, table)))
    rows = "\n".join(data)
    parts["row_counts"] = {"rows": len(data), "sha256": sha256(rows.encode("utf-8"))}
    total = sha256(json.dumps(parts, sort_keys=True).encode("ascii"))
    return {"sha256": total, "parts": parts}


def unclassified(db):
    """Columns of base tables that have neither their own data class nor a table default (data-class.sql)."""
    if not db.value("SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA='%s' "
                    "AND TABLE_NAME='data_class'" % SCHEMA).strip() == "1":
        return ["data_class register missing"]
    rows = db.rows("SELECT c.TABLE_NAME, c.COLUMN_NAME FROM information_schema.COLUMNS c "
                   "JOIN information_schema.TABLES t ON t.TABLE_SCHEMA = c.TABLE_SCHEMA AND t.TABLE_NAME = c.TABLE_NAME "
                   "LEFT JOIN {s}.data_class d1 ON d1.table_name = c.TABLE_NAME AND d1.column_name = c.COLUMN_NAME "
                   "LEFT JOIN {s}.data_class d0 ON d0.table_name = c.TABLE_NAME AND d0.column_name = '' "
                   "WHERE c.TABLE_SCHEMA = '{s}' AND t.TABLE_TYPE = 'BASE TABLE' AND d1.class IS NULL "
                   "AND d0.class IS NULL ORDER BY 1, 2".format(s=SCHEMA))
    return ["%s.%s" % (r[0], r[1]) for r in rows]


def take_lock():
    os.makedirs(os.path.dirname(LOCK), mode=0o755, exist_ok=True)
    fd = os.open(LOCK, os.O_CREAT | os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    return fd


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("status", "apply", "adopt", "check", "fingerprint", "classes", "unfence"))
    parser.add_argument("--socket")
    parser.add_argument("--clean", action="store_true")
    parser.add_argument("--fenced", action="store_true",
                        help="apply or adopt units that need a fenced upgrade: locks the application accounts for the "
                             "run and refuses while any of their sessions is open (stop the services first)")
    parser.add_argument("--release")
    parser.add_argument("--installed")
    parser.add_argument("--previous")
    parser.add_argument("--allow-prerelease", action="store_true",
                        help="check: accept changed baseline units (no public release yet)")
    parser.add_argument("--client", default="/usr/bin/mariadb")
    args = parser.parse_args(argv)
    if args.release is not None and not HEX64.fullmatch(args.release):
        parser.error("--release takes a 64-digit lower-case SHA-256")
    try:
        if args.command == "check":
            problems = offline_check(HERE, args.previous, args.allow_prerelease)
            for p in problems:
                print("FAIL " + p)
            print("OK" if not problems else "REFUSED %d" % len(problems))
            return 0 if not problems else 1
        if not args.socket:
            parser.error("--socket is required")
        db = Database(args.socket, args.client)
        if args.command == "fingerprint":
            print(json.dumps(fingerprint(db), sort_keys=True))
            return 0
        if args.command == "status":
            print(json.dumps(schema_state(db), sort_keys=True))
            return 0
        if args.command == "classes":
            missing = unclassified(db)
            for name in missing:
                print("UNCLASSIFIED " + name)
            print("OK" if not missing else "REFUSED %d" % len(missing))
            return 0 if not missing else 1
        lock = take_lock()
        try:
            if args.command == "unfence":
                print("unlocked %d accounts" % len(unfence(db)))
                return 0
            if args.command == "adopt" and not args.installed:
                parser.error("--installed is required")
            if args.fenced:
                fence(db)
            try:
                if args.command == "apply":
                    done = apply(db, args.clean, args.release, args.fenced)
                    print("applied %d units%s" % (len(done), (": " + " ".join(done)) if done else ""))
                else:
                    print(json.dumps(adopt(db, args.installed, args.release, args.fenced), sort_keys=True))
            finally:
                if args.fenced:
                    unfence(db)
        finally:
            os.close(lock)
        return 0
    except Refused as exc:
        print("REFUSED " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
