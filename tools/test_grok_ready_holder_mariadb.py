#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Grok grok_device: after the card's selection and a verified holder profile, Onboarding.roster() takes over
the selection (same CID) on a disposable, unnetworked MariaDB; then a console restart and a second roster().

The database listens only on a Unix socket (--skip-networking, --default-time-zone=+00:00). Schema: the real
clean installation (nexus_migrate.py apply --clean); the console account exactly as init-owner-db.sh creates it
(unix_socket, role nexus_owner_console). Through the real OwnerStore of that account:
- the owner's setup via OwnerSetup.change with provider=grok (real procedures);
- the card's login Onboarding.invoke(login grok grok_device) -> holder_select (R6a.3, one new CID);
- a fake launcher on a temporary login.sock answers 'stav' with OVERENE (console side: HolderLogin(path));
- Onboarding.roster() -> takeover -> AgentDispatch.refresh(required=True) -> report_local + bind_authenticated;
- a fresh AgentDispatch.restart() and a new Onboarding.roster().
No network, no credentials, no native application (grok_account has no account: no limit sample).
Run as an ordinary (non-root) user: python3 -B tools/test_grok_ready_holder_mariadb.py [--mariadb-prefix /usr]"""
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
# Unit 0086 of Rozhranie 2: the Grok card calls owner_grok_bridge_bind since part D (4c271ddd). Without the unit
# MariaDB answers 1370 (the grant is checked before existence) and the card answers 502 by design.
ASSIGN_COMMIT = "cd5acd7f"
ASSIGN_UNIT = "foundation/grok-bridge-assign.sql"
CARD = dict(action="login", provider="grok", mode="subscription", access_method="grok_device")
SLOT = {"provider_key": "grok", "app_installed": True, "modes": ["subscription", "api"],
        "access": {"methods": [{"id": "grok_device", "nexus_mode": "subscription", "flow": "device",
                                "app_installed": True}]}}
RESULTS = {"PASS": 0, "FAIL": 0}


def check(condition, label, detail=""):
    RESULTS["PASS" if condition else "FAIL"] += 1
    print(("PASS " if condition else "FAIL ") + label + (("  " + str(detail)) if detail and not condition else ""),
          flush=True)
    return condition


def binary(prefix, *names):
    return next(str(prefix / name) for name in names if (prefix / name).exists())


class FakeLauncher:
    """login.sock of the Grok bridge launcher: answers {'op':'stav'} with the configured state."""

    def __init__(self, path, stav="OVERENE"):
        self.path, self.stav, self.asked = str(path), stav, []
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
                conn.sendall((json.dumps({"stav": stav, "dovod": "fixture"}) + "\n").encode())

    def close(self):
        self.srv.close()


def run(prefix):
    from maria_owner import OwnerStore
    import onboarding
    from onboarding import Onboarding
    from owner_setup import OwnerSetup
    import agent_dispatch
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
                # In a composed release the unit is part of the tree; before that it comes from git (as in
                # test_grok_bridge_bind_card.py).
                sql(((ROOT / ASSIGN_UNIT).read_bytes() if (ROOT / ASSIGN_UNIT).is_file() else
                     subprocess.run(["git", "show", f"{ASSIGN_COMMIT}:{ASSIGN_UNIT}"], cwd=ROOT, check=True,
                                    capture_output=True).stdout).decode())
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

                def console_onboarding(on):
                    ob = Onboarding(on)
                    ob.holder_login = grok_holder_login.HolderLogin(launcher.path)
                    return ob

                with patch("onboarding.catalogue", return_value=[SLOT]), \
                        patch("grok_account.begin", side_effect=AssertionError("console account login")):
                    ob = console_onboarding(store)
                    # --- the card's selection (R6a.3) ---------------------------------------------------------
                    answer = ob.invoke(dict(CARD), owner_session="owner-a")
                    cid = answer.get("connection_id")
                    check(isinstance(cid, str) and str(uuid.UUID(cid)) == cid and answer.get("holder_verified") is False,
                          "card login (Onboarding.invoke) created the grok_device selection", answer)
                    check(launcher.asked == [], "selection asked the launcher nothing", launcher.asked)
                    sel0, conns0 = selected(), connections()
                    print("EVIDENCE after card selection: selected=%s connections=%s effects=%s"
                          % (sel0, conns0, effects(cid)), flush=True)
                    # The card's selection session is not confirmed: the chat stays locked before the takeover.
                    ob.dispatch.sessions.clear()  # as after the bridge login or a selection made by SQL/installation
                    # --- control A: the holder profile is NOT verified: nothing taken over, the slot stays locked ---
                    launcher.stav = "NEOVERENE"
                    roster_a = ob.roster()
                    check(ob.dispatch.sessions.get("grok") is None and not effects(cid).startswith("1:")
                          and grok_state(roster_a) and all(st == "unbound" for _, st, _ in grok_state(roster_a)),
                          "control A: holder NOT verified: no takeover, no authenticated report, Grok 'unbound'",
                          (effects(cid), grok_state(roster_a)))
                    check(not Onboarding.ready("grok", "subscription", "grok_device"),
                          "control A: ready() False without a verified holder profile")
                    # --- control B: the holder is verified only for ANOTHER CID: no takeover -------------------
                    ob._holder_cache.clear()
                    launcher.stav, launcher.only = "OVERENE", str(uuid.uuid4())
                    roster_b = ob.roster()
                    check(ob.dispatch.sessions.get("grok") is None and not effects(cid).startswith("1:")
                          and all(st == "unbound" for _, st, _ in grok_state(roster_b)),
                          "control B: holder verified for another CID: no takeover, Grok 'unbound'",
                          (effects(cid), grok_state(roster_b)))
                    check(selected() == sel0 and connections() == conns0, "controls A/B: selection and CID unchanged")
                    ob._holder_cache.clear()
                    launcher.only = None
                    with patch("onboarding.agent_dispatch.agent_readiness.transition",
                               side_effect=AssertionError("transition during takeover")) as tr:
                        roster = ob.roster()
                        check(not tr.called, "roster() takeover made no transition")
                    print("EVIDENCE launcher asked: %s" % launcher.asked, flush=True)
                    after = effects(cid)
                    print("EVIDENCE after roster(): report|app|thread=%s roster grok=%s" % (after, grok_state(roster)),
                          flush=True)
                    s = ob.dispatch.sessions.get("grok")
                    check(s is not None and (s.generation, s.confirmed_action, s.bound) == (cid, True, True),
                          "takeover session has the same CID, confirmed_action, bound", s)
                    check(after.startswith("1:ready|"), "1. readiness_report.authenticated=1 for the CID", after)
                    check(after.split("|")[1] == "signed_in", "2. app_client.auth_state='signed_in'", after)
                    check(after.split("|")[2] == "1", "3. owner_manager_thread_live has the Grok row", after)
                    check(grok_state(roster) and all(st != "unbound" for _, st, _ in grok_state(roster)),
                          "4. Grok in the roster is not 'unbound'", grok_state(roster))
                    check(selected() == sel0 == f"{cid}/grok_device" and connections() == conns0,
                          "5. selection and CID unchanged, no new readiness_connection", (sel0, selected(), conns0,
                                                                                          connections()))

                    # --- console restart -----------------------------------------------------------------------
                    calls = []
                    restarted = OwnerStore(str(sock))
                    real_cursor = restarted.cursor

                    class Recording:
                        def __init__(self, cur):
                            self.cur, self.pending = cur, None

                        def execute(self, query, args=None):
                            self.pending = args if "owner_grok_bridge_readiness" in query else None
                            try:
                                return self.cur.execute(query, args)
                            except Exception as exc:
                                if self.pending is not None:
                                    calls.append((self.pending, "error %s" % (exc.args[:1],)))
                                    self.pending = None
                                raise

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
                    # --- R7 F3 negative cases: the procedure changes nothing for a foreign identity, another
                    # access method or a NULL CID (called as the console, like restart()) ---------------------
                    ready_before = effects(cid)

                    def proc(arg):
                        try:
                            return one("CALL owner_grok_bridge_readiness(%s)", (arg,))
                        except Exception as exc:
                            return "error %s" % (exc.args[:1],)
                    # Foreign identity: another database account calls the procedure (USER() is not the reporter).
                    sql("CREATE USER cudzi_reporter@localhost; "
                        "GRANT EXECUTE ON PROCEDURE nexus.owner_grok_bridge_readiness TO cudzi_reporter@localhost;")
                    done = subprocess.run([str(shim), "--no-defaults", "--socket=" + str(sock), "--user=cudzi_reporter",
                                           "--batch", "--skip-column-names"],
                                          input=f"CALL nexus.owner_grok_bridge_readiness('{cid}')", text=True,
                                          capture_output=True)
                    check(done.returncode == 0 and done.stdout.strip() == "0" and effects(cid) == ready_before
                          and selected() == sel0, "procedure: foreign identity (another account) -> changed=0, "
                          "nothing changed", (done.returncode, done.stdout.strip(), effects(cid)))
                    sql("DROP USER cudzi_reporter@localhost;")
                    # Another access method than grok_device (test server only: the immutability trigger is lifted
                    # for the two UPDATEs and re-created with its definition from agent-readiness.sql).
                    trigger = ("CREATE TRIGGER readiness_connection_immutable BEFORE UPDATE ON readiness_connection "
                               "FOR EACH ROW SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='create_new_connection';")

                    def set_method(method):
                        sql("USE nexus; DROP TRIGGER readiness_connection_immutable; "
                            f"UPDATE readiness_connection SET access_method='{method}' WHERE connection_id='{cid}'; "
                            + trigger)
                    set_method("xai_api")
                    try:
                        answer = proc(cid)
                    finally:
                        set_method("grok_device")
                    check(isinstance(answer, dict) and answer.get("changed") == 0 and effects(cid) == ready_before
                          and selected() == sel0, "procedure: another access method than grok_device -> changed=0, "
                          "nothing changed", (answer, effects(cid), selected()))
                    check(sql("USE nexus; SELECT COUNT(*) FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA='nexus' "
                              "AND TRIGGER_NAME='readiness_connection_immutable'") == "1",
                          "immutability trigger re-created")
                    # NULL cid: the console store hides database messages, so the SIGNAL is read on the server.
                    done = subprocess.run([str(shim), "--no-defaults", "--socket=" + str(sock), "--batch"],
                                          input="CALL nexus.owner_grok_bridge_readiness(NULL)", text=True,
                                          capture_output=True)
                    answer = proc(None)
                    check(done.returncode != 0 and "1644" in done.stderr and "invalid_grok_bridge_readiness" in done.stderr
                          and isinstance(answer, str) and effects(cid) == ready_before and selected() == sel0,
                          "procedure: NULL cid -> SIGNAL invalid_grok_bridge_readiness, nothing changed",
                          (done.returncode, answer))
                    answer = proc(str(uuid.uuid4()))
                    check(isinstance(answer, dict) and answer.get("changed") == 0 and effects(cid) == ready_before,
                          "procedure: unknown CID -> changed=0, nothing changed", answer)
                    launch = sql(f"USE nexus; SELECT COUNT(*) FROM bridge_grok_launch WHERE connection_id='{cid}'")
                    print("EVIDENCE bridge_grok_launch rows for the CID before restart: " + launch, flush=True)
                    with patch.object(restarted, "cursor", recording_cursor):
                        error = None
                        try:
                            agent_dispatch.AgentDispatch(restarted).restart()
                        except Exception as exc:
                            error = exc
                    print("EVIDENCE restart() -> %r; owner_grok_bridge_readiness calls=%r; selected=%s effects=%s"
                          % (error, calls, selected(), effects(cid)), flush=True)
                    check(error is None, "restart() raises nothing", repr(error))
                    changed = calls[0][1].get("changed") if calls and isinstance(calls[0][1], dict) else None
                    # R7 F3 (clean installation, rule 132): before the first bridge launch there is no launch row,
                    # and the restart still keeps the card's selection with the same CID; no simulation.
                    check(launch == "0", "before the first bridge launch: no bridge_grok_launch row for the CID", launch)
                    check(changed == 1 and selected() == sel0 and connections() == conns0,
                          "restart before the first bridge launch keeps the selection and the same CID (changed=1)",
                          (changed, selected(), connections()))
                    check(effects(cid).startswith("0:offline|unknown|"), "restart suspended report and app sign-in",
                          effects(cid))
                    onboarding.Onboarding._live = None
                    ob2 = console_onboarding(OwnerStore(str(sock)))
                    launcher.stav = "NEOVERENE"
                    roster_n = ob2.roster()
                    check(ob2.dispatch.sessions.get("grok") is None and effects(cid).startswith("0:offline|unknown|")
                          and all(st == "unbound" for _, st, _ in grok_state(roster_n)),
                          "after restart, holder NOT verified: no takeover, report stays offline",
                          (effects(cid), grok_state(roster_n)))
                    ob2._holder_cache.clear()
                    launcher.stav = "OVERENE"
                    adopted, refreshed = [], []
                    real_adopt, real_refresh = ob2._adopt_grok, ob2.dispatch.refresh
                    with patch("onboarding.agent_dispatch.agent_readiness.transition",
                               side_effect=AssertionError("transition during takeover")) as tr, \
                            patch.object(ob2, "_adopt_grok",
                                         lambda *a, **kw: adopted.append(1) or real_adopt(*a, **kw)), \
                            patch.object(ob2.dispatch, "refresh",
                                         lambda *a, **kw: refreshed.append(kw.get("required")) or real_refresh(*a, **kw)):
                        roster2 = ob2.roster()
                        check(not tr.called and adopted and True in refreshed,
                              "after restart: takeover only through _adopt_grok and refresh(required=True), no transition",
                              (tr.called, adopted, refreshed))
                    after2 = effects(cid)
                    print("EVIDENCE after restart roster(): report|app|thread=%s roster grok=%s"
                          % (after2, grok_state(roster2)), flush=True)
                    check(after2 == "1:ready|signed_in|1", "after restart: authenticated=1, signed_in, manager thread",
                          after2)
                    check(all(st != "unbound" for _, st, _ in grok_state(roster2)), "after restart: not 'unbound'",
                          grok_state(roster2))
                    check(selected() == sel0 and connections() == conns0, "after restart: same selection and CID",
                          (selected(), connections()))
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
