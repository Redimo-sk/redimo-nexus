#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Grok grok_device quota through the bridge launcher: after the console takes over a selection whose holder
profile is verified, refresh() reads the quota window from the launcher (op 'kvota' on login.sock) because the
console process has no Grok account (grok_account.read_subscription_sample -> None).

Disposable, unnetworked MariaDB (Unix socket only, --skip-networking, --default-time-zone=+00:00), schema of the
real clean installation (nexus_migrate.py apply --clean) plus unit 0086 grok-bridge-assign.sql (from the tree when
the release carries it, otherwise from git commit cd5acd7f); the console account exactly as init-owner-db.sh
creates it. A fake launcher on a temporary login.sock answers 'stav' with OVERENE and 'kvota' with a window of the
shape grok_billing.included_window and observed_at_ms = the current time. The console's default login socket
path (grok_holder_login.LOGIN_SOCKET) is patched to that same socket, so holder_quota finds the same launcher.
- control first: 'kvota' answers {"error":"zlyhanie"} -> takeover, quota_unknown, Grok is not 'ready';
- then 'kvota' answers a window -> seat_limit_window row 'readiness:<CID>', roster quota='positive',
  public_roster state 'ready', same CID.
No network, no credentials, no native application.
Run as an ordinary (non-root) user: cd tools && python3 -B test_grok_quota_bridge_mariadb.py [--mariadb-prefix /usr]"""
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
FOUNDATION = TOOLS.parent / "foundation"
sys.path.insert(0, str(FOUNDATION))
CARD = dict(action="login", provider="grok", mode="subscription", access_method="grok_device")
SLOT = {"provider_key": "grok", "app_installed": True, "modes": ["subscription", "api"],
        "access": {"methods": [{"id": "grok_device", "nexus_mode": "subscription", "flow": "device",
                                "app_installed": True}]}}
RESULTS = {"PASS": 0, "FAIL": 0}
ROOT = TOOLS.parent
ASSIGN_COMMIT = "cd5acd7f"
ASSIGN_UNIT = "foundation/grok-bridge-assign.sql"


def check(condition, label, detail=""):
    RESULTS["PASS" if condition else "FAIL"] += 1
    print(("PASS " if condition else "FAIL ") + label + (("  " + str(detail)) if detail and not condition else ""),
          flush=True)
    return condition


def binary(prefix, *names):
    return next(str(prefix / name) for name in names if (prefix / name).exists())


class FakeLauncher:
    """login.sock of the Grok bridge launcher: 'stav' -> OVERENE, 'kvota' -> the configured quota answer."""

    def __init__(self, path):
        self.path, self.asked = str(path), []
        self.quota = lambda: {"error": "zlyhanie"}
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(self.path)
        self.srv.listen(8)
        threading.Thread(target=self.serve, daemon=True).start()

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
                self.asked.append(req)
                if req.get("op") in ("kvota", "kvota_plan"):
                    answer = self.quota()
                elif req.get("op") == "kvota_detail":
                    answer = {"error": "denied"}  # an older launcher: the console falls back to kvota_plan
                elif req.get("op") == "stav":
                    answer = {"stav": "OVERENE", "dovod": "fixture"}
                else:
                    answer = {"error": "nepodporovane"}
                conn.sendall((json.dumps(answer) + "\n").encode())

    def close(self):
        self.srv.close()


def live_window():
    """A live measurement in the shape of grok_billing.included_window (resets_at in whole seconds)."""
    import grok_billing
    now = time.time()
    start = int(now) - 5 * 86400
    end_ms = (int(now) + 10 * 86400) * 1000 + 456
    iso = lambda ms: datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat(timespec="milliseconds")
    window = grok_billing.included_window({"config": {"currentPeriod": {"start": iso(start * 1000), "end": iso(end_ms)},
                                                      "creditUsagePercent": 12.5}}, now)
    return window, end_ms


def run(prefix):
    from maria_owner import OwnerStore
    import onboarding
    from onboarding import Onboarding
    from owner_setup import OwnerSetup
    import agent_dispatch
    import grok_holder_login
    import grok_account
    import agent_readiness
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
        assign = root / "grok-bridge-assign.sql"
        assign.write_bytes((ROOT / ASSIGN_UNIT).read_bytes() if (ROOT / ASSIGN_UNIT).is_file() else
                           subprocess.run(["git", "show", f"{ASSIGN_COMMIT}:{ASSIGN_UNIT}"], cwd=ROOT, check=True,
                                          capture_output=True).stdout)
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
                # --- clean installation -----------------------------------------------------------------------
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
                sql(assign.read_text())
                check(sql("USE nexus; SELECT COUNT(*) FROM information_schema.routines WHERE routine_schema='nexus' "
                          "AND routine_name='owner_grok_bridge_bind'") == "1", "unit 0086 applied (owner_grok_bridge_bind)")
                sql(f"""CREATE USER '{console}'@'localhost' IDENTIFIED VIA unix_socket;
                        GRANT nexus_owner_console TO '{console}'@'localhost';
                        SET DEFAULT ROLE nexus_owner_console FOR '{console}'@'localhost';
                        USE nexus;
                        INSERT INTO risk_owner_install(singleton,instance_id,owner_id,principal)
                        SELECT 1,UUID(),owner_id,'unix:{os.getuid()}:{console}' FROM owner_thread WHERE thread_key='first'""")
                grants = sql("SHOW GRANTS FOR nexus_owner_console")
                check("owner_grok_bridge_readiness" in grants and "readiness_selection_change" in grants
                      and "readiness_personal_transition" in grants,
                      "clean installation grants the console grok bridge readiness, selection change, transition")
                store = OwnerStore(str(sock))
                check(store.schema_status()["state"] == "ok", "console OwnerStore: schema register ok",
                      store.schema_status())

                def one(query, args=(), on=None):
                    with (on or store).cursor() as cur:
                        cur.execute(query, args)
                        return cur.fetchone()
                who = one("SELECT USER() AS u, CURRENT_ROLE() AS r")
                print("EVIDENCE console session USER()=%s CURRENT_ROLE()=%s" % (who["u"], who["r"]), flush=True)

                # --- owner's setup with provider=grok (real procedures) ---------------------------------------
                setup = OwnerSetup(store)
                with patch("owner_setup.provider_states", return_value={}):
                    for n, (step, value, extra) in enumerate((("manager_count", 1, {}),
                                                              ("manager_slot", 1, {"provider": "grok"}),
                                                              ("nodes", 1, {}), ("path", "migration", {}))):
                        setup.change(dict(step=step, expected_revision=n, value=value, request_id=str(uuid.uuid4()),
                                          **extra))
                ident = sql("""USE nexus; SELECT CONCAT(COUNT(*),':',
                    SUM(EXISTS(SELECT 1 FROM readiness_personal_slot s WHERE s.provider_id=i.provider_id AND s.agent_id=i.agent_id)))
                    FROM owner_manager_identity i JOIN provider p ON p.id=i.provider_id WHERE p.provider_key='grok'""")
                check(ident == "1:1", "setup procedures created the Grok owner_manager_identity and personal slot", ident)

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
                        '|',(SELECT COUNT(*) FROM owner_manager_thread_live WHERE provider_key='grok' AND connection_id='{cid}'))""")

                def grok_state(answer):
                    return [(a["id"], a["state"], a["reason"]) for a in answer["agents"] if a["provider"] == "grok"]

                launcher = FakeLauncher(root / "login.sock")

                def seat_windows(cid):
                    return sql(f"""USE nexus; SELECT CONCAT(COUNT(*),':',COALESCE(GROUP_CONCAT(
                        CONCAT(w.window_kind,'/',w.used_pct,'/',w.source,'/',w.resets_at) ORDER BY w.id),'-'))
                        FROM seat_limit_window w JOIN readiness_connection c ON c.seat_id=w.seat_id
                        JOIN seat st ON st.id=w.seat_id JOIN provider p ON p.id=st.provider_id
                        WHERE c.connection_id='{cid}' AND p.provider_key='grok'
                          AND w.measure_method=CONCAT('readiness:','{cid}')""")

                def readiness(on):
                    with on.cursor() as cur:
                        raw = agent_readiness.roster(cur)
                    return [a for a in raw["agents"] if a["provider"] == "grok"]

                with patch("onboarding.catalogue", return_value=[SLOT]), \
                        patch.object(grok_holder_login, "LOGIN_SOCKET", launcher.path), \
                        patch("grok_account.begin", side_effect=AssertionError("console account login")):
                    ob = Onboarding(store)
                    ob.holder_login = grok_holder_login.HolderLogin(launcher.path)
                    answer = ob.invoke(dict(CARD), owner_session="owner-a")
                    cid = answer.get("connection_id")
                    check(isinstance(cid, str) and str(uuid.UUID(cid)) == cid, "card selection created the CID", answer)
                    check(grok_account.read_subscription_sample(cid) is None,
                          "console process has no Grok account: read_subscription_sample -> None")
                    sel0, conns0 = selected(), connections()
                    ob.dispatch.sessions.clear()

                    # --- control: the launcher's quota read fails ------------------------------------------------
                    launcher.quota = lambda: {"error": "zlyhanie"}
                    roster_c = ob.roster()
                    rc = readiness(store)
                    s = ob.dispatch.sessions.get("grok")
                    print("EVIDENCE control: windows=%s readiness=%s public=%s"
                          % (seat_windows(cid), [(a["quota"], a["state"], a["reasons"]) for a in rc],
                             grok_state(roster_c)), flush=True)
                    check(s is not None and s.generation == cid and s.confirmed_action,
                          "control: takeover of the same CID")
                    check(any(r.get("op") == "kvota_plan" and r.get("connection") == cid for r in launcher.asked),
                          "control: the console asked the launcher 'kvota' for the CID", launcher.asked)
                    check(seat_windows(cid).startswith("0:"), "control: no seat_limit_window row", seat_windows(cid))
                    check(rc and all(a["quota"] == "unknown" and "quota_unknown" in a["reasons"] and not a["dispatchable"]
                                     for a in rc), "control: quota_unknown, not dispatchable",
                          [(a["quota"], a["reasons"]) for a in rc])
                    check(grok_state(roster_c) and all(st != "ready" for _, st, _ in grok_state(roster_c)),
                          "control: public_roster state is not 'ready'", grok_state(roster_c))

                    # --- live measurement through the launcher ------------------------------------------------
                    window, end_ms = live_window()
                    check(window is not None and set(window) == {"kind", "used_pct", "resets_at", "source"},
                          "fixture window has the shape of grok_billing.included_window", window)
                    launcher.asked.clear()
                    launcher.quota = lambda: {"window": window, "observed_at_ms": time.time_ns() // 1_000_000,
                                              "end_ms": end_ms, "plan": "SuperGrok"}
                    ob.dispatch.sessions.clear()
                    roster = ob.roster()
                    rows = readiness(store)
                    print("EVIDENCE launcher asked: %s" % launcher.asked, flush=True)
                    print("EVIDENCE live: windows=%s readiness=%s public=%s"
                          % (seat_windows(cid), [(a["quota"], a["state"], a["reasons"]) for a in rows],
                             grok_state(roster)), flush=True)
                    check([r for r in launcher.asked if r.get("op") == "kvota_plan"] == [{"op": "kvota_plan", "connection": cid}],
                          "exactly one 'kvota' request with the CID", launcher.asked)
                    got = seat_windows(cid)
                    check(got.startswith("1:credits/12.5/device_app/"),
                          "1. seat_limit_window row for the Grok seat, measure_method readiness:<CID>", got)
                    reset = datetime.fromtimestamp(end_ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M:%S.456")
                    check(got.endswith(reset), "   resets_at carries end_ms milliseconds", (got, reset))
                    check(rows and all(a["quota"] == "positive" for a in rows), "2. agent_readiness.roster quota='positive'",
                          [(a["quota"], a["reasons"]) for a in rows])
                    check(rows and all(a["dispatchable"] and a["state"] == "ready" for a in rows),
                          "   readiness state 'ready', dispatchable", [(a["state"], a["reasons"]) for a in rows])
                    check(grok_state(roster) and all(st == "ready" for _, st, _ in grok_state(roster)),
                          "3. public_roster state 'ready'", grok_state(roster))
                    import grok_limits
                    with store.cursor() as cur:
                        cards = grok_limits.studio_services(cur, include_registration=True)
                    card, = [c for c in cards if c["connection_id"] == cid]
                    measured, = card["windows"]
                    check(measured.get("status") == "measured"
                          and measured.get("resets_at", "").endswith(".456Z")
                          and measured["scope"]["connection_id"] == cid,
                          "the owner producer projects the selected holder window and exact reset")
                    with store.cursor() as cur:
                        cur.execute("SELECT agent_id FROM owner_readiness_scope WHERE BINARY connection_id=BINARY %s"
                                    " AND access_mode='subscription' LIMIT 1", (cid,))
                        agent_id = cur.fetchone()["agent_id"]
                        cur.execute(grok_limits._BINDING_SNAPSHOT, {"cid": cid, "thread": 0, "generation": 0, "owner": 0,
                                                                    "project": 0, "agent": 0, "holder": "0" * 64})
                        snap = cur.fetchone()
                    check(snap is not None and snap["generations"] == 1 and type(snap["generation"]) is int
                          and snap["owners"] == 1 and snap["agents"] == 1 and snap["agent"] == agent_id
                          and snap["canonical"] == 0 and snap["live"] == 0,
                          "2001247: the console role runs its binding snapshot (generation, owner, agent)", snap)
                    context = card.get("context", {})
                    check("registration_account" not in context and "resets" not in context
                          and not any(f["id"].startswith("nexus.billing.") for f in context.get("facts", ())),
                          "the current holder wire supplies no registration, manual reset or payment")
                    import owner_limit_cards
                    private = owner_limit_cards.snapshot(store, os.getuid(), ob, lambda: True)
                    service, = private['provider_limits']['services']
                    agent, = private['provider_agents']
                    check(service['connection_id'] == cid and service['windows'][0]['resets_at'] == measured['resets_at'],
                          "private view reads the exact authorized window")
                    check(agent['connection_id'] == cid and agent['generation'] == service['generation'],
                          "private agent matches the selected generation")
                    check(private['lease']['revision'] == owner_limit_cards.snapshot(
                        store, os.getuid(), ob, lambda: True, check_only=True)['revision'],
                        "scope probe keeps the same authorization")
                    import owner_overview
                    projection = owner_overview.snapshot(store, os.getuid())
                    services = [v for v in projection["provider_limits"]["services"] if v["provider_id"] == "grok"]
                    card, = services
                    check(projection["provider_limits"]["version"] == 3 and card["connection_id"] == cid
                          and card["connection_state"] == "connected"
                          and card["context"]["plan"] == {"name": "SuperGrok"},
                          "V3 owner snapshot projects the provider plan of the exact selected holder")
                    check(card["windows"][0]["resets_at"].endswith(".456Z")
                          and not any(f["id"].startswith("nexus.billing.")
                                      for f in card["context"].get("facts", ())),
                          "V3 retains exact included window without inferring subscription payment")
                    check(grok_holder_login.holder_plan(str(uuid.uuid4()),
                          int(datetime.fromisoformat(card["context"]["measured_at"]).timestamp() * 1000)) is None,
                          "the cached plan is unavailable to another connection")
                    check([r for r in launcher.asked if r.get("op") == "kvota_plan"]
                          == [{"op": "kvota_plan", "connection": cid}],
                          "rendering the card does not invoke the holder launcher again")
                    s = ob.dispatch.sessions.get("grok")
                    check(s is not None and s.generation == cid and selected() == sel0 == f"{cid}/grok_device"
                          and connections() == conns0, "4. CID, selection and connections unchanged",
                          (selected(), connections()))
                    with store.cursor() as cur:
                        agent_readiness.transition(cur, "grok", "subscription", "grok_device", None)
                    check(selected() == "-", "owner revocation clears the selected connection")
                    ended = owner_overview.snapshot(store, os.getuid())
                    after = owner_limit_cards.snapshot(store, os.getuid(), ob, lambda: True)
                    check(not after['provider_agents'] and not after['provider_limits']['services']
                          and private['lease']['revision'] != after['lease']['revision'],
                          "private cards and selection revision follow revocation")
                    check(not any(v["provider_id"] == "grok" for v in ended["provider_limits"]["services"]),
                          "the owner snapshot immediately withdraws the plan when authorization is lost")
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
