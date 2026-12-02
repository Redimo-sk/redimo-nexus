#!/usr/bin/python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Owner-approved one-node upgrade from e70539c to the 4e6c624 manager handbook."""
import argparse
import contextlib
import fcntl
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import zipfile

OLD = "5054fad5b996bf401a4a81ff610e31cd70279cb0e9dda8b66cb43b979831d262"
NEW = "e25c0b6c2cd95511d61a3abac45c60e1d82d9e1e029bfa6f039ed3fa9a6e24e2"
ARCHIVE_SHA = "84df52f5427f9c5ef645d122b147a9f1f726989cc0ef8f31b93e8560667a4c8e"
BASE = Path("/opt/redimo-nexus")
STATE = Path("/var/lib/redimo-nexus-setup")
UNIT = "redimo-nexus.service"
HASH = re.compile(r"[a-f0-9]{64}")
LINE = re.compile(rb"([0-9a-f]{64})  ([a-zA-Z0-9_-][a-zA-Z0-9._-]*)\n")
CAP = 32 * 1024 * 1024
TRIGGER = "require_confirmed_handbook"
BODY = """BEGIN
    IF NEW.handbook_revision IS NULL OR NEW.handbook_revision<>1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='brief_preview_changed';
    END IF;
END"""
GUIDE = "0fede21970b822506b9a72aecf000abd7141dfbb903f7e60c2bdccdd370122fa"


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def manifest(raw):
    entries = {}
    for line in raw.splitlines(keepends=True):
        match = LINE.fullmatch(line)
        require(match, "invalid manifest line")
        sha, name = (part.decode("ascii") for part in match.groups())
        require(name != "SHA256SUMS" and name not in entries, "duplicate manifest entry")
        entries[name] = sha
    require(bool(entries), "empty manifest")
    return entries, digest(raw)


def archive(source):
    with zipfile.ZipFile(source) as bundle:
        infos = bundle.infolist()
        require(len(infos) <= 256 and sum(i.file_size for i in infos) <= CAP, "archive exceeds limits")
        names = {i.filename for i in infos}
        require(len(names) == len(infos) and "SHA256SUMS" in names, "incomplete archive")
        data = bundle.read("SHA256SUMS")
        entries, core = manifest(data)
        require(names == set(entries) | {"SHA256SUMS"}, "archive differs from manifest")
        files = {"SHA256SUMS": data}
        for name, sha in entries.items():
            body = bundle.read(name)
            require(digest(body) == sha, "invalid archive file")
            files[name] = body
        return files, core


def secure(path, kind):
    info = path.lstat()
    require(kind(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
            "unsafe installation path " + str(path))


def take_lock(stack, path):
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
    stream = stack.enter_context(os.fdopen(descriptor, "r+b"))
    info = os.fstat(descriptor)
    require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022 and info.st_nlink == 1,
            "unsafe lock")
    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)


def sync_dir(path):
    fd = os.open(path, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        try:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
            os.replace(out.name, path)
            sync_dir(path.parent)
        finally:
            Path(out.name).unlink(missing_ok=True)


def check_release(path, rev):
    secure(path, stat.S_ISDIR)
    mf = path / "SHA256SUMS"
    secure(mf, stat.S_ISREG)
    raw = mf.read_bytes()
    require(digest(raw) == rev, "installed manifest differs from revision")
    entries, core = manifest(raw)
    require(set(p.name for p in path.iterdir()) == set(entries) | {"SHA256SUMS"}, "unexpected installed files")
    for name, sha in entries.items():
        p = path / name
        secure(p, stat.S_ISREG)
        require(digest(p.read_bytes()) == sha, "installed bytes differ from manifest")
    return core


def stage(files, rev):
    releases = BASE / "releases"
    target = releases / rev
    if not target.exists():
        with tempfile.TemporaryDirectory(dir=releases) as tmp:
            directory = Path(tmp) / "release"
            directory.mkdir(mode=0o755)
            for name, data in files.items():
                with (directory / name).open("xb") as out:
                    out.write(data)
                    out.flush()
                    os.fsync(out.fileno())
            sync_dir(directory)
            check_release(directory, rev)
            directory.rename(target)
            sync_dir(releases)
    require(check_release(target, rev) == NEW, "unsupported candidate")


def run(argv, data=None):
    completed = subprocess.run(argv, input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               timeout=75, check=False)
    require(completed.returncode == 0, "command failed: " + Path(argv[0]).name)
    return completed.stdout


def db(statement):
    return run(["/usr/bin/mariadb", "--no-defaults", "--protocol=socket", "--socket=/run/mysqld/mysqld.sock",
                "--user=root", "--batch", "--raw", "--skip-column-names", "--default-character-set=utf8mb4",
                "nexus"], statement.encode()).decode().strip()


def trigger():
    row = db("SELECT CONCAT(EVENT_MANIPULATION,' ',ACTION_TIMING,' ',EVENT_OBJECT_TABLE,' ',ACTION_STATEMENT) "
             "FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA='nexus' AND TRIGGER_NAME='require_confirmed_handbook'")
    if row:
        expected = "INSERT BEFORE owner_migration_attempt " + BODY
        require(" ".join(row.split()) == " ".join(expected.split()), "unowned trigger")
    return bool(row)


def schema_preflight(old, new):
    # The first run refuses an unrelated table/column. After an intentional
    # rollback the exact owned additions may already contain new-release history.
    table = db("SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA='nexus' "
               "AND TABLE_NAME='owner_public_handbook'")
    column = db("SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA='nexus' "
                "AND TABLE_NAME='owner_migration_attempt' AND COLUMN_NAME='handbook_revision'")
    if table == column == "0":
        return
    receipt = STATE / "release-gate-schema"
    secure(receipt, stat.S_ISREG)
    require(json.loads(receipt.read_text()) == [old, new], "unowned schema additions")


def validate_handbook():
    require(db("SELECT COUNT(*) FROM owner_public_handbook WHERE revision=1 "
               "AND BINARY SHA2(CONCAT(guide,CHAR(10),CHAR(10),migration_task),256)=BINARY brief_sha256 "
               "AND brief_sha256='" + GUIDE + "'") == "1", "handbook validation failed")
    require(trigger(), "handbook trigger missing")


def idle():
    require(db("SELECT COALESCE(verified_nodes,1) FROM owner_console_setup") == "1", "not a single-node installation")
    require(db("SELECT COUNT(*) FROM owner_migration_attempt WHERE status='sending'") == "0", "task in flight")


def current():
    link = BASE / "current"
    require(link.is_symlink() and link.lstat().st_uid == 0, "invalid current link")
    path = link.resolve(strict=True)
    require(path.parent == BASE / "releases" and HASH.fullmatch(path.name), "unmanaged release")
    return path.name


def point(rev):
    if current() != rev:
        with tempfile.TemporaryDirectory(dir=BASE) as folder:
            temp = Path(folder) / "current"
            temp.symlink_to(BASE / "releases" / rev)
            os.replace(temp, BASE / "current")
            sync_dir(BASE)


def system(*args):
    return run(["/usr/bin/systemctl", *args])


def health(rev):
    deadline = time.monotonic() + 22
    while time.monotonic() < deadline:
        conn = http.client.HTTPConnection("127.0.0.1", 18745, timeout=3)
        try:
            conn.request("GET", "/source")
            resp = conn.getresponse()
            require(resp.status == 200 and int(resp.getheader("Content-Length", "0")) <= CAP, "source unavailable")
            files, _ = archive(io.BytesIO(resp.read(CAP + 1)))
            require(digest(files["SHA256SUMS"]) == rev, "served another revision")
            require(Path("/run/redimo-nexus/owner.sock").is_socket(), "owner socket unavailable")
            conn.close()
            conn.request("GET", "/state")
            require(conn.getresponse().status == 403, "owner boundary unavailable")
            system("is-active", "--quiet", UNIT)
            return
        except (OSError, EOFError, http.client.HTTPException, RuntimeError, zipfile.BadZipFile):
            time.sleep(.4)
        finally:
            conn.close()
    raise RuntimeError("live release verification failed")


def freeze_if_active():
    state = system("show", "-p", "ActiveState", "--value", UNIT).strip()
    if state == b"active":
        system("freeze", UNIT)
        require(system("show", "-p", "FreezerState", "--value", UNIT).strip() == b"frozen", "freeze failed")
        try:
            # An accepted socket may carry a write not yet committed to MariaDB.
            for table in (Path("/proc/net/tcp"), Path("/proc/net/tcp6")):
                if table.exists():
                    for row in table.read_text().splitlines()[1:]:
                        fields = row.split()
                        require(not (fields[1].endswith(f":{18745:04X}") and fields[3] in ("01", "08")),
                                "owner HTTP request in flight")
            idle()
        except BaseException:
            system("thaw", UNIT)
            raise


def preserve_runtime():
    # Keep private tmpfs in place even if candidate startup fails repeatedly.
    folder = Path("/run/systemd/system") / (UNIT + ".d")
    folder.mkdir(mode=0o755, exist_ok=True)
    secure(folder, stat.S_ISDIR)
    path = folder / "70-nexus-release-gate.conf"
    content = b"[Service]\nRuntimeDirectoryPreserve=yes\n"
    if path.exists() or path.is_symlink():
        secure(path, stat.S_ISREG)
        require(path.read_bytes() == content, "unowned service override")
    else:
        atomic(path, content)
    system("daemon-reload")
    require(system("show", "-p", "RuntimeDirectoryPreserve", "--value", UNIT).strip() == b"yes",
            "runtime retention unavailable")
    return path


def restart_at(rev):
    point(rev)
    system("restart", UNIT)
    health(rev)
    atomic(STATE / "revision", (rev + "\n").encode())


def rollback(old):
    if trigger():
        db("DROP TRIGGER nexus.require_confirmed_handbook")
    restart_at(old)
    require(not trigger(), "legacy trigger behavior was not restored")


class Restored(RuntimeError):
    """The candidate failed and the previous running release passed verification."""


def change(old, new):
    # No snapshot restore. MariaDB retains every committed row, including later writes.
    try:
        db((BASE / "releases" / new / "manager-bootstrap.sql").read_text(encoding="utf-8"))
        validate_handbook()
        restart_at(new)
    except BaseException:
        freeze_if_active()
        rollback(old)
        raise Restored("candidate failed; previous release verified")


def txn(old, new, action):
    journal = STATE / "release-gate-pending"
    receipt = STATE / "release-gate-last"
    record = (json.dumps([old, new]) + "\n").encode()
    if action == "apply":
        require(not journal.exists(), "use recover first")
        atomic(journal, record)
        atomic(STATE / "release-gate-schema", record)
        try:
            change(old, new)
        except Restored:
            journal.unlink()
            sync_dir(STATE)
            raise
        atomic(receipt, record)
    else:
        if action == "rollback":
            require(not journal.exists(), "use recover first")
            atomic(journal, record)
        rollback(old)
    journal.unlink()
    sync_dir(STATE)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("apply", "rollback", "recover"))
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--approve-manifest", required=True)
    parser.add_argument("--owner-confirms-idle", action="store_true",
                        help="Owner paused requests, installs and logins; no memory-only provider session is needed")
    args = parser.parse_args()
    require(os.getuid() == 0 and HASH.fullmatch(args.approve_manifest) and args.owner_confirms_idle,
            "requires local sudo owner, precise manifest approval and a quiet window")
    os.umask(0o022)
    for folder in (BASE, BASE / "releases", STATE):
        secure(folder, stat.S_ISDIR)
    owner = STATE / "owner"
    secure(owner, stat.S_ISREG)
    require(os.environ.get("SUDO_USER") == owner.read_text().strip(), "requires original installation owner")
    with contextlib.ExitStack() as stack:
        take_lock(stack, "/run/lock/redimo-nexus-setup.lock")
        worker = Path("/run/redimo-nexus-prepare")
        worker.mkdir(mode=0o755, exist_ok=True)
        secure(worker, stat.S_ISDIR)
        take_lock(stack, worker / "install.lock")
        active = current()
        if args.action == "apply":
            require(args.archive, "provide candidate ZIP")
            fd = os.open(args.archive, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as source:
                st = os.fstat(source.fileno())
                require(stat.S_ISREG(st.st_mode) and st.st_size <= CAP, "provide regular bounded ZIP")
                blob = source.read(CAP + 1)
                require(len(blob) <= CAP and digest(blob) == ARCHIVE_SHA, "unexpected distribution ZIP")
                files, core = archive(io.BytesIO(blob))
            new = digest(files["SHA256SUMS"])
            old = active
            require(core == NEW and new == args.approve_manifest, "unsupported or unapproved target")
            require(check_release(BASE / "releases" / old, old) == OLD and not trigger(), "unsupported baseline")
            require((STATE / "revision").read_text().strip() == old, "recorded baseline differs")
            schema_preflight(old, new)
            stage(files, new)
        else:
            record = STATE / ("release-gate-last" if args.action == "rollback" else "release-gate-pending")
            secure(record, stat.S_ISREG)
            old, new = json.loads(record.read_text())
            require(all(isinstance(v, str) and HASH.fullmatch(v) for v in (old, new)), "invalid receipt")
            require(args.approve_manifest == old and active in (old, new), "unapproved rollback")
            require(check_release(BASE / "releases" / old, old) == OLD, "invalid legacy slot")
            require(check_release(BASE / "releases" / new, new) == NEW, "invalid new slot")
            if args.action == "rollback":
                require(active == new and trigger(), "new release not active")
        unit = Path("/etc/systemd/system") / UNIT
        secure(unit, stat.S_ISREG)
        require(unit.read_bytes() == (BASE / "releases" / old / UNIT).read_bytes(), "unrecognized unit")
        require(system("show", "-p", "FragmentPath", "--value", UNIT).decode().strip() == str(unit),
                "different live unit")
        dropins = system("show", "-p", "DropInPaths", "--value", UNIT).decode().strip().split()
        allowed = {"/run/systemd/system/" + UNIT + ".d/70-nexus-release-gate.conf"}
        require(set(dropins) <= allowed, "custom service configuration must be reviewed separately")
        require(run(["/usr/bin/findmnt", "-n", "-o", "FSTYPE", "-T", "/run/redimo-nexus"]).strip() == b"tmpfs",
                "owner runtime must be tmpfs")
        idle()
        if args.action != "recover":
            health(active)
        override = preserve_runtime()
        try:
            freeze_if_active()
            txn(old, new, args.action)
        finally:
            # On interrupted rollback keep the protective override for explicit recovery.
            if system("show", "-p", "FreezerState", "--value", UNIT).strip() == b"frozen":
                system("thaw", UNIT)
            if not (STATE / "release-gate-pending").exists():
                override.unlink()
                system("daemon-reload")
        print("Verified active manifest", current())


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
        sys.exit("Upgrade halted: " + str(exc))
