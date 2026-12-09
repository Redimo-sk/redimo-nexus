# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Persistent private Claude profiles (er 121). Synthetic application only: no vendor binary, network or sign-in.

a) a link at any level, b) another owner, c) group or other permissions, d) the file system type,
e) a marker in config/ is never opened, changed or shown, f) G6 after a restart, g) no inherited
API or cloud variable, h) static use of the config/ path.
"""
import io
import json
import os
from pathlib import Path
import pty
import re
import select
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from unittest.mock import patch

FOUNDATION = Path(__file__).resolve().parents[1] / "foundation"
sys.path.insert(0, str(FOUNDATION))
import claude_manager as manager
import claude_manager_scope as bridge
import claude_native

POLLUTED = dict(ANTHROPIC_API_KEY="synthetic-env-marker", ANTHROPIC_AUTH_TOKEN="synthetic-env-marker",
                ANTHROPIC_BASE_URL="https://synthetic-env-marker.example.org", CLAUDE_CODE_USE_BEDROCK="1",
                CLAUDE_CODE_USE_VERTEX="1", HOME="/nonexistent/synthetic-env-marker",
                XDG_STATE_HOME="/nonexistent/synthetic-env-marker", XDG_RUNTIME_DIR="/nonexistent/synthetic-env-marker")
FORBIDDEN = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK",
             "CLAUDE_CODE_USE_VERTEX")
ACCEPTED = ("ext2/ext3", "xfs", "btrfs", "zfs")
REFUSED = ("tmpfs", "ramfs", "nfs", "nfs4", "cifs", "smb2", "smbfs", "fuseblk", "fuse.sshfs", "fuse", "9p", "ceph",
           "overlay", "overlayfs", "squashfs", "vfat", "", None)
STUB = r'''#!/usr/bin/python3
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
args = sys.argv[1:]
if args[:2] == ["auth", "status"]:
    print(json.dumps({"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty",
                      "email": "owner@example.org", "subscriptionType": "max",
                      "loginExpiresAt": "2999-01-01T00:00:00.000Z"}))
    sys.exit(0)
with open(os.path.join(here, "launch.json"), "w") as out:
    json.dump({"argv": args, "env": dict(os.environ), "cwd": os.getcwd()}, out)
'''
BOOT = ("import sys;from pathlib import Path;sys.path.insert(0,sys.argv[1]);import claude_native,claude_manager;"
        "claude_native.BINARY=Path(sys.argv[2]);claude_native.installed=lambda:True;"
        "claude_manager._home=lambda:Path(sys.argv[3]);claude_manager._filesystem=lambda path:'ext2/ext3';"
        "claude_manager.BOOT_ID=Path(sys.argv[3]).parent/'boot_id';"
        "claude_manager.REPORTS=Path(sys.argv[4]);sys.exit(claude_manager.main(sys.argv[5:]))")


def terminal(command, env, cwd=None):
    """Run in a new pseudo terminal, as from the owner's shell; return the exit code and all output."""
    master, slave = pty.openpty()
    process = subprocess.Popen(command, env=env, cwd=cwd, stdin=slave, stdout=slave, stderr=slave,
                               start_new_session=True)
    os.close(slave)
    output = bytearray()
    try:
        until = time.monotonic() + 30
        while time.monotonic() < until:
            if select.select([master], [], [], 0.2)[0]:
                try:
                    block = os.read(master, 4096)
                except OSError:
                    block = b""
                if not block:
                    break
                output.extend(block)
            elif process.poll() is not None:
                break
        return process.wait(timeout=10), bytes(output)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        os.close(master)


class Base(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.app = self.base / "app"
        self.app.mkdir()
        self.binary = self.app / "claude"
        self.binary.write_text(STUB)
        self.binary.chmod(0o755)
        self.home = self.base / "home"
        self.home.mkdir()
        self.home.chmod(0o755)
        self.boot = self.base / "boot_id"
        self.boot.write_text(str(uuid.uuid4()) + "\n")
        self.state = self.home / ".local" / "state" / "redimo-nexus"
        self.profile = self.state / "nexus-claude-manager"
        self.reports = self.base / "reports"
        self.reports.mkdir()
        self.reports.chmod(0o770)
        for change in (patch.object(claude_native, "BINARY", self.binary),
                       patch.object(claude_native, "installed", return_value=True),
                       patch.object(manager, "_home", return_value=self.home),
                       patch.object(manager, "BOOT_ID", self.boot),
                       patch.object(manager, "REPORTS", self.reports),
                       patch.object(manager, "_filesystem", return_value="ext2/ext3")):
            change.start()
            self.addCleanup(change.stop)

    def levels(self):
        return [self.home, self.home / ".local", self.home / ".local" / "state", self.state, self.profile,
                self.profile / "config", self.profile / "work", self.profile / "tmp"]

    def refused(self):
        with self.assertRaises(manager.ProfileError) as caught:
            manager.Profile().prepare()
        self.assertFalse(manager.Profile().usable())
        return str(caught.exception)

    # A copy of the personal launcher with a synthetic vendor binary, account database and file system type.
    def personal(self, filesystem="ext2/ext3", extra=None):
        package = self.base / "package"
        if not package.exists():
            package.mkdir()
            script = (FOUNDATION / "claude-personal.sh").read_text()
            self.assertEqual(script.count("/opt/redimo-nexus-claude/claude"), 1)
            (package / "claude-personal.sh").write_text(script.replace("/opt/redimo-nexus-claude/claude", str(self.binary)))
            (package / "claude_native.py").write_text("def installed():\n    return True\n")
            fake = self.base / "bin"
            fake.mkdir()
            (fake / "getent").write_text('#!/bin/bash\n[[ $1 == passwd && $2 == "$EUID" ]] || exit 2\n'
                                         'echo "owner:x:$EUID:$EUID::%s:/bin/bash"\n' % self.home)
            (fake / "stat").write_text('#!/bin/bash\nif [[ $1 == -f ]]; then\n'
                                       '  if [[ -n ${SYNTHETIC_CONFIG_FS:-} && ${!#} == */config ]]; then echo "$SYNTHETIC_CONFIG_FS"\n'
                                       '  else echo "$SYNTHETIC_FS"; fi; exit 0\nfi\n'
                                       'exec /usr/bin/stat "$@"\n')
            for name in ("getent", "stat"):
                (fake / name).chmod(0o755)
        env = dict(os.environ, PATH=f"{self.base / 'bin'}:/usr/bin:/bin", TERM="xterm-256color",
                   SYNTHETIC_FS=filesystem, **POLLUTED, **(extra or {}))
        return terminal(["bash", str(package / "claude-personal.sh")], env, cwd=self.base)

    def manager_launch(self, *arguments):
        env = dict(os.environ, TERM="xterm-256color", **POLLUTED)
        return terminal([sys.executable, "-IB", "-c", BOOT, str(FOUNDATION), str(self.binary), str(self.home),
                         str(self.reports), *arguments], env)


class Location(Base):
    def test_profiles_live_in_the_account_home_and_stay_apart(self):
        profile = manager.Profile().prepare()
        self.assertEqual(profile.root, self.profile)
        for part in ("config", "work", "tmp"):
            self.assertEqual(getattr(profile, part), self.profile / part)
        self.assertEqual(profile.state, self.profile / "thread.json")
        for part in self.levels()[3:]:
            self.assertEqual(stat.S_IMODE(part.lstat().st_mode), 0o700, part)
        code, output = self.personal()
        self.assertEqual(code, 0, output)
        personal = self.state / "claude-personal"
        self.assertEqual(sorted(path.name for path in personal.iterdir()), ["config", "tmp", "work"])
        self.assertNotEqual(personal, self.profile)
        # HOME and XDG_* of the caller are ignored by both.
        self.assertFalse(Path("/nonexistent/synthetic-env-marker").exists())

    def test_a_link_at_every_level_is_refused(self):
        manager.Profile().prepare()
        for level in self.levels():
            with self.subTest(level=str(level.relative_to(self.base))):
                moved = level.with_name(level.name + ".real")
                level.rename(moved)
                level.symlink_to(moved)
                try:
                    self.refused()
                    if level in self.levels()[:4]:
                        # The shared upper levels are refused by the personal launcher as well.
                        code, output = self.personal()
                        self.assertEqual(code, 1, output)
                finally:
                    level.unlink()
                    moved.rename(level)
        manager.Profile().prepare()
        # The personal launcher, level by level for its own profile.
        self.assertEqual(self.personal()[0], 0)
        personal = self.state / "claude-personal"
        for level in [self.home / ".local", self.home / ".local" / "state", self.state, personal,
                      personal / "config", personal / "work", personal / "tmp"]:
            with self.subTest(personal=str(level.relative_to(self.base))):
                moved = level.with_name(level.name + ".real")
                level.rename(moved)
                level.symlink_to(moved)
                (self.app / "launch.json").unlink(missing_ok=True)
                try:
                    code, output = self.personal()
                    self.assertEqual(code, 1, output)
                    self.assertIn(b"unexpected owner, type or mode", output)
                    self.assertFalse((self.app / "launch.json").exists())
                finally:
                    level.unlink()
                    moved.rename(level)

    def test_another_owner_is_refused(self):
        manager.Profile().prepare()
        with patch.object(manager.os, "getuid", return_value=os.getuid() + 1):
            self.assertIn("unexpected owner", self.refused())
        manager.Profile().prepare()
        # The shell launcher compares the owner with its own EUID: another account sees a foreign owner.
        fake = self.base / "bin"
        self.personal()
        (fake / "stat").write_text('#!/bin/bash\nif [[ $1 == -f ]]; then echo "$SYNTHETIC_FS"; exit 0; fi\n'
                                   'if [[ $2 == %u:%a ]]; then out=$(/usr/bin/stat "$@") || exit 1; '
                                   'echo "$((${out%%:*}+1)):${out#*:}"; exit 0; fi\nexec /usr/bin/stat "$@"\n')
        (self.app / "launch.json").unlink()
        code, output = self.personal()
        self.assertEqual(code, 1, output)
        self.assertIn(b"unexpected owner, type or mode", output)
        self.assertFalse((self.app / "launch.json").exists())

    def test_group_or_other_permissions_are_refused(self):
        manager.Profile().prepare()
        for level in self.levels():
            private = level not in self.levels()[:3]
            for mode in ((0o740, 0o710, 0o704, 0o701, 0o770) if private else (0o775, 0o757, 0o777)):
                with self.subTest(level=str(level.relative_to(self.base)), mode=oct(mode)):
                    original = stat.S_IMODE(level.lstat().st_mode)
                    level.chmod(mode)
                    try:
                        self.refused()
                    finally:
                        level.chmod(original)
        # Read and search for others on the home and its parents are allowed (0o022 rule).
        for level in self.levels()[:3]:
            level.chmod(0o755)
        manager.Profile().prepare()
        self.assertEqual(self.personal()[0], 0)
        personal = self.state / "claude-personal"
        for level in (self.home, self.home / ".local", self.state, personal, personal / "config", personal / "tmp"):
            with self.subTest(personal=str(level.relative_to(self.base))):
                original = stat.S_IMODE(level.lstat().st_mode)
                level.chmod(0o775 if level in (self.home, self.home / ".local") else 0o750)
                try:
                    self.assertEqual(self.personal()[0], 1)
                finally:
                    level.chmod(original)

    def test_only_persistent_local_file_systems_are_accepted(self):
        for kind in ACCEPTED:
            with self.subTest(kind=kind), patch.object(manager, "_filesystem", return_value=kind):
                manager.Profile().prepare()
                self.assertTrue(manager.Profile().usable())
        for kind in REFUSED:
            with self.subTest(kind=kind), patch.object(manager, "_filesystem", return_value=kind):
                self.assertIn("persistent local disk", self.refused())
        # A change of the file system below an existing profile is seen as well.
        with patch.object(manager, "_filesystem", side_effect=lambda path: "tmpfs" if path == self.profile else "xfs"):
            self.refused()
        for kind in ACCEPTED:
            with self.subTest(personal=kind):
                code, output = self.personal(kind)
                self.assertEqual(code, 0, output)
        for kind in ("tmpfs", "ramfs", "nfs", "fuseblk", "cifs", "overlay", ""):
            with self.subTest(personal=kind):
                (self.app / "launch.json").unlink(missing_ok=True)
                code, output = self.personal(kind)
                self.assertEqual(code, 1, output)
                self.assertIn(b"persistent local disk", output)
                self.assertFalse((self.app / "launch.json").exists())

    def test_k3_finding2_a_separately_mounted_config_must_be_on_a_persistent_disk(self):
        """KOP K3 nález 2: the file system of CLAUDE_CONFIG_DIR itself is checked (both launchers)."""
        manager.Profile().prepare()
        for kind in ("tmpfs", "nfs", "fuse.sshfs", "cifs"):
            for part in ("config", "work", "tmp"):
                with self.subTest(kind=kind, part=part), patch.object(
                        manager, "_filesystem", side_effect=lambda path, part=part, kind=kind:
                        kind if path == self.profile / part else "ext2/ext3"):
                    self.assertIn("persistent local disk", self.refused())
        self.assertEqual(self.personal()[0], 0)
        for kind in ("tmpfs", "nfs", "fuseblk"):
            with self.subTest(personal=kind):
                (self.app / "launch.json").unlink(missing_ok=True)
                code, output = self.personal(extra={"SYNTHETIC_CONFIG_FS": kind})
                self.assertEqual(code, 1, output)
                self.assertIn(b"persistent local disk", output)
                self.assertFalse((self.app / "launch.json").exists())

    def test_root_is_refused(self):
        with patch.object(manager.os, "geteuid", return_value=0):
            self.assertIn("non-root", self.refused())


class Marker(Base):
    def test_sign_in_marker_is_never_opened_changed_or_shown(self):
        content = "SYNTHETIC-SIGN-IN-MARKER-" + uuid.uuid4().hex
        profiles = [manager.Profile().prepare().config]
        self.assertEqual(self.personal()[0], 0)
        profiles.append(self.state / "claude-personal" / "config")
        before = {}
        for config in profiles:
            marker = config / ".credentials.json"
            marker.write_text(content)
            marker.chmod(0o000)
            info = marker.lstat()
            before[marker] = (info.st_ino, info.st_size, info.st_mtime_ns, stat.S_IMODE(info.st_mode))
        seen = []
        # A new start of the process (stands in for a restart).
        profile = manager.Profile()
        profile.prepare()
        self.assertTrue(profile.usable())
        measured = manager.measure(profile)
        self.assertEqual(measured["login_state"], "ready")
        self.assertEqual(measured["profile"], "persistent")
        self.assertTrue(manager.write_report(profile, False))
        seen += [json.dumps(measured), json.dumps(manager.read_report(os.getuid())),
                 json.dumps(manager.status(os.getuid())), json.dumps(profile.environment("xterm"))]
        code, output = self.manager_launch()
        self.assertEqual(code, 0, output)
        seen += [output.decode("utf-8", "replace"), (self.app / "launch.json").read_text()]
        code, output = self.personal()
        self.assertEqual(code, 0, output)
        seen += [output.decode("utf-8", "replace"), (self.app / "launch.json").read_text()]
        for path in self.base.rglob("*"):
            if path.is_file() and path not in before and not path.is_symlink():
                seen.append(path.read_bytes().decode("utf-8", "replace"))
        for marker, expected in before.items():
            info = marker.lstat()
            self.assertEqual((info.st_ino, info.st_size, info.st_mtime_ns, stat.S_IMODE(info.st_mode)), expected)
            # Any open by this account would have failed with mode 000 and stopped the work above.
            with self.assertRaises(PermissionError):
                marker.open()
        for text in seen:
            self.assertNotIn(content, text)
            self.assertNotIn("SYNTHETIC-SIGN-IN-MARKER", text)


class Restart(Base):
    def setUp(self):
        super().setUp()
        self.profile_object = manager.Profile().prepare()
        self.pin = "a" * 64
        self.generation = str(uuid.uuid4())
        self.scope = (8, self.generation, 1, str(uuid.uuid4()))

    def reboot(self):
        self.boot.write_text(str(uuid.uuid4()) + "\n")

    def test_g6_restart_with_the_same_account_and_generation_continues_without_the_owner(self):
        profile = self.profile_object
        # Never confirmed: unverified.
        self.assertEqual(manager.binding(profile, self.pin, self.generation), "unverified")
        self.assertTrue(manager._seal(profile, self.pin, self.generation))
        self.assertEqual(manager.binding(profile, self.pin, self.generation), "verified")
        seal = (profile.root / "binding.json")
        self.assertEqual(stat.S_IMODE(seal.lstat().st_mode), 0o600)
        self.assertNotIn(self.pin, seal.read_text())
        for _ in range(2):  # a restart and then an update with another restart
            self.reboot()
            fresh = manager.Profile().prepare()
            self.assertEqual(manager.binding(fresh, self.pin, self.generation), "verified")
            # Live 'auth status' gives the same account, the database scope the same generation:
            # no question, no confirmation call, no new sign-in.
            with patch.object(bridge, "read_scope", return_value=self.scope) as scope, \
                    patch.object(bridge, "confirm_account", side_effect=AssertionError("confirmed")), \
                    patch.object(bridge, "nominated_project", side_effect=AssertionError("offered")), \
                    patch.object(manager, "_sign_in", return_value=(self.pin, None)) as live, \
                    patch("builtins.input", side_effect=AssertionError("asked the owner")), \
                    open(os.devnull, "w") as quiet, patch.object(sys, "stdout", quiet):
                self.assertEqual(manager._authorized_scope(fresh), self.scope)
            live.assert_called_once_with(fresh, binding=True)
            scope.assert_called_once_with(self.pin)
            # The automatic check is recorded with the new boot; account and generation are unchanged.
            record = json.loads(seal.read_text())
            self.assertEqual(record["boot"], self.boot.read_text().strip())
            self.assertEqual(record["generation"], self.generation)
            self.assertEqual(stat.S_IMODE(seal.lstat().st_mode), 0o600)
            self.assertNotIn(self.pin, seal.read_text())

    def test_g6_restart_with_a_mismatch_or_a_failed_check_is_unverified(self):
        profile = self.profile_object
        manager._seal(profile, self.pin, self.generation)
        self.reboot()
        other_scope = (8, str(uuid.uuid4()), 1, str(uuid.uuid4()))
        # Another account or another generation after the restart: unverified, the owner is asked.
        for pin, scope in (("b" * 64, self.scope), (self.pin, other_scope)):
            for answer in ("", "yes", "A", EOFError()):
                with self.subTest(pin=pin[:1], generation=scope[1][:8], answer=answer), \
                        patch.object(bridge, "read_scope", return_value=scope), \
                        patch.object(bridge, "confirm_account", return_value=True) as confirm, \
                        patch("builtins.input", side_effect=[answer]) as asked, \
                        open(os.devnull, "w") as quiet, patch.object(sys, "stdout", quiet):
                    self.assertEqual(manager.binding(profile, pin, scope[1]), "unverified")
                    self.assertIsNone(manager._authorized_scope(profile, pin))
                    asked.assert_called_once()
                    confirm.assert_not_called()
                    self.assertEqual(manager.binding(profile, pin, scope[1]), "unverified")
        # A failed live check ('unknown', 'unverified', signed out) or no database scope: no project.
        for live in (("unknown", None), ("unverified", None), ("idle", None), (None, None)):
            with self.subTest(live=live[0]), patch.object(manager, "_sign_in", return_value=live), \
                    patch.object(bridge, "read_scope", side_effect=AssertionError("scope without a pin")), \
                    patch("builtins.input", side_effect=AssertionError("asked")):
                self.assertIsNone(manager._authorized_scope(profile))
        # A missing boot_id is missing data: unverified even with the same account and generation.
        self.boot.unlink()
        self.assertEqual(manager.binding(profile, self.pin, self.generation), "unverified")
        with patch.object(bridge, "read_scope", return_value=self.scope), \
                patch.object(bridge, "confirm_account", return_value=True) as confirm, \
                patch("builtins.input", side_effect=[""]) as asked, \
                open(os.devnull, "w") as quiet, patch.object(sys, "stdout", quiet):
            self.assertIsNone(manager._authorized_scope(profile, self.pin))
            asked.assert_called_once()
            confirm.assert_not_called()
        self.reboot()
        # The existing confirmation path confirms another generation; then it continues after restarts.
        with patch.object(bridge, "read_scope", return_value=other_scope), \
                patch.object(bridge, "confirm_account", return_value=True) as confirm, \
                patch.object(manager, "_sign_in", return_value=(self.pin, None)), \
                patch("builtins.input", return_value="YES"), \
                open(os.devnull, "w") as quiet, patch.object(sys, "stdout", quiet):
            self.assertEqual(manager._authorized_scope(profile, self.pin), other_scope)
            confirm.assert_called_once_with(other_scope[1], self.pin)
        self.assertEqual(manager.binding(profile, self.pin, other_scope[1]), "verified")
        self.assertEqual(manager.binding(profile, self.pin, self.generation), "unverified")
        # A refused confirmation or another account at the prompt keeps it unverified.
        for observed, accepted in ((self.pin, False), ("b" * 64, True)):
            with self.subTest(observed=observed[:1], accepted=accepted), \
                    patch.object(bridge, "read_scope", return_value=self.scope), \
                    patch.object(bridge, "confirm_account", return_value=accepted), \
                    patch.object(manager, "_sign_in", return_value=(observed, None)), \
                    patch("builtins.input", return_value="YES"), \
                    open(os.devnull, "w") as quiet, patch.object(sys, "stdout", quiet):
                self.assertIsNone(manager._authorized_scope(profile, self.pin))
                self.assertEqual(manager.binding(profile, self.pin, self.generation), "unverified")

    def test_g6_another_generation_or_account_stays_unverified(self):
        profile = self.profile_object
        manager._seal(profile, self.pin, self.generation)
        other = str(uuid.uuid4())
        self.assertEqual(manager.binding(profile, self.pin, other), "unverified")
        self.assertEqual(manager.binding(profile, "b" * 64, self.generation), "unverified")
        with patch.object(bridge, "read_scope", return_value=(8, other, 1, str(uuid.uuid4()))), \
                patch.object(bridge, "confirm_account", return_value=True) as confirm, \
                patch("builtins.input", return_value=""):
            self.assertIsNone(manager._authorized_scope(profile, self.pin))
            confirm.assert_not_called()
        self.assertEqual(manager.binding(profile, self.pin, other), "unverified")
        # No silent return to the earlier generation either: it stays as the owner confirmed it.
        self.assertEqual(manager.binding(profile, self.pin, self.generation), "verified")

    def test_g6_missing_or_unreadable_boot_or_seal_is_unverified(self):
        profile = self.profile_object
        manager._seal(profile, self.pin, self.generation)
        self.boot.unlink()
        self.assertEqual(manager.binding(profile, self.pin, self.generation), "unverified")
        self.assertFalse(manager._seal(profile, self.pin, self.generation))
        self.boot.write_text("not-a-boot-id\n")
        self.assertEqual(manager.binding(profile, self.pin, self.generation), "unverified")
        self.boot.write_text(str(uuid.uuid4()) + "\n")
        manager._seal(profile, self.pin, self.generation)
        seal = profile.root / "binding.json"
        for change in (lambda: seal.chmod(0o644), lambda: seal.write_text("{}"), lambda: seal.write_text("x"),
                       lambda: (seal.unlink(), seal.symlink_to(self.base / "elsewhere"))):
            with self.subTest():
                manager._seal(profile, self.pin, self.generation)
                change()
                self.assertEqual(manager.binding(profile, self.pin, self.generation), "unverified")
                if seal.is_symlink():
                    seal.unlink()

    def quiet(self):
        sink = open(os.devnull, "w")
        self.addCleanup(sink.close)
        return patch.object(sys, "stdout", sink), patch.object(sys, "stderr", sink)

    def test_k4_a_confirmed_database_binding_without_a_scope_is_not_reported_as_failed(self):
        """KOP K4 (R7 P2): after a successful database confirmation, YES and A never say it failed."""
        profile = self.profile_object
        offer = (self.generation, 8, 1, 7, "Skúšobný projekt")
        other = (8, str(uuid.uuid4()), 1, str(uuid.uuid4()))
        for after in (None, other):
            label = "none" if after is None else "other"
            # Branch A: the nomination is accepted in the database, the scope read afterwards is missing or another one.
            captured = io.StringIO()
            with self.subTest(branch="A", after=label), patch.object(sys, "stderr", captured), self.quiet()[0], \
                    patch.object(bridge, "nominated_project", return_value=offer), \
                    patch.object(bridge, "accept_nomination", return_value=True) as accept, \
                    patch.object(manager, "_sign_in", return_value=(self.pin, None)), \
                    patch.object(bridge, "read_scope", side_effect=[None, after]), patch("builtins.input", return_value="A"):
                self.assertIsNone(manager._authorized_scope(profile, self.pin))
                accept.assert_called_once()
                self.assertNotIn("nepodarilo potvrdiť", captured.getvalue())
                self.assertIn("Databáza väzbu potvrdila", captured.getvalue())
                self.assertIn("nie je platný rozsah", captured.getvalue())
                self.assertFalse((profile.root / "binding.json").exists())
            # Branch YES: confirmed in the database and recorded, the fresh scope is missing or another one.
            manager._seal(profile, "b" * 64, self.generation)  # another account: the owner is asked
            captured = io.StringIO()
            with self.subTest(branch="YES", after=label), patch.object(sys, "stderr", captured), self.quiet()[0], \
                    patch.object(bridge, "read_scope", side_effect=[self.scope, after]), \
                    patch.object(bridge, "confirm_account", return_value=True) as confirm, \
                    patch.object(manager, "_sign_in", return_value=(self.pin, None)), \
                    patch("builtins.input", return_value="YES"):
                self.assertIsNone(manager._authorized_scope(profile, self.pin))
                confirm.assert_called_once_with(self.generation, self.pin)
                self.assertNotIn("nepodarilo potvrdiť", captured.getvalue())
                self.assertIn("Databáza väzbu potvrdila", captured.getvalue())
                self.assertIn("nie je platný rozsah", captured.getvalue())
                self.assertEqual(manager.binding(profile, self.pin, self.generation), "verified")
            (profile.root / "binding.json").unlink()
        # A real refusal in the database is still reported as a refusal.
        manager._seal(profile, "b" * 64, self.generation)
        captured = io.StringIO()
        with patch.object(sys, "stderr", captured), self.quiet()[0], \
                patch.object(bridge, "read_scope", return_value=self.scope), \
                patch.object(bridge, "confirm_account", return_value=False), \
                patch.object(manager, "_sign_in", return_value=(self.pin, None)), \
                patch("builtins.input", return_value="YES"):
            self.assertIsNone(manager._authorized_scope(profile, self.pin))
        self.assertIn("Väzbu sa nepodarilo potvrdiť", captured.getvalue())
        self.assertNotIn("Databáza väzbu potvrdila", captured.getvalue())

    def test_docs_describe_separate_mounts_as_the_code_checks_them(self):
        """KOP K4 (R7 P3): a separate mount is refused only on a refused file system type."""
        docs = Path(__file__).resolve().parents[1] / "docs"
        english = " ".join((docs / "claude-manager.md").read_text().split())
        slovak = " ".join((docs / "sk" / "claude-manazer.md").read_text().split())
        self.assertNotIn("so a separately mounted `config/`, `work/` or `tmp/` is refused", english)
        self.assertIn("a separate mount on one of the accepted local file systems passes this check", english)
        self.assertNotIn("takže samostatne pripojený `config/`, `work/` alebo `tmp/` odmietne", slovak)
        self.assertIn("samostatné pripojenie na niektorom z povolených lokálnych súborových systémov touto kontrolou prejde", slovak)
        # The code behind the sentence: a separate config/ on an accepted type passes, on tmpfs it is refused.
        manager.Profile().prepare()
        for kind, accepted in (("xfs", True), ("btrfs", True), ("tmpfs", False)):
            with self.subTest(kind=kind), patch.object(
                    manager, "_filesystem", side_effect=lambda path, kind=kind:
                    kind if path == self.profile / "config" else "ext2/ext3"):
                self.assertIs(manager.Profile().usable(), accepted)

    def test_k3_finding1_only_the_accepted_generation_is_recorded_and_used(self):
        """KOP K3 nález 1: nomination with another generation in the scope read afterwards; YES uses a fresh scope."""
        profile = self.profile_object
        offer = (self.generation, 8, 1, 7, "Skúšobný projekt")
        other = (8, str(uuid.uuid4()), 1, str(uuid.uuid4()))
        out, err = self.quiet()
        with out, err, patch.object(bridge, "nominated_project", return_value=offer), \
                patch.object(bridge, "accept_nomination", return_value=True), \
                patch.object(manager, "_sign_in", return_value=(self.pin, None)), \
                patch.object(bridge, "read_scope", side_effect=[None, other]), patch("builtins.input", return_value="A"):
            self.assertIsNone(manager._authorized_scope(profile, self.pin))
        self.assertFalse((profile.root / "binding.json").exists())
        self.assertEqual(manager.binding(profile, self.pin, other[1]), "unverified")
        # YES: the scope read before the question is never returned.
        fresh = (8, self.generation, 2, str(uuid.uuid4()))
        for after, expected in ((fresh, fresh), (other, None), (None, None)):
            manager._seal(profile, "b" * 64, self.generation)  # another account: the owner is asked
            out, err = self.quiet()
            with self.subTest(after=None if after is None else after[1][:8]), out, err, \
                    patch.object(bridge, "read_scope", side_effect=[self.scope, after]), \
                    patch.object(bridge, "confirm_account", return_value=True), \
                    patch.object(manager, "_sign_in", return_value=(self.pin, None)), \
                    patch("builtins.input", return_value="YES"):
                self.assertEqual(manager._authorized_scope(profile, self.pin), expected)

    def test_k3_finding3_no_database_change_without_a_boot_and_a_failed_record_is_reported(self):
        """KOP K3 nález 3: boot_id is checked before the database; a failed binding.json is not 'refused'."""
        profile = self.profile_object
        self.boot.unlink()
        out, err = self.quiet()
        with out, err, patch.object(os, "isatty", return_value=True), \
                patch.object(manager, "_sign_in", return_value=(self.pin, None)), \
                patch.object(bridge, "confirm_account", return_value=True) as confirm, \
                patch.object(bridge, "read_scope", return_value=self.scope), \
                patch.object(bridge, "nominated_project", return_value=(self.generation, 8, 1, 7, "P")), \
                patch.object(bridge, "accept_nomination", return_value=True) as accept, \
                patch("builtins.input", return_value="YES"):
            self.assertEqual(manager.main(["confirm-account", self.generation]), 1)
            self.assertIsNone(manager._verified_scope(profile, self.scope, self.pin))
            with patch.object(bridge, "read_scope", return_value=None), patch("builtins.input", return_value="A"):
                self.assertIsNone(manager._authorized_scope(profile, self.pin))
            confirm.assert_not_called()
            accept.assert_not_called()
        self.reboot()
        failing = patch.object(manager, "_replace", side_effect=OSError("synthetic write failure"))
        for path in ("action", "yes"):
            captured = io.StringIO()
            with self.subTest(path=path), patch.object(sys, "stderr", captured), self.quiet()[0], \
                    patch.object(os, "isatty", return_value=True), \
                    patch.object(manager, "_sign_in", return_value=(self.pin, None)), \
                    patch.object(bridge, "confirm_account", return_value=True) as confirm, \
                    patch.object(bridge, "read_scope", return_value=self.scope), failing, \
                    patch("builtins.input", return_value="YES"):
                if path == "action":
                    self.assertEqual(manager.main(["confirm-account", self.generation]), 3)
                else:
                    self.assertIsNone(manager._verified_scope(profile, self.scope, self.pin))
                confirm.assert_called_once_with(self.generation, self.pin)
                self.assertIn("Databáza väzbu potvrdila", captured.getvalue())
                self.assertNotIn("No matching assignment", captured.getvalue())
                self.assertEqual(manager.binding(profile, self.pin, self.generation), "unverified")

    def test_g6_confirm_account_action_records_the_owner_confirmation(self):
        with patch.object(os, "isatty", return_value=True), \
                patch.object(manager, "_sign_in", return_value=(self.pin, None)), \
                patch.object(bridge, "confirm_account", return_value=True) as confirm, \
                patch("builtins.input", return_value="YES"), open(os.devnull, "w") as quiet, \
                patch.object(sys, "stdout", quiet):
            self.assertEqual(manager.main(["confirm-account", self.generation]), 0)
        confirm.assert_called_once_with(self.generation, self.pin)
        self.assertEqual(manager.binding(self.profile_object, self.pin, self.generation), "verified")
        self.reboot()
        # Pokyn 3: after a restart the same account and generation stay verified without the owner.
        self.assertEqual(manager.binding(self.profile_object, self.pin, self.generation), "verified")
        self.assertEqual(manager.binding(self.profile_object, "b" * 64, self.generation), "unverified")


class Environment(Base):
    def test_inherited_api_and_cloud_variables_never_reach_the_application(self):
        self.assertEqual(self.manager_launch()[0], 0)
        manager_env = json.loads((self.app / "launch.json").read_text())["env"]
        self.assertEqual(self.personal()[0], 0)
        personal_env = json.loads((self.app / "launch.json").read_text())["env"]
        for env, profile in ((manager_env, self.profile), (personal_env, self.state / "claude-personal")):
            for name in FORBIDDEN:
                self.assertNotIn(name, env)
            self.assertNotIn("synthetic-env-marker", json.dumps(env))
            self.assertEqual(env["CLAUDE_CONFIG_DIR"], str(profile / "config"))
            self.assertEqual(env["HOME"], str(profile))
        self.assertEqual(set(personal_env) - {"PWD", "SHLVL", "_"}, {"HOME", "CLAUDE_CONFIG_DIR", "TMPDIR", "PATH", "LANG", "TERM"})
        self.assertEqual(set(manager_env), {"HOME", "CLAUDE_CONFIG_DIR", "TMPDIR", "PATH", "LANG", "TERM", "DISABLE_UPDATES"})
        for name in FORBIDDEN:
            self.assertNotIn(name, (FOUNDATION / "claude-personal.sh").read_text())

    def test_launcher_keeps_the_profile_and_empties_only_tmp(self):
        self.assertEqual(self.personal()[0], 0)
        personal = self.state / "claude-personal"
        (personal / "work" / "kept").write_text("x")
        self.assertEqual(self.personal()[0], 0)
        self.assertEqual(list((personal / "tmp").iterdir()), [])
        self.assertTrue((personal / "work" / "kept").exists())

    def test_k3_finding4_a_concurrent_session_keeps_its_temporary_files(self):
        """KOP K3 nález 4: each start has its own temporary directory; another session's files survive."""
        self.assertEqual(self.personal()[0], 0)
        personal = self.state / "claude-personal"
        running = personal / "tmp" / "run.othersession"
        running.mkdir(mode=0o700)
        (running / "live").write_text("x")
        seen = []
        for unused in range(2):
            self.assertEqual(self.personal()[0], 0)
            seen.append(Path(json.loads((self.app / "launch.json").read_text())["env"]["TMPDIR"]))
        self.assertTrue((running / "live").exists())
        self.assertNotEqual(seen[0], seen[1])
        for folder in seen:
            self.assertEqual(folder.parent, personal / "tmp")
            self.assertFalse(folder.exists())
        self.assertEqual(sorted(path.name for path in (personal / "tmp").iterdir()), ["run.othersession"])


class Static(unittest.TestCase):
    def test_config_path_is_only_created_checked_and_passed(self):
        source = (FOUNDATION / "claude_manager.py").read_text()
        uses = [line.strip() for line in source.splitlines() if re.search(r"\.config\b|'config'", line)]
        self.assertEqual(uses, [
            "self.config = (self.root / 'config' if self.connection is None else",
            "seats.ROOT / str(os.getuid()) / self.connection / 'config')",
            "((self.base, self.root, self.config, self.work, self.tmp) if self.connection is None else",
            "env = {'HOME': str(self.root), 'CLAUDE_CONFIG_DIR': str(self.config), 'TMPDIR': str(self.tmp),",
            # Documented exception for the architect (KOORDINACIA): existence of a vendor transcript only.
            "return any(path.is_file() for path in profile.config.glob('projects/*/' + session + '.jsonl'))",
            # Quota callback: the path is only compared with CLAUDE_CONFIG_DIR of the running process.
            "if (os.environ.get('CLAUDE_CONFIG_DIR')!=str(profile.config) or disconnected(profile)",
            # Quota options: only whether settings files exist; nothing is opened or changed.
            "if any(os.path.lexists(p) for p in (profile.config/'settings.json',profile.config/'settings.local.json',",
        ])
        shell = (FOUNDATION / "claude-personal.sh").read_text()
        uses = [line.strip() for line in shell.splitlines() if "config" in line and not line.lstrip().startswith("#")]
        self.assertEqual(len(uses), 3, uses)
        self.assertIn('"$personal:077" "$personal/config:077"', uses[0])
        # K3 nález 2: the file system check of the directory passed as CLAUDE_CONFIG_DIR.
        self.assertEqual('"$personal/config" "$personal/work" "$personal/tmp"; do', uses[1])
        self.assertIn('CLAUDE_CONFIG_DIR="$personal/config"', uses[2])
        # K3 nález 4: exactly one temporary directory per start, only below tmp/, removed without rm -rf.
        self.assertEqual(shell.count("mktemp"), 1)
        self.assertIn('run=$(mktemp -d -- "$personal/tmp/run.XXXXXXXX")', shell)
        self.assertIn("trap 'find \"$run\" -delete' EXIT", shell)
        for text in (source, shell, (FOUNDATION / "claude-manager.sh").read_text(),
                     (FOUNDATION / "claude_manager_scope.py").read_text()):
            for forbidden in ("/run/user", "tmpfs", "memory-backed", "rm -rf", "shutil", ".credentials",
                              "XDG_", "expanduser", "os.environ['HOME']", "$HOME"):
                self.assertFalse(forbidden in text, forbidden)
        for text in (source, (FOUNDATION / "claude-manager.sh").read_text(),
                     (FOUNDATION / "claude_manager_scope.py").read_text()):
            self.assertNotIn("mktemp", text)
        # The same two reads test_claude_manager.py allows: TERM for the terminal, CLAUDE_CONFIG_DIR only compared
        # by the quota callback with the profile path.
        self.assertEqual(sorted(re.findall(r"os\.environ\.get\(['\"]([^'\"]+)", source)), ["CLAUDE_CONFIG_DIR", "TERM"])
        self.assertEqual(source.count("os.environ"), 2)


if __name__ == "__main__":
    unittest.main()
