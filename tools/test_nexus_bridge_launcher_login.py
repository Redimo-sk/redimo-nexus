#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Unprivileged tests of the Grok launcher login socket (R6a.2). No root, DB, network or real Grok CLI.

spawn() is replaced by the same helper under the test's own uid (setpriv needs root); the helper and a
synthetic CLI run as real processes, so process ends, the profile lock and the profile path are real.
"""
import hashlib
import contextlib
import dataclasses
import errno
import grp
import io
import json
import os
from pathlib import Path
import pwd
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
FOUNDATION = ROOT / "foundation"
sys.path.insert(0, str(FOUNDATION))
import nexus_bridge_launcher as L  # noqa: E402

CID = "aaaaaaaa-bbbb-4ccc-8ddd-000000000075"
MARKER = "MRKR-7Q2Z"
URL = "https://accounts.x.ai/oauth2/device?user_code=" + MARKER

CLI = r'''#!/usr/bin/python3 -I
import json, os, sys, time
here = os.path.dirname(os.path.abspath(sys.argv[0]))
scen = json.load(open(os.path.join(here, "scenario.json")))
home = os.environ["GROK_HOME"]
auth = os.path.join(home, "auth.json")
def note(name, value):
    with open(os.path.join(here, name), "a") as f:
        f.write(str(value) + "\n")
if sys.argv[1:] == ["models"]:
    note("calls", "models")
    if os.path.exists(auth):
        sys.stdout.write("Default model: grok-build\nAvailable models:\n  grok-build\n")
    else:
        sys.stdout.write("You are not authenticated.\nDefault model: grok-build\nAvailable models:\n")
    sys.exit(scen.get("models_rc", 0))
if sys.argv[1:] == ["login", "--device-auth"]:
    note("calls", "login")
    note("pids", os.getpid())
    out = sys.stdout
    out.write("Grok Build device login\n" + "x" * scen.get("noise", 0) + "\n"); out.flush()
    url = scen["url"]
    half = len(url) // 2
    out.write("Open " + url[:half]); out.flush(); time.sleep(0.2)
    out.write(url[half:] + "\n"); out.flush()
    if scen.get("expires"):
        out.write("The code expires in %d seconds\n" % scen["expires"]); out.flush()
    if scen.get("approve") is not None:
        time.sleep(scen["approve"])
        if scen.get("write_auth", True):
            with open(auth, "w") as f:
                f.write("{}")
            os.chmod(auth, 0o600)
        sys.exit(0)
    time.sleep(1000)
if sys.argv[1:] == ["agent", "--no-leader", "stdio"]:
    note("calls", "agent")
    note("pids", os.getpid())
    note("agent_home", os.environ.get("HOME"))
    for line in sys.stdin:
        req = json.loads(line)
        if req["method"] == "initialize":
            result = {"protocolVersion": 1}
        elif req["method"] == "_x.ai/auth/info" and "auth_info" in scen:
            note("calls", "auth_info")
            time.sleep(scen.get("auth_info_sleep", 0))
            result = scen["auth_info"]
        else:
            time.sleep(scen.get("billing_sleep", 0))
            result = scen["billing"]
            if "billing_end_in_ms" in scen:  # R7 2001247 n4: the period ends this long after the billing answer
                from datetime import datetime, timezone
                result = json.loads(json.dumps(result))
                result["config"]["currentPeriod"]["end"] = datetime.fromtimestamp(
                    time.time() + scen["billing_end_in_ms"] / 1000, timezone.utc).isoformat(timespec="milliseconds")
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": result}) + "\n")
        sys.stdout.flush()
    sys.exit(0)
sys.exit(2)
'''

WRAPPER = '''import dataclasses, sys
from pathlib import Path
sys.path.insert(0, {foundation!r})
import provider_bridge_catalog as c
c.PROVIDERS["grok"] = dataclasses.replace(c.PROVIDERS["grok"], binary=Path({cli!r}), available=None)
import grok_profile_login
sys.exit(grok_profile_login.main())
'''


def gone(pid, seconds=8):
    """True when the process ended (missing or a zombie) within seconds."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            with open(f"/proc/{pid}/stat") as f:
                if f.read().rsplit(")", 1)[1].split()[0] == "Z":
                    return True
        except FileNotFoundError:
            return True
        time.sleep(0.05)
    return False


def wait_for(predicate, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.05)
    return False


class Fixture:
    """Synthetic CLI, holder profile and a launcher login socket served under the test's uid."""

    def __init__(self, console_uid=None, holder_uid=None, provider="grok", work=None, *, start_listener=True):
        self.dir = Path(tempfile.mkdtemp(prefix="grok-login-"))
        os.chmod(self.dir, 0o700)
        self.cli = self.dir / "grok"
        self.cli.write_text(CLI)
        self.cli.chmod(0o700)
        self.scenario(url=URL, approve=0.5)
        self.state = self.dir / "state"
        self.state.mkdir(mode=0o700)
        self.wrapper = self.dir / "helper.py"
        self.wrapper.write_text(WRAPPER.format(foundation=str(FOUNDATION), cli=str(self.cli)))
        self.helpers = []
        self.stderr = []
        item = dict(connection=CID, account=1, owner_state=str(self.state))
        if work is not None:
            item["work"] = work
        holder = SimpleNamespace(pw_uid=os.getuid() + 1 if holder_uid is None else holder_uid,
                                 pw_gid=os.getgid(), pw_dir=str(self.dir))
        self.cfg = SimpleNamespace(provider=provider, grok={"holder": item}, holders={"holder": holder},
                                   work={"holder": True if work is None else work})
        self.wake = {"holder": threading.Event()}
        self.handler = L.HolderLogin(self.cfg, self.wake, os.getuid() if console_uid is None else console_uid)
        self.sock = self.dir / "login.sock"
        self.patch = mock.patch.object(L, "spawn", self.spawn)
        self.patch.start()
        self.srv = L.login_server(self.sock, grp.getgrgid(os.getgid()).gr_name)
        self.stopping = threading.Event()
        self.listen_target = L.login_listener
        self.listener = None
        self.listener_error = None
        if start_listener:
            self.listener = threading.Thread(target=self.listen, args=(self.handler, self.srv), daemon=True)
            self.listener.start()

    def listen(self, handler, srv):
        # Exercise the real accept loop. Only our deliberate shutdown of the
        # listening Unix socket may end it with EINVAL on Linux.
        self.listener = threading.current_thread()
        try:
            self.listen_target(handler, srv)
        except OSError as exc:
            if srv is self.srv and self.stopping.is_set() and exc.errno == errno.EINVAL:
                return
            self.listener_error = exc
        except Exception as exc:
            self.listener_error = exc
        else:
            self.listener_error = AssertionError("listener exited without shutdown")

    def scenario(self, **values):
        (self.dir / "scenario.json").write_text(json.dumps(values))

    def spawn(self, entry, argv, env):
        assert argv == [L.PYTHON, "-I", "-B", str(FOUNDATION / "grok_profile_login.py")]
        # The helper's stderr is the service journal here; it is kept for the marker check.
        with open(self.dir / "helper-stderr", "ab") as journal:
            child = subprocess.Popen([sys.executable, "-I", "-B", str(self.wrapper)], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=journal, cwd="/", bufsize=0,
                                     env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"})
        child.nexus_pidfd = os.pidfd_open(child.pid)
        child.nexus_entry = None
        child.nexus_life = None
        self.helpers.append(child)
        return child

    def lines(self, name):
        try:
            return (self.dir / name).read_text().split()
        except FileNotFoundError:
            return []

    def journal(self):
        for child in self.helpers:
            child.wait(10)
        path = self.dir / "helper-stderr"
        return path.read_bytes() if path.exists() else b""

    def cli_pids(self):
        return [int(x) for x in self.lines("pids")]

    def auth(self):
        return self.state / "providers" / "grok" / "1" / "subscription" / ".grok" / "auth.json"

    def application(self):
        import provider_bridge_catalog as c
        from provider_application import Connection, ProviderApplication
        provider = dataclasses.replace(c.PROVIDERS["grok"], binary=self.cli, available=None)
        return ProviderApplication(provider, Connection(CID, "grok", "subscription", 1, "manager"), self.state)

    def request(self, raw):
        conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        conn.connect(str(self.sock))
        conn.settimeout(60)
        conn.sendall(raw)
        return conn

    def close(self):
        self.stopping.set()
        try:
            self.srv.shutdown(socket.SHUT_RDWR)
            if self.listener is not None:
                self.listener.join(3)
        finally:
            self.srv.close()
            self.patch.stop()
        for child in self.helpers:
            L.stop(child)
        for pid in self.cli_pids():
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, 9)
        shutil.rmtree(self.dir, ignore_errors=True)
        if self.listener is None or self.listener.is_alive():
            raise AssertionError("listener did not start or did not stop")
        if self.listener_error is not None:
            raise self.listener_error


def read_json(conn):
    data = b""
    while b"\n" not in data:
        piece = conn.recv(1)  # Keep a verdict queued after the challenge.
        if not piece:
            break
        data += piece
    return json.loads(data.split(b"\n", 1)[0])


def ask(fx, op="login", cid=CID):
    return fx.request((json.dumps({"op": op, "connection": cid}) + "\n").encode())


class LoginSocketTest(unittest.TestCase):
    def setUp(self):
        self.out = io.StringIO()
        self.redirect = contextlib.redirect_stdout(self.out)
        self.redirect.__enter__()

    def tearDown(self):
        self.redirect.__exit__(None, None, None)
        if getattr(self, "fx", None):
            self.fx.close()

    def test_foreign_uid_is_denied_before_reading(self):
        self.fx = Fixture(console_uid=os.getuid() + 7)
        conn = ask(self.fx)
        self.assertEqual(read_json(conn), {"error": "denied"})
        self.assertEqual(self.fx.helpers, [])

    def test_oversized_or_invalid_request_is_denied(self):
        self.fx = Fixture()
        cases = [b"x" * 600 + b"\n", b"not json\n", b'{"op":"login"}\n',
                 json.dumps({"op": "login", "connection": CID, "holder": "root"}).encode() + b"\n",
                 json.dumps({"op": "logout", "connection": CID}).encode() + b"\n",
                 json.dumps({"op": "login", "connection": CID}).encode() + b"\nextra"]
        for raw in cases:
            with self.subTest(raw=raw[:40]):
                self.assertEqual(read_json(self.fx.request(raw)), {"error": "denied"})
        started = time.monotonic()
        self.assertEqual(read_json(self.fx.request(b'{"op":')), {"error": "denied"})  # no line: ~2 s limit
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(self.fx.helpers, [])

    def test_claude_launcher_knows_neither_login_nor_state(self):
        self.fx = Fixture(provider="claude")
        for op in ("login", "stav"):
            self.assertEqual(read_json(ask(self.fx, op)), {"error": "denied"})
        self.assertEqual(self.fx.helpers, [])

    def test_unknown_connection_is_not_ready_and_starts_nothing(self):
        self.fx = Fixture()
        other = "aaaaaaaa-bbbb-4ccc-8ddd-000000000076"
        self.assertEqual(read_json(ask(self.fx, "login", other)), {"error": "nepripravene"})
        self.assertEqual(self.fx.helpers, [])

    def test_shared_console_and_holder_uid_is_refused(self):
        self.fx = Fixture(holder_uid=os.getuid())
        for op in ("login", "stav"):
            self.assertEqual(read_json(ask(self.fx, op)), {"error": "nepripravene_spolocne_uid"})
        self.assertEqual(self.fx.helpers, [])
        self.assertEqual(self.fx.lines("calls"), [])

    def test_login_writes_the_holder_profile_and_wakes_the_holder(self):
        self.fx = Fixture()
        conn = ask(self.fx)
        challenge = read_json(conn)
        self.assertEqual(challenge, {"url": URL, "code": MARKER, "seconds": 600})
        self.assertEqual(read_json(conn), {"stav": "OVERENE", "dovod": "ok"})
        self.assertTrue(self.fx.auth().is_file())
        self.assertTrue(self.fx.wake["holder"].is_set())
        self.assertNotIn(MARKER, self.out.getvalue())
        self.assertIn('"event":"holder_login"', self.out.getvalue())
        self.assertNotIn(MARKER.encode(), self.fx.journal())

    def test_wake_works_while_a_login_runs(self):
        self.fx = Fixture()
        self.fx.scenario(url=URL)  # never approved
        conn = ask(self.fx)
        self.assertEqual(read_json(conn)["code"], MARKER)
        me = SimpleNamespace(pw_uid=os.getuid())
        wake = {"me": threading.Event()}
        path = self.fx.dir / "launch.sock"
        threading.Thread(target=L.listener, args=(SimpleNamespace(holders={"me": me}), wake, path),
                         daemon=True).start()
        # bind() creates the socket file before listen(). Wait for the first
        # successful connection, never retry a request once accepted.
        def connected():
            nonlocal waker
            pending = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                pending.settimeout(2)
                pending.connect(str(path))
            except (FileNotFoundError, ConnectionRefusedError):
                pending.close()
                return False
            except BaseException:
                pending.close()
                raise
            waker = pending
            return True

        waker = None
        with conn:
            self.assertTrue(wait_for(connected, seconds=2))
            with waker:
                self.assertEqual(waker.recv(16), b"ok\n")
                self.assertTrue(wake["me"].wait(2))

    def test_second_login_ends_the_first_helper_and_cli(self):
        self.fx = Fixture()
        self.fx.scenario(url=URL)
        first = ask(self.fx)
        self.assertEqual(read_json(first)["code"], MARKER)
        pid = self.fx.cli_pids()[0]
        second = ask(self.fx)
        self.assertEqual(read_json(second)["code"], MARKER)
        self.assertTrue(gone(pid))
        self.assertEqual(self.fx.helpers[0].wait(10) is not None, True)
        self.assertEqual(len(self.fx.cli_pids()), 2)
        second.close()
        self.assertTrue(gone(self.fx.cli_pids()[1]))

    def test_state_is_cached_for_five_seconds(self):
        self.fx = Fixture()
        self.assertEqual(read_json(ask(self.fx, "stav")), {"stav": "NEOVERENE", "dovod": "odhlaseny"})
        self.assertEqual(read_json(ask(self.fx, "stav")), {"stav": "NEOVERENE", "dovod": "odhlaseny"})
        self.assertEqual(self.fx.lines("calls"), ["models"])

    def test_busy_profile_of_the_own_registered_cycle_is_signed_in(self):
        self.fx = Fixture()
        cid = (CID,) if "cid" in L.HolderLogin.state.__code__.co_varnames else ()
        state = lambda: self.fx.handler.state("holder", *cid)
        self.addCleanup(L.REGISTERED.clear)
        with self.fx.application().locked_profile(), mock.patch.object(L, "STATE_CACHE_SECONDS", 0):
            self.assertEqual(state(), {"stav": "NEOVERENE", "dovod": "profil_obsadeny"})
            L.REGISTERED["holder"] = "aaaaaaaa-bbbb-4ccc-8ddd-0000000000ff" if cid else CID
            if cid:  # another connection's cycle proves nothing for this one
                self.assertEqual(state(), {"stav": "NEOVERENE", "dovod": "profil_obsadeny"})
            L.REGISTERED["holder"] = CID
            self.assertEqual(state(), {"stav": "OVERENE", "dovod": "ok"})
            L.REGISTERED.clear()
            # The verdict above counts as a recent verification for the rest of the turn.
            self.assertEqual(state(), {"stav": "OVERENE", "dovod": "ok"})

    def test_busy_profile_keeps_a_recent_verified_state_only(self):
        self.fx = Fixture()
        auth = self.fx.auth()
        auth.parent.mkdir(parents=True, mode=0o700)
        for part in auth.parents:
            if part == self.fx.state:
                break
            part.chmod(0o700)
        auth.write_text("{}")
        cid = (CID,) if "cid" in L.HolderLogin.state.__code__.co_varnames else ()
        state = lambda: self.fx.handler.state("holder", *cid)
        with self.fx.application().locked_profile(), mock.patch.object(L, "STATE_CACHE_SECONDS", 0):
            self.assertEqual(state(), {"stav": "NEOVERENE", "dovod": "profil_obsadeny"})  # never verified yet
        with mock.patch.object(L, "STATE_CACHE_SECONDS", 0):
            self.assertEqual(state(), {"stav": "OVERENE", "dovod": "ok"})
            with self.fx.application().locked_profile():
                # The holder's own turn holds the profile and needs the sign-in: the last verdict stays.
                self.assertEqual(state(), {"stav": "OVERENE", "dovod": "ok"})
                with mock.patch.object(L, "BUSY_KEEPS_VERIFIED_SECONDS", 0):
                    self.assertEqual(state(), {"stav": "NEOVERENE", "dovod": "profil_obsadeny"})
            auth.unlink()
            self.assertEqual(state(), {"stav": "NEOVERENE", "dovod": "odhlaseny"})
            with self.fx.application().locked_profile():
                self.assertEqual(state(), {"stav": "NEOVERENE", "dovod": "profil_obsadeny"})

    def test_kept_verdict_is_not_cached_past_its_window(self):
        # R7 F5: a kept OVERENE near the end of the window must not outlive it through the state cache.
        self.fx = Fixture()
        cid = (CID,) if "cid" in L.HolderLogin.state.__code__.co_varnames else ()
        key = ("holder", CID) if cid else "holder"
        handler = self.fx.handler
        # A cache longer than the rest of the window (independent of how long the helper takes).
        with self.fx.application().locked_profile(), mock.patch.object(L, "STATE_CACHE_SECONDS", 1000):
            handler.verified[key] = time.monotonic() - L.BUSY_KEEPS_VERIFIED_SECONDS + 30
            self.assertEqual(handler.state("holder", *cid), {"stav": "OVERENE", "dovod": "ok"})
            at, reply = handler.states[key]
            self.assertEqual(reply, {"stav": "OVERENE", "dovod": "ok"})
            self.assertLessEqual(at + L.STATE_CACHE_SECONDS, handler.verified[key] + L.BUSY_KEEPS_VERIFIED_SECONDS + 1e-6)

    def test_older_state_check_never_overwrites_a_newer_one(self):
        # R7 F6: a check that a newer check or a sign-in overtook answers its caller but records nothing.
        self.fx = Fixture()
        auth = self.fx.auth()
        auth.parent.mkdir(parents=True, mode=0o700)
        for part in auth.parents:
            if part == self.fx.state:
                break
            part.chmod(0o700)
        auth.write_text("{}")
        cid = (CID,) if "cid" in L.HolderLogin.state.__code__.co_varnames else ()
        key = ("holder", CID) if cid else "holder"
        handler = self.fx.handler
        start = handler.start
        def overtaken(name, *args):
            child = start(name, *args)
            with handler.lock:
                handler.generation[name] = handler.generation.get(name, 0) + 1
            return child
        with mock.patch.object(L, "STATE_CACHE_SECONDS", 0):
            with mock.patch.object(handler, "start", overtaken):
                self.assertEqual(handler.state("holder", *cid), {"stav": "OVERENE", "dovod": "ok"})
            self.assertNotIn(key, handler.states)
            self.assertNotIn(key, handler.verified)
            self.assertEqual(handler.state("holder", *cid), {"stav": "OVERENE", "dovod": "ok"})
            self.assertIn(key, handler.verified)

    def test_busy_profile_returns_fixed_code(self):
        self.fx = Fixture()
        with self.fx.application().locked_profile():
            conn = ask(self.fx)
            self.assertEqual(read_json(conn), {"error": "profil_obsadeny"})
        self.assertEqual(self.fx.lines("calls"), [])


def billing(used=12.3):
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    return {"config": {"currentPeriod": {"start": (now - timedelta(days=3)).isoformat(),
                                         "end": (now + timedelta(days=20)).isoformat(),
                                         "type": "USAGE_PERIOD_TYPE_MONTHLY"},
                       "creditUsagePercent": used, "monthlyLimit": {"val": 1000}, "used": {"val": 123},
                       "userId": "ucet-7Q2Z-tajne"},
            "subscription_tier": "SuperGrok", "on_demand_enabled": False}


class QuotaTest(unittest.TestCase):
    """R6a3c op "kvota": only the configured, signed-in holder; one measurement; allowlisted reply only."""

    def setUp(self):
        self.out = io.StringIO()
        self.redirect = contextlib.redirect_stdout(self.out)
        self.redirect.__enter__()

    def tearDown(self):
        self.redirect.__exit__(None, None, None)
        if getattr(self, "fx", None):
            self.fx.close()

    def signed_in(self, **scenario):
        self.fx = Fixture()
        self.fx.scenario(url=URL, billing=billing(), **scenario)
        auth = self.fx.auth()
        auth.parent.mkdir(parents=True, mode=0o700)
        for part in auth.parents:
            if part == self.fx.state:
                break
            part.chmod(0o700)  # private_directory() refuses group-writable profile directories
        auth.write_text('{"token":"x"}')
        auth.chmod(0o600)
        return auth

    def test_quota_reply_has_only_the_allowed_keys_and_keeps_the_login(self):
        auth = self.signed_in()
        before = auth.stat()
        reply = read_json(ask(self.fx, "kvota"))
        self.assertEqual(set(reply), {"window", "observed_at_ms", "end_ms"})
        self.assertEqual(reply["window"]["used_pct"], 12.3)
        self.assertEqual(set(reply["window"]), {"kind", "used_pct", "resets_at", "source"})
        self.assertIsInstance(reply["end_ms"], int)
        self.assertLess(abs(reply["observed_at_ms"] - time.time() * 1000), 60000)
        self.assertEqual(self.fx.lines("calls"), ["models", "agent"])
        profile = str(self.fx.auth().parent.parent)
        self.assertEqual(self.fx.lines("agent_home"), [profile])  # the holder's own profile, not the console's
        after = auth.stat()
        self.assertEqual((after.st_ino, after.st_size, after.st_mtime_ns), (before.st_ino, before.st_size, before.st_mtime_ns))
        log = self.out.getvalue()
        self.assertIn('"op":"kvota"', log)
        self.assertIn('"result":"ok"', log)
        for secret in ("SuperGrok", "ucet-7Q2Z", "12.3", "1000"):
            self.assertNotIn(secret, log)
            self.assertNotIn(secret, json.dumps({k: v for k, v in reply.items() if k != "window"}))
        self.assertNotIn(b"ucet-7Q2Z", self.fx.journal())
        self.assertTrue(gone(self.fx.cli_pids()[0]))

    def test_optional_plan_uses_same_profile_and_rechecks_assignment(self):
        self.signed_in()
        binding = ("subscription", 1, 2, 3, 4, 5)
        with mock.patch.object(self.fx.handler, "plan_binding", return_value=binding) as lookup:
            reply = read_json(ask(self.fx, "kvota_plan"))
        self.assertEqual(lookup.call_count, 2)
        self.assertEqual(set(reply), {"window", "observed_at_ms", "end_ms", "plan"})
        self.assertEqual(reply["plan"], "SuperGrok")
        self.assertEqual(self.fx.lines("agent_home"), [str(self.fx.auth().parent.parent)])
        self.assertNotIn("SuperGrok", self.out.getvalue())
        with mock.patch.object(self.fx.handler, "plan_binding", side_effect=[binding, ("subscription", 9, 2, 3, 4, 5)]):
            self.assertEqual(read_json(ask(self.fx, "kvota_plan")), {"error": "neplatne_spojenie"})

    @staticmethod
    def assignment(mode="subscription", generation=3, connection=CID):
        return dict(mode=mode, generation=generation, connection=connection,
                    owner=2, project=4, thread=5, agent=6)

    def test_static_holder_without_plan_binding_keeps_legacy_window(self):
        self.signed_in()
        with mock.patch.object(L, "unix_login", return_value="holder"), mock.patch.object(L.reg, "grok_assignment") as assign:
            for outcome in (None, OSError("fixture: registrar unavailable"), self.assignment(mode="api")):
                with self.subTest(outcome=type(outcome)):
                    if isinstance(outcome, Exception):
                        assign.side_effect = outcome
                    else:
                        assign.side_effect = None
                        assign.return_value = outcome
                    reply = read_json(ask(self.fx, "kvota_plan"))
                    self.assertEqual(set(reply), {"window", "observed_at_ms", "end_ms"})
                    self.assertEqual(reply["window"]["used_pct"], 12.3)
        self.assertEqual(self.fx.lines("calls").count("agent"), 3)

    def test_dynamic_holder_requires_current_assignment_for_quota_and_plan(self):
        self.signed_in()
        self.fx.cfg.grok["holder"]["connection"] = None
        with mock.patch.object(L, "unix_login", return_value="holder"), mock.patch.object(L.reg, "grok_assignment") as assign:
            assign.return_value = self.assignment()
            self.assertEqual(read_json(ask(self.fx, "kvota_plan"))["plan"], "SuperGrok")
            assign.side_effect = [self.assignment(), self.assignment(), None]
            self.assertEqual(read_json(ask(self.fx, "kvota_plan")), {"error": "neplatne_spojenie"})
            assign.side_effect = None
            assign.return_value = None
            before = len(self.fx.helpers)
            self.assertEqual(read_json(ask(self.fx, "kvota_plan")), {"error": "neplatne_spojenie"})
            self.assertEqual(len(self.fx.helpers), before)

    def test_static_holder_rejects_foreign_or_revoked_binding(self):
        self.signed_in()
        with mock.patch.object(L, "unix_login", return_value="holder"), mock.patch.object(L.reg, "grok_assignment") as assign:
            assign.return_value = self.assignment(connection="aaaaaaaa-bbbb-4ccc-8ddd-000000000076")
            self.assertEqual(read_json(ask(self.fx, "kvota_plan")), {"error": "neplatne_spojenie"})
            self.assertEqual(self.fx.helpers, [])
            assign.side_effect = [self.assignment(), None]
            self.assertEqual(read_json(ask(self.fx, "kvota_plan")), {"error": "neplatne_spojenie"})

    def test_optional_plan_drops_untrusted_labels_but_preserves_quota(self):
        base = {"window": None, "observed_at_ms": 5, "end_ms": None}
        reply = L.HolderLogin.quota_reply(dict(base, plan="someone@example.invalid"), include_plan=True)
        self.assertEqual(reply, base)
        from grok_billing import subscription_plan
        self.assertEqual(subscription_plan({"subscriptionTier": "SuperGrok"}), "SuperGrok")
        self.assertIsNone(subscription_plan({"subscriptionTier": "SuperGrok", "subscription_tier": "Ultra"}))

    def test_foreign_connection_is_refused_and_starts_nothing(self):
        self.signed_in()
        other = "aaaaaaaa-bbbb-4ccc-8ddd-000000000076"
        self.assertEqual(read_json(ask(self.fx, "kvota", other)), {"error": "neplatne_spojenie"})
        self.assertEqual(self.fx.helpers, [])

    def test_signed_out_holder_is_not_measured(self):
        self.fx = Fixture()
        self.fx.scenario(url=URL, billing=billing())
        self.assertEqual(read_json(ask(self.fx, "kvota")), {"error": "nepripravene"})
        self.assertEqual(self.fx.lines("calls"), ["models"])

    def test_timeout_ends_the_measurement_and_the_cli(self):
        self.signed_in(billing_sleep=60)
        with mock.patch.object(L, "QUOTA_SECONDS", 2):
            started = time.monotonic()
            self.assertEqual(read_json(ask(self.fx, "kvota")), {"error": "vyprsalo"})
        self.assertLess(time.monotonic() - started, 15)
        self.assertTrue(gone(self.fx.cli_pids()[0]))
        self.assertEqual(self.fx.handler.measuring, set())

    def test_concurrent_request_gets_prebieha(self):
        self.signed_in(billing_sleep=3)
        first = ask(self.fx, "kvota")
        self.assertTrue(wait_for(lambda: "agent" in self.fx.lines("calls")))
        self.assertEqual(read_json(ask(self.fx, "kvota")), {"error": "prebieha"})
        self.assertEqual(set(read_json(first)), {"window", "observed_at_ms", "end_ms"})
        self.assertEqual(self.fx.lines("calls").count("agent"), 1)

    def test_busy_profile_is_an_error_not_a_window(self):
        self.signed_in()
        read_json(ask(self.fx, "stav"))  # cache the sign-in, then hold the profile like a running turn
        with self.fx.application().locked_profile():
            self.assertEqual(read_json(ask(self.fx, "kvota")), {"error": "zlyhanie"})
        self.assertNotIn("agent", self.fx.lines("calls"))

    def test_helper_values_outside_the_allowlist_are_refused(self):
        bad = [{"window": None, "observed_at_ms": 1, "end_ms": None, "plan": "SuperGrok"},
               {"window": {"kind": "credits", "used_pct": 1.0, "resets_at": 5, "source": "device_app", "x": 1},
                "observed_at_ms": 1, "end_ms": None},
               {"window": None, "observed_at_ms": "1", "end_ms": None}]
        for event in bad:
            with self.subTest(event=event), self.assertRaises(L.LoginRefused):
                L.HolderLogin.quota_reply(event)
        self.assertEqual(L.HolderLogin.quota_reply({"window": None, "observed_at_ms": 5, "end_ms": None}),
                         {"window": None, "observed_at_ms": 5, "end_ms": None})

    def test_claude_launcher_has_no_quota(self):
        self.fx = Fixture(provider="claude")
        self.assertEqual(read_json(ask(self.fx, "kvota")), {"error": "denied"})
        self.assertEqual(self.fx.helpers, [])


SUBJECT = "user-7Q2Z-subject"
EMAIL = "vlastnik-7q2z@example.invalid"
AUTH_INFO = {"methodId": "cached_token", "principalType": "User", "principalId": SUBJECT, "email": EMAIL}


class QuotaDetailTest(unittest.TestCase):
    """2001247 op "kvota_detail": bound to the current subscription binding; the window is dropped with the binding,
    only the detail with a refused billing read. The console compares the binding with its own snapshot."""
    setUp, tearDown, signed_in = QuotaTest.setUp, QuotaTest.tearDown, QuotaTest.signed_in
    assignment = staticmethod(QuotaTest.assignment)

    def assigned(self, *answers):
        if not answers:
            answers = (self.assignment(),)
        patches = [mock.patch.object(L, "unix_login", return_value="holder"),
                   mock.patch.object(L.reg, "grok_assignment",
                                     **({"return_value": answers[0]} if len(answers) == 1 else {"side_effect": list(answers)}))]
        for one in patches:
            one.start()
            self.addCleanup(one.stop)
        return patches[1]

    def test_detail_reply_carries_binding_and_allowlisted_detail(self):
        self.signed_in(auth_info=AUTH_INFO)
        self.assigned()
        reply = read_json(ask(self.fx, "kvota_detail"))
        self.assertEqual(set(reply), {"window", "observed_at_ms", "end_ms", "detail", "binding", "profile_generation"})
        self.assertEqual(reply["binding"], {"connection": CID, "generation": 3, "owner": 2, "project": 4, "thread": 5,
                                            "agent": 6, "mode": "subscription",
                                            "holder": hashlib.sha256(b"nexus-holder/holder-grok").hexdigest()})
        self.assertEqual(reply["profile_generation"], 0)
        self.assertEqual(reply["window"]["used_pct"], 12.3)
        detail = reply["detail"]
        self.assertEqual(set(detail), {"plan", "start_ms", "end_ms", "cycle", "monthlyLimit", "used", "on_demand_enabled",
                                       "registration"})
        self.assertEqual((detail["plan"], detail["cycle"], detail["monthlyLimit"], detail["used"]),
                         ("SuperGrok", "monthly", 1000, 123))
        self.assertIs(detail["on_demand_enabled"], False)
        self.assertEqual(detail["registration"], {"subject": SUBJECT, "email": EMAIL})
        self.assertEqual(detail["end_ms"], reply["end_ms"])
        self.assertNotIn("ucet-7Q2Z", json.dumps(reply))
        self.assertEqual(self.fx.lines("calls"), ["models", "agent", "auth_info"])  # one ACP process, billing first
        self.assertEqual(L.reg.grok_assignment.call_count, 2)  # before and after the measurement
        self.assertLessEqual(len(json.dumps(reply)) + 1, L.QUOTA_REPLY_LIMIT)
        log = self.out.getvalue()
        self.assertIn('"op":"kvota_detail"', log)
        self.assertIn('"result":"ok"', log)
        for secret in (SUBJECT, EMAIL, "SuperGrok", "ucet-7Q2Z"):
            self.assertNotIn(secret, log)
            self.assertNotIn(secret.encode(), self.fx.journal())
        # R7 2001247: the registration leaves only in the reply; no file of the holder tree (profile, owner state,
        # helper journal, CLI notes) holds it. scenario.json is the input of the synthetic CLI itself.
        for path in self.fx.dir.rglob("*"):
            if path.is_file() and not path.is_symlink() and path.name != "scenario.json":
                data = path.read_bytes()
                for secret in (SUBJECT, EMAIL):
                    self.assertNotIn(secret.encode(), data, str(path))
        self.assertTrue(gone(self.fx.cli_pids()[0]))

    def test_binding_change_or_revocation_during_measurement_drops_the_window(self):
        self.signed_in(auth_info=AUTH_INFO)
        for after in (self.assignment(generation=4), None, self.assignment(mode="api"),
                      self.assignment(connection="aaaaaaaa-bbbb-4ccc-8ddd-000000000076"), OSError("fixture")):
            with self.subTest(after=after):
                with mock.patch.object(L, "unix_login", return_value="holder"), \
                        mock.patch.object(L.reg, "grok_assignment", side_effect=[self.assignment(), after]):
                    self.assertEqual(read_json(ask(self.fx, "kvota_detail")), {"error": "neplatne_spojenie"})
        self.assertEqual(self.fx.lines("calls").count("agent"), 5)

    def test_without_a_current_subscription_binding_nothing_is_measured(self):
        self.signed_in()
        for before in (None, self.assignment(mode="api"), self.assignment(connection="aaaaaaaa-bbbb-4ccc-8ddd-000000000076"),
                       self.assignment(generation=0), OSError("fixture")):
            with self.subTest(before=before):
                with mock.patch.object(L, "unix_login", return_value="holder"), \
                        mock.patch.object(L.reg, "grok_assignment",
                                          **({"side_effect": before} if isinstance(before, Exception) else {"return_value": before})):
                    self.assertEqual(read_json(ask(self.fx, "kvota_detail")), {"error": "neplatne_spojenie"})
        self.assertEqual(self.fx.helpers, [])

    def test_sign_in_during_measurement_drops_the_window(self):
        self.signed_in()
        handler = self.fx.handler

        calls = []

        def answer(*_args):
            calls.append(1)
            if len(calls) == 2:  # after the measurement: a sign-in began meanwhile
                with handler.lock:
                    handler.attempt["holder"] = handler.attempt.get("holder", 0) + 1
            return self.assignment()
        with mock.patch.object(L, "unix_login", return_value="holder"), \
                mock.patch.object(L.reg, "grok_assignment", side_effect=answer):
            self.assertEqual(read_json(ask(self.fx, "kvota_detail")), {"error": "nepripravene"})

    def test_unauthenticated_billing_or_refused_identity_keeps_the_window(self):
        self.signed_in(auth_info=dict(AUTH_INFO, methodId="api_key"))
        self.assigned()
        reply = read_json(ask(self.fx, "kvota_detail"))
        self.assertEqual(reply["window"]["used_pct"], 12.3)
        self.assertNotIn("registration", reply["detail"])
        self.fx.scenario(url=URL, billing={"subscription_tier": "SuperGrok"}, auth_info=AUTH_INFO)
        reply = read_json(ask(self.fx, "kvota_detail"))
        self.assertEqual(set(reply), {"window", "observed_at_ms", "end_ms", "binding", "profile_generation"})
        self.assertEqual(self.fx.lines("calls")[-1], "agent")  # the second ACP read no identity without authenticated billing

    def test_foreign_or_unknown_detail_drops_only_the_detail(self):
        base = {"window": None, "observed_at_ms": 5, "end_ms": None}
        good = {"plan": "SuperGrok", "used": 1, "registration": {"subject": SUBJECT, "email": EMAIL}}
        self.assertEqual(L.HolderLogin.quota_reply(dict(base, detail=good), detail=True), dict(base, detail=good))
        for bad in ({"plan": "someone@example.invalid"}, {"userId": "ucet-7Q2Z"}, {"used": -1}, {"used": True},
                    {"cycle": "daily"}, {"unified": 1}, {"registration": {"subject": SUBJECT}},
                    {"registration": {"subject": SUBJECT, "email": "a@b@c"}}, ["plan"], "x"):
            with self.subTest(bad=bad):
                self.assertEqual(L.HolderLogin.quota_reply(dict(base, detail=bad), detail=True), base)
        with self.assertRaises(L.LoginRefused):  # an op without detail never accepts one
            L.HolderLogin.quota_reply(dict(base, detail=good))
        codex = {"windows": [], "observed_at": 5}
        self.assertEqual(L.HolderLogin.quota_reply(codex, "codex", detail=True), codex)

    def test_codex_slot_asks_its_own_binding_and_measures_without_detail(self):
        self.signed_in()
        with mock.patch.object(L, "unix_login", return_value="holder"), \
                mock.patch.object(L.reg, "grok_assignment", return_value=self.assignment()) as assign, \
                mock.patch.object(self.fx.handler, "holder", return_value="holder"), \
                mock.patch.object(self.fx.handler, "state", return_value={"stav": "OVERENE", "dovod": "ok"}):
            self.fx.cfg.grok["holder"]["provider"] = "codex"
            with mock.patch.object(self.fx.handler, "start", side_effect=OSError("fixture: no codex helper")) as start:
                self.assertEqual(read_json(ask(self.fx, "kvota_detail")), {"error": "zlyhanie"})
        self.assertEqual(assign.call_args_list[0], mock.call("holder", "codex"))
        self.assertEqual(start.call_args[0][1], "kvota")  # the Codex helper op, never Grok's detail

    def test_old_ops_are_unchanged(self):
        self.signed_in(auth_info=AUTH_INFO)
        self.assertEqual(set(read_json(ask(self.fx, "kvota"))), {"window", "observed_at_ms", "end_ms"})
        self.assertNotIn("auth_info", self.fx.lines("calls"))

    # --- R7 2001247 kolo 1 -------------------------------------------------------------------------------------
    def pinned_context(self, thread=7, **changes):
        return dict(dict(v=1, session="s", connection=CID, generation=3, owner=2, project=4, thread=thread, agent=6,
                         mode="subscription"), **changes)

    def test_r7_n2_pinned_holder_bound_only_in_its_project_thread_keeps_the_window(self):
        """Nález 2: the pinned connection's exact live binding (connection and thread from /etc), no canonical
        assignment asked; a change or loss of that binding drops the measurement as before."""
        self.signed_in(auth_info=AUTH_INFO)
        self.fx.cfg.grok["holder"]["thread"] = 7
        with mock.patch.object(L, "unix_login", return_value="holder"), \
                mock.patch.object(L.reg, "grok_assignment", side_effect=AssertionError("canonical asked")), \
                mock.patch.object(L.reg, "grok_context", side_effect=lambda *a: self.pinned_context()) as context:
            reply = read_json(ask(self.fx, "kvota_detail"))
        self.assertNotIn("error", reply)
        self.assertEqual(reply.get("binding"), {"connection": CID, "generation": 3, "owner": 2, "project": 4, "thread": 7,
                                            "agent": 6, "mode": "subscription",
                                            "holder": hashlib.sha256(b"nexus-holder/holder-grok").hexdigest()})
        self.assertEqual(reply["window"]["used_pct"], 12.3)
        self.assertEqual(context.call_args_list, [mock.call("holder", CID, 7)] * 2)  # before and after
        for after in (self.pinned_context(generation=4), self.pinned_context(mode="api"),
                      L.reg.BindingGone("bridge_unavailable"), OSError("fixture")):
            with self.subTest(after=after):
                with mock.patch.object(L, "unix_login", return_value="holder"), \
                        mock.patch.object(L.reg, "grok_context", side_effect=[self.pinned_context(), after]):
                    self.assertEqual(read_json(ask(self.fx, "kvota_detail")), {"error": "neplatne_spojenie"})
        with mock.patch.object(L, "unix_login", return_value="holder"), \
                mock.patch.object(L.reg, "grok_context", side_effect=L.reg.BindingGone("bridge_unavailable")):
            calls = self.fx.lines("calls").count("agent")
            self.assertEqual(read_json(ask(self.fx, "kvota_detail")), {"error": "neplatne_spojenie"})
            self.assertEqual(self.fx.lines("calls").count("agent"), calls)  # no binding, nothing measured

    def test_r7_n2_codex_slot_of_a_pinned_holder_asks_its_own_context(self):
        self.signed_in()
        self.fx.cfg.grok["holder"].update(thread=7, provider="codex")
        with mock.patch.object(L, "unix_login", return_value="holder"), \
                mock.patch.object(L.reg, "grok_context", side_effect=lambda *a: self.pinned_context()) as context, \
                mock.patch.object(self.fx.handler, "holder", return_value="holder"), \
                mock.patch.object(self.fx.handler, "state", return_value={"stav": "OVERENE", "dovod": "ok"}), \
                mock.patch.object(self.fx.handler, "start", side_effect=OSError("fixture: no codex helper")):
            self.assertEqual(read_json(ask(self.fx, "kvota_detail")), {"error": "zlyhanie"})
        self.assertEqual(context.call_args_list[0], mock.call("holder", CID, 7, "codex"))

    def test_r7_n3_valid_unicode_registration_over_1024_bytes_keeps_window_and_detail(self):
        """Nález 3: a valid registration whose ASCII helper line exceeds 1 024 B; the worst valid case fits both
        the helper limit and the console reply limit."""
        import grok_billing
        cases = (("\U0001F600" * 60 + "@" + "\U0001F600" * 60, SUBJECT),
                 ("\U0001F600" * 63 + "@" + "\U0001F600" * 64, "S" + "x" * 127))
        for index, (email, subject) in enumerate(cases):
            info = dict(AUTH_INFO, email=email, principalId=subject)
            self.assertEqual(grok_billing._registration(info), (subject, email))  # valid by the producer's rule
            with self.subTest(length=len(email)):
                if index:
                    self.fx.close()
                self.signed_in(auth_info=info)
                self.assigned()
                reply = read_json(ask(self.fx, "kvota_detail"))
                self.assertNotIn("error", reply)
                self.assertEqual(reply["window"]["used_pct"], 12.3)
                self.assertEqual(reply["detail"]["registration"], {"subject": subject, "email": email})
                helper = {key: reply[key] for key in ("window", "observed_at_ms", "end_ms", "detail")}
                line = len(json.dumps(helper, separators=(",", ":"))) + 1
                self.assertGreater(line, L.HELPER_LIMIT)
                self.assertLessEqual(line, L.QUOTA_DETAIL_HELPER_LIMIT)
                self.assertLessEqual(len(json.dumps(reply)) + 1, L.QUOTA_REPLY_LIMIT)

    def test_r7_n3_other_helper_ops_keep_the_1024_byte_limit(self):
        self.assertEqual(L.HELPER_LIMIT, 1024)
        r, w = os.pipe()
        os.write(w, b"{" + b" " * 1100 + b"}\n")
        os.close(w)
        child = SimpleNamespace(stdout=os.fdopen(r, "rb"))
        try:
            with self.assertRaises(L.LoginRefused) as refused:
                L.helper_line(child, 5)
            self.assertEqual(str(refused.exception), "pomocnik_vystup")
        finally:
            child.stdout.close()

    def test_r7_n4_identity_timeout_across_the_reset_keeps_the_billing_window(self):
        """Nález 4: billing answers 500 ms before the reset, the optional identity read (at most 1 s) times out after
        it; the window and observed_at_ms belong to the billing answer."""
        self.signed_in(auth_info=AUTH_INFO, auth_info_sleep=2.6, billing_end_in_ms=500)
        self.assigned()
        reply = read_json(ask(self.fx, "kvota_detail"))
        self.assertNotIn("error", reply)
        self.assertIsNotNone(reply["window"])
        self.assertEqual(reply["window"]["used_pct"], 12.3)
        self.assertLess(reply["observed_at_ms"], reply["end_ms"])
        self.assertNotIn("registration", reply["detail"])  # the identity read itself timed out
        self.assertEqual(self.fx.lines("calls")[-1], "auth_info")


class WorkFlagTest(unittest.TestCase):
    def test_flag_parsing_keeps_existing_configurations(self):
        grok = pwd.struct_passwd(("grok-holder", "x", 4243, 4243, "", "/home/grok", "/usr/sbin/nologin"))
        base = dict(name=grok.pw_name, provider="grok", connection=CID, thread=3, account=1,
                    owner_state="/home/grok/state")
        with mock.patch.object(pwd, "getpwnam", return_value=grok):
            self.assertEqual(L.Config({"holders": [base]}, "grok").work, {"grok-holder": True})
            self.assertEqual(L.Config({"holders": [dict(base, work=False)]}, "grok").work, {"grok-holder": False})
            with self.assertRaises(ValueError):
                L.Config({"holders": [dict(base, work="no")]}, "grok")

    def test_work_false_serves_login_but_starts_no_cycle(self):
        fx = Fixture(work=False, start_listener=False)
        out = io.StringIO()
        try:
            registrar = SimpleNamespace(pw_name=L.reg.GROK_REGISTRAR)
            console = SimpleNamespace(pw_uid=os.getuid())

            class Done(Exception):
                pass

            def serve_forever():
                # The service now serves only login.sock: a full login works and no cycle ran.
                conn = ask(fx)
                self.assertEqual(read_json(conn)["code"], MARKER)
                self.assertEqual(read_json(conn)["stav"], "OVERENE")
                raise Done

            with (contextlib.redirect_stdout(out),
                  mock.patch.object(L.os, "getuid", return_value=4000), mock.patch.object(L.os, "geteuid", return_value=4000),
                  mock.patch.object(L.pwd, "getpwuid", return_value=registrar),
                  mock.patch.object(L.pwd, "getpwnam", return_value=console),
                  mock.patch.object(L.Config, "load", return_value=fx.cfg),
                  mock.patch.object(L.seccomp, "install"),
                  mock.patch.object(L, "listener"),
                  mock.patch.object(L, "login_server", return_value=fx.srv),
                  mock.patch.object(L, "login_listener", fx.listen),
                  mock.patch.object(L, "HolderLogin", return_value=fx.handler),
                  mock.patch.object(L, "cycle") as cycle,
                  mock.patch.object(L, "serve_forever", serve_forever),
                  mock.patch.object(L.signal, "signal")):
                fx.cfg.range = (61000, 61999)
                fx.cfg.socket = fx.dir / "launch.sock"
                with self.assertRaises(Done):
                    L.main()
            cycle.assert_not_called()
            self.assertNotIn(MARKER, out.getvalue())
        finally:
            fx.close()


OTHER = "aaaaaaaa-bbbb-4ccc-8ddd-000000000086"


def assigned(cid):
    return dict(v=1, session="s", connection=cid, generation=1, owner=1, project=1, thread=3, agent=7,
                mode="subscription")


class AssignedHolderTest(unittest.TestCase):
    """R2-P132: a Grok holder without a pinned connection; the database names its one assignment."""

    def setUp(self):
        self.out = io.StringIO()
        self.redirect = contextlib.redirect_stdout(self.out)
        self.redirect.__enter__()
        self.fx = None

    def tearDown(self):
        self.redirect.__exit__(None, None, None)
        if self.fx:
            self.fx.close()

    def dynamic(self, answer):
        self.fx = Fixture()
        self.fx.cfg.grok["holder"]["connection"] = None
        patch = mock.patch.object(L.reg, "grok_assignment", side_effect=answer)
        patch.start()
        self.addCleanup(patch.stop)

    def test_login_only_for_the_assigned_connection(self):
        self.dynamic(lambda holder: assigned(CID))
        conn = ask(self.fx)
        self.assertEqual(read_json(conn)["code"], MARKER)
        self.assertEqual(read_json(conn)["stav"], "OVERENE")
        self.assertTrue(self.fx.wake["holder"].is_set())

    def test_other_connection_is_not_prepared(self):
        self.dynamic(lambda holder: assigned(OTHER))
        self.assertEqual(read_json(ask(self.fx)), {"error": "nepripravene"})
        self.assertEqual(self.fx.helpers, [])

    def test_no_assignment_or_mismatch_is_not_prepared(self):
        for answer in (lambda holder: None, L.reg.HolderMismatch(), RuntimeError("db")):
            with self.subTest(answer=answer):
                self.dynamic(answer if callable(answer) else mock.Mock(side_effect=answer))
                self.assertEqual(read_json(ask(self.fx, op="stav")), {"error": "nepripravene"})
                self.assertEqual(self.fx.helpers, [])
                self.fx.close()
                self.fx = None

    def test_cycle_waits_without_assignment_and_stops_on_mismatch(self):
        cfg = SimpleNamespace(holders={"h": SimpleNamespace(pw_uid=4000, pw_gid=4000, pw_dir="/nonexistent")},
                              grok={"h": dict(connection=None, thread=None, account=1, owner_state="/x")},
                              range=(61000, 61999))
        with mock.patch.object(L, "spawn") as spawn:
            with mock.patch.object(L.reg, "grok_assignment", return_value=None):
                self.assertEqual(L.cycle(cfg, "h"), "no_assignment")
            with mock.patch.object(L.reg, "grok_assignment", side_effect=L.reg.HolderMismatch()):
                self.assertEqual(L.cycle(cfg, "h"), "holder_mismatch")
            spawn.assert_not_called()
        self.assertIn('"event":"holder_mismatch"', self.out.getvalue())
        wake = threading.Event(); wake.set()
        self.assertEqual(L.wait_cycle("no_assignment", 5, wake), L.AUTH_WAIT)
        self.assertFalse(wake.is_set())

    def test_config_shapes(self):
        nobody = pwd.getpwnam("nobody")
        base = dict(name="nobody", provider="grok", account=1, owner_state="/home/x/.local/state/redimo-nexus")
        with mock.patch.object(L.pwd, "getpwnam", return_value=nobody):
            cfg = L.Config({"holders": [base]}, "grok")
            self.assertIsNone(cfg.grok["nobody"]["connection"])
            self.assertTrue(cfg.work["nobody"])
            pinned = L.Config({"holders": [dict(base, connection=CID, thread=3, work=False)]}, "grok")
            self.assertEqual(pinned.grok["nobody"]["connection"], CID)
            for bad in (dict(base, work=False), dict(base, connection=CID), dict(base, thread=3)):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    L.Config({"holders": [bad]}, "grok")
        # A Grok launcher with only the Claude holder string waits idle; the Claude launcher still refuses empty.
        self.assertEqual(L.Config({"holders": ["root"]}, "grok").holders, {})
        with self.assertRaisesRegex(ValueError, "config_empty"):
            L.Config({"holders": []}, "claude")

    def test_main_without_grok_holder_stays_idle(self):
        class Done(Exception):
            pass
        registrar = SimpleNamespace(pw_name=L.reg.GROK_REGISTRAR)
        cfg = SimpleNamespace(holders={}, grok={}, work={}, provider="grok", range=(61000, 61999))
        with (mock.patch.object(L.os, "getuid", return_value=4000), mock.patch.object(L.os, "geteuid", return_value=4000),
              mock.patch.object(L.pwd, "getpwuid", return_value=registrar),
              mock.patch.object(L.Config, "load", return_value=cfg),
              mock.patch.object(L.seccomp, "install") as install,
              mock.patch.object(L, "serve_forever", side_effect=Done)):
            with self.assertRaises(Done):
                L.main()
        install.assert_not_called()
        self.assertIn('"event":"launcher_idle"', self.out.getvalue())


class CodexSlotTest(unittest.TestCase):
    """R6a-CX: the Codex profile of the same holder is the slot "<name>+codex"; Grok calls keep their arguments."""

    def config(self, *items):
        nobody = pwd.getpwnam("nobody")
        with mock.patch.object(L.pwd, "getpwnam", return_value=nobody):
            return L.Config({"holders": list(items)}, "grok")

    def item(self, provider, **extra):
        return dict(name="nobody", provider=provider, account=1, owner_state="/home/x/.local/state/redimo-nexus", **extra)

    def test_one_grok_and_one_codex_slot_per_holder(self):
        cfg = self.config(self.item("grok"), self.item("codex"))
        self.assertEqual(sorted(cfg.holders), ["nobody", "nobody+codex"])
        self.assertEqual(cfg.grok["nobody+codex"]["provider"], "codex")
        self.assertEqual(L.unix_login("nobody+codex"), "nobody")
        self.assertEqual(L.unix_login("nobody"), "nobody")
        for bad in ((self.item("codex"), self.item("codex")), (self.item("grok"), self.item("grok")),
                    (self.item("codex", connection=CID),)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.config(*bad)
        # Another login with the same uid stays refused.
        with self.assertRaises(ValueError):
            self.config(self.item("grok"), dict(self.item("codex"), name="daemon"))

    def test_login_socket_finds_the_codex_slot_and_grok_keeps_its_call(self):
        cfg = self.config(self.item("grok"), self.item("codex"))
        other = "aaaaaaaa-bbbb-4ccc-8ddd-000000000099"
        answer = mock.Mock(side_effect=lambda login, *provider: assigned(CID if provider == ("codex",) else other))
        with mock.patch.object(L.reg, "grok_assignment", answer):
            login = L.HolderLogin(cfg, {}, console_uid=0)
            self.assertEqual(login.holder(CID), "nobody+codex")
            self.assertEqual(login.holder(other), "nobody")
        self.assertIn(mock.call("nobody"), answer.call_args_list)
        self.assertIn(mock.call("nobody", "codex"), answer.call_args_list)
        self.assertTrue(all(c in (mock.call("nobody"), mock.call("nobody", "codex")) for c in answer.call_args_list))


WRITER = 'import sys, time\nwhile True:\n    sys.stdout.write("progress\\n"); sys.stdout.flush(); time.sleep(0.05)\n'


class RevokeTest(unittest.TestCase):
    """R6a-CX: a registered bridge cycle ends when its binding ends, also while waiting for an answer."""

    def test_ask_ends_when_the_binding_ends(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addCleanup(child.kill)
        calls = []
        def alive():
            calls.append(1)
            return len(calls) < 2
        app = L.Provider(child, b"", grok=True)
        start = time.monotonic()
        with mock.patch.object(L, "REVOKE_CHECK_SECONDS", 0.2), self.assertRaises(L.Revoked):
            app.ask("text", seconds=30, alive=alive)
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(len(calls), 2)

    def test_ask_ends_when_the_binding_ends_while_the_client_keeps_writing(self):
        child = subprocess.Popen([sys.executable, "-c", WRITER], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addCleanup(child.kill)
        calls = []
        def alive():
            calls.append(1)
            return len(calls) < 2
        start = time.monotonic()
        with mock.patch.object(L, "REVOKE_CHECK_SECONDS", 0.3), self.assertRaises(L.Revoked):
            L.Provider(child, b"", grok=True).ask("text", seconds=30, alive=alive)
        self.assertLess(time.monotonic() - start, 5)

    def test_binding_ended_only_when_the_registrar_says_so(self):
        ctx = dict(connection=CID, thread=3, generation=7, owner=1, project=1, agent="codex", mode="rw")
        same = dict(ctx)
        with mock.patch.object(L.reg, "grok_context", return_value=same):
            self.assertFalse(L.binding_ended("majitel", ctx, ("codex",)))
        with mock.patch.object(L.reg, "grok_context", return_value=dict(ctx, generation=8)):
            self.assertTrue(L.binding_ended("majitel", ctx, ("codex",)))
        with mock.patch.object(L.reg, "grok_context", side_effect=L.reg.BindingGone("bridge_unavailable")):
            self.assertTrue(L.binding_ended("majitel", ctx, ("codex",)))
        with mock.patch.object(L.reg, "grok_context", side_effect=L.reg.Unavailable("bridge_unavailable")):
            self.assertFalse(L.binding_ended("majitel", ctx, ("codex",)))
        with mock.patch.object(L.reg, "grok_context", side_effect=OSError("socket")):
            self.assertFalse(L.binding_ended("majitel", ctx, ("codex",)))

    def test_ask_without_check_keeps_the_plain_timeout(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addCleanup(child.kill)
        with self.assertRaises(TimeoutError):
            L.Provider(child, b"", grok=True).ask("text", seconds=0.3)

    def test_binding_alive_compares_the_pinned_context_and_fails_closed(self):
        ctx = dict(v=1, session="s1", connection=CID, generation=CID, owner=1, project=1, thread=3, agent=2, mode="subscription")
        same = dict(ctx, session="s2")
        with mock.patch.object(L.reg, "grok_context", return_value=same) as call:
            self.assertTrue(L.binding_alive("nobody", ctx, ("codex",)))
        call.assert_called_once_with("nobody", CID, 3, "codex")
        with mock.patch.object(L.reg, "grok_context", return_value=dict(same, agent=9)):
            self.assertFalse(L.binding_alive("nobody", ctx, ()))
        with mock.patch.object(L.reg, "grok_context", side_effect=RuntimeError("gone")):
            self.assertFalse(L.binding_alive("nobody", ctx, ()))

    def test_first_refusal_retries_soon_and_repeated_refusals_back_off(self):
        wake = threading.Event()
        delays = []
        with mock.patch.object(wake, "wait", side_effect=lambda d: delays.append(d) or False):
            delay, last = L.AUTH_WAIT, "signed_out"  # carried over from the sign-in wait
            for outcome in ("refused", "refused", "refused", "ok", "refused"):
                delay = L.wait_cycle(outcome, L.retry_base(outcome, last, delay), wake)
                last = outcome
        self.assertEqual(delays, [2, 4, 8, 1, 2])
        self.assertEqual(L.retry_base("unavailable", "signed_out", 20), 20)  # other outcomes keep their back-off

    def test_revoked_waits_like_no_assignment(self):
        wake = threading.Event()
        with mock.patch.object(L, "AUTH_WAIT", 0.01):
            self.assertEqual(L.wait_cycle("revoked", 1, wake), 0.01)


if __name__ == "__main__":
    unittest.main(verbosity=2)
