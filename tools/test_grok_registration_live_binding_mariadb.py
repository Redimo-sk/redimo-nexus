#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""2001247 R7 kolo 1 (nález 1 and the missing positive proof): the Grok registration detail is shown only while the
owner's live holder binding exists, checked by the console role itself on a real MariaDB.

Disposable, unnetworked MariaDB (Unix socket only, --default-time-zone=+00:00); the real clean installation (with
unit owner-grok-live-binding.sql); the console account as init-owner-db.sh creates it. The owner's terms and setup
(Codex and Grok), the holder row and install-canonical-thread.sh as in test_codex_holder_chat_route_mariadb.py, then
the Grok card's login (owner_grok_bridge_bind). A fake launcher answers 'stav' OVERENE and 'kvota_detail' with a
window, the binding of exactly the live bridge_grok_launch row and a synthetic registration.
- positive: roster() reads the window through the holder; grok_limits.studio_services(include_registration=True)
  under the console role shows the registration label, the snapshot sees live=1, and owner_limit_cards.snapshot
  keeps the label after its final confirmation;
- nález 1: the agent's scope for the canonical thread ends (the bridge row disappears), the selection, generation,
  owner, agent and canonical thread stay; the window stays, the label disappears from studio_services and from the
  private snapshot, and no '@' is left.
--mutant: the live part of the snapshot is replaced by a constant 1; the nález-1 checks must then fail.
--mutant-holder: the holder reference is not compared; the check of another holder (kolo 2, nález 2) must fail.
No network, no credentials, no native application.
Run as an ordinary (non-root) user: python3 -B tools/test_grok_registration_live_binding_mariadb.py [--mariadb-prefix /usr] [--mutant]"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch
import uuid

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
import test_codex_ready_holder_mariadb as base  # noqa: E402  (shared fixture helpers, unchanged)
from test_codex_ready_holder_mariadb import FOUNDATION, UNITS, HOLDER, CARD, SLOT, check, binary, unit_text, FakeLauncher  # noqa: E402

EMAIL = "owner@example.test"


class DetailLauncher(FakeLauncher):
    """'stav' -> OVERENE; 'kvota_detail' -> self.detail() (None: an older launcher, {"error": "denied"})."""

    def __init__(self, path):
        self.detail = lambda: None
        super().__init__(path, stav="OVERENE")

    def serve(self):
        while True:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            with conn:
                data = b""
                while b"\n" not in data:
                    piece = conn.recv(1024)
                    if not piece:
                        break
                    data += piece
                try:
                    req = json.loads(data.split(b"\n", 1)[0])
                except ValueError:
                    continue
                self.asked.append((req.get("op"), req.get("connection")))
                if req.get("op") == "kvota_detail":
                    answer = self.detail() or {"error": "denied"}
                elif req.get("op") in ("kvota", "kvota_plan"):
                    answer = {"error": "zlyhanie"}
                else:
                    answer = {"stav": self.stav, "dovod": "fixture"}
                conn.sendall((json.dumps(answer) + "\n").encode())


def holder_ref(login):
    """The launcher's opaque holder reference (nexus_bridge_launcher.detail_binding), R7 2001247 kolo 2, nález 2."""
    return hashlib.sha256(("nexus-holder/" + login).encode()).hexdigest()


def run(prefix, mutant):
    from maria_owner import OwnerStore
    from onboarding import Onboarding
    from owner_setup import OwnerSetup
    import agent_readiness
    import grok_holder_login
    import grok_limits
    import owner_limit_cards
    console = pwd.getpwuid(os.getuid()).pw_name
    assert os.getuid() != 0, "run as an ordinary user: the console account must not be root"
    if mutant == "holder":
        assert grok_limits._BINDING_SNAPSHOT.count(" AND BINARY l.holder_ref=BINARY %(holder)s") == 1
        grok_limits._BINDING_SNAPSHOT = grok_limits._BINDING_SNAPSHOT.replace(" AND BINARY l.holder_ref=BINARY %(holder)s", "")
    elif mutant:
        head, sep, _ = grok_limits._BINDING_SNAPSHOT.partition(",\n       (SELECT COUNT(*) FROM owner_grok_live_binding")
        assert sep, "live part not found"
        grok_limits._BINDING_SNAPSHOT = head + ",\n       1 AS live\n"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        root.chmod(0o755)
        data, sock = root / "db", root / "db.sock"
        client = binary(prefix, "bin/mariadb", "bin/mysql")
        shim = root / "admin-client"
        shim.write_text(f'#!/bin/sh\n[ "$1" = --no-defaults ] && shift\nexec {client} --no-defaults --user=root "$@"\n')
        shim.chmod(0o700)
        bindir = root / "bin"
        bindir.mkdir()
        (bindir / "mariadb").symlink_to(shim)
        units = []
        for commit, path in UNITS:
            target = root / Path(path).name
            target.write_text(unit_text(commit, path))
            units.append(target)
        with (root / "db.log").open("wb") as log:
            subprocess.run([binary(prefix, "bin/mariadb-install-db", "bin/mysql_install_db"), "--no-defaults",
                            "--auth-root-authentication-method=normal", "--skip-test-db", "--basedir=" + str(prefix),
                            "--datadir=" + str(data)], stdout=log, stderr=log, check=True)
            server = subprocess.Popen([binary(prefix, "sbin/mariadbd", "bin/mariadbd"), "--no-defaults",
                                       "--skip-networking", "--default-time-zone=+00:00", "--basedir=" + str(prefix),
                                       "--datadir=" + str(data), "--socket=" + str(sock),
                                       "--pid-file=" + str(root / "pid")], stdout=log, stderr=log)
            launcher = None
            try:
                for _ in range(300):
                    if sock.is_socket():
                        break
                    time.sleep(.1)

                def sql(query):
                    done = subprocess.run([str(shim), "--no-defaults", "--socket=" + str(sock), "--batch",
                                           "--skip-column-names"], input=query, text=True, capture_output=True)
                    assert done.returncode == 0, done.stderr[-1500:]
                    return done.stdout.strip()
                assert sql("SELECT @@skip_networking") == "1"
                pkg = root / "pkg"
                shutil.copytree(FOUNDATION, pkg, ignore=shutil.ignore_patterns("__pycache__"))
                subprocess.run(["sha256sum", "--strict", "-c", "SHA256SUMS"], cwd=pkg, check=True, stdout=subprocess.DEVNULL)
                release = subprocess.run(["sha256sum", "SHA256SUMS"], cwd=pkg, check=True, capture_output=True,
                                         text=True).stdout.split()[0]
                done = subprocess.run([sys.executable, "-I", "-B", "nexus_migrate.py", "apply", "--clean", "--socket",
                                       str(sock), "--release", release, "--client", str(shim)], cwd=pkg,
                                      capture_output=True, text=True)
                assert done.returncode == 0, (done.stdout[-1500:], done.stderr[-1500:])
                listed = {entry["file"] for entry in json.loads((pkg / "schema-migrations.json").read_text())["units"]}
                check("owner-grok-live-binding.sql" in listed, "the release carries unit owner-grok-live-binding.sql")
                for unit in units:
                    if unit.name not in listed:
                        sql(unit.read_text())
                principal = f"unix:{os.getuid()}:{console}"
                sql(f"""CREATE USER '{console}'@'localhost' IDENTIFIED VIA unix_socket;
                        GRANT nexus_owner_console TO '{console}'@'localhost';
                        SET DEFAULT ROLE nexus_owner_console FOR '{console}'@'localhost';
                        USE nexus;
                        INSERT INTO risk_owner_install(singleton,instance_id,owner_id,principal)
                        SELECT 1,UUID(),owner_id,'{principal}' FROM owner_thread WHERE thread_key='first'""")
                store = OwnerStore(str(sock))
                text = "fixture terms"
                with store.cursor() as cur:
                    cur.execute("CALL risk_owner_decide(%s,SHA2(%s,256),%s,1,0)", (principal, text, text))
                setup = OwnerSetup(store)
                with patch("owner_setup.provider_states", return_value={}):
                    for n, (step, value, extra) in enumerate((("manager_count", 2, {}),
                                                              ("manager_slot", 1, {"provider": "codex"}),
                                                              ("manager_slot", 2, {"provider": "grok"}),
                                                              ("nodes", 1, {}), ("path", "migration", {}))):
                        setup.change(dict(step=step, expected_revision=n, value=value, request_id=str(uuid.uuid4()),
                                          **extra))
                launcher = DetailLauncher(root / "login.sock")
                grok_holder_login.CODEX_LOGIN_SOCKET = str(root / "no-codex-quota.sock")
                binds = []
                real_bind = agent_readiness.bridge_bind

                def recording_bind(cur, cid, provider="grok"):
                    result = real_bind(cur, cid, provider)
                    binds.append((provider, result))
                    return result

                def forbidden(*args, **kwargs):
                    raise AssertionError("provider or native application reached")
                grok_slot = {"provider_key": "grok", "app_installed": True, "modes": ["subscription"],
                             "access": {"methods": [{"id": "grok_device", "nexus_mode": "subscription",
                                                     "app_installed": True, "flow": "device"}]}}
                grok_card = dict(action="login", provider="grok", mode="subscription", access_method="grok_device")
                with patch("onboarding.catalogue", return_value=[SLOT, grok_slot]), \
                        patch("onboarding.agent_readiness.bridge_bind", recording_bind), \
                        patch.object(grok_holder_login, "LOGIN_SOCKET", launcher.path), \
                        patch("grok_account.begin", side_effect=forbidden), \
                        patch("codex_adapter.begin", side_effect=forbidden), \
                        patch("codex_adapter.login_state", side_effect=forbidden), \
                        patch("codex_adapter.plan", side_effect=forbidden):
                    ob = Onboarding(store)
                    ob.codex_holder_login = grok_holder_login.HolderLogin(launcher.path, provider="codex")
                    ob.holder_login = grok_holder_login.HolderLogin(launcher.path)
                    ob.invoke(dict(CARD), owner_session="owner-a")
                    sql(f"USE nexus; INSERT INTO bridge_grok_holder(login_name) VALUES('{HOLDER}')")
                    steps = root / "canonical-state"
                    steps.mkdir(mode=0o700)
                    env = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}")
                    done = subprocess.run(["sh", str(FOUNDATION / "install-canonical-thread.sh"), str(sock), str(steps)],
                                          env=env, capture_output=True, text=True)
                    check(done.returncode == 0, "install-canonical-thread.sh succeeded", done.stderr[-800:])
                    g = ob.invoke(dict(grok_card), owner_session="owner-a")
                    gcid = g.get("connection_id")
                    live = sql(f"""USE nexus; SELECT CONCAT_WS('|',generation,owner_id,project_id,thread_id,agent_id)
                        FROM bridge_grok_launch WHERE provider_key='grok' AND connection_id='{gcid}'""")
                    check(len(live.splitlines()) == 1, "Grok card login: one live holder binding for the selection",
                          (binds[-2:], g, live))
                    gen, owner, project, thread, agent = map(int, live.split("|"))
                    binding = dict(connection=gcid, generation=gen, owner=owner, project=project, thread=thread,
                                   agent=agent, mode="subscription", holder=holder_ref(HOLDER))
                    print(f"EVIDENCE live binding: {binding}", flush=True)

                    def detail():
                        now_ms = time.time_ns() // 1_000_000
                        end_ms = now_ms + 10 * 86_400_000
                        return {"window": {"kind": "credits", "used_pct": 12.5, "resets_at": end_ms // 1000,
                                           "source": "device_app"},
                                "observed_at_ms": now_ms, "end_ms": end_ms, "binding": dict(binding),
                                "profile_generation": 0,
                                "detail": {"plan": "SuperGrok", "registration": {"subject": "user-1234", "email": EMAIL}}}
                    launcher.detail = detail

                    def card():
                        with store.cursor() as cur:
                            cards = [c for c in grok_limits.studio_services(cur, include_registration=True)
                                     if c["connection_id"] == gcid]
                        return cards[0] if len(cards) == 1 else None

                    def private():
                        snap = owner_limit_cards.snapshot(store, os.getuid(), ob, lambda: True)
                        return [s for s in snap["provider_limits"]["services"]
                                if s["provider_id"] == "grok" and s["connection_id"] == gcid]

                    # --- positive: the console role authorizes the detail of its own live binding ----------------
                    ob.dispatch.sessions.clear()
                    ob.roster()
                    check(("kvota_detail", gcid) in launcher.asked, "the console read 'kvota_detail' for the CID",
                          launcher.asked[-4:])
                    with store.cursor() as cur:
                        cur.execute(grok_limits._BINDING_SNAPSHOT,
                                    dict({k: binding[k] for k in grok_limits._BINDING_KEYS}, cid=gcid,
                                         holder=binding["holder"]))
                        snap = cur.fetchone()
                    print(f"EVIDENCE console snapshot: {snap}", flush=True)
                    check(snap is not None and snap["live"] == 1 and snap["canonical"] == 1 and snap["agents"] == 1,
                          "positive: the console role sees its live binding (live=1, canonical, one agent)", snap)
                    c = card()
                    windows = [w for w in (c or {}).get("windows", []) if w.get("status") == "measured"]
                    account = (c or {}).get("context", {}).get("registration_account")
                    print(f"EVIDENCE positive card: windows={[w.get('window_id') for w in windows]} account={account}", flush=True)
                    check(bool(windows) and account is not None and account.get("label") == EMAIL,
                          "positive: studio_services shows the measured window and the registration label", c)
                    p = private()
                    check(len(p) == 1 and p[0].get("context", {}).get("registration_account", {}).get("label") == EMAIL,
                          "positive: owner_limit_cards keeps the label after its final confirmation", p)

                    # --- R7 kolo 2, nález 2: the same context measured by another holder ---------------------------
                    failed = base.RESULTS["FAIL"]
                    binding["holder"] = holder_ref("other-holder")
                    ob.dispatch.sessions.clear()
                    ob.roster()
                    c = card()
                    windows = [w for w in (c or {}).get("windows", []) if w.get("status") == "measured"]
                    print(f"EVIDENCE other holder card: windows={[w.get('window_id') for w in windows]} "
                          f"context={sorted((c or {}).get('context', {}))}", flush=True)
                    check(c is not None and "registration_account" not in c.get("context", {}) and "@" not in json.dumps(c),
                          "kolo 2 nález 2: another holder's measurement of the same context shows no registration label", c)
                    p = private()
                    check(len(p) == 1 and "registration_account" not in p[0].get("context", {}) and "@" not in json.dumps(p),
                          "kolo 2 nález 2: the private snapshot carries no label of another holder", p)
                    holder_failures = base.RESULTS["FAIL"] - failed
                    binding["holder"] = holder_ref(HOLDER)
                    ob.dispatch.sessions.clear()
                    ob.roster()
                    c = card()
                    check(c is not None and c.get("context", {}).get("registration_account", {}).get("label") == EMAIL,
                          "the label returns with the live holder's own measurement", c)

                    # --- nález 1: the binding ends, the selection stays -------------------------------------------
                    before = sql(f"""USE nexus; SELECT CONCAT_WS('|',(SELECT COUNT(*) FROM readiness_selected WHERE connection_id='{gcid}'),
                        (SELECT generation FROM readiness_connection WHERE connection_id='{gcid}'),
                        (SELECT COUNT(*) FROM owner_canonical_project_thread WHERE thread_id={thread}))""")
                    sql(f"USE nexus; DELETE FROM task_agent_scope WHERE agent_id={agent} AND thread_id={thread}")
                    after = sql(f"""USE nexus; SELECT CONCAT_WS('|',(SELECT COUNT(*) FROM readiness_selected WHERE connection_id='{gcid}'),
                        (SELECT generation FROM readiness_connection WHERE connection_id='{gcid}'),
                        (SELECT COUNT(*) FROM owner_canonical_project_thread WHERE thread_id={thread}))""")
                    gone = sql(f"USE nexus; SELECT COUNT(*) FROM bridge_grok_launch WHERE connection_id='{gcid}'")
                    print(f"EVIDENCE after the scope ended: selection|generation|canonical {before} -> {after}; bridge rows {gone}", flush=True)
                    check(before == after and gone == "0",
                          "setup: the bridge row is gone while selection, generation and canonical thread stay",
                          (before, after, gone))
                    failed = base.RESULTS["FAIL"]
                    c = card()
                    windows = [w for w in (c or {}).get("windows", []) if w.get("status") == "measured"]
                    print(f"EVIDENCE nález 1 card: windows={[w.get('window_id') for w in windows]} "
                          f"context={sorted((c or {}).get('context', {}))}", flush=True)
                    check(bool(windows), "nález 1: the measured window stays (only the detail depends on the binding)", c)
                    check(c is not None and "registration_account" not in c.get("context", {}) and "@" not in json.dumps(c),
                          "nález 1: studio_services shows no registration label once the binding is gone", c)
                    p = private()
                    check(len(p) == 1 and "registration_account" not in p[0].get("context", {})
                          and "@" not in json.dumps(p), "nález 1: the private snapshot carries no label and no '@'", p)
                    mutant_failures = base.RESULTS["FAIL"] - failed
            finally:
                if launcher:
                    launcher.close()
                server.terminate()
                server.wait(timeout=60)
    print(f"RESULT PASS={base.RESULTS['PASS']} FAIL={base.RESULTS['FAIL']}", flush=True)
    if mutant:
        caught = (holder_failures if mutant == "holder" else mutant_failures) > 0
        print("MUTANT CAUGHT" if caught else "MUTANT NOT CAUGHT", flush=True)
        return 0 if caught else 1
    return 1 if base.RESULTS["FAIL"] else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mariadb-prefix", default="/usr")
    parser.add_argument("--mutant", action="store_const", const="live")
    parser.add_argument("--mutant-holder", dest="mutant", action="store_const", const="holder")
    args = parser.parse_args()
    sys.exit(run(Path(args.mariadb_prefix), args.mutant))
