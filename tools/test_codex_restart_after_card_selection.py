#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""R6a.3c-T: console restart with a Codex selection created by the card, on a disposable, unnetworked MariaDB.

The database listens only on a Unix socket (--skip-networking). The schema is the real clean installation
(nexus_migrate.py apply --clean, as init-owner-db.sh does) plus codex-personal-readiness.sql and
readiness-selection-change.sql; the console account is created exactly as init-owner-db.sh creates it
(unix_socket, role nexus_owner_console). Everything else runs through the real OwnerStore of that account:
- the owner's setup through OwnerSetup.change (owner_change_setup_roster + readiness_bind_selected_managers),
  so the personal slot, app_client and owner_manager_identity come from the procedures, not from INSERTs;
- the card's login: Onboarding.invoke({action:'login', provider:'codex', mode:'subscription',
  access_method:'chatgpt_device'}) -> codex_select -> readiness_selection_change(expected NULL);
- a fresh AgentDispatch (a new process) and restart().
Control case: the same selection created by another DB account with the same role; restart() of the console
(2001060): owner_codex_readiness may not suspend it (changed=0), so the restart drops the selection like any other
provider's and the console starts; a second restart has nothing left to do.
No network, no credentials, no native application (codex_adapter is replaced by AssertionError).
Run as an ordinary (non-root) user: python3 -B tools/test_codex_restart_after_card_selection.py [--mariadb-prefix /usr]"""
import argparse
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
FOUNDATION = TOOLS.parent / "foundation"
sys.path.insert(0, str(FOUNDATION))
EXTRA_UNITS = ("codex-personal-readiness.sql", "readiness-selection-change.sql")
OTHER = "nx_other_console"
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


def run(prefix):
    import pymysql
    from maria_owner import OwnerStore
    from onboarding import Onboarding
    from owner_setup import OwnerSetup
    import agent_dispatch
    console = pwd.getpwuid(os.getuid()).pw_name
    assert os.getuid() != 0, "run as an ordinary user: the console account must not be root"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        root.chmod(0o755)
        data, sock = root / "db", root / "db.sock"
        client = binary(prefix, "bin/mariadb", "bin/mysql")
        # The migration runner calls "<client> --no-defaults ..." as the OS user; the administrator here is root.
        shim = root / "admin-client"
        shim.write_text(f'#!/bin/sh\n[ "$1" = --no-defaults ] && shift\nexec {client} --no-defaults --user=root "$@"\n')
        shim.chmod(0o700)
        with (root / "db.log").open("wb") as log:
            subprocess.run([binary(prefix, "bin/mariadb-install-db", "bin/mysql_install_db"), "--no-defaults",
                            "--auth-root-authentication-method=normal", "--skip-test-db", "--basedir=" + str(prefix),
                            "--datadir=" + str(data)], stdout=log, stderr=log, check=True)
            server = subprocess.Popen([binary(prefix, "sbin/mariadbd", "bin/mariadbd"), "--no-defaults",
                                       "--skip-networking", "--basedir=" + str(prefix), "--datadir=" + str(data),
                                       "--socket=" + str(sock), "--pid-file=" + str(root / "pid")],
                                      stdout=log, stderr=log)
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
                net = sql("SELECT @@skip_networking")
                assert net == "1", net
                assert sql(f"SELECT COUNT(*) FROM mysql.user WHERE User='{console}'") == "0"
                # --- clean installation (init-owner-db.sh: nexus_migrate apply --clean + console account) -----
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
                for name in EXTRA_UNITS:
                    sql((FOUNDATION / name).read_text())
                sql(f"""CREATE USER '{console}'@'localhost' IDENTIFIED VIA unix_socket;
                        GRANT nexus_owner_console TO '{console}'@'localhost';
                        SET DEFAULT ROLE nexus_owner_console FOR '{console}'@'localhost';
                        CREATE USER '{OTHER}'@'localhost';
                        GRANT nexus_owner_console TO '{OTHER}'@'localhost';
                        SET DEFAULT ROLE nexus_owner_console FOR '{OTHER}'@'localhost';
                        USE nexus;
                        INSERT INTO risk_owner_install(singleton,instance_id,owner_id,principal)
                        SELECT 1,UUID(),owner_id,'unix:{os.getuid()}:{console}' FROM owner_thread WHERE thread_key='first'""")
                grants = sql(f"SHOW GRANTS FOR nexus_owner_console")
                assert "owner_codex_readiness" in grants and "readiness_selection_change" in grants, grants

                store = OwnerStore(str(sock))
                check(store.schema_status()["state"] == "ok", "console OwnerStore: schema register ok",
                      store.schema_status())

                def one(query, args=(), on=None):
                    with (on or store).cursor() as cur:
                        cur.execute(query, args)
                        return cur.fetchone()

                who = one("SELECT USER() AS u, CURRENT_USER() AS c, CURRENT_ROLE() AS r")
                print("EVIDENCE console session USER()=%s CURRENT_USER()=%s CURRENT_ROLE()=%s"
                      % (who["u"], who["c"], who["r"]), flush=True)
                check(who["u"] == console + "@localhost" and who["r"] == "nexus_owner_console",
                      "console connects as its own unix_socket account with role nexus_owner_console", who)

                # --- the owner's setup through the console (real procedures) -----------------------------------
                setup = OwnerSetup(store)
                with patch("owner_setup.provider_states", return_value={}):
                    for n, (step, value, extra) in enumerate((("manager_count", 1, {}),
                                                              ("manager_slot", 1, {"provider": "codex"}),
                                                              ("nodes", 1, {}), ("path", "migration", {}))):
                        setup.change(dict(step=step, expected_revision=n, value=value, request_id=str(uuid.uuid4()),
                                          **extra))
                ident = sql("""USE nexus; SELECT CONCAT(COUNT(*),':',
                    SUM(EXISTS(SELECT 1 FROM readiness_personal_slot s WHERE s.provider_id=i.provider_id AND s.agent_id=i.agent_id)),':',
                    SUM(EXISTS(SELECT 1 FROM app_client a JOIN readiness_personal_slot s ON s.app_id=a.id WHERE a.agent_id=i.agent_id)))
                    FROM owner_manager_identity i JOIN provider p ON p.id=i.provider_id WHERE p.provider_key='codex'""")
                check(ident == "1:1:1", "setup procedures created Codex owner_manager_identity, personal slot, app_client",
                      ident)

                def selected():
                    return sql("""USE nexus; SELECT COALESCE(GROUP_CONCAT(CONCAT(s.connection_id,'/',c.access_method,'/',c.reporter)),'-')
                        FROM readiness_selected s JOIN readiness_connection c ON c.connection_id=s.connection_id""")

                def prepare(cid, on):
                    """A fresh authenticated report and an issued lease for the selected CID (what a working
                    manager leaves behind), so restart() has something to invalidate."""
                    lease = str(uuid.uuid4())
                    try:
                        with on.cursor() as cur:
                            cur.execute("CALL readiness_local_report('codex','subscription','chatgpt_device',%s,"
                                        "UTC_TIMESTAMP(3),1,'ready','official_app',NULL,NULL)", (cid,))
                    except Exception as exc:  # the report needs reporter=USER(); for the control case only root may
                        print("NOTE readiness_local_report as the creating account: " + type(exc).__name__, flush=True)
                    sql(f"""USE nexus; INSERT INTO mcp_launch_lease(lease_uuid,login_name,agent_id,seat_id,connection_id,
                         generation,thread_id,epoch,state,issued_at,attach_by)
                         SELECT '{lease}','fixture',agent_id,seat_id,connection_id,generation,
                         (SELECT id FROM owner_thread WHERE thread_key='first'),1,'issued',UTC_TIMESTAMP(6),
                         UTC_TIMESTAMP(6)+INTERVAL 1 HOUR FROM readiness_connection WHERE connection_id='{cid}'""")
                    return lease

                def effects(cid, lease):
                    return sql(f"""USE nexus; SELECT CONCAT(
                        COALESCE((SELECT CONCAT(authenticated,':',availability) FROM readiness_report WHERE connection_id='{cid}'),'none'),
                        '|',(SELECT CONCAT(state,':',COALESCE(end_reason,'-')) FROM mcp_launch_lease WHERE lease_uuid='{lease}'),
                        '|',(SELECT CONCAT(app.auth_state,':',COALESCE(app.signed_in_seat_id,'-')) FROM readiness_connection c
                             JOIN app_client app ON app.id=c.app_id WHERE c.connection_id='{cid}'))""")

                def restart_once(on):
                    """A new console process: a fresh AgentDispatch; records every owner_codex_readiness answer."""
                    calls = []
                    dispatch = agent_dispatch.AgentDispatch(on)
                    real_cursor = on.cursor

                    class Recording:
                        def __init__(self, cur):
                            self.cur, self.pending = cur, None

                        def execute(self, query, args=None):
                            self.pending = (query, args) if "owner_codex_readiness" in query else None
                            return self.cur.execute(query, args)

                        def fetchone(self):
                            row = self.cur.fetchone()
                            if self.pending:
                                calls.append((self.pending[1], row))
                                self.pending = None
                            return row

                        def __getattr__(self, name):
                            return getattr(self.cur, name)

                    from contextlib import contextmanager

                    @contextmanager
                    def recording_cursor(**kw):
                        with real_cursor(**kw) as cur:
                            yield Recording(cur)
                    with patch.object(on, "cursor", recording_cursor):
                        try:
                            dispatch.restart()
                            return None, calls
                        except Exception as exc:
                            return exc, calls

                def reporter_of(cid, on):
                    """The console role may not read readiness_connection: the administrator reads the reporter,
                    the console session gives its own USER(); compared exactly as owner_codex_readiness does."""
                    reporter = sql(f"SELECT reporter FROM nexus.readiness_connection WHERE connection_id='{cid}'")
                    user = one("SELECT USER() AS u", on=on)["u"]
                    return {"reporter": reporter, "u": user, "same": int(reporter + "@localhost" == user)}

                ob = Onboarding(store)
                with patch("onboarding.catalogue", return_value=[SLOT]), \
                        patch("codex_adapter.begin", side_effect=AssertionError), \
                        patch("codex_adapter.login_state", side_effect=AssertionError), \
                        patch("codex_adapter.disconnect", side_effect=AssertionError):
                    # --- main case: the card creates the selection as the console account -----------------------
                    answer = ob.invoke(dict(CARD))
                    cid = answer.get("connection_id")
                    check(isinstance(cid, str) and str(uuid.UUID(cid)) == cid and
                          answer.get("login_state") == "personal_profile_required",
                          "card login (Onboarding.invoke) created the chatgpt_device selection", answer)
                    row = reporter_of(cid, store)
                    print("EVIDENCE card selection %s reporter=%s console USER()=%s equal=%s"
                          % (cid, row["reporter"], row["u"], row["same"]), flush=True)
                    check(row["reporter"] == console and row["same"] == 1,
                          "reporter of the card's selection equals the console's USER()", row)
                    lease = prepare(cid, store)
                    before = effects(cid, lease)
                    print("EVIDENCE before restart report|lease|app=" + before, flush=True)
                    selection_before = selected()
                    error, calls = restart_once(OwnerStore(str(sock)))
                    check(error is None, "restart() of a new AgentDispatch raises nothing", repr(error))
                    check(len(calls) == 1 and calls[0][0] == ("suspend", cid) and calls[0][1] == {"changed": 1},
                          "owner_codex_readiness('suspend', cid) returned changed=1", calls)
                    check(selected() == selection_before == f"{cid}/chatgpt_device/{console}",
                          "selection stays after restart", (selection_before, selected()))
                    after = effects(cid, lease)
                    print("EVIDENCE after restart report|lease|app=" + after, flush=True)
                    check(after == "0:offline|revoked:console_restart|unknown:-",
                          "report and lease invalidated, app sign-in cleared", after)
                    # The card answers with the same CID after the restart; no second CID. Since R6a-CX the card
                    # reads an existing selection through the holder bridge, which needs the owner session that
                    # nexus.py always passes; no launcher runs here, so the holder is 'idle' (not ready).
                    again = Onboarding(OwnerStore(str(sock))).invoke(dict(CARD, action="status"),
                                                                     owner_session="restart-test")
                    check(again.get("connection_id") == cid and again.get("login_state") == "idle"
                          and selected() == selection_before,
                          "card status after restart returns the same CID, no new selection", again)
                    # Clean up through the card's own disconnect (revoke by CID).
                    gone = ob.invoke(dict(CARD, action="disconnect", connection_id=cid))
                    check(gone.get("removed") is True and selected() == "-", "card disconnect removes the selection",
                          (gone, selected()))

                    # --- control case: same selection, but created by another DB account ------------------------
                    other = OwnerStore(str(sock))
                    other.user = OTHER  # same role and the same OwnerStore code, another MariaDB account
                    check(other.schema_status()["state"] == "ok", "control: second account passes the schema gate",
                          other.schema_status())
                    foreign = Onboarding(other).invoke(dict(CARD))
                    fcid = foreign.get("connection_id")
                    frow = reporter_of(fcid, store)
                    print("EVIDENCE control selection %s reporter=%s console USER()=%s equal=%s"
                          % (fcid, frow["reporter"], frow["u"], frow["same"]), flush=True)
                    check(frow["reporter"] == OTHER and frow["same"] == 0,
                          "control: reporter differs from the console's USER()", frow)
                    flease = prepare(fcid, other)
                    fbefore, fsel = effects(fcid, flease), selected()
                    print("EVIDENCE control before restart report|lease|app=" + fbefore, flush=True)
                    error, calls = restart_once(OwnerStore(str(sock)))
                    print("EVIDENCE control restart() -> %r (cause %r); owner_codex_readiness calls=%r"
                          % (error, getattr(error, "__cause__", None), calls), flush=True)
                    check(error is None, "control: restart() starts the console (2001060)", repr(error))
                    check(calls == [(("suspend", fcid), {"changed": 0})],
                          "control: owner_codex_readiness('suspend') returned changed=0", calls)
                    fafter = effects(fcid, flease)
                    print("EVIDENCE control after restart report|lease|app=%s selected=%s" % (fafter, selected()),
                          flush=True)
                    check(fsel != "-" and selected() == "-",
                          "control: the foreign selection is dropped (no lease or bridge accepts its CID any more)",
                          (fsel, selected()))
                    check(fafter.endswith("|unknown:-"), "control: the app sign-in of that connection is cleared", fafter)
                    error2, calls2 = restart_once(OwnerStore(str(sock)))
                    check(error2 is None and calls2 == [], "control: a second restart has nothing to do", (error2, calls2))
            finally:
                server.terminate()
                server.wait(30)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mariadb-prefix", type=Path, default=Path("/usr"))
    run(parser.parse_args().mariadb_prefix)
    print("RESULT PASS=%d FAIL=%d" % (RESULTS["PASS"], RESULTS["FAIL"]))
    sys.exit(1 if RESULTS["FAIL"] else 0)
