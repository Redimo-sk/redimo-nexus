#!/usr/bin/python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Deploy a Redimo Nexus release on a single node: plan, apply, rollback, recover.

The caller approves the target by the SHA-256 of its SHA256SUMS (--approve-manifest); the archive must carry exactly
that manifest and every file it names. The starting point is the release that runs now (BASE/current). The class of
the change comes from the two manifests (release_class, a pure function the operator's build calls too):
  1  no new schema unit and no changed .sql, .service, .timer, .socket or .slice file: stage, switch, restart, health;
     on a failure switch back and verify the previous release (no database backup is needed);
  2  only expand units: stop the Nexus services, backup and verify it, runner, switch, start, health; on a failure
     restore the backup (only when the runner had started) and switch back;
  3  fenced units, contract units or an installation from before the runner: as class 2, but only with --fenced
     (the runner locks the application accounts and refuses while any of their sessions is open). Changed system
     files (.service, .timer, .socket and the files setup-ubuntu.sh installs) need the installation step: they are
     refused unless --system-installed is given and every changed one is already installed, byte for byte equal
     to the new release, at the path setup-ubuntu.sh installs it to (plan shows the same refusal).
     For Git panel unit changes, supply --project-repository-proof to let this controller capture their old state
     before preparation, activate only on the new current, and restore the prior units and socket during rollback.
Classes 2 and 3 use nexus_backup.py and nexus_migrate.py of the new release. Every step of them is written to
STATE/upgrade-pending.json before it runs, so recover knows whether the database changed and restores the backup
only then. A rollback of class 2 or 3 restores the backup taken before that upgrade and needs --restore-backup:
writes made after the upgrade leave the running database (the replaced data directory is kept aside). A backup
is put back once per journal: the journal then reads "restored", so a recover after a failed return never sets
aside what was written since. It reads "restoring", with a new attempt id, before the data directory is touched;
nexus_backup.py records the completion of that attempt next to the backup only after the physical restore passed
its check. A recover after an interrupted restore moves on only with that record of the same attempt and backup;
without it the fence stays and the restore is left to the operator: it is never run a second time. The fence a
run takes carries its owner id (kept in the journal); only that record is lifted, and a return whose journal has no
owner, or whose tools cannot lift by owner or record a restore, stops before anything is stopped, for the operator.
A Git socket that was active before the upgrade is confirmed after health by a connection to it and the fixed
answer of the worker to an empty request (read only). A journal of an earlier version of this tool does not say whether its backup was put
back: recover refuses it when a receipt shows the restore (it never restores that backup again) and otherwise
restores only with --restore-backup. Such a journal is closed in two steps: --attest-legacy (read only) prints an
attestation of the last restore, the verified backup and the running release with its SHA-256; --attestation FILE
--attestation-sha256 SHA (the digest relayed independently) measures again, records the completion and keeps the
original journal byte for byte in STATE/journals. Any doubt refuses without a change; a repeat changes nothing.
The vault (OpenBao: program and storage outside the release) is never stopped or restarted: a restarted vault is
sealed until its owner unseals it, and the K9 broker cannot start without it. apply and rollback are refused unless
the vault unit is absent or the vault is ready: sys/health answers 200 (initialized, unsealed, the active node, not
a standby whose storage is still read only) and the KV v2 mount "nexus/" exists, read without a token. A standby
(429, 473) is waited for up to 60 seconds; sealed or not initialized (503, 501) refuses at once. Before the services
start the vault must be ready within the same 60 seconds. The services
start in one systemctl call, so systemd keeps their After= order, and the main service starts last; they stop the
other way round.
The tool runs as root from an installed release or straight from the unpacked archive of the new release: it uses
only the standard library and the archive it deploys, nothing of the installed release. One JSON document goes to
stdout and is appended to STATE/releases.jsonl. Exit status: 0 done, planned or unchanged; 1 refused (nothing
changed); 2 failed and the previous release verified; 3 failed and the previous release not verified.
"""
import argparse
import contextlib
import datetime
import fcntl
import fnmatch
import hashlib
import http.client
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys
import tempfile
import time
import zipfile

HEX64 = re.compile(r"[0-9a-f]{64}")
LINE = re.compile(rb"([0-9a-f]{64})  ([a-zA-Z0-9_-][a-zA-Z0-9._-]*)\n")
MAX_FILES = 2048
CAP = 64 * 1024 * 1024
UNITS = "schema-migrations.json"
MAIN = "redimo-nexus.service"
KEEP_RUNNING = frozenset({"redimo-nexus-cockpit.service"})
VAULT = "redimo-nexus-vault.service"
VAULT_SOCKET = "/run/redimo-nexus-vault/bao.sock"
GATEWAY = "redimo-nexus-brana-boti.service"  # installed outside the release by install_grokbot.py
BRIDGE = "redimo-nexus-most.service"  # likewise; a client of the database (pymysql), the gateway requires it
# Run outside the release; never restarted with the release services (journals of earlier versions list them).
OUTSIDE = frozenset({VAULT, GATEWAY, BRIDGE})
# Clients of the database outside the release services (2001087, 2000907). A class 1 switch leaves them alone. Around
# a database step (classes 2 and 3, every return to the previous release) they are recorded, masked, stopped (sockets
# and timers first, the gateway before the bridge), and afterwards only those that ran before start again.
# The timers first: their oneshot services Requires=mariadb.service (audit-seal every minute, the update check), so a
# timer that fires during a backup or a restore would start the database again (R7-05, 15. 12. 2026).
DB_CLIENTS = ("redimo-nexus-audit-seal.timer", "redimo-nexus-update.timer",
              "redimo-nexus-k9-console.socket", "redimo-nexus-k9-readers.socket",
              "redimo-nexus-k9-lease-files.socket", "redimo-nexus-k9-worker@*.socket",
              "redimo-nexus-audit-seal.service", "redimo-nexus-update.service", GATEWAY, BRIDGE)
STOPPED_STATES = ("inactive", "failed")  # the only is-active states a stopped client may report (R7 round 2)


def client_rank(name):
    """Position of a unit in the stop order DB_CLIENTS gives (None for a unit it does not name)."""
    return next((i for i, pattern in enumerate(DB_CLIENTS) if fnmatch.fnmatchcase(name, pattern)), None)
CLIENT_WAIT = 60.0  # seconds a restarted client has to become active; longer is a failed check
# A runtime mask in /run/systemd/system does not override a unit file in /etc (9. 12. 2026): masks go here.
UNIT_MASKS = "/run/systemd/system.control"
# K9 adapters (2001539): the executables K9 runs, kept equal to the adapters of the running release. The module
# nexus_k9_adapters.py next to this tool does the atomic work; the suspended methods (K9 list 0d6431ca, 15. 12. 2026)
# keep their files untouched and are reported. Kimi is active. A node without the directory has no K9 installation:
# install-k9.sh creates it, this tool only keeps it in step.
K9_ADAPTERS = "/etc/redimo-nexus/k9-adapters"
K9_ADAPTER_PREFIX = "k9-adapter-"
K9_SUSPENDED = ("anthropic_vault_api", "openai_vault_api", "xai_vault_api")
JOURNAL_VERSION = 2  # journals without it were written by an earlier version (their phase is not moved on a restore)
K9 = "redimo-nexus-k9.service"
# What a legacy completion needs, attested and measured again (the K9 grant itself is not probed: its renewal has
# an effect; k9_grant_accepted means the broker runs with its credential and the invocation the attestation saw).
LEGACY_CHECKS = ("database", "services", "source", "owner_boundary", "git_units_restored", "git_socket_restored",
                 "vault_ready", "k9_grant_accepted")
# Installed outside the release directory by setup-ubuntu.sh; a change needs that installation step, not a switch.
SYSTEM_SUFFIXES = (".service", ".timer", ".socket", ".slice")
SYSTEM_FILES = frozenset({"redimo-nexus-connect", "nexus-pripojit", "nexus-browser-login.sh", "lan-tls.conf"})
DB_TOOLS = ("nexus_backup.py", "nexus_migrate.py")  # classes 2 and 3 run these from the new release
CHANGED_DB = ("migrating", "switching")  # journal phases after which a failure restores the backup
RUN_ID = re.compile(r"[0-9a-f]{32}")  # fence owner and restore attempt ids (os.urandom(16).hex())


class Refused(RuntimeError):
    """Nothing was changed."""


class Failed(RuntimeError):
    """A change was made and did not pass its check."""


def require(ok, message, kind=Refused):
    if not ok:
        raise kind(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def parse_sums(raw):
    """{file name: sha256} of a SHA256SUMS manifest."""
    entries = {}
    for line in raw.splitlines(keepends=True):
        match = LINE.fullmatch(line)
        require(match, "invalid manifest line")
        sha, name = (part.decode("ascii") for part in match.groups())
        require(name != "SHA256SUMS" and name not in entries, "duplicate manifest entry")
        entries[name] = sha
    require(bool(entries), "empty manifest")
    return entries


# ---------------------------------------------------------------- class of a change (pure)

def release_class(old_sums, new_sums, old_units, new_units):
    """Class of the change from one release to another, from their manifests only.

    old_sums, new_sums: {file name: sha256} of SHA256SUMS. old_units, new_units: the "units" lists of
    schema-migrations.json; old_units is None for a release made before the runner. Returns
    {"class": 1|2|3, "reasons": [...], "refused": [...]}; refused lists changes that no class deploys."""
    reasons, refused = [], []
    cls = 1
    changed = sorted(n for n in set(old_sums) | set(new_sums) if old_sums.get(n) != new_sums.get(n))
    system = [n for n in changed if n.endswith(SYSTEM_SUFFIXES) or n in SYSTEM_FILES]
    new_ids = {u["id"] for u in new_units}
    old_by_id = {u["id"]: u for u in (old_units or [])}
    added = []
    for unit in new_units:
        old = old_by_id.get(unit["id"])
        if old is None:
            added.append(unit)
        elif (old["file"], old["sha256"], old.get("kind")) != (unit["file"], unit["sha256"], unit.get("kind")):
            refused.append("unit %s (%s) differs from the previous release" % (unit["id"], unit["file"]))
    for unit_id, old in sorted(old_by_id.items()):
        if unit_id not in new_ids:
            refused.append("unit %s (%s) is missing from the new release" % (unit_id, old["file"]))
    unit_files = {u["file"] for u in new_units} | {u["file"] for u in (old_units or [])}
    if old_units is None:
        cls = 3
        reasons.append("the previous release has no unit manifest: the installation is adopted on the fenced path")
    for unit in added:
        if old_units is None and unit.get("kind") in ("baseline", "clean_only"):
            continue  # the installation was made from them; the runner adopts it (nexus_migrate.py adopt)
        if unit.get("kind") == "baseline":
            refused.append("new baseline unit %s runs only on a clean installation" % unit["id"])
        elif unit.get("requires_fenced_upgrade"):
            cls = 3
            reasons.append("unit %s requires a fenced upgrade" % unit["id"])
        elif unit.get("kind") == "contract":
            cls = 3
            reasons.append("contract unit %s" % unit["id"])
        else:
            cls = max(cls, 2)
            reasons.append("new %s unit %s (%s)" % (unit.get("kind"), unit["id"], unit["file"]))
    if system:
        cls = 3
        reasons.append("system files changed: " + ", ".join(system))
    loose_sql = [n for n in changed if n.endswith(".sql") and n not in unit_files]
    if loose_sql:
        cls = max(cls, 2)
        reasons.append("SQL files outside the unit manifest changed: " + ", ".join(loose_sql))
    if not changed:
        reasons.append("same release")
    elif cls == 1:
        reasons.append("%d files changed, none of them schema or system files" % len(changed))
    return {"class": cls, "reasons": reasons, "refused": refused}


def system_changes(old_sums, new_sums):
    return sorted(n for n in set(old_sums) | set(new_sums) if old_sums.get(n) != new_sums.get(n)
                  and (n.endswith(SYSTEM_SUFFIXES) or n in SYSTEM_FILES))


# Where setup-ubuntu.sh (and the install-*.sh it calls) puts a release file; any other unit goes to
# etc/systemd/system under its own name. Paths are relative to the system root (/ outside tests).
INSTALLED_AS = {
    "redimo-nexus-github-worker.service": "etc/systemd/system/redimo-nexus-github@.service",
    "redimo-nexus-prepare-worker.service": "etc/systemd/system/redimo-nexus-prepare@.service",
    "redimo-nexus-speech-worker.service": "etc/systemd/system/redimo-nexus-speech@.service",
    "redimo-nexus-owner-password-worker.service": "etc/systemd/system/redimo-nexus-owner-password@.service",
    "redimo-nexus-k9-worker.service": "etc/systemd/system/redimo-nexus-k9-worker@.service",
    "redimo-nexus-k9-worker.socket": "etc/systemd/system/redimo-nexus-k9-worker@.socket",
    "redimo-nexus-connect": "usr/local/bin/redimo-nexus-connect",
    "nexus-pripojit": "usr/local/bin/nexus-pripojit",
    "nexus-browser-login.sh": "etc/profile.d/redimo-nexus-browser.sh",
    "lan-tls.conf": "etc/systemd/system/redimo-nexus.service.d/20-lan.conf",
}


def installed_path(root, name):
    return Path(root) / INSTALLED_AS.get(name, "etc/systemd/system/" + name)


def system_refusal(root, old_sums, new_sums, installed):
    """None when no system file changed or (installed=True) every changed one is installed exactly as in the new
    release; otherwise the refusal text. A file the new release drops must not stay installed."""
    names = system_changes(old_sums, new_sums)
    if not names:
        return None
    if not installed:
        return ("system files changed (%s): they need the installation step of setup-ubuntu.sh; install them first, "
                "then run with --system-installed" % ", ".join(names))
    wrong = []
    for name in names:
        path = installed_path(root, name)
        want = new_sums.get(name)
        if want is None:
            if path.exists() or path.is_symlink():
                wrong.append("%s (dropped by the release, still installed at %s)" % (name, path))
            continue
        try:
            require(not path.is_symlink() and path.is_file(), "")
            got = hashlib.sha256(path.read_bytes()).hexdigest()
        except (OSError, Refused):
            wrong.append("%s (not installed at %s)" % (name, path))
            continue
        if got != want:
            wrong.append("%s (installed copy at %s differs from the release)" % (name, path))
    if wrong:
        return "system files not installed as in the release: " + "; ".join(wrong)
    return None


# ---------------------------------------------------------------- releases on disk

def read_archive(path):
    """Verified {name: bytes} of a release ZIP and its revision (SHA-256 of SHA256SUMS)."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_size <= CAP, "provide a regular bounded ZIP")
        blob = source.read(CAP + 1)
    require(len(blob) <= CAP, "archive exceeds limits")
    with zipfile.ZipFile(io.BytesIO(blob)) as bundle:
        infos = bundle.infolist()
        require(len(infos) <= MAX_FILES and sum(i.file_size for i in infos) <= CAP, "archive exceeds limits")
        names = {i.filename for i in infos}
        require(len(names) == len(infos) and "SHA256SUMS" in names, "incomplete archive")
        raw = bundle.read("SHA256SUMS")
        entries = parse_sums(raw)
        require(names == set(entries) | {"SHA256SUMS"}, "archive differs from its manifest")
        files = {"SHA256SUMS": raw}
        for name, sha in entries.items():
            body = bundle.read(name)
            require(digest(body) == sha, "archive file differs from its manifest: " + name)
            files[name] = body
    return files, digest(raw)


def backup_tools(files):
    """Runs `nexus_backup.py tools` of the new release straight from its archive, before anything is staged,
    stopped or copied. The list of programs lives only there (nexus_backup.TOOLS). None when every program is
    installed, else the refusal to report."""
    if not all(name in files for name in DB_TOOLS):
        return "the new release carries no " + " or ".join(n for n in DB_TOOLS if n not in files)
    with tempfile.TemporaryDirectory(prefix="nexus-tools-") as scratch:
        for name in DB_TOOLS:
            (Path(scratch) / name).write_bytes(files[name])
        done = subprocess.run([sys.executable, "-I", "-B", str(Path(scratch) / "nexus_backup.py"), "tools"],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120, check=False)
    lines = done.stdout.decode("utf-8", "replace").strip().splitlines()
    try:
        out = json.loads(lines[-1])
    except (IndexError, ValueError):
        return "nexus_backup.py tools gave no answer (exit %d)" % done.returncode
    if done.returncode == 0 and out.get("result") == "ok":
        return None
    return "backup tools: " + str(out.get("error") or out.get("result"))


def secure(path, kind):
    info = path.lstat()
    require(kind(info.st_mode) and info.st_uid == os.geteuid() and not info.st_mode & 0o022,
            "unsafe installation path " + str(path))


def check_release(path, rev):
    """The installed release directory holds exactly its manifest's files with their bytes."""
    secure(path, stat.S_ISDIR)
    raw = (path / "SHA256SUMS").read_bytes()
    require(digest(raw) == rev, "installed manifest differs from revision " + rev[:12])
    entries = parse_sums(raw)
    require({p.name for p in path.iterdir()} == set(entries) | {"SHA256SUMS"}, "unexpected installed files")
    for name, sha in entries.items():
        file = path / name
        secure(file, stat.S_ISREG)
        require(digest(file.read_bytes()) == sha, "installed bytes differ from the manifest: " + name)
    return entries


def units_of(files_or_dir):
    raw = files_or_dir.get(UNITS) if isinstance(files_or_dir, dict) else (
        (files_or_dir / UNITS).read_bytes() if (files_or_dir / UNITS).is_file() else None)
    return None if raw is None else json.loads(raw.decode("utf-8"))["units"]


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
            os.chmod(out.name, 0o644)
            os.replace(out.name, path)
            sync_dir(path.parent)
        finally:
            Path(out.name).unlink(missing_ok=True)


class Node:
    def __init__(self, args):
        self.base = Path(args.base)
        self.state = Path(args.state)
        self.system_root = getattr(args, "system_root", "/")
        self.git_proof = getattr(args, "project_repository_proof", None)
        self.git_listen = Path(GIT_LISTEN)  # where the restored Git socket must listen (confirmed after health)
        self.ctl = args.systemctl
        self.port = args.port
        self.lock = args.lock
        self.wait = args.health_seconds
        self.socket = args.socket
        self.db_unit = args.db_unit
        self.backups = args.backups
        self.vault_socket = getattr(args, "vault_socket", VAULT_SOCKET)
        self.vault_wait = getattr(args, "vault_wait", 60.0)
        self.client_wait = getattr(args, "client_wait", CLIENT_WAIT)
        self.unit_masks = Path(getattr(args, "unit_masks", UNIT_MASKS))
        self.k9_target = Path(getattr(args, "k9_adapters", K9_ADAPTERS))
        self.k9_reconciled = False  # set once this run has reconciled adapters: a vanished directory then fails

    # releases -------------------------------------------------------
    def current(self):
        link = self.base / "current"
        require(link.is_symlink() and link.lstat().st_uid == os.geteuid(), "invalid current link")
        path = link.resolve(strict=True)
        require(path.parent == (self.base / "releases").resolve() and HEX64.fullmatch(path.name), "unmanaged release")
        return path.name

    def stage(self, files, rev):
        releases = self.base / "releases"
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
                    os.chmod(directory / name, 0o644)
                sync_dir(directory)
                check_release(directory, rev)
                directory.rename(target)
                sync_dir(releases)
        check_release(target, rev)

    def point(self, rev):
        if self.current() != rev:
            with tempfile.TemporaryDirectory(dir=self.base) as folder:
                temp = Path(folder) / "current"
                temp.symlink_to(self.base / "releases" / rev)
                os.replace(temp, self.base / "current")
                sync_dir(self.base)

    # services -------------------------------------------------------
    def systemctl(self, *args, check=True):
        # a start waits for every job of the group: the K9 broker's ExecStartPre may wait up to 60 s and its
        # TimeoutStartSec is 90 s, so start, stop and restart get 180 s; an expired call is a failure, not a crash
        limit = 180 if args and args[0] in ("start", "stop", "restart") else 90
        try:
            done = subprocess.run([self.ctl, *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  timeout=limit, check=False)
        except subprocess.TimeoutExpired:
            raise Failed("systemctl %s did not return within %d s" % (args[0], limit)) from None
        if check and done.returncode != 0:
            raise Failed("systemctl %s failed" % args[0])
        return done.returncode, done.stdout.decode("utf-8", "replace")

    def services(self):
        """Long-running Nexus services that run now; the main service always belongs to them."""
        _, out = self.systemctl("list-units", "--type=service", "--state=active", "--plain", "--no-legend",
                                "--no-pager", "redimo-nexus*.service", check=False)
        names = {MAIN}
        for line in out.splitlines():
            name = line.split()[0] if line.split() else ""
            if re.fullmatch(r"redimo-nexus[a-z0-9-]*\.service", name) and name not in OUTSIDE:
                _, kind = self.systemctl("show", "-p", "Type", "--value", name, check=False)
                if kind.strip() != "oneshot":
                    names.add(name)
        return sorted(names)

    @staticmethod
    def groups(services, skip=()):
        """The services this tool manages, in order: all but the main service in one systemctl call (systemd orders
        them by their After= and Before=, so the K9 broker follows the vault it needs), then the main service."""
        names = [n for n in services if n not in OUTSIDE and n not in skip]
        return [g for g in ([n for n in names if n != MAIN], [n for n in names if n == MAIN]) if g]

    def call(self, verb, group):
        if self.systemctl(verb, *group, check=False)[0] != 0:
            down = [n for n in group if verb != "stop"
                    and self.systemctl("is-active", "--quiet", n, check=False)[0] != 0]
            raise Failed("systemctl %s failed: %s" % (verb, ", ".join(down or group)))

    def restart(self, services):
        # A class 1 switch never restarts the owner's Cockpit terminal (socket activated); a changed
        # Cockpit file is a class 2 deployment, whose offline stop (stop below) still includes it.
        for group in self.groups(services, KEEP_RUNNING):
            self.call("restart", group)

    def stop(self, services):
        for group in reversed(self.groups(services)):
            self.call("stop", group)

    def start(self, services):
        groups = self.groups(services)
        if groups:
            self.vault_gate()
        for group in groups:
            self.call("start", group)

    # clients of the database outside the release (2001087, 2000907) --
    def unit_states(self, names):
        """{name: is-active state} for every name; systemd that does not answer for each of them is a failure, never
        an inactive unit (R7-02)."""
        if not names:
            return {}
        _, out = self.systemctl("is-active", *names, check=False)  # non-zero whenever one is not active
        states = out.split()
        require(len(states) == len(names), "systemd did not report the state of %s" % ", ".join(names), Failed)
        return dict(zip(names, states))

    def db_clients(self):
        """The loaded units DB_CLIENTS names, in stop order: [{"unit", "active", "enabled"}]. A listing systemd does
        not complete is a failure before anything stops, never an empty list (R7-02)."""
        rc, out = self.systemctl("list-units", "--all", "--plain", "--no-legend", "--no-pager", *DB_CLIENTS,
                                 check=False)
        require(rc == 0, "systemd did not list the database clients outside the release (rc %d): no database step "
                "without them" % rc, Failed)
        rank = {}
        for line in out.splitlines():
            parts = line.split()
            if len(parts) < 2 or parts[1] == "not-found":
                continue
            if client_rank(parts[0]) is not None:
                rank[parts[0]] = client_rank(parts[0])
        names = sorted(rank, key=lambda n: (rank[n], n))
        states = self.unit_states(names)
        return [{"unit": n, "active": states[n] == "active",
                 "enabled": self.systemctl("is-enabled", "--quiet", n, check=False)[0] == 0} for n in names]

    def load_state(self, name):
        _, out = self.systemctl("show", "-p", "LoadState", name, check=False)
        props = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
        require(props.get("LoadState"), "systemd did not report the load state of " + name, Failed)
        return props["LoadState"]

    def is_mask(self, name):
        path = self.unit_masks / name
        return path.is_symlink() and os.readlink(path) == "/dev/null"

    def quiesce_clients(self, report, pending):
        """Before a database step: the clients are recorded once per journal (what ran before the first step
        counts), masked so that no Restart=, socket or timer starts them, stopped and checked inactive."""
        if "db_clients" not in pending:
            pending["db_clients"] = self.db_clients()
            pending.setdefault("db_client_masks", [])
            write_journal(self, pending)
        else:  # a return or a recovery: units loaded since the journal was written join it as they are now (R7-06)
            known = {c["unit"] for c in pending["db_clients"]}
            joined = [c for c in self.db_clients() if c["unit"] not in known]
            if joined:  # merged in the stop order: a timer loaded late still stops before the services
                pending["db_clients"] = sorted(pending["db_clients"] + joined,
                                               key=lambda c: (client_rank(c["unit"]), c["unit"]))
                write_journal(self, pending)
        units = [c["unit"] for c in pending["db_clients"]]
        if not units:
            return  # none loaded: nothing to stop and no step in the report
        # Every entry reconciles the masks with the journal (R7-01): an interruption after the journal and before
        # or between the masks, a reboot that emptied /run, or an interrupted removal leave masks missing. A mask
        # that exists stays (ours from before, or the owner's own: not recorded, so never removed); anything else
        # in its place is a failure.
        missing = []
        for n in units:
            if self.is_mask(n):
                continue
            require(not (self.unit_masks / n).is_symlink() and not (self.unit_masks / n).exists(),
                    "%s is not a mask: the database clients cannot be masked" % (self.unit_masks / n), Failed)
            missing.append(n)
        own = pending["db_client_masks"]
        if any(n not in own for n in missing):
            pending["db_client_masks"] = own + [n for n in missing if n not in own]  # durable before the masks exist
            write_journal(self, pending)
        if missing:
            self.unit_masks.mkdir(parents=True, exist_ok=True)
        for n in missing:
            (self.unit_masks / n).symlink_to("/dev/null")
        self.systemctl("daemon-reload")  # also when none was missing: masks made before an interruption load now
        unmasked = [n for n in units if not self.is_mask(n) or self.load_state(n) != "masked"]  # systemd's view too
        require(not unmasked, "database clients outside the release not masked: " + ", ".join(unmasked), Failed)
        stopped = []
        for n in units:
            self.systemctl("stop", n, check=False)
            stopped.append({"unit": n, "at": now()})
        states = self.unit_states(units)
        running = [n for n in units if states[n] not in STOPPED_STATES]  # an unknown state is not stopped
        report.step("db_clients_stop", {"stopped": stopped, "masked": pending["db_client_masks"]})
        require(not running, "database clients outside the release not stopped: " + ", ".join(
            "%s (%s)" % (n, states[n]) for n in running), Failed)

    def resume_clients(self, report, pending):
        """After the database step: this journal's masks go, and only the clients that ran before start again;
        each has client_wait seconds to become active, else the check fails and names it."""
        if not pending.get("db_clients"):
            return
        masks = pending.get("db_client_masks") or []
        if masks:
            for n in masks:
                path = self.unit_masks / n
                if path.is_symlink() and os.readlink(path) == "/dev/null":
                    path.unlink()
            pending["db_client_masks"] = []
            write_journal(self, pending)
            self.systemctl("daemon-reload")
        ran = [c["unit"] for c in pending.get("db_clients") or [] if c["active"]]
        started = []
        for n in reversed(ran):  # the bridge before the gateway, the services before their sockets
            self.systemctl("start", "--no-block", n, check=False)
            started.append({"unit": n, "at": now()})
        deadline = time.monotonic() + self.client_wait
        late = list(ran)
        while late:
            # the whole set each time: a client active once and down again while another one starts is late (R7-04)
            states = self.unit_states(ran)
            late = [n for n in ran if states[n] != "active"]
            if not late or time.monotonic() >= deadline:
                break
            time.sleep(0.5)
        report.step("db_clients_start", {"started": started, "active_at": now(), "not_active": late})
        require(not late, "database clients outside the release not active within %d s: %s"
                % (self.client_wait, ", ".join(late)), Failed)

    # K9 adapters (2001539) -----------------------------------------------
    def k9_adapters(self, report, rev, verify_only=False):
        """Before the services of release rev start: /etc/redimo-nexus/k9-adapters gets exactly the adapters of rev
        (physical release directory, its approved manifest digest), then a read-only check. With verify_only (after
        the health check) only the check. A failure is Failed: the caller returns to the previous release, which
        reconciles the whole previous set again. Suspended and unmanaged files stay where they are (warnings)."""
        release = (self.base / "releases" / rev).resolve(strict=True)
        names = [n for n in parse_sums((release / "SHA256SUMS").read_bytes()) if n.startswith(K9_ADAPTER_PREFIX)]
        step = "k9_adapters_verify" if verify_only else "k9_adapters"
        present = self.k9_target.is_dir()
        if not names or not present:
            # skipped only where K9 is shown absent: no adapter directory (nor anything in its place), systemd does
            # not know the broker, and this run reconciled no adapters (R7-03); else a missing directory or a release
            # without adapters is a failure (a release from before K9 cannot serve a node that runs K9)
            installed = (present or self.k9_target.exists() or self.k9_target.is_symlink() or self.k9_reconciled
                         or self.k9_installed())
            require(not installed, "K9 adapters of %s: %s while K9 is installed" % (
                rev[:12], "the release carries no adapters" if not names
                else "the adapter directory %s is missing" % self.k9_target), Failed)
            report.doc.setdefault("k9_adapters_skipped", []).append(
                {"release": rev, "check": step, "reason": "K9 not installed (no adapter directory, no broker unit)"})
            return None  # no step: the receipt names the skip
        module = k9_module()
        try:
            if verify_only:
                out = module.reconcile(str(release), rev, suspended=K9_SUSPENDED, target=self.k9_target,
                                       verify_only=True)
            else:
                out = module.reconcile(str(release), rev, suspended=K9_SUSPENDED, target=self.k9_target)
                checked = module.reconcile(str(release), rev, suspended=K9_SUSPENDED, target=self.k9_target,
                                           verify_only=True)
                require(checked["verified"] == out["verified"] and not checked["changed"],
                        "K9 adapters of %s changed after their installation" % rev[:12], Failed)
        except module.AdapterError as exc:
            raise Failed("K9 adapters of %s: %s (replaced before the error: %s)"
                         % (rev[:12], exc, ", ".join(exc.changed) or "none")) from None
        self.k9_reconciled = True
        report.doc["k9_adapters"] = dict(out, suspended=list(K9_SUSPENDED))  # the policy this run applied
        report.step(step, out)
        return out

    def k9_installed(self):
        """Whether systemd knows the K9 broker unit (any load state but not-found); no answer is a failure."""
        _, out = self.systemctl("show", "-p", "LoadState", K9, check=False)
        props = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
        require(props.get("LoadState"), "systemd did not report whether K9 is installed", Failed)
        return props["LoadState"] != "not-found"

    def vault_request(self, route):
        """(HTTP status, JSON object) of one unauthenticated GET on the vault socket."""
        conn = http.client.HTTPConnection("localhost", timeout=2)
        try:
            conn.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            conn.sock.settimeout(2)
            conn.sock.connect(str(self.vault_socket))
            conn.request("GET", "/v1/" + route)
            resp = conn.getresponse()
            body = resp.read(1024 * 1024 + 1)
            if len(body) > 1024 * 1024:
                raise ValueError("vault answer too long")
            out = json.loads(body or b"{}")
            if not isinstance(out, dict):
                raise ValueError("vault answer")
            return resp.status, out
        finally:
            conn.close()

    def vault_call(self, route):
        status, out = self.vault_request(route)
        if status != 200:
            raise ValueError("vault answered %d" % status)
        return out

    def vault_state(self):
        """absent (no vault unit), inactive, or by sys/health without a token: awaiting_owner (501), sealed (503),
        standby (429, 473: unsealed, storage still read only), configure (active, no KV v2 mount "nexus/"), ready
        (200 and the mount) or unavailable."""
        _, out = self.systemctl("show", "-p", "LoadState", "-p", "ActiveState", VAULT, check=False)
        props = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
        if props.get("LoadState") != "loaded":
            return "absent"
        if props.get("ActiveState") != "active":
            return "inactive"
        try:
            code, health = self.vault_request("sys/health")
            if code == 501:
                return "awaiting_owner"
            if code == 503:
                return "sealed"
            if code in (429, 473):
                return "standby"
            if code != 200 or health.get("initialized") is not True or health.get("sealed") is not False \
                    or health.get("standby") is not False:
                return "unavailable"
            mount = self.vault_call("sys/internal/ui/mounts")["data"]["secret"].get("nexus/")
        except (OSError, ValueError, KeyError, TypeError, AttributeError, http.client.HTTPException):
            return "unavailable"
        if mount is None:
            return "configure"
        options = mount.get("options") if isinstance(mount, dict) else None
        return "ready" if mount.get("type") == "kv" and isinstance(options, dict) and options.get("version") == "2" \
            else "unavailable"

    def vault_settle(self):
        """The vault state once it is no longer a standby, waiting at most vault_wait seconds for that."""
        deadline = time.monotonic() + self.vault_wait
        while True:
            state = self.vault_state()
            if state != "standby" or time.monotonic() >= deadline:
                return state
            time.sleep(1)

    def vault_gate(self):
        """Before the services start: the vault unit is absent or the vault is ready (a standby waited for)."""
        state = self.vault_settle()
        if state not in ("absent", "ready"):
            raise Failed("the vault is %s (waited up to %d s for a standby): its owner unseals it; this tool never "
                         "restarts the vault" % (state, self.vault_wait))
        return state

    def identity(self):
        root = Path(self.system_root)
        machine = (root / "etc" / "machine-id").read_text(encoding="ascii").strip()
        boot = (root / "proc" / "sys" / "kernel" / "random" / "boot_id").read_text(encoding="ascii").strip()
        require(machine and boot, "no machine or boot identity")
        return machine, boot

    def invocations(self, names):
        out = {}
        for name in names:
            _, value = self.systemctl("show", "-p", "InvocationID", "--value", name, check=False)
            out[name] = value.strip() or None
        return out

    def active(self, name):
        return self.systemctl("is-active", "--quiet", name, check=False)[0] == 0

    def probe(self, rev):
        """One read of /source and /state, no retry: (release served, status of /state)."""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            conn.request("GET", "/source", headers={"Host": "127.0.0.1:%d" % self.port})
            resp = conn.getresponse()
            body = resp.read(CAP + 1)
            served = None
            if resp.status == 200 and len(body) <= CAP:
                with zipfile.ZipFile(io.BytesIO(body)) as zipped:
                    served = digest(zipped.read("SHA256SUMS"))
            conn.request("GET", "/state", headers={"Host": "127.0.0.1:%d" % self.port})
            resp = conn.getresponse()
            resp.read()
            return served, resp.status
        except (OSError, http.client.HTTPException, zipfile.BadZipFile, KeyError):
            return None, None
        finally:
            conn.close()

    # database tools of a release (classes 2 and 3) -------------------
    def tool(self, rev, name, *args):
        """Runs nexus_backup.py or nexus_migrate.py of an installed, verified release; returns (code, last line)."""
        require(name in DB_TOOLS, "unknown tool")
        script = self.base / "releases" / rev / name
        require(script.is_file(), "release %s carries no %s" % (rev[:12], name))
        done = subprocess.run([sys.executable, "-I", "-B", str(script), *args], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=6 * 3600, check=False)
        lines = (done.stdout.decode("utf-8", "replace") + done.stderr.decode("utf-8", "replace")).strip().splitlines()
        return done.returncode, lines[-1] if lines else ""

    def backup_tool(self, rev, command, *args):
        code, line = self.tool(rev, "nexus_backup.py", command, *args, "--root", self.backups, "--socket",
                               self.socket, "--systemctl", self.ctl, "--unit", self.db_unit)
        try:
            out = json.loads(line)
        except ValueError:
            raise Failed("nexus_backup.py %s: %s" % (command, line[:300])) from None
        checks = (out.get("check") or out).get("checks") or {}
        differ = sorted(name for name, check in checks.items() if not check.get("ok"))
        require(code == 0 and out.get("result") != "refused", "nexus_backup.py %s: %s"
                % (command, out.get("error") or ("checks differ: " + ", ".join(differ) if differ else None)
                   or out.get("result") or code), Failed)
        return out

    def caps(self, rev):
        """What the database tools of a release support ({} for a release from before 'capabilities')."""
        found = {}
        for name in DB_TOOLS:
            code, line = self.tool(rev, name, "capabilities")
            try:
                doc = json.loads(line) if code == 0 else None
            except ValueError:
                doc = None
            if isinstance(doc, dict):
                found.update(doc)
        return found

    def git_probe(self):
        return git_probe(self.git_listen)

    def runner(self, rev, *args):
        code, line = self.tool(rev, "nexus_migrate.py", *args, "--socket", self.socket)
        require(code == 0, "nexus_migrate.py %s: %s" % (args[0], line[:300]), Failed)
        return line

    def db_state(self, rev):
        return json.loads(self.runner(rev, "status"))["state"]

    def health(self, rev, services):
        """The running process serves this release (/source) and its owner boundary answers (403 on /state,
        so the schema gate of the store is open), and every restarted service is active."""
        deadline = time.monotonic() + self.wait
        last = "no answer"
        while True:
            try:
                for name in [n for n in services if n not in OUTSIDE]:
                    require(self.systemctl("is-active", "--quiet", name, check=False)[0] == 0, name + " inactive",
                            Failed)
                conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
                try:
                    conn.request("GET", "/source", headers={"Host": "127.0.0.1:%d" % self.port})
                    resp = conn.getresponse()
                    body = resp.read(CAP + 1)
                    require(resp.status == 200 and len(body) <= CAP, "source unavailable (%d)" % resp.status, Failed)
                    with zipfile.ZipFile(io.BytesIO(body)) as served:
                        served_rev = digest(served.read("SHA256SUMS"))
                    require(served_rev == rev, "the running process serves release " + served_rev[:12], Failed)
                    conn.request("GET", "/state", headers={"Host": "127.0.0.1:%d" % self.port})
                    resp = conn.getresponse()
                    resp.read()
                    require(resp.status == 403, "owner boundary answered %d" % resp.status, Failed)
                finally:
                    conn.close()
                return {"served": served_rev, "state": 403, "services": services}
            except (OSError, http.client.HTTPException, zipfile.BadZipFile, KeyError, Failed) as exc:
                last = str(exc)
            if time.monotonic() >= deadline:
                raise Failed("health of %s: %s" % (rev[:12], last))
            time.sleep(.4)


# ---------------------------------------------------------------- report

class Report:
    def __init__(self, mode):
        self.doc = {"tool": "nexus_upgrade", "version": 1, "mode": mode, "prev": None, "new": None, "class": None,
                    "reasons": [], "refused": [], "steps": [], "health": None, "rolled_back": False,
                    "backup_id": None, "result": None, "started_at": now(), "finished_at": None}

    def step(self, name, detail=None):
        self.doc["steps"].append({"step": name, "at": now(), "detail": detail})

    def record(self, result, node):
        """Append the receipt to releases.jsonl and make it durable (file and directory synced). Called under the
        setup lock BEFORE the journal is removed: rollback and recover read it, so no interruption may leave the
        new release active with neither a journal nor a receipt."""
        self.doc["result"] = result
        self.doc["finished_at"] = now()
        text = json.dumps(self.doc, sort_keys=True, ensure_ascii=False)
        with open(node.state / "releases.jsonl", "a", encoding="utf-8") as log:
            log.write(text + "\n")
            log.flush()
            os.fsync(log.fileno())
        sync_dir(node.state)
        self.recorded = text

    def finish(self, result, node=None):
        if getattr(self, "recorded", None) and self.doc["result"] == result:
            print(self.recorded)  # the receipt was made durable before the journal was removed
            return
        self.doc["result"] = result
        self.doc["finished_at"] = now()
        text = json.dumps(self.doc, sort_keys=True, ensure_ascii=False)
        # plan and an attestation only read: they leave no receipt
        if node is not None and self.doc["mode"] != "plan" and result != "attested" and node.state.is_dir():
            with open(node.state / "releases.jsonl", "a", encoding="utf-8") as log:
                log.write(text + "\n")
                log.flush()
                os.fsync(log.fileno())
        print(text)


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@contextlib.contextmanager
def locked(path):
    Path(path).parent.mkdir(mode=0o755, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and info.st_nlink == 1, "unsafe lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Refused("another installation or upgrade is running") from None
        yield
    finally:
        os.close(fd)


# ---------------------------------------------------------------- modes

def k9_module():
    """nexus_k9_adapters.py from the directory of this tool (the verified release it runs from), never from
    sys.path, without writing bytecode into the release."""
    path = Path(__file__).resolve().with_name("nexus_k9_adapters.py")
    require(path.is_file(), "this release of the upgrade tool carries no nexus_k9_adapters.py", Failed)
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("nexus_k9_adapters", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def switch_and_verify(node, report, target, services):
    node.k9_adapters(report, target)  # before its services restart; a return reconciles the previous set
    node.point(target)
    report.step("switch", target)
    node.restart(services)
    report.step("restart", services)
    report.doc["health"] = node.health(target, services)
    report.step("health", target)
    node.k9_adapters(report, target, verify_only=True)


def back_to(node, report, prev, services):
    """Switch back to prev and verify it; True when the previous release passed its health check."""
    try:
        switch_and_verify(node, report, prev, services)
        report.doc["rolled_back"] = True
        return True
    except (Failed, Refused, OSError, subprocess.SubprocessError) as exc:
        report.step("rollback_failed", str(exc))
        return False


def apply_class1(node, report, prev, new, files):
    journal = node.state / "upgrade-pending.json"
    node.stage(files, new)
    report.step("stage", new)
    services = node.services()
    atomic(journal, json.dumps({"prev": prev, "new": new, "class": 1, "services": services}).encode("ascii"))
    try:
        switch_and_verify(node, report, new, services)
    except (Failed, Refused, OSError, subprocess.SubprocessError) as exc:
        report.step("failed", str(exc))
        ok = back_to(node, report, prev, services)
        if ok:
            journal.unlink()
        return "failed_rolled_back" if ok else "failed"
    atomic(node.state / "revision", (new + "\n").encode("ascii"))
    report.record("ok", node)
    journal.unlink()
    sync_dir(node.state)
    return "ok"


# Git panel external units. A verified previous release supplies the backup bytes;
# the journal records the actual presence, permissions and socket state before preparation.
GIT_SOCKET = "redimo-nexus-github.socket"
GIT_LISTEN = "/run/redimo-nexus-github.sock"  # ListenStream= of GIT_SOCKET
GIT_UNITS = (MAIN, GIT_SOCKET, "redimo-nexus-github-worker.service")
GIT_PROBE = b"{}\n"  # an empty request: github_worker.py refuses it before it reads a policy or contacts GitHub
GIT_PROBE_ANSWER = {"ok": False, "error": "github_invalid_request"}


def git_probe(path, timeout=20.0):
    """A connection to the Git socket (one bound without listen() refuses it) and the fixed answer of the worker
    systemd starts for it to an empty request. Read only: the worker refuses the request before it reads a policy,
    a lease or the network."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
        peer.settimeout(timeout)
        try:
            peer.connect(str(path))
        except OSError as exc:
            return {"listening": False, "error": exc.__class__.__name__}
        try:
            peer.sendall(GIT_PROBE)
            peer.shutdown(socket.SHUT_WR)
            with peer.makefile("rb") as stream:
                line = stream.readline(4097)
        except OSError as exc:
            return {"listening": True, "worker": False, "error": exc.__class__.__name__}
    try:
        answer = json.loads(line)
    except ValueError:
        answer = None
    return {"listening": True, "worker": answer == GIT_PROBE_ANSWER}


def git_unit_change(old, new):
    return (GIT_SOCKET in old or GIT_SOCKET in new) and bool(set(system_changes(old, new)).intersection(GIT_UNITS))


def git_unit_info(path):
    if not os.path.lexists(path):
        return None
    secure(path, stat.S_ISREG)
    st = path.lstat()
    require(st.st_gid == 0 and st.st_nlink == 1 and stat.S_IMODE(st.st_mode) == 0o644,
            "nonstandard Git panel unit at " + str(path))
    return digest(path.read_bytes())


def git_socket_link(node):
    d = installed_path(node.system_root, GIT_SOCKET).parent
    secure(d, stat.S_ISDIR)
    want = d / "sockets.target.wants"
    if os.path.lexists(want):
        secure(want, stat.S_ISDIR)
    p = want / GIT_SOCKET
    if not os.path.lexists(p):
        return p, None
    require(p.is_symlink() and p.lstat().st_uid == os.geteuid()
            and p.resolve() == d / GIT_SOCKET, "unmanaged Git socket link")
    return p, os.readlink(p)


def git_socket_state(node):
    rc, out = node.systemctl("show", "--all", "-p", "LoadState", "-p", "ActiveState", "-p", "UnitFileState", "-p", "FragmentPath",
                             GIT_SOCKET, check=False)
    state = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
    require(rc in (0, 4) and state.get("LoadState") in ("loaded", "not-found")
            and state.get("ActiveState") in ("active", "inactive", "failed")
            and state.get("UnitFileState") in ("", "not-found", "disabled", "enabled"),
            "cannot identify normal persistent Git socket state", Failed)
    fragment = state.get("FragmentPath", "")
    require((state["LoadState"] == "not-found" and not fragment) or
            (state["LoadState"] == "loaded" and fragment == str(installed_path(node.system_root, GIT_SOCKET))),
            "Git socket loaded from a different unit file", Failed)
    return state


def git_idle(node):
    _, out = node.systemctl("list-units", "--type=service", "--state=activating,active,deactivating",
                            "--plain", "--no-legend", "--no-pager", "redimo-nexus-github@*.service")
    require(not out.strip(), "a GitHub worker is still running", Failed)


def git_quiesce(node):
    state = git_socket_state(node)
    if state["LoadState"] == "loaded" and state["ActiveState"] != "inactive":
        node.systemctl("stop", GIT_SOCKET)
    require(git_socket_state(node)["ActiveState"] == "inactive", "Git socket still active", Failed)
    git_idle(node)


def git_snapshot(node, prev, old):
    state = git_socket_state(node)
    git_idle(node)
    _, link = git_socket_link(node)
    active = state["ActiveState"] == "active"
    require(state["ActiveState"] != "failed" and (state["UnitFileState"] == "enabled") == (link is not None),
            "Git socket is failed or enabled outside its managed link")
    units = {n: git_unit_info(installed_path(node.system_root, n)) for n in GIT_UNITS}
    require((state["LoadState"] == "loaded") == (units[GIT_SOCKET] is not None),
            "Git unit on disk and systemd disagree before preparation")
    require(units[MAIN] is not None, "running portal has no managed unit")
    require(all(v is None or old.get(n) == v for n, v in units.items()), "installed Git units differ from prior release")
    require(not (active or link) or (units[GIT_SOCKET] and units[GIT_UNITS[2]] and
            (node.base / "releases" / prev / "github_worker.py").is_file()), "existing socket without prior worker")
    return {"units": units, "link": link, "active": active}


def git_install(node, rev, mode, proof=None):
    require(node.base == Path("/opt/redimo-nexus") and Path(node.system_root) == Path("/"),
            "the project installer requires the standard installation paths", Failed)
    release = node.base / "releases" / rev
    check_release(release, rev)
    cmd = ["/bin/bash", str(release / "install-project-repository.sh"), "--" + mode]
    if proof is not None:
        cmd.append(str(proof))
    done = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, timeout=180, check=False)
    require(done.returncode == 0, "project repository " + mode + " failed", Failed)


def git_restore_units(node, pending):
    snap = pending["git_units"]
    olddir = node.base / "releases" / pending["prev"]
    old = check_release(olddir, pending["prev"])
    new = check_release(node.base / "releases" / pending["new"], pending["new"])
    require(set(snap["units"]) == set(GIT_UNITS) and type(snap["active"]) is bool, "invalid saved Git unit state", Failed)
    changed = []
    for n in GIT_UNITS:
        want = snap["units"][n]
        path = installed_path(node.system_root, n)
        require(want is None or old.get(n) == want, "invalid saved Git unit digest", Failed)
        got = git_unit_info(path)
        # A previous interrupted restore can already have restored any subset.
        require(got in (want, new.get(n)), "Git unit changed independently: " + n, Failed)
        if got != want:
            changed.append((path, (olddir / n).read_bytes() if want is not None else None))
    link, current = git_socket_link(node)
    prior = snap["link"]
    if prior is not None:
        require(isinstance(prior, str) and (link.parent / prior).resolve() == link.parent.parent / GIT_SOCKET,
                "invalid saved Git socket link", Failed)
    if current != prior:
        if current is not None:
            link.unlink()
            sync_dir(link.parent)
        if prior is not None:
            secure(link.parent, stat.S_ISDIR)
            link.symlink_to(prior)
            sync_dir(link.parent)
    for path, data in changed:
        if data is None:
            path.unlink()
            sync_dir(path.parent)
        else:
            atomic(path, data)
    node.systemctl("daemon-reload")
    require(all(git_unit_info(installed_path(node.system_root, n)) == snap["units"][n] for n in GIT_UNITS)
            and git_socket_link(node)[1] == prior, "Git unit restoration not verified", Failed)


def git_restore_socket(node, snap):
    if snap["active"]:
        node.systemctl("start", GIT_SOCKET)
    state = git_socket_state(node)
    require(state["ActiveState"] == ("active" if snap["active"] else "inactive")
            and (state["UnitFileState"] == "enabled") == (snap["link"] is not None),
            "restored Git socket state differs", Failed)


def owner_args(pending):
    """The fence owner of this journal; tools_gate() made sure a return has one and tools that accept it."""
    require(RUN_ID.fullmatch(pending.get("fence_owner") or ""), "the journal names no fence owner", Failed)
    return ["--owner", pending["fence_owner"]]


def tools_gate(node, pending, kind=Failed):
    """Before anything stops: a return that lifts the fence needs this journal's owner id and a runner that lifts
    only that owner's record; one that restores (or confirms an interrupted restore) needs a backup tool that
    records the completion of an attempt. Otherwise nothing is stopped and the operator takes over."""
    unfence = bool(pending.get("fence") or (pending.get("fenced") and "git_units" not in pending))
    restore = pending.get("phase") in CHANGED_DB + ("restoring",)
    if not (unfence or restore):
        return
    hand = (" Nothing was stopped: check the fence records (nexus_migrate.py) and the database, then lift the fence "
            "or restore by hand and run recover.")
    if unfence:
        require(RUN_ID.fullmatch(pending.get("fence_owner") or ""), "the journal names no fence owner: the fence is "
                "not lifted automatically." + hand, kind)
    caps = node.caps(pending["new"])
    if unfence:
        require(caps.get("fence_owner") == 1, "nexus_migrate.py of %s cannot lift only this run's fence (--owner)."
                % pending["new"][:12] + hand, kind)
    if restore:
        require(caps.get("restore_attempt") == 1, "nexus_backup.py of %s records no completed restore attempt."
                % pending["new"][:12] + hand, kind)


def git_panel_confirm(node, snap):
    """After the restored release passed health: the Git panel is as it was before the upgrade. A socket that was
    active accepts a connection again and its worker answers (git_probe); one that was inactive stays inactive and
    is recorded so. Its
    enablement equals the snapshot."""
    state = git_socket_state(node)
    enabled = state["UnitFileState"] == "enabled"
    require(enabled == (snap["link"] is not None), "Git socket enablement differs from before the upgrade", Failed)
    if not snap["active"]:
        require(state["ActiveState"] == "inactive", "Git socket was inactive before the upgrade but is %s"
                % state["ActiveState"], Failed)
        return {"socket": "inactive", "enabled": enabled, "as_before": True,
                "note": "inactive before the upgrade: kept inactive"}
    require(state["ActiveState"] == "active", "Git socket is %s after the return" % state["ActiveState"], Failed)
    probe = node.git_probe()
    require(probe.get("listening") is True, "Git socket is active but does not accept a connection (%s)"
            % probe.get("error"), Failed)
    require(probe.get("worker") is True, "the Git worker did not give its read-only answer", Failed)
    return {"socket": "active", "enabled": enabled, "as_before": True, "listening": True, "worker": "answered"}


def write_journal(node, pending):
    atomic(node.state / "upgrade-pending.json", json.dumps(pending, sort_keys=True).encode("ascii"))


def apply_db(node, report, prev, new, files, cls, fenced):
    """Classes 2 and 3: the services stop, a verified backup is taken, the runner of the new release applies (or
    adopts) the units, the new release starts. A failure after the runner started restores the backup."""
    node.stage(files, new)
    report.step("stage", new)
    for name in DB_TOOLS:
        require((node.base / "releases" / new / name).is_file(), "the new release carries no " + name)
    caps = node.caps(new)
    require(caps.get("fence_owner") == 1 and caps.get("fence_held_owner") == 1 and caps.get("restore_attempt") == 1,
            "the database tools of the new release cannot fence by owner, check a held fence by owner (--fence-held "
            "--owner) or record a restore")
    services = node.services()
    pending = {"prev": prev, "new": new, "class": cls, "services": services, "phase": "stopping",
               "backup_id": None, "fenced": fenced, "fence": False, "fence_accounts": [],
               "fence_owner": os.urandom(16).hex(), "journal_version": JOURNAL_VERSION}
    if getattr(node, "git_proof", None):
        old = check_release(node.base / "releases" / prev, prev)
        snap = git_snapshot(node, prev, old)
        pending["git_units"] = report.doc["git_units"] = snap
    write_journal(node, pending)
    try:
        node.quiesce_clients(report, pending)
        if "git_units" in pending:
            git_quiesce(node)
        node.stop(services)
        report.step("stop", services)
        # the services are stopped: the adapters of the new release, before the database is touched (a refusal
        # here restores nothing; the return reconciles the previous set)
        node.k9_adapters(report, new)
        if "git_units" in pending:
            git_install(node, new, "prepare", node.git_proof)
            require(all(git_unit_info(installed_path(node.system_root, n)) == digest(files[n]) for n in GIT_UNITS),
                    "prepared Git units differ", Failed)
            report.step("git_prepare")
        state = node.db_state(new)
        report.step("database", state)
        require(state in ("ok", "upgrade_pending", "unregistered"), "database state %s: nothing is applied" % state,
                Failed)
        require(state != "unregistered" or fenced, "an installation without a register is adopted only on the "
                "fenced path", Failed)
        # Writes are fenced BEFORE the backup: from the backup until the runner has finished no application
        # account can write, so a later restore drops no committed write. A refusal here (an open session) leaves
        # the database untouched: the phase is not a changed-database phase and nothing is restored.
        pending.update(phase="fencing", fence=True)
        write_journal(node, pending)
        locked_now = json.loads(node.runner(new, "fence", *owner_args(pending)))["locked"]
        pending["fence_accounts"] = locked_now
        report.doc["fence_accounts"] = locked_now
        write_journal(node, pending)
        report.step("fence", len(locked_now))
        made = node.backup_tool(new, "backup", "--release", prev)
        pending.update(phase="backed_up", backup_id=made["id"])
        write_journal(node, pending)
        report.doc["backup_id"] = made["id"]
        checked = node.backup_tool(new, "verify", "--id", made["id"])
        require(checked["result"] == "ok", "backup %s failed its verification" % made["id"], Failed)
        report.step("backup", {"id": made["id"], "quiescent": made["quiescent"], "verified": True})
        pending["phase"] = "migrating"  # only now: the writers are verified fenced and the backup verified
        write_journal(node, pending)
        # nexus_migrate.py does not hold its command lock between fence and apply: with --owner the runner checks
        # that the record is this run's and that every application account is locked right now
        fence = ["--fence-held", *owner_args(pending)] + (["--fenced"] if fenced else [])
        if state == "unregistered":
            line = node.runner(new, "adopt", "--installed", str(node.base / "releases" / prev), "--release", new,
                               *fence)
        else:
            line = node.runner(new, "apply", "--release", new, *fence)
        report.step("migrate", line[:500])
        require(node.db_state(new) == "ok", "the runner left the database short of the new release", Failed)
        pending["phase"] = "switching"
        write_journal(node, pending)
        report.step("unfence", node.runner(new, "unfence", "--accounts", json.dumps(locked_now), *owner_args(pending)))
        node.point(new)
        report.step("switch", new)
        if "git_units" in pending:
            git_install(node, new, "activate")
            report.step("git_activate")
        node.start(services)
        report.step("start", services)
        node.resume_clients(report, pending)
        report.doc["health"] = node.health(new, services)
        report.step("health", new)
        node.k9_adapters(report, new, verify_only=True)
    except (Failed, Refused, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        report.step("failed", str(exc))
        ok = return_to(node, report, pending)
        if ok:
            atomic(node.state / "revision", (pending["prev"] + "\n").encode("ascii"))
            report.record("failed_rolled_back", node)
            (node.state / "upgrade-pending.json").unlink()
            sync_dir(node.state)
        return "failed_rolled_back" if ok else "failed"
    atomic(node.state / "revision", (new + "\n").encode("ascii"))
    report.record("ok", node)  # durable receipt first: rollback needs it once the journal is gone
    (node.state / "upgrade-pending.json").unlink()
    sync_dir(node.state)
    return "ok"


def return_to(node, report, pending):
    """Brings the node back to pending["prev"] with the database it had then: the services stop, the backup is
    restored when the journal says the database may have changed, the fence is lifted, prev starts and is verified.
    The tools come from pending["new"], the release the journal was written for. True when prev passed health."""
    try:
        tools_gate(node, pending)
        node.quiesce_clients(report, pending)
        if "git_units" in pending:
            git_quiesce(node)
        node.stop(pending["services"])
        if "git_units" in pending:
            git_restore_units(node, pending)
            report.step("git_restore_units")
        if pending["phase"] == "restored":
            # put back by an earlier run of this journal: what was written since stays in the running database
            pending["phase"] = "restored"
            write_journal(node, pending)
            report.step("restore", {"id": pending["backup_id"], "already": True})
        elif pending["phase"] == "restoring":
            # a physical restore of this journal started and never reported back (the controller stopped). Equal
            # counts or schema prove nothing about this attempt: only the completion record nexus_backup.py writes
            # once the restore of this attempt passed its check does. Without it the fence stays and the restore is
            # left to the operator; it is never run a second time.
            attempt = pending.get("restore_attempt") or ""
            hand = ("the interrupted restore of backup %s (attempt %s) has no completion record: it is not run "
                    "again and the fence stays; restore it by hand (nexus_backup.py restore --id %s --attempt %s) "
                    "and run recover" % (pending["backup_id"], attempt or "none", pending["backup_id"],
                                         attempt or "<32 hex digits>"))
            require(RUN_ID.fullmatch(attempt), hand, Failed)
            try:
                out = node.backup_tool(pending["new"], "restored", "--id", pending["backup_id"], "--attempt", attempt)
            except Failed as exc:
                raise Failed(hand + " (%s)" % exc) from None
            require(out.get("result") == "ok" and out.get("id") == pending["backup_id"]
                    and out.get("attempt") == attempt, hand, Failed)
            pending["phase"] = "restored"
            write_journal(node, pending)
            report.step("restore", {"id": pending["backup_id"], "interrupted": True, "completion": attempt})
        elif pending["phase"] in CHANGED_DB:
            require(pending.get("backup_id"), "no backup recorded for a changed database", Failed)
            # durable before the data directory is touched, with the id the completion record will carry
            pending.update(phase="restoring", restore_attempt=os.urandom(16).hex())
            write_journal(node, pending)
            out = node.backup_tool(pending["new"], "restore", "--id", pending["backup_id"], "--server", "systemd",
                                   "--attempt", pending["restore_attempt"])
            require(out.get("check", {}).get("result") == "ok", "the restored database differs from backup %s"
                    % pending["backup_id"], Failed)
            require(out.get("completion") == pending["restore_attempt"], "the restore recorded no completion", Failed)
            pending["phase"] = "restored"
            write_journal(node, pending)
            report.step("restore", {"id": pending["backup_id"], "kept_aside": out.get("kept_aside")})
        if pending.get("fence") or (pending.get("fenced") and "git_units" not in pending):
            # the backup was taken under the fence: the restored accounts are locked even when the fence record is
            # gone; the journal (and the receipt) lists them
            # only this journal's fence record is lifted: a fence another run held before this one was refused
            # stays with its locks (nexus_migrate.py unfence --owner)
            report.step("unfence", node.runner(pending["new"], "unfence", "--accounts",
                                               json.dumps(pending.get("fence_accounts") or []), *owner_args(pending)))
        node.k9_adapters(report, pending["prev"])  # the whole previous set, also when nothing was replaced
        node.point(pending["prev"])
        report.step("switch", pending["prev"])
        if "git_units" in pending:
            git_restore_socket(node, pending["git_units"])
            report.step("git_restore_socket")
        node.start(pending["services"])
        report.step("start", pending["services"])
        node.resume_clients(report, pending)  # a client that does not come back fails the return (no retry)
        report.doc["health"] = node.health(pending["prev"], pending["services"])
        report.step("health", pending["prev"])
        node.k9_adapters(report, pending["prev"], verify_only=True)
        if "git_units" in pending:
            report.doc["git_panel"] = git_panel_confirm(node, pending["git_units"])
            report.step("git_panel", report.doc["git_panel"])
        report.doc["rolled_back"] = True
        return True
    except (Failed, Refused, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        report.step("rollback_failed", str(exc))
        return False


# ---------------------------------------------------------------- journals of an earlier version

def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def moment(value):
    if isinstance(value, bool) or value is None:
        raise ValueError("no time")
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value)
    if re.fullmatch(r"\d{8}T\d{6}Z", text):
        text = "%s-%s-%sT%s:%s:%sZ" % (text[:4], text[4:6], text[6:8], text[9:11], text[11:13], text[13:15])
    return datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


def receipts(node):
    """(sha256 of the line, entry) of every receipt in releases.jsonl."""
    path = node.state / "releases.jsonl"
    out = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict):
                out.append((digest(line.encode("utf-8")), entry))
    return out


def restore_records(node, backup_id):
    """Receipts with a verified restore of this backup (the step is written only after its check passed)."""
    found = []
    for sha, entry in receipts(node):
        for i, step in enumerate(entry.get("steps") or []):
            detail = step.get("detail") if isinstance(step, dict) else None
            if step.get("step") == "restore" and isinstance(detail, dict) and detail.get("id") == backup_id \
                    and not detail.get("already"):
                found.append((sha, entry, i))
    return found


def completions(node):
    return [entry["legacy_completion"] for _, entry in receipts(node) if isinstance(entry.get("legacy_completion"), dict)]


def fence_records():
    folder = Path(os.environ.get("NEXUS_FENCE_DIR", "/var/lib/redimo-nexus-migrate"))
    return sorted(str(p) for p in folder.glob("fence-*.json")) + \
        [p for p in ("/run/lock/redimo-nexus-migrate.fence",) if os.path.exists(p)]


def backup_evidence(node, backup_id):
    """The backup as nexus_backup.py left it, read only: (record, SHA-256 of files.sha256 when every file matches)."""
    require(re.fullmatch(r"\d{8}T\d{6}Z(-\d+)?", backup_id or ""), "invalid backup id")
    copy = Path(node.backups) / backup_id
    doc = json.loads((copy / "backup.json").read_text(encoding="utf-8"))
    listed = (copy / "files.sha256").read_bytes()
    data = copy / "data"
    lines = ["%s  %s" % (digest(p.read_bytes()), p.relative_to(data).as_posix())
             for p in sorted(p for p in data.rglob("*") if p.is_file())]
    actual = digest(listed) if ("\n".join(lines) + "\n").encode("utf-8") == listed else None
    checked = copy / "verified.json"
    verified = checked.is_file() and json.loads(checked.read_text(encoding="utf-8")).get("result") == "ok"
    machine, _ = node.identity()
    return {"id": doc.get("id"), "sha256": digest(listed), "release": doc.get("release"), "instance": machine,
            "verified": verified, "taken_at": doc.get("created_at"),
            "logical_digest": (doc.get("fingerprint") or {}).get("sha256")}, actual


def live_state(node, pending):
    """The running node, read only, in the terms of LEGACY_CHECKS."""
    names = [n for n in pending["services"] if n not in OUTSIDE]
    vault = node.vault_state()
    machine, boot = node.identity()
    current = node.current()
    served, status = node.probe(current)
    units_ok = socket_ok = True
    snap = pending.get("git_units")
    if snap:
        units_ok = all(git_unit_info(installed_path(node.system_root, n)) == snap["units"][n] for n in GIT_UNITS) \
            and git_socket_link(node)[1] == snap["link"]
        state = git_socket_state(node)
        socket_ok = state["ActiveState"] == ("active" if snap["active"] else "inactive") \
            and (state["UnitFileState"] == "enabled") == (snap["link"] is not None)
    try:
        database = node.db_state(current) == "ok" and not fence_records()
    except (Failed, Refused, OSError, ValueError, KeyError):
        database = False
    return {"instance": machine, "boot": boot, "manifest": current, "database": database,
            "services": all(node.active(n) for n in names), "source": served == current,
            "owner_boundary": status == 403, "git_units_restored": units_ok, "git_socket_restored": socket_ok,
            "vault_ready": vault in ("absent", "ready"), "k9_grant_accepted": K9 not in names or node.active(K9),
            "as_of": now(), "service_invocations": node.invocations(names + ([VAULT] if vault != "absent" else []))}


def legacy_completion(inputs):
    """Pure decision for a journal of an earlier version after a changed database: ("already_completed", receipt)
    when a completion of these journal bytes is stored, ("completed", receipt) when the independently anchored
    attestation, the verified backup and the running node agree; Refused otherwise (nothing to change)."""
    try:
        journal = inputs["pending_bytes"]
        jsha = digest(journal)
        for done in inputs.get("stored_completion") or []:
            if isinstance(done, dict) and done.get("pending_sha256") == jsha:
                return "already_completed", done
        pending = json.loads(journal)
        require(isinstance(pending, dict) and pending.get("journal_version") is None and pending.get("class") in (2, 3)
                and pending.get("phase") in CHANGED_DB and HEX64.fullmatch(str(pending.get("prev")))
                and HEX64.fullmatch(str(pending.get("new"))) and pending.get("backup_id"),
                "not a journal of an earlier version after a changed database")
        att, anchor = inputs["restore_receipt"], inputs["trusted_anchor"]
        require(isinstance(att, dict) and HEX64.fullmatch(str(anchor)) and digest(canonical(att)) == anchor,
                "the attestation does not match its independently relayed digest")
        backup, actual, live = inputs["verified_backup"], inputs["actual_backup_sha256"], inputs["live_read_only"]
        require(att.get("pending_sha256") == jsha, "the attestation names another journal")
        require(att.get("backup_id") == pending["backup_id"] == backup.get("id"), "the backup id differs")
        require(backup.get("verified") is True and HEX64.fullmatch(str(actual)) and backup.get("sha256") == actual
                and att.get("backup_sha256") == actual, "the backup is not the verified copy the attestation names")
        require(backup.get("release") == pending["prev"] == att.get("manifest") == live.get("manifest"),
                "the release differs from the journal's previous release")
        require(att.get("restored_db_digest") is not None and att.get("restored_db_digest") == backup.get("logical_digest"),
                "the attestation does not show the database put back to that backup")
        checks = att.get("checks")
        require(isinstance(checks, dict) and all(checks.get(k) is True for k in LEGACY_CHECKS),
                "the attestation lacks a passed check")
        require(all(live.get(k) is True for k in LEGACY_CHECKS), "the running node does not pass every check now")
        require(att.get("instance") and att.get("instance") == live.get("instance") == backup.get("instance"),
                "another node")
        require(att.get("boot") and att.get("boot") == live.get("boot"), "the node booted since the attestation")
        require(moment(backup["taken_at"]) < moment(att["restored_at"]) <= moment(att["checked_at"])
                <= moment(live["as_of"]), "the times of backup, restore, attestation and now are out of order")
        require(att.get("service_invocations") and att.get("service_invocations") == live.get("service_invocations"),
                "a service started again since the attestation")
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise Refused("incomplete evidence: %s" % exc) from None
    return "completed", {"pending_sha256": jsha, "manifest": pending["prev"], "backup_sha256": actual,
                         "restore_receipt_sha256": anchor}


def keep_journal(node, data):
    folder = node.state / "journals"
    folder.mkdir(mode=0o700, exist_ok=True)
    secure(folder, stat.S_ISDIR)
    path = folder / ("upgrade-pending-%s.json" % digest(data))
    if path.exists():
        require(path.read_bytes() == data, "a different journal is kept under " + path.name, Failed)
    else:
        atomic(path, data)
    return path


def legacy_attestation(node, pending, journal_bytes, records):
    require(records, "no receipt shows backup %s put back: nothing to attest" % pending["backup_id"])
    line_sha, entry, i = max(records, key=lambda r: moment(r[1]["steps"][r[2]]["at"]))
    after = entry["steps"][i + 1:]
    names = [s.get("step") for s in after]
    require("switch" in names and after[names.index("switch")].get("detail") == pending["prev"],
            "the receipt of the last restore does not switch back to " + pending["prev"][:12])
    require(not pending.get("fence") or "unfence" in names[:names.index("switch")],
            "the receipt of the last restore does not lift the fence")
    backup, actual = backup_evidence(node, pending["backup_id"])
    require(backup["verified"] and actual, "backup %s is not verified or its files differ" % pending["backup_id"])
    live = live_state(node, pending)
    failing = [k for k in LEGACY_CHECKS if live[k] is not True] + ([] if live["manifest"] == pending["prev"] else ["manifest"])
    require(not failing, "the running node does not pass: " + ", ".join(failing))
    return {"instance": live["instance"], "boot": live["boot"], "manifest": live["manifest"],
            "backup_id": pending["backup_id"], "backup_sha256": actual, "restored_at": entry["steps"][i]["at"],
            "checked_at": live["as_of"], "restored_db_digest": backup["logical_digest"],
            "pending_sha256": digest(journal_bytes), "checks": {k: live[k] for k in LEGACY_CHECKS},
            "service_invocations": live["service_invocations"], "restore_record_sha256": line_sha,
            "restore_record_mode": entry.get("mode")}


def legacy_inputs(node, args, pending, journal_bytes):
    require(args.attestation_sha256, "--attestation needs --attestation-sha256, the digest relayed independently")
    backup, actual = backup_evidence(node, pending["backup_id"])
    return {"pending_bytes": journal_bytes, "trusted_anchor": args.attestation_sha256,
            "restore_receipt": json.loads(Path(args.attestation).read_bytes()), "verified_backup": backup,
            "actual_backup_sha256": actual, "live_read_only": live_state(node, pending),
            "stored_completion": completions(node)}


def legacy_recover(node, report, args, pending, journal_bytes):
    """A journal of an earlier version after a changed database: its phase does not say whether the backup was put
    back. A receipt that shows the restore means never restore it again: attest, then complete."""
    journal = node.state / "upgrade-pending.json"
    records = restore_records(node, pending["backup_id"])
    report.doc["legacy_journal"] = {"sha256": digest(journal_bytes), "restores": len(records)}
    if args.attest_legacy:
        att = legacy_attestation(node, pending, journal_bytes, records)
        report.doc["attestation"] = att
        report.doc["attestation_sha256"] = digest(canonical(att))
        report.step("attest", report.doc["attestation_sha256"])
        return "attested"
    if args.attestation:
        outcome, receipt = legacy_completion(legacy_inputs(node, args, pending, journal_bytes))
        kept = keep_journal(node, journal_bytes)
        if outcome == "completed":
            node.k9_adapters(report, pending["prev"])  # the earlier tool never managed the adapters
            report.doc["legacy_completion"] = dict(receipt, journal_kept=kept.name)
            report.step("complete", receipt["restore_receipt_sha256"])
            atomic(node.state / "revision", (pending["prev"] + "\n").encode("ascii"))
            report.record("ok", node)
        else:
            report.doc["legacy_completion_found"] = receipt
            report.step("complete", "already recorded")
        journal.unlink()
        sync_dir(node.state)
        return "ok" if outcome == "completed" else "unchanged"
    require(not records, "backup %s of this journal of an earlier version was already put back (%d receipts): this "
            "tool never restores it again; attest the running release with --attest-legacy, then complete it with "
            "--attestation" % (pending["backup_id"], len(records)))
    require(args.restore_backup, "journal of an earlier version: its phase does not prove the database state; "
            "confirm the restore of backup %s with --restore-backup" % pending["backup_id"])
    keep_journal(node, journal_bytes)
    check_release(node.base / "releases" / pending["new"], pending["new"])
    report.doc["prev"] = pending["new"]
    report.step("journal", pending["phase"])
    if not return_to(node, report, pending):
        return "failed"
    atomic(node.state / "revision", (pending["prev"] + "\n").encode("ascii"))
    report.record("ok", node)
    journal.unlink()
    sync_dir(node.state)
    return "ok"


def legacy_repeat(node, report, args):
    """No journal left: the same completion again answers unchanged."""
    require(args.attestation_sha256, "--attestation needs --attestation-sha256")
    att = json.loads(Path(args.attestation).read_bytes())
    for done in completions(node):
        if done.get("pending_sha256") == att.get("pending_sha256") and \
                done.get("restore_receipt_sha256") == args.attestation_sha256 and done.get("manifest") == node.current():
            report.doc["legacy_completion_found"] = done
            report.step("complete", "already recorded")
            return "unchanged"
    raise Refused("no interrupted upgrade")


def vault_ready(node, report):
    """Refuses (nothing changed) unless the vault is absent or runs unsealed."""
    state = report.doc["vault"] = node.vault_settle()
    require(state in ("absent", "ready"), "the vault is %s: its owner starts and unseals it first; this tool "
            "never restarts the vault" % state)


def last_receipt(node):
    path = node.state / "releases.jsonl"
    if not path.is_file():
        return None
    for line in reversed(path.read_text(encoding="utf-8").splitlines()):
        entry = json.loads(line)
        if entry.get("mode") == "apply" and entry.get("result") == "ok" and entry.get("prev") != entry.get("new"):
            return entry
    return None


def run(args, report):
    node = Node(args)
    require(HEX64.fullmatch(args.approve_manifest or ""), "--approve-manifest takes the 64-digit SHA-256 of SHA256SUMS")
    if args.owner_session:
        owner = node.state / "owner"
        secure(owner, stat.S_ISREG)
        require(os.environ.get("SUDO_USER") == owner.read_text().strip(), "requires the original installation owner")
    for folder in (node.base, node.base / "releases", node.state):
        secure(folder, stat.S_ISDIR)
    with locked(node.lock):
        prev = node.current()
        report.doc["prev"] = prev
        old_entries = check_release(node.base / "releases" / prev, prev)
        journal = node.state / "upgrade-pending.json"
        if args.mode in ("plan", "apply"):
            require(args.archive, "provide the release archive (--archive)")
            files, new = read_archive(args.archive)
            report.doc["new"] = new
            require(new == args.approve_manifest, "the archive carries release %s, not the approved one" % new[:12])
            new_entries = parse_sums(files["SHA256SUMS"])
            verdict = release_class(old_entries, new_entries,
                                    units_of(node.base / "releases" / prev), units_of(files) or [])
            if verdict["class"] in (2, 3):
                # A class 2 or 3 change starts with a backup: every program it needs must be installed first.
                missing = backup_tools(files)
                if missing:
                    verdict["refused"].append(missing)
            installed = getattr(args, "system_installed", False)
            managed = git_unit_change(old_entries, new_entries)
            old_other, new_other = old_entries, new_entries
            if managed:
                if not node.git_proof or "install-project-repository.sh" not in files or not all(n in files for n in GIT_UNITS):
                    verdict["refused"].append("Git panel system files require --project-repository-proof and the complete installer")
                else:
                    old_other = {n: v for n, v in old_entries.items() if n not in GIT_UNITS}
                    new_other = {n: v for n, v in new_entries.items() if n not in GIT_UNITS}
                    report.doc["project_repository_managed"] = True
            elif node.git_proof:
                verdict["refused"].append("no Git panel unit transition in this release")
            if new != prev:
                vault = report.doc["vault"] = node.vault_settle()
                if vault not in ("absent", "ready"):
                    verdict["refused"].append("the vault is %s: its owner starts and unseals it first; this tool "
                                              "never restarts the vault" % vault)
            refusal = system_refusal(getattr(args, "system_root", "/"), old_other, new_other, installed)
            if refusal:
                verdict["refused"].append(refusal)
            elif installed:
                report.doc["system_installed"] = system_changes(old_other, new_other)
            report.doc.update({"class": verdict["class"], "reasons": verdict["reasons"], "refused": verdict["refused"]})
            report.step("classify", verdict["class"])
            if args.mode == "plan":
                return "planned"
            require(not journal.exists(), "an interrupted upgrade is pending: run recover first")
            require(not verdict["refused"], "refused: " + "; ".join(verdict["refused"]))
            if new == prev:
                report.doc["health"] = node.health(prev, node.services())
                report.step("health", prev)
                return "unchanged"
            if verdict["class"] == 1:
                return apply_class1(node, report, prev, new, files)
            require(verdict["class"] == 2 or args.fenced, "class 3 runs only with --fenced: the writers are stopped "
                    "and the application accounts locked for the runner")
            return apply_db(node, report, prev, new, files, verdict["class"], verdict["class"] == 3)
        if args.mode == "recover":
            if not journal.exists() and getattr(args, "attestation", None):
                return legacy_repeat(node, report, args)
            require(journal.exists(), "no interrupted upgrade")
            journal_bytes = journal.read_bytes()
            pending = json.loads(journal_bytes.decode("ascii"))
            report.doc.update({"new": pending["new"], "class": pending["class"],
                               "backup_id": pending.get("backup_id"), "vault": node.vault_state()})
            require(args.approve_manifest == pending["prev"], "recover returns to %s: approve that release"
                    % pending["prev"][:12])
            require(prev in (pending["prev"], pending["new"]), "current release is neither side of the pending upgrade")
            check_release(node.base / "releases" / pending["prev"], pending["prev"])
            if pending["class"] != 1 and "git_units" not in pending:
                incoming = check_release(node.base / "releases" / pending["new"], pending["new"])
                previous = check_release(node.base / "releases" / pending["prev"], pending["prev"])
                require(not git_unit_change(previous, incoming), "no recorded pre-prepare Git units; use the verified separate restore")
            done = last_receipt(node)
            if (pending.get("direction") != "return" and done is not None and prev == pending["new"] and done.get("new") == pending["new"]
                    and done.get("prev") == pending["prev"] and done.get("backup_id") == pending.get("backup_id")
                    and done.get("git_units") == pending.get("git_units")):
                # interrupted after the durable receipt, before the journal was removed: the upgrade is complete
                report.step("journal", "completed upgrade, receipt %s" % done.get("finished_at"))
                journal.unlink()
                sync_dir(node.state)
                return "ok"
            if pending["class"] != 1 and pending.get("journal_version") != JOURNAL_VERSION \
                    and pending["phase"] in CHANGED_DB:
                return legacy_recover(node, report, args, pending, journal_bytes)
            require(not (getattr(args, "attest_legacy", False) or getattr(args, "attestation", None)),
                    "--attest-legacy and --attestation apply only to a journal of an earlier version after a changed "
                    "database")
            report.doc["prev"] = pending["new"]
            if pending["class"] == 1:
                ok = back_to(node, report, pending["prev"], pending["services"])
            else:
                check_release(node.base / "releases" / pending["new"], pending["new"])
                report.step("journal", pending["phase"])
                ok = return_to(node, report, pending)
            if not ok:
                return "failed"
            atomic(node.state / "revision", (pending["prev"] + "\n").encode("ascii"))
            report.record("ok", node)
            journal.unlink()
            sync_dir(node.state)
            return "ok"
        # rollback of the last completed apply
        require(not journal.exists(), "an interrupted upgrade is pending: run recover first")
        receipt = last_receipt(node)
        require(receipt is not None and receipt["new"] == prev, "the running release was not installed by this tool")
        require(args.approve_manifest == receipt["prev"], "rollback returns to %s: approve that release"
                % receipt["prev"][:12])
        vault_ready(node, report)
        previous = check_release(node.base / "releases" / receipt["prev"], receipt["prev"])
        if git_unit_change(previous, old_entries):
            require(receipt.get("git_units"), "no recorded pre-prepare Git units; use the verified separate restore")
        if receipt["class"] != 1:
            require(args.restore_backup, "class %d rollback restores backup %s taken before that upgrade: writes made "
                    "since leave the running database (kept aside); confirm with --restore-backup"
                    % (receipt["class"], receipt.get("backup_id")))
            require(receipt.get("backup_id"), "the upgrade recorded no backup")
            report.doc.update({"new": receipt["prev"], "class": receipt["class"], "backup_id": receipt["backup_id"]})
            # the journal is written as for an upgrade that changed the database: recover finishes the return
            pending = {"prev": receipt["prev"], "new": prev, "class": receipt["class"], "services": node.services(),
                       "phase": "migrating", "backup_id": receipt["backup_id"], "fenced": receipt["class"] == 3,
                       "fence": bool(receipt.get("fence_accounts")), "fence_accounts": receipt.get("fence_accounts") or []}
            pending["direction"] = "return"
            pending["journal_version"] = JOURNAL_VERSION
            pending["fence_owner"] = os.urandom(16).hex()  # owns no record: the receipt's accounts are unlocked only
            if "git_units" in receipt:
                pending["git_units"] = receipt["git_units"]
            # the tools of the running release: refused before the journal exists and before anything stops
            tools_gate(node, pending, Refused)
            write_journal(node, pending)
            if not return_to(node, report, pending):
                return "failed"
            atomic(node.state / "revision", (receipt["prev"] + "\n").encode("ascii"))
            report.record("ok", node)
            journal.unlink()
            sync_dir(node.state)
            return "ok"
        report.doc.update({"new": receipt["prev"], "class": 1})
        services = node.services()
        atomic(journal, json.dumps({"prev": prev, "new": receipt["prev"], "class": 1, "services": services}).encode("ascii"))
        try:
            switch_and_verify(node, report, receipt["prev"], services)
        except (Failed, Refused, OSError, subprocess.SubprocessError) as exc:
            report.step("failed", str(exc))
            ok = back_to(node, report, prev, services)
            if ok:
                journal.unlink()
            return "failed_rolled_back" if ok else "failed"
        journal.unlink()
        atomic(node.state / "revision", (receipt["prev"] + "\n").encode("ascii"))
        return "ok"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=("plan", "apply", "rollback", "recover"))
    parser.add_argument("--archive", type=Path, help="release ZIP (plan, apply)")
    parser.add_argument("--approve-manifest", required=True, help="SHA-256 of the target release's SHA256SUMS")
    parser.add_argument("--fenced", action="store_true",
                        help="class 3: the runner locks the application accounts and refuses while any of their "
                             "sessions is open (the tool stops the Nexus services; stop other writers first)")
    parser.add_argument("--restore-backup", action="store_true",
                        help="rollback of class 2 or 3: restore the backup taken before that upgrade")
    parser.add_argument("--owner-session", action="store_true",
                        help="public installations: require the original installation owner through sudo")
    parser.add_argument("--system-installed", action="store_true",
                        help="changed system files are already installed (checked byte for byte against the release)")
    parser.add_argument("--project-repository-proof", type=Path,
                        help="verified project Git provenance. Let the upgrade controller prepare, activate and restore the panel units")
    parser.add_argument("--system-root", default="/", help=argparse.SUPPRESS)
    parser.add_argument("--base", default="/opt/redimo-nexus")
    parser.add_argument("--state", default="/var/lib/redimo-nexus-setup")
    parser.add_argument("--lock", default="/run/lock/redimo-nexus-setup.lock")
    parser.add_argument("--systemctl", default="/usr/bin/systemctl")
    parser.add_argument("--port", type=int, default=18745)
    parser.add_argument("--health-seconds", type=float, default=30.0)
    parser.add_argument("--socket", default="/run/mysqld/mysqld.sock", help="database socket (classes 2 and 3)")
    parser.add_argument("--db-unit", default="mariadb.service", help="database service restarted by a restore")
    parser.add_argument("--backups", default="/var/backups/redimo-nexus", help="backup root of nexus_backup.py")
    parser.add_argument("--vault-socket", default=VAULT_SOCKET, help="OpenBao socket (seal status and mounts only)")
    parser.add_argument("--vault-wait", type=float, default=60.0, help=argparse.SUPPRESS)
    parser.add_argument("--client-wait", type=float, default=CLIENT_WAIT, help=argparse.SUPPRESS)
    parser.add_argument("--unit-masks", default=UNIT_MASKS, help=argparse.SUPPRESS)
    parser.add_argument("--k9-adapters", default=K9_ADAPTERS, help=argparse.SUPPRESS)
    parser.add_argument("--attest-legacy", action="store_true",
                        help="recover, journal of an earlier version: print an attestation (read only)")
    parser.add_argument("--attestation", type=Path, help="recover: the attestation file to complete with")
    parser.add_argument("--attestation-sha256", help="recover: SHA-256 of the attestation, relayed independently")
    args = parser.parse_args(argv)
    report = Report(args.mode)
    os.umask(0o022)
    node = None
    try:
        require(os.geteuid() == 0, "run as root")
        node = Node(args)
        result = run(args, report)
    except Refused as exc:
        report.step("refused", str(exc))
        report.finish("refused", node)
        return 1
    except (Failed, OSError, ValueError, KeyError, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
        report.step("failed", str(exc))
        report.finish("failed", node)
        return 3
    report.finish(result, node)
    return {"ok": 0, "planned": 0, "unchanged": 0, "attested": 0, "refused": 1, "failed_rolled_back": 2}.get(result, 3)


if __name__ == "__main__":
    sys.exit(main())
