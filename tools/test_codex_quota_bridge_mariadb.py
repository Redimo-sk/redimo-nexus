#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Codex chatgpt_device quota through the bridge launcher: after the console takes over a selection whose holder
profile is verified, refresh() reads the quota windows from the launcher (op 'kvota' on login.sock) because the
console process has no Codex account (codex_adapter.read_subscription_windows -> None, recorded).

Disposable, unnetworked MariaDB (Unix socket only, --skip-networking, --default-time-zone=+00:00): the real clean
installation (nexus_migrate.py apply --clean, up to 0085) plus units 0086 grok-bridge-assign.sql and 0087
holder-bridge-codex.sql (from the tree or from git, as in test_codex_ready_holder_mariadb.py); the console account
exactly as init-owner-db.sh creates it. The card's selection, the holder row and install-canonical-thread.sh as in
test_codex_ready_holder_mariadb.py. A fake launcher on a temporary login.sock answers 'stav' with OVERENE and 'kvota'
with the confirmed Codex shape {"windows":[...], "observed_at": <current time, s>}; the Codex quota socket
(grok_holder_login.CODEX_LOGIN_SOCKET) is patched to that same socket.
- control first: 'kvota' answers {"error":"zlyhanie"} -> takeover, quota_unknown, Codex is not 'ready';
- then 'kvota' answers windows -> seat_limit_window rows 'readiness:<CID>' for the Codex seat, roster
  quota='positive', public_roster state 'ready', same CID;
- freshness: a launcher measurement that takes 1.5 s and stamps observed_at at its end is still accepted;
  a stale stamp (sampled - 3 s) is not (quota_unknown).
No network, no credentials, no native application (codex_adapter begin/login_state/disconnect raise).
Run as an ordinary (non-root) user: cd tools && python3 -B test_codex_quota_bridge_mariadb.py [--mariadb-prefix /usr]"""
import argparse
from datetime import datetime, timezone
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
    """login.sock of the bridge launcher: 'stav' -> the configured state, 'kvota' -> the configured quota answer."""

    def __init__(self, path, stav="OVERENE"):
        self.path, self.stav, self.asked = str(path), stav, []
        self.only = None  # when set: OVERENE only for this connection, NEOVERENE for any other
        self.quota = lambda: {"error": "zlyhanie"}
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
                if req.get("op") == "kvota":
                    answer = self.quota()
                else:
                    stav = self.stav if self.only is None or req.get("connection") == self.only else "NEOVERENE"
                    answer = {"stav": stav, "dovod": "fixture"}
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
    import codex_adapter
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
                windows = []

                def recording_windows():
                    windows.append(None)  # the console process has no Codex account
                    return None

                def seat_windows(cid):
                    return sql(f"""USE nexus; SELECT CONCAT(COUNT(*),':',COALESCE(GROUP_CONCAT(
                        CONCAT(w.window_kind,'/',w.used_pct,'/',w.source,'/',COALESCE(w.resets_at,'-'))
                        ORDER BY w.window_kind),'-'))
                        FROM seat_limit_window w JOIN readiness_connection c ON c.seat_id=w.seat_id
                        JOIN seat st ON st.id=w.seat_id JOIN provider p ON p.id=st.provider_id
                        WHERE c.connection_id='{cid}' AND p.provider_key='codex'
                          AND w.measure_method=CONCAT('readiness:','{cid}')""")

                def readiness(on):
                    with on.cursor() as cur:
                        raw = agent_readiness.roster(cur)
                    return [a for a in raw["agents"] if a["provider"] == "codex"]

                def fresh_roster(on=None):
                    target = on or ob
                    target._codex_holder_cache.clear()
                    target.dispatch.sessions.clear()  # as after a selection made in another console process
                    return target.roster()

                with patch("onboarding.catalogue", return_value=[SLOT]), \
                        patch.object(grok_holder_login, "CODEX_LOGIN_SOCKET", launcher.path), \
                        patch("onboarding.agent_readiness.bridge_bind", recording_bind), \
                        patch("codex_adapter.read_subscription_windows", recording_windows), \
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
                    answer = ob.invoke(dict(CARD), owner_session="owner-a")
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
                    answer = ob.invoke(dict(CARD), owner_session="owner-a")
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
                    # --- control: the launcher's quota read fails ----------------------------------------------
                    launcher.asked.clear()
                    launcher.quota = lambda: {"error": "zlyhanie"}
                    roster_c = fresh_roster()
                    rc = readiness(store)
                    s = ob.dispatch.sessions.get("codex")
                    print("EVIDENCE control: windows=%s readiness=%s public=%s asked=%s"
                          % (seat_windows(cid), [(a["quota"], a["state"], a["reasons"]) for a in rc],
                             codex_state(roster_c), launcher.asked), flush=True)
                    check(s is not None and s.generation == cid and s.confirmed_action and s.bound,
                          "control: takeover of the same CID")
                    check(("kvota", cid) in launcher.asked, "control: the console asked the launcher 'kvota' for the CID",
                          launcher.asked)
                    check(windows and all(w is None for w in windows),
                          "control: console account read first (read_subscription_windows -> None)", windows)
                    check(seat_windows(cid).startswith("0:"), "control: no seat_limit_window row", seat_windows(cid))
                    check(rc and all(a["quota"] == "unknown" and "quota_unknown" in a["reasons"] and not a["dispatchable"]
                                     for a in rc), "control: quota_unknown, not dispatchable",
                          [(a["quota"], a["reasons"]) for a in rc])
                    check(codex_state(roster_c) and all(st != "ready" for _, st, _ in codex_state(roster_c)),
                          "control: public_roster state is not 'ready'", codex_state(roster_c))

                    # --- live measurement through the launcher --------------------------------------------------
                    reset5, resetw = int(time.time()) + 3 * 3600, int(time.time()) + 4 * 86400
                    live = [{"window_key": "primary", "used_percent": 12, "window_minutes": 300, "resets_at": reset5},
                            {"window_key": "secondary", "used_percent": 40, "window_minutes": 10080,
                             "resets_at": resetw}]
                    launcher.asked.clear()
                    windows.clear()
                    launcher.quota = lambda: {"windows": live, "observed_at": int(time.time())}
                    roster = fresh_roster()
                    rows = readiness(store)
                    got = seat_windows(cid)
                    print("EVIDENCE launcher asked: %s" % launcher.asked, flush=True)
                    print("EVIDENCE live: windows=%s readiness=%s public=%s"
                          % (got, [(a["quota"], a["state"], a["reasons"]) for a in rows], codex_state(roster)),
                          flush=True)
                    check([r for r in launcher.asked if r[0] == "kvota"] == [("kvota", cid)],
                          "exactly one 'kvota' request with the CID", launcher.asked)
                    check(windows == [None], "console account asked first, then the bridge", windows)
                    utc = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
                    want = "2:five_hour/12.00/device_app/%s,weekly/40.00/device_app/%s" % (utc(reset5), utc(resetw))
                    check(got.startswith("2:five_hour/12") and "weekly/40" in got and utc(reset5) in got
                          and utc(resetw) in got,
                          "1. seat_limit_window rows for the Codex seat, measure_method readiness:<CID>", (got, want))
                    check(rows and all(a["quota"] == "positive" for a in rows), "2. agent_readiness.roster quota='positive'",
                          [(a["quota"], a["reasons"]) for a in rows])
                    check(rows and all(a["dispatchable"] and a["state"] == "ready" for a in rows),
                          "   readiness state 'ready', dispatchable", [(a["state"], a["reasons"]) for a in rows])
                    check(codex_state(roster) and all(st == "ready" for _, st, _ in codex_state(roster)),
                          "3. public_roster state 'ready'", codex_state(roster))
                    # Buzz K3: /agent-readiness names the agent's connection exactly as its connection record.
                    for agent in [a for a in roster["agents"] if a["provider"] == "codex"]:
                        record = sql("USE nexus; SELECT GROUP_CONCAT(c.connection_id) FROM readiness_connection c "
                                     "JOIN agent g ON g.id=c.agent_id JOIN readiness_selected s ON s.connection_id="
                                     "c.connection_id AND s.agent_id=c.agent_id WHERE g.agent_key='%s'" % agent["id"])
                        check(agent.get("connection_id") == cid == record,
                              "3b. public_roster connection_id equals the agent's connection record",
                              (agent.get("connection_id"), cid, record))
                    s = ob.dispatch.sessions.get("codex")
                    check(s is not None and s.generation == cid and selected() == sel0 == f"{cid}/chatgpt_device"
                          and connections() == conns0, "4. CID, selection and connections unchanged",
                          (selected(), connections()))

                    # --- freshness: a slow measurement (1.5 s) stamped at its end -------------------------------
                    def slow():
                        time.sleep(1.5)
                        return {"windows": [dict(live[0], used_percent=13), dict(live[1], used_percent=41)],
                                "observed_at": int(time.time())}
                    launcher.quota = slow
                    roster_s = fresh_roster()
                    got_s, rows_s = seat_windows(cid), readiness(store)
                    print("EVIDENCE slow (1.5 s, stamped at end): windows=%s readiness=%s"
                          % (got_s, [(a["quota"], a["reasons"]) for a in rows_s]), flush=True)
                    check("five_hour/13" in got_s and "weekly/41" in got_s
                          and all(a["quota"] == "positive" for a in rows_s)
                          and all(st == "ready" for _, st, _ in codex_state(roster_s)),
                          "freshness: a 1.5 s measurement stamped at its end passes sampled-1 <= stamp <= now+1",
                          (got_s, [(a["quota"], a["reasons"]) for a in rows_s]))

                    # --- freshness control: a stale stamp (older than sampled - 1 s) ----------------------------
                    launcher.quota = lambda: {"windows": [dict(live[0], used_percent=14), live[1]],
                                              "observed_at": int(time.time()) - 3}
                    roster_o = fresh_roster()
                    got_o, rows_o = seat_windows(cid), readiness(store)
                    print("EVIDENCE stale stamp (-3 s): windows=%s readiness=%s"
                          % (got_o, [(a["quota"], a["reasons"]) for a in rows_o]), flush=True)
                    check("five_hour/14" not in got_o and all(a["quota"] != "positive" for a in rows_o)
                          and all(st != "ready" for _, st, _ in codex_state(roster_o)),
                          "freshness control: a stamp older than sampled-1 is not accepted (not positive)",
                          (got_o, [(a["quota"], a["reasons"]) for a in rows_o]))
                    check(selected() == sel0 and connections() == conns0, "freshness: same selection and CID")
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
