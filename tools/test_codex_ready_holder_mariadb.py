#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Codex chatgpt_device: after the card's selection, its bind to the bridge holder and a verified holder profile,
Onboarding.roster() takes over the selection (same CID) on a disposable, unnetworked MariaDB; then a console
restart (owner_codex_readiness 'suspend') and a second roster().

The database listens only on a Unix socket (--skip-networking, --default-time-zone=+00:00). Schema: the real clean
installation (nexus_migrate.py apply --clean, up to 0085) plus the two Rozhranie 2 units of the holder bridge:
grok-bridge-assign.sql (0086, bridge_grok_holder, from the tree or git cd5acd7f) and holder-bridge-codex.sql (0087,
owner_codex_bridge_bind, from the tree or git 941b3ecf), each into a temporary file. The console account exactly as
init-owner-db.sh creates it (unix_socket, role nexus_owner_console). Through the real OwnerStore of that account:
- the owner's risk terms (risk_owner_decide) and setup via OwnerSetup.change with provider=codex (real procedures);
- the card's login Onboarding.invoke(login codex chatgpt_device) -> codex_select -> owner_codex_bridge_bind:
  holder_missing; holder inserted by root + install-canonical-thread.sh -> bound;
- a fake launcher on a temporary login.sock answers 'stav' (console side: HolderLogin(path, provider='codex'));
- Onboarding.roster() -> takeover -> AgentDispatch.refresh(required=True) -> provider_observations.collect
  (synthetic windows from the same holder socket for the selected CID only, no console read) -> report_local +
  bind_authenticated; controls A (NEOVERENE) and B (OVERENE only for another CID);
- a fresh AgentDispatch.restart() (suspend, changed=1) and a new Onboarding.roster(); then the card's status.
No network, no credentials, no native application (codex_adapter begin/login_state/disconnect raise).
Run as an ordinary (non-root) user: python3 -B tools/test_codex_ready_holder_mariadb.py [--mariadb-prefix /usr]"""
import argparse
from contextlib import contextmanager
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
from unittest.mock import patch
import uuid

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
FOUNDATION = ROOT / "foundation"
sys.path.insert(0, str(FOUNDATION))
# Rozhranie 2 units (in a composed release they are part of the tree; before that they come from git).
UNITS = (("cd5acd7f", "foundation/grok-bridge-assign.sql"),   # 0086: bridge_grok_holder, owner_grok_bridge_bind
         ("941b3ecf", "foundation/holder-bridge-codex.sql"))  # 0087: owner_codex_bridge_bind (needs 0086's table)
FETCH = ("/mnt/devshared/redimo-nexus.git", "refs/heads/rozhranie2/codex-holder-bridge-20261211")
HOLDER = "nxvlastnik-grok"
CARD = dict(action="login", provider="codex", mode="subscription", access_method="chatgpt_device")
SLOT = {"provider_key": "codex", "app_installed": True, "modes": ["subscription"],
        "access": {"methods": [{"id": "chatgpt_device", "nexus_mode": "subscription", "app_installed": True,
                                "flow": "device"}]}}
RESULTS = {"PASS": 0, "FAIL": 0}


def check(condition, label, detail=""):
    RESULTS["PASS" if condition else "FAIL"] += 1
    print(("PASS " if condition else "FAIL ") + label + (("  " + str(detail)) if detail and not condition else ""),
          flush=True)
    return condition


def binary(prefix, *names):
    return next(str(prefix / name) for name in names if (prefix / name).exists())


def unit_text(commit, path):
    if (ROOT / path).is_file():
        return (ROOT / path).read_text()
    have = subprocess.run(["git", "cat-file", "-e", f"{commit}^{{commit}}"], cwd=ROOT, capture_output=True)
    if have.returncode != 0:
        subprocess.run(["git", "fetch", *FETCH], cwd=ROOT, check=True, capture_output=True)
    return subprocess.run(["git", "show", f"{commit}:{path}"], cwd=ROOT, check=True, capture_output=True).stdout.decode()


class FakeLauncher:
    """Simulate status and the two quota windows on the selected holder's login.sock."""

    def __init__(self, path, stav="OVERENE"):
        self.path, self.stav, self.asked = str(path), stav, []
        self.weekly = 40
        self.only = None  # when set: OVERENE only for this connection, NEOVERENE for any other
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(self.path)
        self.srv.listen(8)
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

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
                stav = self.stav if self.only is None or req.get("connection") == self.only else "NEOVERENE"
                if req.get("op") == "stav":
                    answer = {"stav": stav, "dovod": "fixture"}
                elif req.get("op") == "kvota" and stav == "OVERENE" and self.only is not None:
                    now = int(time.time())
                    windows = [dict(window_key=key, window_minutes=minutes, used_percent=used, resets_at=now + 7200)
                               for key, minutes, used in (("primary", 300, 0), ("secondary", 10080, self.weekly))]
                    answer = {"windows": windows, "observed_at": now}
                else:
                    answer = {"error": "denied"}
                conn.sendall((json.dumps(answer) + "\n").encode())

    def close(self):
        self.srv.close()


def run(prefix):
    from maria_owner import OwnerStore
    import onboarding
    from onboarding import Onboarding
    from owner_setup import OwnerSetup
    import agent_dispatch
    import agent_readiness
    import grok_holder_login
    console = pwd.getpwuid(os.getuid()).pw_name
    assert os.getuid() != 0, "run as an ordinary user: the console account must not be root"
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

                def sql(query, check_rc=True):
                    done = subprocess.run([str(shim), "--no-defaults", "--socket=" + str(sock), "--batch",
                                           "--skip-column-names"], input=query, text=True, capture_output=True)
                    assert not check_rc or done.returncode == 0, done.stderr[-1500:]
                    return done.stdout.strip()
                assert sql("SELECT @@skip_networking") == "1"
                tz = sql("SELECT @@global.time_zone")
                check(tz == "+00:00", "server runs with --default-time-zone=+00:00", tz)
                # --- clean installation + 0086 + 0087 -----------------------------------------------------------
                pkg = root / "pkg"
                shutil.copytree(FOUNDATION, pkg, ignore=shutil.ignore_patterns("__pycache__"))
                subprocess.run(["sha256sum", "--strict", "-c", "SHA256SUMS"], cwd=pkg, check=True,
                               stdout=subprocess.DEVNULL)
                release = subprocess.run(["sha256sum", "SHA256SUMS"], cwd=pkg, check=True, capture_output=True,
                                         text=True).stdout.split()[0]
                done = subprocess.run([sys.executable, "-I", "-B", "nexus_migrate.py", "apply", "--clean", "--socket",
                                       str(sock), "--release", release, "--client", str(shim)], cwd=pkg,
                                      capture_output=True, text=True)
                assert done.returncode == 0, (done.stdout[-1500:], done.stderr[-1500:])
                last = sql("USE nexus; SELECT CONCAT(unit_id,' ',file_name,' ',state) FROM schema_migration ORDER BY seq DESC LIMIT 1")
                print("EVIDENCE clean installation, last registered unit: %s" % last, flush=True)
                # Once 0086/0087 are in the manifest (Saturday R6a-CX), the clean installation applies them itself.
                manifest = json.loads((pkg / "schema-migrations.json").read_text())["units"]
                listed = {entry["file"] for entry in manifest}
                check(last.startswith(manifest[-1]["id"] + " "),
                      "clean installation ends with the manifest's last unit %s" % manifest[-1]["id"], last)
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
                grants = sql("SHOW GRANTS FOR nexus_owner_console")
                bind_grant = [line for line in grants.splitlines() if "owner_codex_bridge_bind" in line]
                print("EVIDENCE SHOW GRANTS FOR nexus_owner_console (bind): %s" % bind_grant, flush=True)
                check(len(bind_grant) == 1 and "EXECUTE" in bind_grant[0],
                      "SHOW GRANTS: the console role has EXECUTE on owner_codex_bridge_bind", bind_grant)
                check("owner_codex_readiness" in grants and "readiness_selection_change" in grants,
                      "SHOW GRANTS: owner_codex_readiness and readiness_selection_change")
                store = OwnerStore(str(sock))
                check(store.schema_status()["state"] == "ok", "console OwnerStore: schema register ok",
                      store.schema_status())

                def one(query, args=(), on=None):
                    with (on or store).cursor() as cur:
                        cur.execute(query, args)
                        return cur.fetchone()
                who = one("SELECT USER() AS u, CURRENT_ROLE() AS r")
                print("EVIDENCE console session USER()=%s CURRENT_ROLE()=%s" % (who["u"], who["r"]), flush=True)

                # --- the owner's terms and setup with provider=codex (real procedures) ------------------------
                text = "fixture terms"
                with store.cursor() as cur:
                    cur.execute("CALL risk_owner_decide(%s,SHA2(%s,256),%s,1,0)", (principal, text, text))
                setup = OwnerSetup(store)
                with patch("owner_setup.provider_states", return_value={}):
                    for n, (step, value, extra) in enumerate((("manager_count", 1, {}),
                                                              ("manager_slot", 1, {"provider": "codex"}),
                                                              ("nodes", 1, {}), ("path", "migration", {}))):
                        setup.change(dict(step=step, expected_revision=n, value=value, request_id=str(uuid.uuid4()),
                                          **extra))
                ident = sql("""USE nexus; SELECT CONCAT(COUNT(*),':',
                    SUM(EXISTS(SELECT 1 FROM readiness_personal_slot s WHERE s.provider_id=i.provider_id AND s.agent_id=i.agent_id)))
                    FROM owner_manager_identity i JOIN provider p ON p.id=i.provider_id WHERE p.provider_key='codex'""")
                check(ident == "1:1", "setup procedures created the Codex owner_manager_identity and personal slot",
                      ident)

                def connections():
                    return sql("USE nexus; SELECT COUNT(*) FROM readiness_connection")

                def selected():
                    return sql("""USE nexus; SELECT COALESCE(GROUP_CONCAT(CONCAT(s.connection_id,'/',c.access_method)),'-')
                        FROM readiness_selected s JOIN readiness_connection c ON c.connection_id=s.connection_id""")

                def effects(cid):
                    return sql(f"""USE nexus; SELECT CONCAT(
                        COALESCE((SELECT CONCAT(authenticated,':',availability) FROM readiness_report WHERE connection_id='{cid}'),'none'),
                        '|',(SELECT app.auth_state FROM readiness_connection c JOIN app_client app ON app.id=c.app_id
                             WHERE c.connection_id='{cid}'),
                        '|',(SELECT COUNT(*) FROM owner_manager_thread_live WHERE provider_key='codex' AND connection_id='{cid}'))""")

                def launch_rows(cid):
                    return sql(f"USE nexus; SELECT COUNT(*) FROM bridge_grok_launch WHERE connection_id='{cid}'")

                def codex_state(answer):
                    return [(a["id"], a["state"], a["reason"]) for a in answer["agents"] if a["provider"] == "codex"]

                launcher = FakeLauncher(root / "login.sock", stav="OVERENE")

                def console_onboarding(on):
                    ob = Onboarding(on)
                    ob.codex_holder_login = grok_holder_login.HolderLogin(launcher.path, provider="codex")
                    ob.holder_login = grok_holder_login.HolderLogin(str(root / "no-grok-launcher.sock"))
                    return ob

                binds = []
                real_bind = agent_readiness.bridge_bind

                def recording_bind(cur, cid, provider="grok"):
                    try:
                        result = real_bind(cur, cid, provider)
                    except Exception as exc:
                        binds.append((provider, "error %s" % (exc.args[:1],)))
                        raise
                    binds.append((provider, result))
                    return result

                def quota_calls():
                    return [target for op, target in launcher.asked if op == "kvota"]

                def measured(cid, weekly):
                    return sql(f"""USE nexus; SELECT COUNT(*) FROM seat_limit_window w
                        JOIN readiness_connection c ON c.seat_id=w.seat_id
                        JOIN readiness_report rr ON rr.connection_id=c.connection_id AND rr.measured_at=w.measured_at
                        WHERE c.connection_id='{cid}' AND w.measure_method='readiness:{cid}'
                          AND w.source='device_app' AND w.resets_at > UTC_TIMESTAMP()
                          AND ((w.window_kind='five_hour' AND w.used_pct=0)
                            OR (w.window_kind='weekly' AND w.used_pct={weekly}))""") == "2"

                with patch("onboarding.catalogue", return_value=[SLOT]), \
                        patch("onboarding.agent_readiness.bridge_bind", recording_bind), \
                        patch.object(grok_holder_login, "CODEX_LOGIN_SOCKET", launcher.path), \
                        patch("codex_adapter.read_subscription_windows",
                              side_effect=AssertionError("unexpected console quota")) as console_read, \
                        patch("codex_adapter.begin", side_effect=AssertionError("codex_adapter.begin")), \
                        patch("codex_adapter.login_state", side_effect=AssertionError("codex_adapter.login_state")), \
                        patch("codex_adapter.disconnect", side_effect=AssertionError("codex_adapter.disconnect")):
                    ob = console_onboarding(store)
                    # --- 1. the card's selection; no holder: holder_missing -----------------------------------------
                    answer = ob.invoke(dict(CARD), owner_session="owner-a")
                    cid = answer.get("connection_id")
                    print("EVIDENCE login 1 -> %r; bind=%r; launcher=%r" % (answer, binds, launcher.asked), flush=True)
                    check(isinstance(cid, str) and str(uuid.UUID(cid)) == cid
                          and answer.get("login_state") == "personal_profile_required",
                          "card login (Onboarding.invoke) created the chatgpt_device selection", answer)
                    check(binds == [("codex", "holder_missing")], "bind without bridge_grok_holder: holder_missing",
                          binds)
                    check(launcher.asked == [], "selection asked the launcher nothing", launcher.asked)
                    # --- 2. holder inserted by root; without the system thread: thread_missing ----------------------
                    sql(f"USE nexus; INSERT INTO bridge_grok_holder(login_name) VALUES('{HOLDER}')")
                    answer = ob.invoke(dict(CARD, connection_id=cid), owner_session="owner-a")
                    print("EVIDENCE login 2 (holder) -> %r; bind=%r" % (answer, binds[-1:]), flush=True)
                    check(binds[-1] == ("codex", "thread_missing") and answer.get("connection_id") == cid
                          and answer.get("login_state") == "idle",
                          "holder, clean installation without install-canonical-thread.sh: thread_missing, idle",
                          (binds[-1:], answer))
                    # --- 3. install-canonical-thread.sh (setup-ubuntu.sh step): bound ------------------------------
                    steps = root / "canonical-state"
                    steps.mkdir(mode=0o700)
                    env = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}")
                    done = subprocess.run(["sh", str(FOUNDATION / "install-canonical-thread.sh"), str(sock), str(steps)],
                                          env=env, capture_output=True, text=True)
                    check(done.returncode == 0, "install-canonical-thread.sh succeeded", done.stderr[-800:])
                    answer = ob.invoke(dict(CARD, connection_id=cid), owner_session="owner-a")
                    print("EVIDENCE login 3 -> %r; bind=%r; launch rows=%s; launcher=%r"
                          % (answer, binds[-1:], launch_rows(cid), launcher.asked), flush=True)
                    check(binds[-1] == ("codex", "bound") and launch_rows(cid) == "1",
                          "after holder and system thread: bound, exactly one bridge_grok_launch row",
                          (binds[-1:], launch_rows(cid)))
                    check(answer.get("holder_verified") is True and answer.get("connection_id") == cid,
                          "bound: the holder login reads OVERENE through the launcher", answer)
                    check(not ob.dispatch.confirmed_connection("codex", "subscription", "chatgpt_device"),
                          "card login takes nothing over")
                    sel0, conns0 = selected(), connections()
                    print("EVIDENCE after card selection: selected=%s connections=%s effects=%s"
                          % (sel0, conns0, effects(cid)), flush=True)
                    ob.dispatch.sessions.clear()  # as after a selection made in another console process
                    # --- control A: NOT verified: nothing taken over -----------------------------------------------
                    ob._codex_holder_cache.clear()
                    launcher.stav = "NEOVERENE"
                    roster_a = ob.roster()
                    check(ob.dispatch.sessions.get("codex") is None and not effects(cid).startswith("1:")
                          and codex_state(roster_a) and all(st == "unbound" for _, st, _ in codex_state(roster_a)),
                          "control A: holder NOT verified: no takeover, no authenticated report, Codex 'unbound'",
                          (effects(cid), codex_state(roster_a)))
                    check(not Onboarding.ready("codex", "subscription", "chatgpt_device"),
                          "control A: ready() False without a verified holder profile")
                    # --- control B: verified only for ANOTHER CID ---------------------------------------------------
                    ob._codex_holder_cache.clear()
                    launcher.stav, launcher.only = "OVERENE", str(uuid.uuid4())
                    roster_b = ob.roster()
                    check(ob.dispatch.sessions.get("codex") is None and not effects(cid).startswith("1:")
                          and all(st == "unbound" for _, st, _ in codex_state(roster_b)),
                          "control B: holder verified for another CID: no takeover, Codex 'unbound'",
                          (effects(cid), codex_state(roster_b)))
                    check(selected() == sel0 and connections() == conns0, "controls A/B: selection and CID unchanged")
                    # --- takeover ------------------------------------------------------------------------------------
                    ob._codex_holder_cache.clear()
                    check(not quota_calls() and not console_read.called, "controls A/B: no quota lookup")
                    launcher.only = cid
                    with patch("onboarding.agent_dispatch.agent_readiness.transition",
                               side_effect=AssertionError("transition during takeover")) as tr:
                        roster = ob.roster()
                        check(not tr.called, "roster() takeover made no transition")
                    after = effects(cid)
                    print("EVIDENCE after roster(): report|app|thread=%s roster codex=%s"
                          % (after, codex_state(roster)), flush=True)
                    s = ob.dispatch.sessions.get("codex")
                    check(s is not None and (s.generation, s.confirmed_action, s.bound) == (cid, True, True),
                          "takeover session has the same CID, confirmed_action, bound", s)
                    check(after.startswith("1:ready|"), "1. readiness_report.authenticated=1 for the CID", after)
                    check(after.split("|")[1] == "signed_in", "2. app_client.auth_state='signed_in'", after)
                    check(after.split("|")[2] == "1", "3. owner_manager_thread_live has the Codex row", after)
                    check(codex_state(roster) and all(st != "unbound" for _, st, _ in codex_state(roster)),
                          "4. Codex in the roster is not 'unbound'", codex_state(roster))
                    check(selected() == sel0 == f"{cid}/chatgpt_device" and connections() == conns0,
                          "5. selection and CID unchanged, no new readiness_connection", (sel0, selected()))
                    check(quota_calls() == [cid] and measured(cid, 40) and not console_read.called,
                          "collect: selected holder only, measured zero and weekly usage recorded for this CID")

                    # --- console restart -----------------------------------------------------------------------
                    calls = []
                    restarted = OwnerStore(str(sock))
                    real_cursor = restarted.cursor

                    class Recording:
                        def __init__(self, cur):
                            self.cur, self.pending = cur, None

                        def execute(self, query, args=None):
                            self.pending = args if "owner_codex_readiness" in query else None
                            return self.cur.execute(query, args)

                        def fetchone(self):
                            row = self.cur.fetchone()
                            if self.pending is not None:
                                calls.append((self.pending, row))
                                self.pending = None
                            return row

                        def __getattr__(self, name):
                            return getattr(self.cur, name)

                    @contextmanager
                    def recording_cursor(**kw):
                        with real_cursor(**kw) as cur:
                            yield Recording(cur)
                    onboarding.Onboarding._live = None
                    with patch.object(restarted, "cursor", recording_cursor):
                        error = None
                        try:
                            agent_dispatch.AgentDispatch(restarted).restart()
                        except Exception as exc:
                            error = exc
                    suspended = effects(cid)
                    print("EVIDENCE restart() -> %r; owner_codex_readiness calls=%r; selected=%s effects=%s"
                          % (error, calls, selected(), suspended), flush=True)
                    check(error is None, "restart() raises nothing", repr(error))
                    check(calls == [(("suspend", cid), {"changed": 1})],
                          "restart: owner_codex_readiness('suspend', cid) changed=1", calls)
                    check(selected() == sel0, "restart: the selection stays", selected())
                    check(suspended.startswith("0:offline|unknown|"),
                          "restart: authenticated=0, app_client 'unknown'", suspended)
                    launcher.asked.clear()
                    launcher.weekly = 41
                    ob2 = console_onboarding(OwnerStore(str(sock)))
                    roster2 = ob2.roster()
                    after2 = effects(cid)
                    print("EVIDENCE after restart roster(): report|app|thread=%s roster codex=%s"
                          % (after2, codex_state(roster2)), flush=True)
                    check(after2 == "1:ready|signed_in|1", "after restart: authenticated=1, signed_in, manager thread",
                          after2)
                    check(all(st != "unbound" for _, st, _ in codex_state(roster2)), "after restart: not 'unbound'",
                          codex_state(roster2))
                    check(selected() == sel0 and connections() == conns0, "after restart: same selection and CID",
                          (selected(), connections()))

                    check(quota_calls() == [cid] and measured(cid, 41) and not console_read.called,
                          "after restart: fresh holder request for the same CID and both windows")
                    launcher.asked.clear()
                    # --- a second restart, taken over by the card's status (codex_device('status')) ---------------
                    onboarding.Onboarding._live = None
                    agent_dispatch.AgentDispatch(OwnerStore(str(sock))).restart()
                    check(effects(cid).startswith("0:offline|unknown|"), "second restart suspended again", effects(cid))
                    launcher.weekly = 42
                    ob3 = console_onboarding(OwnerStore(str(sock)))
                    status = ob3.invoke(dict(CARD, action="status"), owner_session="owner-b")
                    after3 = effects(cid)
                    print("EVIDENCE card status after second restart -> %r; report|app|thread=%s" % (status, after3),
                          flush=True)
                    check(status.get("holder_verified") is True and status.get("connection_id") == cid
                          and after3 == "1:ready|signed_in|1",
                          "card status (OVERENE) took the selection over: authenticated=1, signed_in, manager thread",
                          (status, after3))
                    check(selected() == sel0 and connections() == conns0, "card status: same selection and CID")
                    check(quota_calls() == [cid] and measured(cid, 42) and not console_read.called,
                          "card status: fresh holder request for the same CID and both windows")
            finally:
                if launcher:
                    launcher.close()
                onboarding.Onboarding._live = None
                server.terminate()
                server.wait(30)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mariadb-prefix", type=Path, default=Path("/usr"))
    run(parser.parse_args().mariadb_prefix)
    print("RESULT PASS=%d FAIL=%d" % (RESULTS["PASS"], RESULTS["FAIL"]))
    sys.exit(1 if RESULTS["FAIL"] else 0)
