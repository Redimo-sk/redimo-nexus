# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Synthetic application only: no vendor binary, network, sign-in or account data."""
import json
import os
from pathlib import Path
import pty
import select
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from datetime import timedelta
from unittest.mock import patch

FOUNDATION = Path(__file__).resolve().parents[1] / "foundation"
sys.path.insert(0, str(FOUNDATION))
import claude_manager as manager
import claude_native

FILESYSTEM = manager._filesystem
ROOT_RUN = os.geteuid() == 0
POLLUTED = dict(ANTHROPIC_API_KEY="synthetic-marker", ANTHROPIC_AUTH_TOKEN="synthetic-marker",
                CLAUDE_CODE_OAUTH_TOKEN="synthetic-marker", CLAUDE_CODE_USE_BEDROCK="1",
                ANTHROPIC_BASE_URL="https://synthetic-marker.example.org", ANTHROPIC_PROFILE="synthetic-marker",
                CLAUDE_CONFIG_DIR="/nonexistent/synthetic-marker")
STUB = r'''#!/usr/bin/python3
import json, os, subprocess, sys, time
here = os.path.dirname(os.path.abspath(__file__))
mode = open(os.path.join(here, "mode")).read().strip()
args = sys.argv[1:]
seen = {"argv": args, "env": dict(os.environ), "cwd": os.getcwd(), "tty": [os.isatty(0), os.isatty(1)]}
if args[:2] == ["auth", "status"]:
    with open(os.path.join(here, "status-call.json"), "w") as out:
        json.dump(seen, out)
    if mode == "hang":
        child = subprocess.Popen(["/bin/sleep", "300"])
        with open(os.path.join(here, "grandchild"), "w") as out:
            out.write(str(child.pid))
        time.sleep(300)
    if mode == "garbage":
        print("not json")
        sys.exit(0)
    account = {"email": "owner@example.org", "orgName": "Example Org", "orgId": "org-synthetic",
               "subscriptionType": "max", "planTier": "synthetic-tier", "apiProvider": "firstParty"}
    if mode == "signed_out":
        print(json.dumps({"loggedIn": False, "authMethod": "none", "apiProvider": "firstParty"}))
        sys.exit(1)
    if mode == "subscription":
        print(json.dumps(dict(account, loggedIn=True, authMethod="claude.ai", loginExpiresAt="2999-01-01T00:00:00.000Z")))
        sys.exit(0)
    if mode == "expired":
        print(json.dumps(dict(account, loggedIn=True, authMethod="claude.ai", loginExpiresAt="2001-01-01T00:00:00.000Z")))
        sys.exit(0)
    if mode == "console":
        print(json.dumps(dict(account, loggedIn=True, authMethod="console")))
        sys.exit(0)
    sys.exit(3)
with open(os.path.join(here, "launch.json"), "w") as out:
    json.dump(seen, out)
if "--session-id" in args:
    folder = os.path.join(os.environ["CLAUDE_CONFIG_DIR"], "projects", "-synthetic-work")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, args[args.index("--session-id") + 1] + ".jsonl"), "w") as out:
        out.write("{}\n")
until = time.monotonic() + 30
while os.path.exists(os.path.join(here, "hold")) and time.monotonic() < until:
    time.sleep(0.05)
if os.path.exists(os.path.join(here, "exit")):
    sys.exit(int(open(os.path.join(here, "exit")).read()))
'''
BOOT = ("import sys;from pathlib import Path;sys.path.insert(0,sys.argv[1]);import claude_native,claude_manager;"
        "claude_native.BINARY=Path(sys.argv[2]);claude_native.installed=lambda:True;"
        "claude_manager._home=lambda:Path(sys.argv[3]);claude_manager._filesystem=lambda path:'ext2/ext3';"
        "claude_manager.BOOT_ID=Path(sys.argv[3]).parent/'boot_id';"
        "claude_manager.REPORTS=Path(sys.argv[4]);claude_manager.REPORT_INTERVAL=0.2;"
        "claude_manager.os.geteuid=lambda:1000;"
        "sys.exit(claude_manager.main(sys.argv[5:]))")
REPORT_KEYS = {"version", "time", "application", "login_state", "login_expires_at", "automatic_calls",
               "session_running", "thread"}
WEB_KEYS = {"application", "login_state", "login_expires_at", "session_running", "automatic_calls", "thread",
            "reported_at"}
MEASURED_KEYS = {"application", "login_state", "login_expires_at", "automatic_calls", "profile", "thread"}


class ClaudeManager(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.app = base / "app"
        self.app.mkdir()
        self.binary = self.app / "claude"
        self.binary.write_text(STUB)
        self.binary.chmod(0o755)
        self.mode("signed_out")
        self.home = base / "home"
        self.home.mkdir(mode=0o755)
        self.home.chmod(0o755)
        self.boot = base / "boot_id"
        self.boot.write_text(str(uuid.uuid4()) + "\n")
        self.user = self.home / ".local" / "state" / "redimo-nexus"
        self.profile = self.user / manager.NAME
        self.reports = base / "reports"
        self.reports.mkdir()
        self.reports.chmod(0o770)
        self.uid = os.getuid()
        self.notice = self.reports / ("claude.%d.json" % self.uid)
        if ROOT_RUN:
            # The sandbox can run as UID 0 without permission to switch users.
            # Model the owner's notice UID only at the reader's fstat boundary.
            self.uid = 1000
            fstat, notice = os.fstat, manager._notice

            def owner_stat(fd):
                info = fstat(fd)
                try:
                    owner_file = self.notice.lstat()
                except FileNotFoundError:
                    return info
                if (info.st_dev, info.st_ino) == (owner_file.st_dev, owner_file.st_ino):
                    fields = list(info)
                    fields[4] = self.uid
                    return os.stat_result(fields)
                return info

            for change in (patch.object(os, "fstat", side_effect=owner_stat),
                           patch.object(manager, "_notice", side_effect=lambda uid:
                                        self.notice if uid in (0, self.uid) else notice(uid))):
                change.start()
                self.addCleanup(change.stop)
        for change in (patch.object(os, "geteuid", return_value=1000),
                       patch.object(claude_native, "BINARY", self.binary),
                       patch.object(claude_native, "installed", return_value=True),
                       patch.object(manager, "_home", return_value=self.home),
                       patch.object(manager, "BOOT_ID", self.boot),
                       patch.object(manager, "REPORTS", self.reports),
                       patch.object(manager, "_filesystem", return_value="ext2/ext3")):
            change.start()
            self.addCleanup(change.stop)

    def mode(self, name):
        (self.app / "mode").write_text(name)

    def seen(self, name="launch.json"):
        return json.loads((self.app / name).read_text())

    def launch(self, *arguments, terminal=True):
        """Run the launcher in its own process, as the owner's shell would, with a hostile environment."""
        command = [sys.executable, "-IB", "-c", BOOT, str(FOUNDATION), str(self.binary), str(self.home),
                   str(self.reports), *arguments]
        env = dict(os.environ, TERM="xterm-256color", **POLLUTED)
        if not terminal:
            done = subprocess.run(command, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
            return done.returncode, done.stdout + done.stderr
        master, slave = pty.openpty()
        process = subprocess.Popen(command, env=env, stdin=slave, stdout=slave, stderr=slave, start_new_session=True)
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

    def eventually(self, check, seconds=10):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            value = check()
            if value:
                return value
            time.sleep(0.05)
        self.fail("The expected state did not appear in time")

    def test_owner_terminal_gets_a_private_persistent_profile_and_a_clean_environment(self):
        code, output = self.launch()
        self.assertEqual(code, 0, output)
        seen = self.seen()
        self.assertEqual(seen["tty"], [True, True])
        self.assertEqual(set(seen["env"]), {"HOME", "CLAUDE_CONFIG_DIR", "TMPDIR", "PATH", "LANG", "TERM", "DISABLE_UPDATES"})
        self.assertNotIn("synthetic-marker", json.dumps(seen))
        self.assertEqual(seen["env"]["HOME"], str(self.profile))
        self.assertEqual(seen["env"]["CLAUDE_CONFIG_DIR"], str(self.profile / "config"))
        self.assertEqual(seen["env"]["TMPDIR"], str(self.profile / "tmp"))
        self.assertEqual(seen["env"]["PATH"], "/usr/bin:/bin")
        self.assertEqual(seen["env"]["DISABLE_UPDATES"], "1")
        self.assertEqual(seen["cwd"], str(self.profile / "work"))
        # The unmodified interactive application in its own session: no print, bare or bypass mode.
        self.assertEqual(seen["argv"][0], "--session-id")
        self.assertEqual(str(uuid.UUID(seen["argv"][1])), seen["argv"][1])
        self.assertEqual(len(seen["argv"]), 2)
        for part in (self.profile, self.profile / "config", self.profile / "work", self.profile / "tmp"):
            info = part.lstat()
            self.assertTrue(stat.S_ISDIR(info.st_mode))
            self.assertEqual((info.st_uid, stat.S_IMODE(info.st_mode)), (os.getuid(), 0o700))
        self.assertEqual(sorted(path.name for path in (self.profile / "work").iterdir()), [])
        # Unlike the disposable personal profile, this one stays for the next start of the process.
        record = self.profile / "thread.json"
        self.assertEqual(stat.S_IMODE(record.lstat().st_mode), 0o600)
        self.assertNotEqual(manager.NAME[:13], "nexus-claude.")
        self.assertIn(b"Nexus never reads it", output)
        self.assertNotIn(b"memory only", output)

    def test_thread_resumes_after_restart_and_renewal_keeps_the_earlier_transcript(self):
        self.assertEqual(self.launch()[0], 0)
        first = self.seen()["argv"]
        self.assertEqual(self.launch()[0], 0)
        self.assertEqual(self.seen()["argv"], ["--resume", first[1]])
        view = manager.thread()
        self.assertEqual((view["exists"], view["resets"], view["started"]), (True, 0, True))
        self.assertNotIn(first[1], json.dumps(manager.measure()))
        self.assertEqual(self.launch("new")[0], 0)
        renewed = self.seen()["argv"]
        self.assertEqual(renewed[0], "--session-id")
        self.assertNotEqual(renewed[1], first[1])
        transcripts = {path.stem for path in (self.profile / "config" / "projects").glob("*/*.jsonl")}
        self.assertEqual(transcripts, {first[1], renewed[1]})
        self.assertEqual(manager.thread()["resets"], 1)
        self.assertEqual(self.launch()[0], 0)
        self.assertEqual(self.seen()["argv"], ["--resume", renewed[1]])

    def test_foundation_thread_key_selects_one_session_per_conversation(self):
        self.assertEqual(self.launch()[0], 0)
        opened = self.seen()["argv"][1]
        for key, expected in (("connection-1:1", ["--resume", opened]), ("connection-1:1", ["--resume", opened])):
            self.assertEqual(self.launch("open", key)[0], 0)
            self.assertEqual(self.seen()["argv"], expected)
        self.assertEqual(self.launch("open", "connection-1:2")[0], 0)
        renewed = self.seen()["argv"]
        self.assertEqual(renewed[0], "--session-id")
        self.assertNotEqual(renewed[1], opened)
        for arguments in (("open", "connection-1:2"), ("open",), ()):
            self.assertEqual(self.launch(*arguments)[0], 0)
            self.assertEqual(self.seen()["argv"], ["--resume", renewed[1]])
        (self.app / "launch.json").unlink()
        code, output = self.launch("open", "../other")
        self.assertEqual(code, 1, output)
        self.assertFalse((self.app / "launch.json").exists())
        self.assertEqual(manager.thread()["resets"], 1)
        self.assertEqual(json.loads((self.profile / "thread.json").read_text())["key"], "connection-1:2")

    def test_resume_existing_conversation_only_after_verified_scope(self):
        import claude_manager_scope as bridge
        if True:
            profile = manager.Profile().prepare()
            scope=(8,str(uuid.uuid4()),1,str(uuid.uuid4()))
            first,env=manager._launch_args(profile,scope,None,False)
            session=first[first.index('--session-id')+1]
            # The lease (class T4) is passed in the process environment only, never in argv.
            self.assertEqual(env,{'NEXUS_LEASE_SESSION':scope[3]})
            self.assertFalse(any(scope[3] in part for part in first))
            config=json.loads(first[first.index('--mcp-config')+1])
            self.assertEqual(config['mcpServers']['nexus']['env'],{'NEXUS_LEASE_SESSION':'${NEXUS_LEASE_SESSION}'})
            transcripts=profile.config/'projects'/'synthetic'
            transcripts.mkdir(parents=True)
            (transcripts/(session+'.jsonl')).touch()
            # A new launcher instance sees the same vendor work and persistent state.
            reopened,_=manager._launch_args(manager.Profile().prepare(),scope,None,False)
            self.assertEqual(reopened[1:3],['--resume',session])
            self.assertEqual(manager._launch_args(manager.Profile().prepare(),None,None,False),([str(manager.claude_native.BINARY)],{}))
            replacement=(8,str(uuid.uuid4()),1,str(uuid.uuid4()))
            changed,_=manager._launch_args(manager.Profile().prepare(),replacement,None,False)
            self.assertIn('--session-id',changed)
            self.assertNotIn(session,changed)

    def test_owner_confirms_offer_without_copying_identifiers(self):
        import claude_manager_scope as bridge
        offer=(str(uuid.uuid4()),8,1,7,'Skúšobný projekt')
        scope=(8,offer[0],1,str(uuid.uuid4()))
        pin='a'*64
        profile=manager.Profile().prepare()
        with patch.object(bridge,'nominated_project',return_value=offer), patch.object(bridge,'accept_nomination',return_value=True) as accept:
            with patch.object(manager,'_sign_in',return_value=(pin,None)), patch.object(bridge,'read_scope',side_effect=[None,scope]), patch('builtins.input',return_value='A'):
                self.assertEqual(manager._authorized_scope(profile),scope)
            # Accepting in this terminal is the owner's confirmation for this boot, account and generation.
            self.assertEqual(manager.binding(profile,pin,offer[0]),'verified')
            accept.assert_called_once_with(offer,pin)
            accept.reset_mock()
            with patch.object(bridge,'read_scope',return_value=None), patch('builtins.input',return_value=''), patch.object(manager,'_sign_in',return_value=(pin,None)):
                self.assertIsNone(manager._authorized_scope(object()))
            with patch.object(bridge,'read_scope',return_value=None), patch('builtins.input',return_value='A'), patch.object(manager,'_sign_in',side_effect=[(pin,None),('b'*64,None)]):
                self.assertIsNone(manager._authorized_scope(object()))
            accept.assert_not_called()

    def test_subject_binding(self):
        from claude_manager_scope import account_pin
        report = dict(loggedIn=True, authMethod='claude.ai', apiProvider='firstParty',
                      email='User@example.org', subscriptionType='max', orgId=None)
        original = account_pin(report)
        self.assertRegex(original,r'^[0-9a-f]{64}$')
        self.assertNotEqual(original,account_pin(dict(report,email='user@example.org')))
        group = dict(report,subscriptionType='team',orgId='82fa2059-c3e0-4889-a75a-9b07db4c864a')
        self.assertNotEqual(original,account_pin(group))
        for changed in (dict(loggedIn=False),dict(authMethod='api_key'),dict(apiProvider='gateway'),
                        dict(subscriptionType='team'),dict(subscriptionType='free'),
                        dict(orgId='bad'),dict(email=''),dict(loginExpiresAt='yesterday'),
                        dict(loginExpiresAt='2000-01-01T00:00:00Z')):
            self.assertIsNone(account_pin(dict(report,**changed)))

    def test_owner_measurement_keeps_the_marks_apart_and_carries_no_account_data(self):
        nothing = {"application": True, "login_state": "idle", "login_expires_at": None,
                   "automatic_calls": False, "profile": "persistent", "thread": {"exists": False}}
        self.assertEqual(manager.measure(), nothing)
        self.assertFalse((self.app / "status-call.json").exists())
        self.assertFalse(self.profile.exists())
        self.assertEqual(self.launch()[0], 0)
        expected = {"signed_out": ("idle", None), "subscription": ("ready", "2999-01-01T00:00:00.000Z"),
                    "expired": ("expired", "2001-01-01T00:00:00.000Z"), "console": ("unverified", None),
                    "garbage": ("unknown", None), "unexpected": ("unknown", None)}
        with patch.dict(os.environ, POLLUTED):
            for mode, (state, ends) in expected.items():
                self.mode(mode)
                report = manager.measure()
                self.assertEqual((report["login_state"], report["login_expires_at"]), (state, ends), mode)
                self.assertIs(report["application"], True)
                self.assertIs(report["automatic_calls"], False)
                self.assertEqual(set(report), set(nothing))
                text = json.dumps(report)
                for private in ("example.org", "Example Org", "org-synthetic", "synthetic-tier", "max", "firstParty"):
                    self.assertNotIn(private, text)
            call = self.seen("status-call.json")
        self.assertEqual(call["argv"], ["auth", "status"])
        self.assertEqual(set(call["env"]), {"HOME", "CLAUDE_CONFIG_DIR", "TMPDIR", "PATH", "LANG", "DISABLE_UPDATES"})
        self.assertEqual(call["env"]["CLAUDE_CONFIG_DIR"], str(self.profile / "config"))
        self.assertNotIn("synthetic-marker", json.dumps(call))
        (self.app / "status-call.json").unlink()
        self.mode("subscription")
        with patch.object(claude_native, "installed", return_value=False):
            report = manager.measure()
        self.assertEqual((report["application"], report["login_state"], report["automatic_calls"]),
                         (False, "unavailable", False))
        self.assertFalse((self.app / "status-call.json").exists())

    def test_status_timeout_stops_the_whole_process_group(self):
        self.assertEqual(self.launch()[0], 0)
        self.mode("hang")
        started = time.monotonic()
        with patch.object(manager, "STATUS_TIMEOUT", 2):
            self.assertEqual(manager.measure()["login_state"], "unknown")
        self.assertLess(time.monotonic() - started, 10)
        process = Path("/proc") / (self.app / "grandchild").read_text()
        for unused in range(50):
            try:
                if process.joinpath("stat").read_text().rsplit(")", 1)[1].split()[0] == "Z":
                    break
            except OSError:
                break
            time.sleep(0.1)
        else:
            self.fail("A process started by the application survived the time limit")

    def test_unsafe_profile_locations_are_refused(self):
        self.assertEqual(self.launch()[0], 0)
        elsewhere = Path(self.temp.name) / "elsewhere"
        elsewhere.mkdir(mode=0o700)
        (self.app / "launch.json").unlink()
        moved = Path(self.temp.name) / "moved"
        self.profile.rename(moved)
        self.profile.symlink_to(elsewhere)
        code, output = self.launch()
        self.assertEqual(code, 1, output)
        self.assertIn(b"unexpected owner, type or mode", output)
        self.assertEqual(manager.measure()["login_state"], "idle")
        self.profile.unlink()
        moved.rename(self.profile)
        self.profile.chmod(0o750)
        self.assertEqual(self.launch()[0], 1)
        self.profile.chmod(0o700)
        self.user.chmod(0o750)
        code, output = self.launch()
        self.assertEqual(code, 1, output)
        self.assertIn(b"unexpected owner, type or mode", output)
        self.user.chmod(0o700)
        self.home.chmod(0o775)
        self.assertEqual(self.launch()[0], 1)
        self.home.chmod(0o755)
        with patch.object(manager, "_filesystem", return_value="tmpfs"):
            with self.assertRaises(manager.ProfileError):
                manager.Profile().prepare()
        self.assertFalse((self.app / "launch.json").exists())
        self.assertEqual(list(elsewhere.iterdir()), [])
        if Path("/usr/bin/stat").exists() and Path("/dev/shm").is_dir():
            self.assertEqual(FILESYSTEM(Path("/dev/shm")), "tmpfs")
            self.assertEqual(FILESYSTEM(Path("/proc")), "proc")

    def test_terminal_and_account_guards(self):
        code, output = self.launch(terminal=False)
        self.assertEqual(code, 2, output)
        self.assertIn(b"personal, non-root Ubuntu terminal", output)
        with open(os.devnull, "w") as quiet, patch.object(sys, "stderr", quiet):
            with patch.object(os, "geteuid", return_value=0), patch.object(os, "isatty", return_value=True):
                self.assertEqual(manager.main(["open"]), 2)
                self.assertEqual(manager.main(["status"]), 2)
            for arguments in (["bare"], ["status", "key"], ["open", "a", "b"], ["-p"]):
                self.assertEqual(manager.main(arguments), 2)
            with patch.object(os, "isatty", return_value=True), patch.object(claude_native, "installed", return_value=False):
                self.assertEqual(manager.main(["open"]), 1)
        self.assertFalse((self.app / "launch.json").exists())
        self.assertFalse(self.profile.exists())

    def test_confirm_account_closed_or_interrupted_input_is_a_refusal(self):
        # As the nomination: a closed input (EOFError) or an interruption ends without a binding or a traceback.
        class FakeProfile:
            def prepare(self):
                return self
        key = str(uuid.uuid4())
        for problem in (EOFError, KeyboardInterrupt):
            with open(os.devnull, "w") as quiet, patch.object(sys, "stdout", quiet), \
                    patch.object(os, "isatty", return_value=True), patch.object(claude_native, "installed", return_value=True), \
                    patch.object(manager, "Profile", FakeProfile), patch("builtins.input", side_effect=problem), \
                    patch.object(manager, "_sign_in") as sign_in:
                self.assertEqual(manager.main(["confirm-account", key]), 1, problem.__name__)
                sign_in.assert_not_called()

    def test_second_launch_after_sign_in_handles_profile_errors(self):
        # The launch after the personal sign-in is guarded like the first one: a profile error ends with 1, no traceback.
        class FakeProfile:
            def prepare(self):
                return self
        for problem in (manager.ProfileError("The manager profile is not private."), OSError("synthetic")):
            with open(os.devnull, "w") as quiet, patch.object(sys, "stdout", quiet), patch.object(sys, "stderr", quiet), \
                    patch.object(os, "isatty", return_value=True), patch.object(claude_native, "installed", return_value=True), \
                    patch.object(manager, "Profile", FakeProfile), patch.object(manager, "_single", return_value=99), \
                    patch.object(manager, "_sign_in", return_value=(None, None)), \
                    patch.object(manager, "_launch_args", return_value=(["claude"], {})), \
                    patch.object(manager, "_sealed", return_value=None), \
                    patch.object(manager, "reporting", return_value=True), \
                    patch.object(manager, "_foreground", return_value=0) as foreground, \
                    patch.object(manager, "_authorized_scope", side_effect=problem):
                self.assertEqual(manager.main(["open"]), 1, type(problem).__name__)
                self.assertEqual(foreground.call_count, 1)

    def test_owner_facing_text_is_readable_utf8(self):
        # A mis-encoded copy once replaced this message; keep the exact text and no double-encoded UTF-8.
        text = (FOUNDATION / "claude_manager.py").read_bytes().decode("utf-8")
        self.assertIn("raise claude_native.ProviderError('Overená aplikácia Claude Code nie je dostupná.')", text)
        for broken in ("Ă", "Ä‚", "â€", "Ĺ", "Ã"):
            self.assertNotIn(broken, text)

    def test_shell_launcher_guards_before_any_profile_work(self):
        script = FOUNDATION / "claude-manager.sh"
        self.assertEqual(subprocess.run(["bash", "-n", str(script)], timeout=20).returncode, 0)
        for arguments in ((), ("new",), ("open", "a", "b")):
            refused = subprocess.run(["bash", str(script), *arguments], stdin=subprocess.DEVNULL,
                                     capture_output=True, timeout=20, env=dict(os.environ, **POLLUTED))
            self.assertEqual(refused.returncode, 2)
            self.assertIn(b"personal, non-root Ubuntu terminal", refused.stderr)
        report = subprocess.run(["bash", str(script), "status"], stdin=subprocess.DEVNULL, capture_output=True,
                                timeout=40, env=dict(os.environ, **POLLUTED))
        if ROOT_RUN:
            self.assertEqual(report.returncode, 2, report.stderr)
            self.assertIn(b"personal, non-root Ubuntu terminal", report.stderr)
        else:
            self.assertEqual(report.returncode, 0, report.stderr)
            answer = json.loads(report.stdout)
            self.assertEqual(set(answer), MEASURED_KEYS)
            self.assertIs(answer["automatic_calls"], False)
        text = script.read_text()
        self.assertNotIn("sudo", text)
        self.assertIn("exec /usr/bin/python3 -IB -c", text)

    def test_subscription_catalogue_uses_the_official_terminal(self):
        providers = json.loads((FOUNDATION / "provider-access.json").read_text())["providers"]
        methods = {method["id"]: method for method in providers["claude"]["methods"]}
        subscription = methods["claude_subscription"]
        self.assertEqual(subscription["nexus_mode"], providers["codex"]["methods"][0]["nexus_mode"])
        self.assertEqual((subscription["billing"], subscription["flow"]), ("subscription", "official_terminal"))
        self.assertEqual(set(methods), {"claude_subscription", "claude_manager_terminal",
                                        "claude_personal", "anthropic_vault_api"})

    def test_subscription_terminal_reports_login_from_application(self):
        self.mode("console")
        code, output = self.launch("sign-in")
        self.assertEqual(code, 0, output)
        self.assertEqual(self.seen()["argv"], [])
        self.assertEqual(self.seen()["env"]["CLAUDE_CONFIG_DIR"], str(self.profile / "config"))
        self.assertFalse((self.profile / "binding.json").exists())
        self.assertEqual(manager.status(self.uid)["login_state"], "unverified")
        self.assertEqual(set(json.loads(self.notice.read_text())), REPORT_KEYS)
        self.mode("signed_out")
        self.assertEqual(self.launch("sign-in")[0], 0)
        self.assertEqual(manager.status(self.uid)["login_state"], "idle")

    def test_running_application_reports_sign_in_changes_to_the_web_service(self):
        (self.app / "hold").write_text("")
        (self.app / "exit").write_text("7")
        result = []
        session = threading.Thread(target=lambda: result.append(self.launch()))
        session.start()
        try:
            seen = self.eventually(lambda: manager.read_report(self.uid))
            self.assertEqual((seen["session_running"], seen["login_state"], seen["fresh"]), (True, "idle", True))
            self.assertEqual(seen["thread"], {"exists": True, "started": True, "resets": 0})
            web = manager.status(self.uid)
            self.assertEqual(set(web), WEB_KEYS)
            self.assertEqual((web["application"], web["login_state"], web["session_running"], web["automatic_calls"]),
                             (True, "idle", True, False))
            # The owner signs in inside the application; the web sees it shortly afterwards.
            self.mode("subscription")
            web = self.eventually(lambda: (lambda now: now if now["login_state"] == "ready" else None)(manager.status(self.uid)))
            self.assertEqual(web["login_expires_at"], "2999-01-01T00:00:00.000Z")
            info = os.lstat(self.notice)
            self.assertEqual((info.st_uid, stat.S_IMODE(info.st_mode), info.st_nlink), (os.getuid(), 0o644, 1))
            raw = self.notice.read_text()
            self.assertEqual(set(json.loads(raw)), REPORT_KEYS)
            identifier = json.loads((self.profile / "thread.json").read_text())["session"]
            for private in (identifier, "example.org", "Example Org", "org-synthetic", "synthetic-tier", "max", "firstParty"):
                self.assertNotIn(private, raw)
            # One process per manager thread.
            code, output = self.launch()
            self.assertEqual(code, 1, output)
            self.assertIn(b"already open", output)
            # A sign-out inside the application is seen as well.
            self.mode("signed_out")
            self.eventually(lambda: manager.status(self.uid)["login_state"] == "idle")
            self.mode("subscription")
            self.eventually(lambda: manager.status(self.uid)["login_state"] == "ready")
        finally:
            (self.app / "hold").unlink()
            session.join(timeout=40)
        self.assertEqual(result[0][0], 7, result)
        web = manager.status(self.uid)
        self.assertEqual((web["session_running"], web["login_state"]), (False, "ready"))
        later = manager._now() + timedelta(seconds=manager.REPORT_FRESH + 5)
        self.assertIs(manager.read_report(self.uid, later)["fresh"], False)
        with patch.object(manager, "_now", return_value=later):
            web = manager.status(self.uid)
        self.assertEqual((web["login_state"], web["session_running"], web["login_expires_at"]), ("unknown", False, None))

    def test_cancelled_sign_in_returns_to_the_same_place_and_nothing_else_changes(self):
        step = manager.begin()
        self.assertEqual(step, {"flow": "official_terminal", "command": "bash /opt/redimo-nexus/current/claude-manager.sh",
                                "profile": "persistent"})
        self.assertEqual(list(self.reports.iterdir()), [])
        self.assertFalse(self.user.exists())
        before = manager.status(self.uid)
        self.assertEqual((before["login_state"], before["session_running"], before["reported_at"]), ("idle", False, None))
        # The owner opens the official application and leaves its prompt with Ctrl+C.
        (self.app / "exit").write_text("130")
        self.assertEqual(self.launch()[0], 130)
        after = manager.status(self.uid)
        self.assertEqual((after["login_state"], after["session_running"], after["automatic_calls"]), ("idle", False, False))
        self.assertEqual(manager.begin(), step)
        # After the owner signs in, only the sign-in mark changes. No state here is a connected manager.
        self.mode("subscription")
        (self.app / "exit").write_text("0")
        self.assertEqual(self.launch()[0], 0)
        signed = manager.status(self.uid)
        self.assertEqual((signed["application"], signed["login_state"], signed["session_running"], signed["automatic_calls"]),
                         (True, "ready", False, False))
        self.assertEqual(set(signed), WEB_KEYS)
        self.assertEqual(manager.begin(), step)
        for word in ("connected", "url", "code", "L0"):
            self.assertNotIn(word, json.dumps([step, signed]))
        with patch.object(claude_native, "installed", return_value=False):
            self.assertEqual(manager.status(self.uid)["login_state"], "unavailable")
            with self.assertRaises(claude_native.ProviderError):
                manager.begin()

    def test_web_service_reader_is_strict_about_owner_type_size_age_and_shape(self):
        good = {"version": 1, "time": manager._now().strftime("%Y-%m-%dT%H:%M:%SZ"), "application": True,
                "login_state": "ready", "login_expires_at": "2999-01-01T00:00:00.000Z", "automatic_calls": False,
                "session_running": True, "thread": {"exists": True, "started": True, "resets": 2}}

        def write(record, mode=0o644, name=None):
            target = name or self.notice
            if target.is_symlink() or target.exists():
                target.unlink()
            target.write_text(record if isinstance(record, str) else json.dumps(record))
            target.chmod(mode)

        write(good)
        seen = manager.read_report(self.uid)
        self.assertEqual({key: seen[key] for key in good}, good)
        self.assertIs(seen["fresh"], True)
        self.assertEqual(manager.status(self.uid)["login_state"], "ready")
        for value in (0, -1, True, str(self.uid), None, self.uid + 1):
            self.assertIsNone(manager.read_report(value))
        other = self.reports / ("claude.%d.json" % (self.uid + 1))
        write(good, name=other)
        self.assertIsNone(manager.read_report(self.uid + 1))
        other.unlink()
        for mode in (0o664, 0o646, 0o666):
            write(good, mode)
            self.assertIsNone(manager.read_report(self.uid), oct(mode))
        aged = (manager._now() - timedelta(seconds=manager.REPORT_FRESH + 30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        ahead = (manager._now() + timedelta(seconds=120)).strftime("%Y-%m-%dT%H:%M:%SZ")
        broken = ["not json", "[]", json.dumps(good) + " " * 1024, dict(good, automatic_calls=True),
                  dict(good, version=2), dict(good, version=True), dict(good, login_state="connected"),
                  dict(good, extra=1), {k: v for k, v in good.items() if k != "thread"},
                  dict(good, session="synthetic"), dict(good, thread=dict(good["thread"], session="synthetic")),
                  dict(good, thread=dict(good["thread"], resets=-1)), dict(good, thread="none"),
                  dict(good, time=ahead), dict(good, time="2026-13-40T00:00:00Z"), dict(good, time="yesterday"),
                  dict(good, login_expires_at="soon"), dict(good, application="yes"), dict(good, session_running=1)]
        for record in broken:
            write(record)
            self.assertIsNone(manager.read_report(self.uid), record)
        write(good)
        elsewhere = Path(self.temp.name) / "elsewhere.json"
        self.notice.rename(elsewhere)
        self.notice.symlink_to(elsewhere)
        self.assertIsNone(manager.read_report(self.uid))
        self.notice.unlink()
        os.link(elsewhere, self.notice)
        self.assertIsNone(manager.read_report(self.uid))
        self.notice.unlink()
        os.mkfifo(self.notice, 0o644)
        self.assertIsNone(manager.read_report(self.uid))
        self.notice.unlink()
        self.assertEqual(manager.status(self.uid)["login_state"], "idle")
        write(dict(good, time=aged))
        seen = manager.read_report(self.uid)
        self.assertEqual((seen["fresh"], seen["session_running"]), (False, True))
        web = manager.status(self.uid)
        self.assertEqual((web["login_state"], web["session_running"], web["thread"]),
                         ("unknown", False, {"exists": False, "started": False, "resets": 0}))
        write(dict(good, login_expires_at="2001-01-01T00:00:00.000Z"))
        self.assertEqual(manager.status(self.uid)["login_state"], "expired")
        self.notice.unlink()
        self.reports.rmdir()
        self.assertIsNone(manager.read_report(self.uid))
        self.assertEqual(manager.status(self.uid)["login_state"], "unknown")

    def test_missing_shared_directory_does_not_block_the_application(self):
        self.reports.rmdir()
        code, output = self.launch()
        self.assertEqual(code, 0, output)
        self.assertIn(b"shared status directory is unavailable", output)
        self.assertEqual(self.seen()["argv"][0], "--session-id")
        self.assertFalse(self.reports.exists())

    def test_this_path_never_sends_work_and_is_not_an_automatic_route(self):
        import l0_catalog
        self.assertNotIn("claude", l0_catalog.SUBSCRIPTION_APPS)
        self.assertIs(manager.automatic_calls(), False)
        for name in ("plan", "send", "connect", "finish", "ready", "disconnect"):
            self.assertFalse(hasattr(manager, name), name)
        import re
        source = (FOUNDATION / "claude_manager.py").read_text()
        for forbidden in (".credentials", "--bare", "--print", "ANTHROPIC", "OAUTH_TOKEN", "dangerously",
                          "owner_setup", "maria_owner", "agent_readiness", "l0_catalog", "pymysql", "cursor"):
            self.assertNotIn(forbidden, source)
        # Claude's print mode (-p) is never used. The only -p allowed is the read of the quota pane by tmux
        # (tmux(['capture-pane', '-p', ...])), which prints that pane to stdout and sends nothing to Claude.
        import ast
        tree = ast.parse(source)
        flags = [n for n in ast.walk(tree) if isinstance(n, ast.Constant) and n.value == "-p"]
        pane_reads = [e for call in ast.walk(tree)
                      if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "tmux"
                      and call.args and isinstance(call.args[0], ast.List) and call.args[0].elts
                      and isinstance(call.args[0].elts[0], ast.Constant) and call.args[0].elts[0].value == "capture-pane"
                      for e in call.args[0].elts if isinstance(e, ast.Constant) and e.value == "-p"]
        self.assertEqual([id(n) for n in flags], [id(n) for n in pane_reads])
        self.assertLessEqual(len(pane_reads), 1)
        for text in (n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)):
            self.assertIsNone(re.search(r"claude\S*\s(?:.*\s)?-p\b", text), text)
        # The optional native quota callback also verifies its config directory against
        # the bound slot. Neither field is copied into the vendor environment unfiltered.
        self.assertEqual(sorted(re.findall(r"os\.environ\.get\(['\"]([^'\"]+)",source)),["CLAUDE_CONFIG_DIR","TERM"])
        self.assertEqual(source.count("os.environ"),2)


if __name__ == "__main__":
    unittest.main()
