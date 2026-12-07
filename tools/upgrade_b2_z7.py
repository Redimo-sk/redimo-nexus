#!/usr/bin/python3 -I
"""Offline operator companion to the pinned Nexus upgrade module. Only the B2/Z7 pair."""
import argparse
import hashlib
import tempfile
import json
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess
import sys
import types

B2 = "c717292edce825631891d670beaf7c95311a75422275e3d9be7e70602fa2b13b"
Z7 = "8f222b8cdba9ffdf846fe54ae428753abad1fb3ba3be5dd058bb766126a3a8b5"
GATE = "1c80a50da6b172c7c2957c78cf2a792a1838f047c036c112cd91b96cc239248f"
BASE = Path("/opt/redimo-nexus")
STATE = Path("/var/lib/redimo-nexus-setup")
UNITS = Path("/etc/systemd/system")
HELPER = "attach-personal-terminal.py"
TEMPLATES = {"redimo-nexus-pty.service": "redimo-nexus-pty@.service",
             "redimo-nexus-pty-control.service": "redimo-nexus-pty-control@.service",
             "redimo-nexus-pty-control.socket": "redimo-nexus-pty-control@.socket"}
MARK = "operator-8bb-v4z7-v1"
COCKPIT = "redimo-nexus-cockpit"
JOURNAL = "upgrade-pending.json"
RECEIPT = "upgrade-8bb-v4z7.json"


def insist(ok, message):
    if not ok:
        raise RuntimeError(message)


def trusted_dir(path):
    for item in [*reversed(path.parents), path]:
        info = item.lstat()
        insist(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
               "unsafe directory " + str(item))


def load_gate():
    # The companion has no configurable execution path or root-program argument.
    target = BASE / "releases" / B2 / "nexus_upgrade.py"
    trusted_dir(target.parent)
    info = target.lstat()
    insist(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
           "unsafe prerequisite module")
    source = target.read_bytes()
    insist(hashlib.sha256(source).hexdigest() == GATE, "unrecognized prerequisite module")
    module = types.ModuleType("nexus_upgrade")
    exec(compile(source, str(target), "exec"), module.__dict__)
    return module


def pair(g, old, target, files):
    insist(target == Z7, "unsupported target manifest")
    new = g.parse_sums(files["SHA256SUMS"])
    insist(set(g.system_changes(old, new)) == set(TEMPLATES)
           and not set(TEMPLATES).intersection(old), "unexpected system delta")
    insist(all(old.get(n) == new.get(n) for n in set(old) | set(new)
               if n.endswith(".sql") or n == g.UNITS), "unexpected schema delta")


def archive_contents(g, archive):
    insist(archive is not None, "provide the released Z7 archive")
    pin = "68e7355854394ea22372f1f4754598ba23a01fcbd7dc75872910cd39a6bae470"
    fd = os.open(archive, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as source, tempfile.TemporaryDirectory() as tmp:
        info = os.fstat(source.fileno())
        insist(stat.S_ISREG(info.st_mode) and info.st_size <= g.CAP, "invalid archive")
        data = source.read(g.CAP + 1)
        insist(len(data) <= g.CAP and hashlib.sha256(data).hexdigest() == pin, "unapproved release ZIP")
        copied = Path(tmp) / "release.zip"
        copied.write_bytes(data)
        return g.read_archive(copied)


def save(g, path, value):
    g.atomic(path, json.dumps(value, sort_keys=True).encode("ascii"))


class Platform:
    def __init__(self, g, node, uid):
        self.g, self.n, self.uid = g, node, uid
        self.sock = "redimo-nexus-pty-control@%d.socket" % uid
        self.resources = {HELPER: Path("/usr/lib/redimo-nexus") / HELPER}
        self.resources.update({name: UNITS / dest for name, dest in TEMPLATES.items()})

    def prop(self, unit, name):
        return self.n.systemctl("show", "-p", name, "--value", unit)[1].strip()

    def inactive(self, unit):
        return self.prop(unit, "ActiveState") == "inactive"

    def baseline(self, rev):
        trusted_dir(UNITS)
        parent = self.resources[HELPER].parent
        trusted_dir(parent if os.path.lexists(parent) else parent.parent)
        for name in (COCKPIT + ".socket", COCKPIT + ".service", COCKPIT + "-prepare.service"):
            path = UNITS / name
            self.g.secure(path, stat.S_ISREG)
            insist(self.prop(name, "FragmentPath") == str(path) and not self.prop(name, "DropInPaths")
                   and path.read_bytes() == (self.n.base / "releases" / rev / name).read_bytes(),
                   "unrecognized Cockpit unit: " + name)
        insist((UNITS / "cockpit.socket").is_symlink() and os.readlink(UNITS / "cockpit.socket") == "/dev/null",
               "standard Cockpit socket must remain masked")
        self.g.secure(Path("/usr/bin/tmux"), stat.S_ISREG)
        insist(subprocess.check_output(["/usr/bin/dpkg-query", "-W", "-f=${db:Status-Status}", "tmux"],
                                       text=True) == "installed", "install official Ubuntu tmux before this operation")

    def fresh(self, retained, files):
        for name, path in self.resources.items():
            if retained and name == "redimo-nexus-pty.service":
                self.g.secure(path, stat.S_ISREG)
                insist(path.read_bytes() == files[name], "retained template differs from approved release")
            else:
                insist(not os.path.lexists(path), "preexisting artifact requires explicit review: " + str(path))
        for template in TEMPLATES.values():
            name = template.replace("@.", "@%d." % self.uid)
            for local in (UNITS / (template + ".d"), UNITS / name, UNITS / (name + ".d")):
                insist(not os.path.lexists(local), "local terminal override requires review: " + str(local))
            if retained and template == "redimo-nexus-pty@.service":
                insist(self.prop(name, "FragmentPath") == str(UNITS / template) and
                       not self.prop(name, "DropInPaths"), "retained personal unit differs")
            else:
                insist(self.prop(name, "LoadState") == "not-found" and not self.prop(name, "DropInPaths"),
                       "preexisting systemd unit or override: " + name)
        insist(self.prop(COCKPIT + ".socket", "ActiveState") == "active"
               and self.inactive(COCKPIT + ".service"), "drain existing Cockpit sessions first")
        if not retained:
            insist(not os.path.lexists(Path("/run/redimo-nexus-pty") / str(self.uid)),
                   "unknown personal tmux service")
        for path in (Path("/run/redimo-nexus-pty-control") / ("%d.sock" % self.uid),
                     UNITS / "sockets.target.wants" / self.sock):
            insist(not os.path.lexists(path), "preexisting terminal state requires review")

    def hold(self):
        # Socket stop does not stop the Cockpit service. An in-flight session makes the operation wait.
        insist(self.inactive(COCKPIT + ".service"), "drain current Cockpit transports first")
        self.n.systemctl("stop", COCKPIT + ".socket")
        insist(self.inactive(COCKPIT + ".service"),
               "Cockpit still has a running service; drain before restarting Nexus")

    def release(self):
        self.n.systemctl("start", COCKPIT + ".socket")

    def install(self, slot, retained):
        parent = self.resources[HELPER].parent
        parent.mkdir(mode=0o755, exist_ok=True)
        trusted_dir(parent)
        for name, dest in self.resources.items():
            if retained and name == "redimo-nexus-pty.service":
                self.g.secure(dest, stat.S_ISREG)
                insist(dest.read_bytes() == (slot / name).read_bytes(), "changed retained template")
                continue
            insist(not os.path.lexists(dest), "installation collision")
            self.g.atomic(dest, (slot / name).read_bytes())
            dest.chmod(0o644)
            with dest.open("rb") as stream:
                os.fsync(stream.fileno())
        self.n.systemctl("daemon-reload")
        for template in TEMPLATES.values():
            name = template.replace("@.", "@%d." % self.uid)
            insist(self.prop(name, "FragmentPath") == str(UNITS / template) and not self.prop(name, "DropInPaths"),
                   "unexpected effective terminal unit: " + name)
        self.n.systemctl("enable", "--now", self.sock)
        endpoint = Path("/run/redimo-nexus-pty-control") / ("%d.sock" % self.uid)
        console = pwd.getpwnam("nexus-console")
        info = endpoint.lstat()
        insist(stat.S_ISSOCK(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o660 and
               info.st_uid == console.pw_uid and info.st_gid == console.pw_gid, "wrong control socket owner or mode")

        # Readiness is an actual authenticated local control response, checked without emitting its data.
        program = ("import json,socket,struct,sys; s=socket.socket(socket.AF_UNIX); s.settimeout(8); "
                   "s.connect('/run/redimo-nexus-pty-control/%s.sock'%sys.argv[1]); "
                   "assert struct.unpack('3i',s.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1]==0; "
                   "s.sendall(b'{\"op\":\"enumerate\"}\\n'); raw=s.makefile('rb').readline(4097); "
                   "assert len(raw)<=4096 and raw.endswith(b'\\n'); r=json.loads(raw); "
                   "assert r.get('ok') is True and isinstance(r.get('windows'),list)")
        subprocess.run(["/usr/sbin/runuser", "-u", "nexus-console", "--", "/usr/bin/python3", "-IB",
                        "-c", program, str(self.uid)], check=True, timeout=15, capture_output=True)

    def withdraw(self, slot):
        # No PID, signal, stop, restart, or kill-server is ever directed at a personal tmux service.
        parent = self.resources[HELPER].parent
        trusted_dir(parent if os.path.lexists(parent) else parent.parent)
        trusted_dir(UNITS)
        for name, path in self.resources.items():
            if os.path.lexists(path):
                self.g.secure(path, stat.S_ISREG)
                insist(path.read_bytes() == (slot / name).read_bytes(), "changed OS artifact: " + name)
        control = "redimo-nexus-pty-control@%d.service" % self.uid
        if self.prop(self.sock, "LoadState") != "not-found":
            self.n.systemctl("disable", "--now", self.sock)
            insist(self.inactive(self.sock) and not os.path.lexists(UNITS / "sockets.target.wants" / self.sock),
                   "terminal control socket still enabled or active")
        if self.prop(control, "LoadState") != "not-found":
            self.n.systemctl("stop", control)
        survivor = "redimo-nexus-pty@%d.service" % self.uid
        retained = not self.inactive(survivor)
        for name, dest in self.resources.items():
            if retained and name == "redimo-nexus-pty.service":
                continue
            if dest.exists():
                dest.unlink()
                self.g.sync_dir(dest.parent)
        self.n.systemctl("daemon-reload")
        return retained


def workflow(g, n, oslayer, mode, approve, archive, report):
    journal, receipt = n.state / JOURNAL, n.state / RECEIPT
    current = n.current()
    active = g.check_release(n.base / "releases" / current, current)
    slot = n.base / "releases" / Z7
    if mode in ("plan", "apply"):
        insist(current == B2 and approve == Z7 and not journal.exists(), "unexpected starting state")
        insist((n.state / "revision").read_text().strip() == current, "release state mismatch")
        files, target = archive_contents(g, archive)
        pair(g, active, target, files)
        oslayer.baseline(B2)
        retained = False
        if receipt.exists():
            g.secure(receipt, stat.S_ISREG)
            prior = json.loads(receipt.read_bytes())
            insist(prior in ({"running": B2, "retained_personal_service": True, "uid": oslayer.uid},
                             {"running": B2, "retained_personal_service": False, "uid": oslayer.uid}),
                   "unrecognized prior receipt")
            retained = prior["retained_personal_service"]
        oslayer.fresh(retained, files)
        n.health(B2, [g.MAIN])
        if mode == "plan":
            return "planned"
        n.stage(files, Z7)
        # Mark prev with a non-manifest sentinel: an older generic recover cannot consume this private journal.
        pending = {"prev": MARK, "source": B2, "new": Z7, "uid": oslayer.uid, "phase": "before_hold", "prior_retained": retained}
        save(g, journal, pending)
        try:
            oslayer.hold()
            pending["phase"] = "installing"
            save(g, journal, pending)
            oslayer.install(slot, retained)
            g.switch_and_verify(n, report, Z7, [g.MAIN])
            oslayer.release()
            g.atomic(n.state / "revision", (Z7 + "\n").encode())
            save(g, receipt, {"source": B2, "target": Z7, "uid": oslayer.uid})
            pending["phase"] = "committed"
            save(g, journal, pending)
            journal.unlink()
            g.sync_dir(n.state)
            return "ok"
        except Exception:
            if journal.exists():
                workflow(g, n, oslayer, "recover", B2, None, report)
            raise
    insist(approve == B2 and current in (B2, Z7), "unexpected recovery approval")
    if mode == "rollback":
        insist(current == Z7 and not journal.exists() and
               json.loads(receipt.read_bytes()) == {"source": B2, "target": Z7, "uid": oslayer.uid},
               "no matching successful application")
        g.secure(receipt, stat.S_ISREG)
        oslayer.baseline(Z7)
        insist(oslayer.inactive(COCKPIT + ".service"), "drain current Cockpit transports first")
        save(g, journal, {"prev": MARK, "source": B2, "new": Z7, "uid": oslayer.uid, "phase": "rollback"})
    g.secure(journal, stat.S_ISREG)
    pending = json.loads(journal.read_bytes())
    insist(pending["prev"] == MARK and pending["source"] == B2 and pending["new"] == Z7
           and pending["uid"] == oslayer.uid, "foreign journal")
    g.check_release(n.base / "releases" / B2, B2)
    g.check_release(slot, Z7)
    if pending["phase"] == "committed":
        insist(current == Z7 and (n.state / "revision").read_text().strip() == Z7 and
               json.loads(receipt.read_bytes()) == {"source": B2, "target": Z7, "uid": oslayer.uid},
               "inconsistent committed journal")
        n.health(Z7, [g.MAIN])
        journal.unlink()
        g.sync_dir(n.state)
        return "ok"
    insist(pending["phase"] in ("before_hold", "installing", "rollback"), "unknown journal phase")
    oslayer.baseline(current)
    retained = pending.get("prior_retained", False)
    if pending["phase"] != "before_hold":
        oslayer.hold()
        retained = oslayer.withdraw(slot)
        if current == Z7:
            g.switch_and_verify(n, report, B2, [g.MAIN])
        else:
            try:
                report.doc["health"] = n.health(B2, [g.MAIN])
            except g.Failed:
                g.switch_and_verify(n, report, B2, [g.MAIN])
    oslayer.release()
    g.atomic(n.state / "revision", (B2 + "\n").encode())
    save(g, receipt, {"running": B2, "retained_personal_service": retained, "uid": oslayer.uid})
    journal.unlink()
    g.sync_dir(n.state)
    return "returned_to_b2"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("plan", "apply", "recover", "rollback"))
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--approve-manifest", required=True)
    args = parser.parse_args()
    insist(os.geteuid() == 0, "root operator required")
    os.umask(0o022)
    g = load_gate()
    n = g.Node(types.SimpleNamespace(base=BASE, state=STATE, systemctl="/usr/bin/systemctl",
            port=18745, lock="/run/lock/redimo-nexus-setup.lock", health_seconds=30,
            socket="/run/mysqld/mysqld.sock", db_unit="mariadb.service", backups="/var/backups/redimo-nexus"))
    for directory in (BASE, BASE / "releases", STATE):
        trusted_dir(directory)
    with g.locked(n.lock):
        owner = STATE / "owner"
        g.secure(owner, stat.S_ISREG)
        name = owner.read_text().strip()
        insist(re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", name), "invalid enrolled owner")
        uid = pwd.getpwnam(name).pw_uid
        insist(uid >= 1000 and uid != pwd.getpwnam("nexus-console").pw_uid, "invalid personal owner")
        insist(not os.environ.get("SUDO_USER") or os.environ["SUDO_USER"] in ("root",name),
               "requires the original owner or authorized root operator")
        report = g.Report(args.mode)
        result = workflow(g, n, Platform(g, n, uid), args.mode, args.approve_manifest, args.archive, report)
        print(result)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        sys.exit("B2/Z7 stopped: " + str(exc))
