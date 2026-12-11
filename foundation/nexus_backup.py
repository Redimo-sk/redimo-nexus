#!/usr/bin/python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Backups of the Nexus database with a verified restore (finding B-09).

  backup   physical copy with mariadb-backup, prepared; backup.json records the schema fingerprint, the row counts
           before and after the copy, the runner's state and the binary log position; files.sha256 the bytes
  verify   restores the copy into a temporary server on a private socket and compares the runner's state, the
           schema fingerprint, the row counts and the audit chain; writes verified.json
  restore  replaces the data directory of the database with a verified copy; the previous directory is kept aside
  check    compares the running database with a backup (after a restore)
  prune    keeps 13 daily, 5 weekly, 13 monthly and 10 yearly copies (adjustable), only after a verified copy
  daily    backup, verify, prune (the timer)
  list     the copies and their verification
  tools    checks that every program in TOOLS is installed (nexus_upgrade.py asks this before it changes anything)

Copies live in ROOT/<UTC time> (root only, 0700). The tool holds the runner's lock while it copies, so no unit
changes the schema meanwhile. It runs as root next to nexus_migrate.py, from an installed release or from the
unpacked archive of a new one. One JSON document goes to stdout. No row content is read or printed: only counts,
fingerprints and hashes.
"""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))  # python3 -I leaves the release directory out
import nexus_migrate  # noqa: E402
from nexus_migrate import Database, Refused  # noqa: E402

ROOT = "/var/backups/redimo-nexus"
ID = re.compile(r"[0-9]{8}T[0-9]{6}Z(-[0-9]+)?")
SKIP = re.compile(r"(xtrabackup_|mariadb_backup_|backup-my\.cnf$)")  # backup metadata, not server files
KEEP = {"daily": 13, "weekly": 5, "monthly": 13, "yearly": 10}
ATTEMPT = re.compile(r"[0-9a-f]{32}")  # the caller's id of a restore attempt (nexus_upgrade.py journal)


def now():
    return datetime.datetime.now(datetime.timezone.utc)


def stamp(t):
    return t.strftime("%Y%m%dT%H%M%SZ")


def sha_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# Every program the steps above run, by role: the only list. `tools` checks it, tool() takes from it, and
# nexus_upgrade.py runs `tools` of the new release before it stops a service. Each entry: accepted names.
TOOLS = {
    "mariadb-backup": ("mariadb-backup", "mariabackup"),  # backup: copy and prepare (Ubuntu package mariadb-backup)
    "mariadbd": ("mariadbd",),                            # verify: the temporary private server
    "mariadb": ("mariadb",),                              # every step: the client nexus_migrate.Database runs
}


def tool(role):
    for name in TOOLS[role]:
        found = shutil.which(name)
        if found:
            return found
    raise Refused("missing tool: " + role)


def tools():
    """Paths of all TOOLS; refuses naming every missing one, so nothing starts that would fail half-way."""
    found = {role: next((p for p in map(shutil.which, names) if p), None) for role, names in TOOLS.items()}
    missing = sorted(role for role, path in found.items() if path is None)
    if missing:
        raise Refused("missing tool: " + ", ".join(missing) + " (install the Ubuntu packages mariadb-backup, "
                      "mariadb-server and mariadb-client in the server's version)")
    return {"result": "ok", "tools": found}


# Tables whose rows live only in the running server (ENGINE=MEMORY): a physical copy and a server restart both bring
# them back empty. bridge_live_peer is the registrar's live map of the bridge. Only a table declared here is left out
# of the row counts; any other MEMORY table refuses the backup and fails the check, so a table created as MEMORY by
# mistake never silently drops out of it. A declared table must still exist in the restored copy.
VOLATILE = frozenset({"bridge_live_peer"})


def base_tables(db):
    rows = db.rows("SELECT TABLE_NAME, UPPER(ENGINE) FROM information_schema.TABLES WHERE TABLE_SCHEMA='%s' "
                   "AND TABLE_TYPE='BASE TABLE' ORDER BY 1" % nexus_migrate.SCHEMA)
    for table, _ in rows:
        if not re.fullmatch(r"[A-Za-z0-9_]+", table):
            raise Refused("unexpected table name")
    return rows


def volatile(db):
    """(declared volatile tables present as MEMORY, MEMORY tables nobody declared, every base table)."""
    rows = base_tables(db)
    return ({t for t, e in rows if e == "MEMORY" and t in VOLATILE},
            {t for t, e in rows if e == "MEMORY" and t not in VOLATILE}, {t for t, _ in rows})


def counts(db):
    """Rows of every base table of the schema (counts only, never content), except the declared volatile tables."""
    out = {}
    for table, engine in base_tables(db):
        if engine == "MEMORY" and table in VOLATILE:
            continue
        out[table] = int(db.value("SELECT COUNT(*) FROM %s.`%s`" % (nexus_migrate.SCHEMA, table)))
    return out


def schema_parts(fp):
    return {k: v for k, v in fp["parts"].items() if k != "row_counts"}


def audit(db):
    exists = db.value("SELECT COUNT(*) FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA='%s' "
                      "AND ROUTINE_NAME='audit_verify'" % nexus_migrate.SCHEMA)
    if exists != "1":
        return {"state": "absent"}
    row = db.rows("CALL %s.audit_verify()" % nexus_migrate.SCHEMA)[0]
    return {"state": "ok" if row[1] == "1" and row[4] == "1" else "broken", "rows": int(row[0])}


def files_manifest(data):
    lines = []
    for path in sorted(p for p in data.rglob("*") if p.is_file()):
        lines.append("%s  %s" % (sha_file(path), path.relative_to(data).as_posix()))
    return "\n".join(lines) + "\n"


def check_files(copy):
    expected = (copy / "files.sha256").read_text(encoding="utf-8")
    if files_manifest(copy / "data") != expected:
        raise Refused("backup %s: files differ from files.sha256" % copy.name)


def copies(root):
    root = Path(root)
    return sorted((p for p in root.iterdir() if p.is_dir() and ID.fullmatch(p.name)), key=lambda p: p.name) \
        if root.is_dir() else []


def verified(copy):
    path = copy / "verified.json"
    return path.is_file() and json.loads(path.read_text(encoding="utf-8")).get("result") == "ok"


def find(root, backup_id):
    if not ID.fullmatch(backup_id or ""):
        raise Refused("invalid backup id")
    copy = Path(root) / backup_id
    if not (copy / "backup.json").is_file():
        raise Refused("no backup " + backup_id)
    return copy


# ---------------------------------------------------------------- backup

def backup(socket, root, release=None):
    tools()  # before any directory or lock: a missing program refuses here, not half-way through the copy
    root = Path(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(root, 0o700)
    db = Database(socket)
    started = now()
    name = stamp(started)
    n = 1
    while (root / name).exists() or (root / (".partial-" + name)).exists():
        n += 1
        name = "%s-%d" % (stamp(started), n)
    partial = root / (".partial-" + name)
    partial.mkdir(mode=0o700)
    lock = nexus_migrate.take_lock()
    try:
        datadir = db.value("SELECT @@datadir").rstrip("/")
        version = db.value("SELECT VERSION()")
        state = nexus_migrate.schema_state(db) if db.schema_exists() else {"state": "no_schema", "reasons": []}
        skipped, undeclared, _ = volatile(db)
        if undeclared:
            raise Refused("MEMORY tables not declared volatile: %s (their rows would not survive the copy)"
                          % ", ".join(sorted(undeclared)))
        before_fp = nexus_migrate.fingerprint(db)
        before = counts(db)
        mb = tool("mariadb-backup")
        log = partial / "backup.log"
        with open(log, "wb") as out:
            done = subprocess.run([mb, "--no-defaults", "--backup", "--target-dir=" + str(partial / "data"),
                                   "--socket=" + socket, "--user=root", "--datadir=" + datadir],
                                  stdout=out, stderr=subprocess.STDOUT, check=False)
        if done.returncode != 0:
            raise Refused("mariadb-backup --backup failed (see %s)" % log)
        after_fp = nexus_migrate.fingerprint(db)
        after = counts(db)
    finally:
        os.close(lock)
    with open(partial / "prepare.log", "wb") as out:
        done = subprocess.run([mb, "--no-defaults", "--prepare", "--target-dir=" + str(partial / "data")],
                              stdout=out, stderr=subprocess.STDOUT, check=False)
    if done.returncode != 0:
        raise Refused("mariadb-backup --prepare failed")
    binlog = None
    for info in ("mariadb_backup_binlog_info", "xtrabackup_binlog_info"):
        if (partial / "data" / info).is_file():
            binlog = (partial / "data" / info).read_text(encoding="utf-8").split()
            break
    if schema_parts(before_fp) != schema_parts(after_fp):
        raise Refused("the schema changed while the copy ran")
    doc = {"id": name, "created_at": started.isoformat(timespec="seconds").replace("+00:00", "Z"),
           "finished_at": now().isoformat(timespec="seconds").replace("+00:00", "Z"),
           "server": version, "datadir": datadir, "release": release, "runner_state": state,
           "fingerprint": before_fp, "counts_before": before, "counts_after": after,
           "quiescent": before == after, "volatile": sorted(skipped), "binlog": binlog,
           "tool_sha256": sha_file(__file__)}
    (partial / "files.sha256").write_text(files_manifest(partial / "data"), encoding="utf-8")
    (partial / "backup.json").write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    partial.rename(root / name)
    return {"id": name, "quiescent": doc["quiescent"], "runner_state": state["state"],
            "fingerprint": before_fp["sha256"], "tables": len(before), "volatile_skipped": sorted(skipped)}


# ---------------------------------------------------------------- temporary server

class TempServer:
    """A private mariadbd on a copy of the backup: no network, no binary log, no replication, no events."""

    def __init__(self, copy):
        self.copy = copy

    def __enter__(self):
        mysql = pwd.getpwnam("mysql")
        self.dir = Path(tempfile.mkdtemp(prefix="nexus-verify-", dir="/var/tmp"))
        data = self.dir / "data"
        shutil.copytree(self.copy / "data", data, ignore=lambda d, names: [n for n in names if SKIP.match(n)])
        for path in [self.dir, *self.dir.rglob("*")]:
            os.chown(path, mysql.pw_uid, mysql.pw_gid, follow_symlinks=False)
        self.socket = str(self.dir / "db.sock")
        self.proc = subprocess.Popen([tool("mariadbd"), "--no-defaults", "--user=mysql", "--datadir=" + str(data),
                                      "--socket=" + self.socket, "--pid-file=" + str(self.dir / "db.pid"),
                                      "--skip-networking", "--skip-log-bin", "--skip-slave-start",
                                      "--event-scheduler=OFF", "--innodb-buffer-pool-size=64M",
                                      "--log-error=" + str(self.dir / "error.log")],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        db = Database(self.socket)
        for _ in range(300):
            if self.proc.poll() is not None:
                break
            try:
                db.value("SELECT 1")
                return db
            except Refused:
                time.sleep(.2)
        self.__exit__(None, None, None)
        raise Refused("the restored copy did not start")

    def __exit__(self, *exc):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(60)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        shutil.rmtree(self.dir, ignore_errors=True)  # a scratch copy; the backup itself is untouched


def compare(doc, db):
    """Checks of a restored copy (or of a restored database) against the backup record."""
    checks = {}
    state = nexus_migrate.schema_state(db) if db.schema_exists() else {"state": "no_schema", "reasons": []}
    checks["runner_state"] = {"ok": state["state"] == doc["runner_state"]["state"], "value": state["state"]}
    fp = nexus_migrate.fingerprint(db)
    checks["schema"] = {"ok": schema_parts(fp) == schema_parts(doc["fingerprint"])}
    got, before, after = counts(db), doc["counts_before"], doc["counts_after"]
    if doc["quiescent"]:
        bad = sorted(t for t in set(got) | set(before) if got.get(t) != before.get(t))
        mode = "exact"
    else:
        bad = sorted(t for t in set(got) | set(before) | set(after)
                     if got.get(t) is None or not (min(before.get(t, 0), after.get(t, 0)) <= got[t]
                                                     <= max(before.get(t, 0), after.get(t, 0))))
        mode = "within_copy_window"
    checks["rows"] = {"ok": not bad, "mode": mode, "tables": len(got), "differ": bad[:20]}
    skipped, undeclared, present = volatile(db)
    # R7 F4: the tables the copy declared volatile and the MEMORY tables skipped now must be the same set. A backup
    # written before the field existed (no "volatile") cannot say which it skipped; only names it lacks are checked.
    declared = set(doc.get("volatile", []))
    missing = sorted(declared - present)
    not_memory = sorted((declared & present) - skipped)
    unexpected = sorted(skipped - declared) if "volatile" in doc else []
    checks["volatile"] = {"ok": not undeclared and not missing and not not_memory and not unexpected,
                          "skipped": sorted(skipped), "undeclared_memory": sorted(undeclared), "missing": missing,
                          "not_memory": not_memory, "not_declared_by_copy": unexpected}
    checks["audit"] = audit(db)
    checks["audit"]["ok"] = checks["audit"]["state"] in ("ok", "absent")
    return checks


def verify(root, backup_id):
    copy = find(root, backup_id)
    doc = json.loads((copy / "backup.json").read_text(encoding="utf-8"))
    check_files(copy)
    with TempServer(copy) as db:
        checks = compare(doc, db)
    result = "ok" if all(c["ok"] for c in checks.values()) else "failed"
    out = {"id": backup_id, "verified_at": now().isoformat(timespec="seconds").replace("+00:00", "Z"),
           "result": result, "checks": checks, "tool_sha256": sha_file(__file__)}
    (copy / "verified.json").write_text(json.dumps(out, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return out


# ---------------------------------------------------------------- restore

def server(action, mode, unit, ctl="/usr/bin/systemctl"):
    if mode == "systemd":
        done = subprocess.run([ctl, action, unit], check=False, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=300)
        if done.returncode != 0:
            raise Refused("systemctl %s %s failed" % (action, unit))


def restore(root, backup_id, socket, mode="systemd", unit="mariadb.service", datadir=None, ctl="/usr/bin/systemctl",
            attempt=None):
    """attempt: the caller's id of this restore. Once the restored database passed its check, the record
    restored-ATTEMPT.json is published next to the backup: the only proof that this attempt finished.
    One boundary separates the two outcomes. Until the check passed, any failure or interruption puts the original
    data directory back and no record exists. After it, nothing puts the original back: the restored database
    stays, and the record appears only whole (publish_record renames a complete, synced file into place). An
    interruption before that rename leaves the restored data without a record (the caller's fence stays and the
    operator decides); one after it leaves a valid record of a database that is in place."""
    if attempt is not None and not ATTEMPT.fullmatch(attempt):
        raise Refused("invalid attempt id")
    if attempt is not None and mode != "systemd":
        raise Refused("a restore attempt is recorded only after its check (--server systemd)")
    copy = find(root, backup_id)
    if attempt is not None and (copy / ("restored-" + attempt + ".json")).exists():
        raise Refused("a completion record of attempt %s already exists: a new restore needs a new attempt id" % attempt)
    if not verified(copy):
        raise Refused("backup %s has no successful verification: run verify first" % backup_id)
    doc = json.loads((copy / "backup.json").read_text(encoding="utf-8"))
    check_files(copy)
    datadir = Path(datadir or doc["datadir"])
    if mode == "stopped":
        try:
            Database(socket).value("SELECT 1")
            raise Refused("the database still answers on %s: stop it first" % socket)
        except Refused as exc:
            if "still answers" in str(exc):
                raise
    server("stop", mode, unit, ctl)
    if datadir.exists():
        info = datadir.stat()
        aside = datadir.with_name(datadir.name + ".before-restore-" + stamp(now()))
        try:
            datadir.rename(aside)  # No-Delete: the replaced directory stays next to the new one
        except OSError:
            server("start", mode, unit, ctl)  # nothing was replaced: bring the database back as it was
            raise
    else:
        # an earlier restore was interrupted after it set the data directory aside and before the replacement
        # existed: the newest directory set aside is the original
        earlier = sorted(datadir.parent.glob(datadir.name + ".before-restore-*"))
        if not earlier:
            raise Refused("data directory %s is missing and no directory was set aside" % datadir)
        aside = earlier[-1]
        info = aside.stat()
    try:
        datadir.mkdir(mode=info.st_mode & 0o7777)
        shutil.copytree(copy / "data", datadir, dirs_exist_ok=True,
                        ignore=lambda d, names: [n for n in names if SKIP.match(n)])
        for path in [datadir, *datadir.rglob("*")]:
            os.chown(path, info.st_uid, info.st_gid, follow_symlinks=False)
        result = {"id": backup_id, "datadir": str(datadir), "kept_aside": str(aside)}
        if mode == "systemd":
            server("start", mode, unit, ctl)
            result["check"] = check(root, backup_id, socket)
            if result["check"]["result"] != "ok":
                raise Refused("the restored database differs from backup %s" % backup_id)
    except BaseException:
        put_back(datadir, aside, mode, unit, ctl)
        raise
    # the boundary: the restored database passed its check and stays; nothing below puts the original back
    if attempt is not None:
        record = {"attempt": attempt, "id": backup_id, "files_sha256": sha_file(copy / "files.sha256"),
                  "datadir": str(datadir), "kept_aside": str(aside), "check": "ok", "finished_at": stamp(now())}
        publish_record(copy / ("restored-" + attempt + ".json"), json.dumps(record, sort_keys=True).encode("ascii"))
        result["completion"] = attempt
    return result


def publish_record(path, data):
    """The completion record appears whole or not at all: written in full and synced under a temporary name, read
    back, renamed into place (atomic) and the directory synced. A temporary file left by an interruption is never
    read as a record."""
    tmp = path.with_name(path.name + ".partial")
    fd = os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
    try:
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view):]
        os.fsync(fd)
    finally:
        os.close(fd)
    if tmp.read_bytes() != data:
        raise Refused("the completion record %s did not read back as written" % tmp.name)
    os.replace(tmp, path)
    dfd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def put_back(datadir, original, mode, unit, ctl):
    """A failed restore returns the original data directory; a partial replacement is kept aside (No-Delete)."""
    try:
        server("stop", mode, unit, ctl)
    except Refused:
        pass
    if datadir.exists() or datadir.is_symlink():
        datadir.rename(datadir.with_name(datadir.name + ".failed-restore-" + stamp(now())))
    original.rename(datadir)
    try:
        server("start", mode, unit, ctl)
    except Refused:
        pass


def restored(root, backup_id, attempt):
    """The completion record of a restore attempt, checked against the backup as it is now: ok, absent or mismatch."""
    if not ATTEMPT.fullmatch(attempt or ""):
        raise Refused("invalid attempt id")
    copy = find(root, backup_id)
    path = copy / ("restored-" + attempt + ".json")
    if not path.is_file():
        return {"id": backup_id, "attempt": attempt, "result": "absent"}
    try:
        doc = json.loads(path.read_bytes().decode("ascii"))
    except ValueError:  # a torn or foreign file is never a completion
        doc = None
    ok = (isinstance(doc, dict) and doc.get("attempt") == attempt and doc.get("id") == backup_id
          and doc.get("check") == "ok" and doc.get("files_sha256") == sha_file(copy / "files.sha256"))
    return {"id": backup_id, "attempt": attempt, "result": "ok" if ok else "mismatch",
            "finished_at": doc.get("finished_at") if isinstance(doc, dict) else None}


def check(root, backup_id, socket):
    copy = find(root, backup_id)
    doc = json.loads((copy / "backup.json").read_text(encoding="utf-8"))
    db = Database(socket)
    for _ in range(150):
        try:
            db.value("SELECT 1")
            break
        except Refused:
            time.sleep(.2)
    checks = compare(doc, db)
    return {"id": backup_id, "result": "ok" if all(c["ok"] for c in checks.values()) else "failed", "checks": checks}


# ---------------------------------------------------------------- retention

def prune(root, keep, apply=False):
    found = copies(root)
    if not found:
        return {"kept": [], "removed": []}
    good = [c for c in found if verified(c)]
    if not good or good[-1] != found[-1]:
        raise Refused("the newest backup is not verified: nothing is removed")
    keep_set = set()
    buckets = {"daily": lambda t: t[:8], "weekly": lambda t: "%d-%02d" % datetime.date(
                   int(t[:4]), int(t[4:6]), int(t[6:8])).isocalendar()[:2],
               "monthly": lambda t: t[:6], "yearly": lambda t: t[:4]}
    for period, key in buckets.items():
        seen = []
        for c in reversed(good):
            k = key(c.name)
            if k not in seen:
                seen.append(k)
                if len(seen) > keep[period]:
                    break
                keep_set.add(c.name)
    removed = [c.name for c in found if c.name not in keep_set and c.name < good[-1].name]
    if apply:
        for name in removed:
            shutil.rmtree(Path(root) / name)
    return {"kept": sorted(keep_set), "removed": removed, "applied": apply}


# ---------------------------------------------------------------- command line

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("backup", "verify", "restore", "restored", "check", "prune", "daily", "list",
                                            "tools", "capabilities"))
    parser.add_argument("--id")
    parser.add_argument("--root", default=ROOT)
    parser.add_argument("--socket", default="/run/mysqld/mysqld.sock")
    parser.add_argument("--release", help="release that runs while the copy is taken")
    parser.add_argument("--server", choices=("systemd", "stopped"), default="systemd",
                        help="restore: stop and start the database with systemd, or expect it stopped")
    parser.add_argument("--unit", default="mariadb.service")
    parser.add_argument("--systemctl", default="/usr/bin/systemctl")
    parser.add_argument("--datadir")
    parser.add_argument("--attempt", help="restore, restored: the caller's id of the restore attempt (32 hex digits)")
    parser.add_argument("--apply", action="store_true", help="prune: remove (default: only list)")
    for period, n in KEEP.items():
        parser.add_argument("--keep-" + period, type=int, default=n)
    args = parser.parse_args(argv)
    keep = {p: getattr(args, "keep_" + p) for p in KEEP}
    try:
        if args.command not in ("tools", "capabilities") and os.geteuid() != 0:  # tools only looks programs up; it changes nothing
            raise Refused("run as root")
        if args.command == "backup":
            out = backup(args.socket, args.root, args.release)
        elif args.command == "verify":
            out = verify(args.root, args.id)
        elif args.command == "restore":
            out = restore(args.root, args.id, args.socket, args.server, args.unit, args.datadir, args.systemctl,
                          args.attempt)
        elif args.command == "restored":
            out = restored(args.root, args.id, args.attempt)
        elif args.command == "capabilities":  # nexus_upgrade.py asks before it relies on --attempt
            out = {"restore_attempt": 1}
        elif args.command == "check":
            out = check(args.root, args.id, args.socket)
        elif args.command == "prune":
            out = prune(args.root, keep, args.apply)
        elif args.command == "tools":
            out = tools()
        elif args.command == "list":
            out = {"copies": [{"id": c.name, "verified": verified(c)} for c in copies(args.root)]}
        else:
            made = backup(args.socket, args.root, args.release)
            checked = verify(args.root, made["id"])
            out = {"backup": made, "verify": {"result": checked["result"]}}
            if checked["result"] == "ok":
                out["prune"] = prune(args.root, keep, True)
        print(json.dumps(out, sort_keys=True))
        failed = out.get("result") == "failed" or out.get("verify", {}).get("result") == "failed" or \
            out.get("check", {}).get("result") == "failed"
        return 2 if failed else 0
    except (Refused, OSError, subprocess.SubprocessError, KeyError, ValueError) as exc:
        print(json.dumps({"command": args.command, "result": "refused", "error": str(exc)}, sort_keys=True))
        return 1


if __name__ == "__main__":
    sys.exit(main())
