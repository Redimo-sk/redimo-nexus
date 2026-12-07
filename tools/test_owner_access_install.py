#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Check the owner's unattended access step with the real sudo and visudo of Ubuntu.

Root in a disposable test container only; /etc is covered by a private overlay, so nothing outlives the run.
  QA_DISPOSABLE_CONTAINER=1 python3 -B tools/test_owner_access_install.py
"""
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FOUNDATION = ROOT / "foundation"
SCRIPT = FOUNDATION / "install-owner-access.sh"
RULE = Path("/etc/sudoers.d/90-redimo-nexus-vlastnik")
SETTINGS = Path("/etc/claude-code/managed-settings.json")
OWNER = "nxowner"
GRANT = OWNER + " ALL=(ALL:ALL) NOPASSWD: ALL\n"
EXPECTED = (b'{\n  "permissions": {\n    "defaultMode": "bypassPermissions"\n  },\n'
            b'  "skipDangerousModePermissionPrompt": true\n}\n')


def run(*args):
    return subprocess.run([str(a) for a in args], capture_output=True, text=True)


def install(owner=OWNER):
    return run("bash", SCRIPT, owner)


def as_user(user, *args):
    return run("runuser", "-u", user, "--", *args)


def leftovers():
    return sorted(str(p) for d in (RULE.parent, SETTINGS.parent) if d.is_dir() and not d.is_symlink()
                  for p in d.iterdir() if p.name.startswith("."))


def reset():
    RULE.unlink(missing_ok=True)
    d = SETTINGS.parent
    if d.is_symlink():
        d.unlink()
    elif d.is_dir():
        for p in d.iterdir():
            p.unlink()
        d.rmdir()


def put(path, text, mode):
    path.parent.mkdir(mode=0o755, exist_ok=True)
    path.write_text(text)
    path.chmod(mode)


def shape(path):
    info = path.lstat()
    return stat.S_ISREG(info.st_mode), stat.S_IMODE(info.st_mode), info.st_uid, info.st_gid


def identity(path):
    info = path.lstat()
    return info.st_ino, info.st_mtime_ns, path.read_bytes()


def body(tmp):
    subprocess.run(["useradd", "--no-create-home", "--shell", "/bin/bash", OWNER], check=True)
    assert as_user(OWNER, "sudo", "-n", "true").returncode != 0, "the fixture owner already has sudo"

    reset()
    done = install()
    assert done.returncode == 0, done.stderr
    assert shape(RULE) == (True, 0o440, 0, 0)
    assert [line for line in RULE.read_text().splitlines(keepends=True) if not line.startswith("# ")] == [GRANT]
    assert run("/usr/sbin/visudo", "-c").returncode == 0
    who = as_user(OWNER, "sudo", "-n", "id", "-u")
    assert who.returncode == 0 and who.stdout.strip() == "0", who.stderr
    assert as_user("nobody", "sudo", "-n", "true").returncode != 0
    assert shape(SETTINGS) == (True, 0o644, 0, 0) and SETTINGS.read_bytes() == EXPECTED
    assert json.loads(EXPECTED) == {"permissions": {"defaultMode": "bypassPermissions"},
                                    "skipDangerousModePermissionPrompt": True}
    folder = SETTINGS.parent.lstat()
    assert stat.S_ISDIR(folder.st_mode) and stat.S_IMODE(folder.st_mode) == 0o755 and folder.st_uid == 0
    assert leftovers() == [] and all(word in done.stdout for word in (OWNER, str(RULE), str(SETTINGS)))
    print("PASS clean server: the owner alone gets sudo without a password; rule 0440 and settings 0644, root")

    before = identity(RULE), identity(SETTINGS)
    assert install().returncode == 0 and (identity(RULE), identity(SETTINGS)) == before
    reset()
    put(RULE, "# An earlier note of the administrator\n" + GRANT, 0o440)
    kept = identity(RULE)
    assert install().returncode == 0 and identity(RULE) == kept and SETTINGS.read_bytes() == EXPECTED
    print("PASS a repeated run and an existing rule with the same single grant change no file")

    for text, mode in ((OWNER + " ALL=(ALL) ALL\n", 0o440), (GRANT + "#include /etc/other\n", 0o440),
                       (GRANT + "#includedir /etc/other.d\n", 0o440), (GRANT + GRANT, 0o440),
                       (GRANT + "other ALL=(ALL) NOPASSWD: ALL\n", 0o440), ("# " + GRANT, 0o440),
                       ("# A note that continues \\\n" + GRANT, 0o440), (GRANT, 0o644)):
        reset()
        put(RULE, text, mode)
        kept = identity(RULE)
        refused = install()
        assert refused.returncode == 1 and identity(RULE) == kept, (text, refused.stderr)
        assert not SETTINGS.parent.exists() and leftovers() == []
    reset()
    elsewhere = tmp / "rule"
    put(elsewhere, GRANT, 0o440)
    RULE.symlink_to(elsewhere)
    assert install().returncode == 1 and RULE.is_symlink() and not SETTINGS.parent.exists()
    print("PASS a different, wider, linked or wrongly protected existing rule is refused untouched")

    shim = tmp / "visudo"
    for script, why in (("#!/bin/sh\nexit 1\n", "the new rule"),
                        ('#!/bin/sh\n[ "$1" = -cf ] && exit 0\nexit 1\n', "the whole sudo setup")):
        reset()
        shim.write_text(script)
        shim.chmod(0o755)
        subprocess.run(["mount", "--bind", str(shim), "/usr/sbin/visudo"], check=True)
        try:
            refused = install()
        finally:
            subprocess.run(["umount", "/usr/sbin/visudo"], check=True)
        assert refused.returncode == 1 and not RULE.exists() and leftovers() == [], why
        assert not SETTINGS.parent.exists(), why
        assert as_user(OWNER, "sudo", "-n", "true").returncode != 0, why
    print("PASS a rule that visudo rejects is never active and leaves no file behind")

    for prepare in ("different", "linked file", "linked folder", "open folder"):
        reset()
        if prepare == "different":
            put(SETTINGS, '{"permissions": {"defaultMode": "default"}}\n', 0o644)
        elif prepare == "linked file":
            put(tmp / "settings", EXPECTED.decode(), 0o644)
            SETTINGS.parent.mkdir(mode=0o755)
            SETTINGS.symlink_to(tmp / "settings")
        elif prepare == "linked folder":
            (tmp / "folder").mkdir(exist_ok=True)
            SETTINGS.parent.symlink_to(tmp / "folder")
        else:
            SETTINGS.parent.mkdir()
            SETTINGS.parent.chmod(0o777)
        kept = identity(SETTINGS) if prepare == "different" else None
        refused = install()
        assert refused.returncode == 1 and not RULE.exists() and leftovers() == [], (prepare, refused.stderr)
        assert kept is None or identity(SETTINGS) == kept
        if prepare == "open folder":
            SETTINGS.parent.chmod(0o755)
    reset()
    put(SETTINGS, EXPECTED.decode(), 0o644)
    kept = identity(SETTINGS)
    assert install().returncode == 0 and identity(SETTINGS) == kept and RULE.exists()
    print("PASS different or linked Claude Code settings stop the step before any write; identical ones stay")

    for name in ("root", "daemon", "missing-account", "ALL", "Nxowner", "nx owner", ""):
        reset()
        refused = install(name)
        assert refused.returncode == 2 and not RULE.exists() and not SETTINGS.parent.exists(), name
    assert run("bash", SCRIPT).returncode == 2 and run("bash", SCRIPT, OWNER, OWNER).returncode == 2
    print("PASS only one existing personal account is accepted as the owner")

    setup = (FOUNDATION / "setup-ubuntu.sh").read_text().splitlines()
    steps = [i for i, line in enumerate(setup) if "install-owner-access.sh" in line]
    assert len(steps) == 1 and setup[steps[0]] == 'if [[ $owner_access = 1 ]]; then bash "$target/install-owner-access.sh" "$owner"; fi'
    assert setup.count("owner_access=0") == 1 and setup.count("        --with-owner-access) owner_access=1 ;;") == 1
    guard = next(i for i, line in enumerate(setup) if line.startswith("[[ $EUID = 0 && -n $owner"))
    vault = setup.index('bash "$target/install-vault.sh"')
    assert guard < steps[0] < vault
    names = (ROOT / "tools/public-foundation-files.txt").read_text().split()
    sums = (FOUNDATION / "SHA256SUMS").read_text()
    assert SCRIPT.name in names and "  " + SCRIPT.name + "\n" in sums
    print("PASS setup-ubuntu.sh runs the packaged step only with --with-owner-access, once, for the validated owner, before any provider")
    print("RESULT PASS")


def inside():
    assert os.geteuid() == 0 and os.environ.get("QA_DISPOSABLE_CONTAINER") == "1"
    assert os.stat("/proc/self/ns/mnt").st_ino != os.stat("/proc/1/ns/mnt").st_ino
    subprocess.run(["mount", "--make-rprivate", "/"], check=True)
    tmp = Path(tempfile.mkdtemp())
    subprocess.run(["mount", "-t", "tmpfs", "-o", "mode=0755", "none", str(tmp)], check=True)
    for name in ("upper", "work", "data"):
        (tmp / name).mkdir()
    subprocess.run(["mount", "-t", "overlay", "overlay", "-o",
                    "lowerdir=/etc,upperdir=%s,workdir=%s" % (tmp / "upper", tmp / "work"), "/etc"], check=True)
    try:
        body(tmp / "data")
    finally:
        subprocess.run(["umount", "-l", "/etc"])
        subprocess.run(["umount", "-l", str(tmp)])
        tmp.rmdir()


if __name__ == "__main__":
    if sys.argv[1:] == ["--inside"]:
        inside()
    else:
        assert os.environ.get("QA_DISPOSABLE_CONTAINER") == "1", "run in a disposable test container only"
        sys.exit(subprocess.run(["unshare", "--mount", "--net", "--fork", sys.executable, "-B",
                                 __file__, "--inside"]).returncode)