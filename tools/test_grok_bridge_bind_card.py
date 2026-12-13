#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""R2-P132 D: the Grok card binds its selection to the bridge holder (owner_grok_bridge_bind) on a disposable,
unnetworked MariaDB.

The database listens only on a Unix socket (--skip-networking). The schema is the real clean installation
(nexus_migrate.py apply --clean, as init-owner-db.sh does) plus readiness-selection-change.sql of this tree and
grok-bridge-assign.sql of Rozhranie 2 (unit 0086, read from git commit cd5acd7f into a temporary file; it is not
part of this tree). The console account is created exactly as init-owner-db.sh creates it (unix_socket, role
nexus_owner_console). The owner's setup goes through the real procedures (OwnerSetup.change, risk_owner_decide).
The card is the real Onboarding.invoke({action:'login', provider:'grok', mode:'subscription',
access_method:'grok_device'}) of the console's own OwnerStore; the bridge launcher is unavailable (no socket),
so a bound selection answers exactly as R6a.2 does today without a launcher (grok_holder_unavailable).
Steps: no holder -> holder_missing; holder inserted by root -> thread_missing on the clean installation without
install-canonical-thread.sh; after that real installer step -> bound with exactly one bridge_grok_launch row;
a repeated login changes nothing and, with the bridge already in place, binds nothing (R6a-CX poistka). The server runs in UTC (--default-time-zone=+00:00): bridge_grok_launch
compares valid_from columns filled by CURRENT_TIMESTAMP (session time zone) with task_now() (UTC); on a host
with another time zone a fresh seat, agent and project would only become valid hours later. No network, no credentials, no native application.
Run as an ordinary (non-root) user: python3 -B tools/test_grok_bridge_bind_card.py [--mariadb-prefix /usr]"""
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
ROOT = TOOLS.parent
FOUNDATION = ROOT / "foundation"
sys.path.insert(0, str(FOUNDATION))
ASSIGN_COMMIT = "cd5acd7f"
ASSIGN_UNIT = "foundation/grok-bridge-assign.sql"
HOLDER = "nxvlastnik-grok"
CARD = dict(action="login", provider="grok", mode="subscription", access_method="grok_device")
SLOT = {"provider_key": "grok", "app_installed": True, "modes": ["subscription"],
        "access": {"methods": [{"id": "grok_device", "nexus_mode": "subscription", "app_installed": True,
                                "flow": "device"}]}}
IDLE = {"provider": "grok", "mode": "subscription", "ready": False, "login_state": "idle", "holder_verified": False}
RESULTS = {"PASS": 0, "FAIL": 0}


def check(condition, label, detail=""):
    RESULTS["PASS" if condition else "FAIL"] += 1
    print(("PASS " if condition else "FAIL ") + label + (("  " + str(detail)) if detail and not condition else ""),
          flush=True)
    return condition


def binary(prefix, *names):
    return next(str(prefix / name) for name in names if (prefix / name).exists())


def run(prefix):
    from maria_owner import OwnerStore
    from onboarding import Onboarding
    from owner_setup import OwnerSetup
    import agent_readiness
    import grok_holder_login
    console = pwd.getpwuid(os.getuid()).pw_name
    assert os.getuid() != 0, "run as an ordinary user: the console account must not be root"
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        root.chmod(0o755)
        data, sock = root / "db", root / "db.sock"
        client = binary(prefix, "bin/mariadb", "bin/mysql")
        # The migration runner and the installer step call the client as the OS user; the administrator is root.
        shim = root / "admin-client"
        shim.write_text(f'#!/bin/sh\n[ "$1" = --no-defaults ] && shift\nexec {client} --no-defaults --user=root "$@"\n')
        shim.chmod(0o700)
        bindir = root / "bin"
        bindir.mkdir()
        (bindir / "mariadb").symlink_to(shim)
        assign = root / "grok-bridge-assign.sql"
        # In a composed release the unit is part of the tree (Integrator); before that it came from git.
        assign.write_bytes((ROOT / ASSIGN_UNIT).read_bytes() if (ROOT / ASSIGN_UNIT).is_file() else
                           subprocess.run(["git", "show", f"{ASSIGN_COMMIT}:{ASSIGN_UNIT}"], cwd=ROOT, check=True,
                                          capture_output=True).stdout)
        with (root / "db.log").open("wb") as log:
            subprocess.run([binary(prefix, "bin/mariadb-install-db", "bin/mysql_install_db"), "--no-defaults",
                            "--auth-root-authentication-method=normal", "--skip-test-db", "--basedir=" + str(prefix),
                            "--datadir=" + str(data)], stdout=log, stderr=log, check=True)
            server = subprocess.Popen([binary(prefix, "sbin/mariadbd", "bin/mariadbd"), "--no-defaults",
                                       "--skip-networking", "--default-time-zone=+00:00", "--basedir=" + str(prefix), "--datadir=" + str(data),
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
                sql((FOUNDATION / "readiness-selection-change.sql").read_text())
                sql(assign.read_text())
                principal = f"unix:{os.getuid()}:{console}"
                sql(f"""CREATE USER '{console}'@'localhost' IDENTIFIED VIA unix_socket;
                        GRANT nexus_owner_console TO '{console}'@'localhost';
                        SET DEFAULT ROLE nexus_owner_console FOR '{console}'@'localhost';
                        USE nexus;
                        INSERT INTO risk_owner_install(singleton,instance_id,owner_id,principal)
                        SELECT 1,UUID(),owner_id,'{principal}' FROM owner_thread WHERE thread_key='first'""")
                grants = sql("SHOW GRANTS FOR nexus_owner_console")
                assert "owner_grok_bridge_bind" in grants and "readiness_selection_change" in grants, grants

                store = OwnerStore(str(sock))
                check(store.schema_status()["state"] == "ok", "console OwnerStore: schema register ok",
                      store.schema_status())

                def one(query, args=()):
                    with store.cursor() as cur:
                        cur.execute(query, args)
                        return cur.fetchone()
                who = one("SELECT USER() AS u, CURRENT_ROLE() AS r")
                print("EVIDENCE console session USER()=%s CURRENT_ROLE()=%s" % (who["u"], who["r"]), flush=True)
                check(who["u"] == console + "@localhost" and who["r"] == "nexus_owner_console",
                      "console connects as its own unix_socket account with role nexus_owner_console", who)

                # --- the owner's setup through the console (real procedures) -----------------------------------
                text = "fixture terms"
                with store.cursor() as cur:
                    cur.execute("CALL risk_owner_decide(%s,SHA2(%s,256),%s,1,0)", (principal, text, text))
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

                def selected():
                    return sql("""USE nexus; SELECT COALESCE(GROUP_CONCAT(CONCAT(s.connection_id,'/',c.access_method,'/',c.reporter)),'-')
                        FROM readiness_selected s JOIN readiness_connection c ON c.connection_id=s.connection_id""")

                def state(cid):
                    """Everything owner_grok_bridge_bind may write, plus the launch rows of the CID."""
                    return sql(f"""USE nexus; SELECT CONCAT_WS('|',
                        (SELECT COUNT(*) FROM bridge_grok_launch WHERE connection_id='{cid}'),
                        (SELECT COALESCE(GROUP_CONCAT(CONCAT(id,':',member_role,':',source_ref,':',IFNULL(valid_to,'-')) ORDER BY id),'-')
                           FROM project_member WHERE source='owner-manager-assignment' AND created_by='owner-console'),
                        (SELECT COALESCE(GROUP_CONCAT(CONCAT(login_name,':',agent_id,':',valid_from,':',IFNULL(valid_to,'-'))),'-')
                           FROM task_agent_binding WHERE login_name='{HOLDER}'),
                        (SELECT COALESCE(GROUP_CONCAT(CONCAT(agent_id,':',thread_id) ORDER BY agent_id,thread_id),'-')
                           FROM task_agent_scope))""")

                binds = []
                real_bind = agent_readiness.bridge_bind

                def recording_bind(cur, cid):
                    try:
                        result = real_bind(cur, cid)
                    except Exception as exc:
                        binds.append((cid, "error %s" % (exc.args,)))
                        raise
                    binds.append((cid, result))
                    return result
                asked = []
                real_ask = grok_holder_login._ask

                def recording_ask(*args, **kw):
                    asked.append(args[1])
                    return real_ask(*args, **kw)

                ob = Onboarding(store)
                ob.holder_login = grok_holder_login.HolderLogin(str(root / "no-launcher.sock"))
                with patch("onboarding.catalogue", return_value=[SLOT]), \
                        patch("onboarding.agent_readiness.bridge_bind", recording_bind), \
                        patch("grok_holder_login._ask", recording_ask):

                    def login(expected=None):
                        try:
                            return ob.invoke(dict(CARD, connection_id=expected), owner_session="owner-a")
                        except Exception as exc:
                            return exc

                    # --- 1. no holder: the card creates the selection, the bind answers holder_missing --------
                    answer = login()
                    cid = answer.get("connection_id") if isinstance(answer, dict) else None
                    print("EVIDENCE login 1 -> %r; bind=%r; launcher=%r" % (answer, binds, asked), flush=True)
                    check(isinstance(cid, str) and str(uuid.UUID(cid)) == cid and answer == dict(IDLE, connection_id=cid),
                          "login without a selection: idle with the new CID", answer)
                    check(binds == [(cid, "holder_missing")], "bind after the selection: holder_missing", binds)
                    check(asked == [], "holder_missing: launcher not asked", asked)
                    check(selected() == f"{cid}/grok_device/{console}", "selection reporter is the console account",
                          selected())

                    # --- 2. holder installed by root; clean installation without the system thread ---------------
                    sql(f"USE nexus; INSERT INTO bridge_grok_holder(login_name) VALUES('{HOLDER}')")
                    canonical = sql("USE nexus; SELECT COUNT(*) FROM owner_canonical_project_thread")
                    answer = login(cid)
                    print("EVIDENCE login 2 (holder, owner_canonical_project_thread rows=%s) -> %r; bind=%r"
                          % (canonical, answer, binds[-1:]), flush=True)
                    check(canonical == "0" and binds[-1] == (cid, "thread_missing") and answer == dict(IDLE, connection_id=cid),
                          "clean installation without install-canonical-thread.sh: thread_missing, idle with the CID",
                          (canonical, binds[-1:], answer))
                    check(asked == [] and state(cid).startswith("0|-|-|"), "thread_missing: nothing written, no launcher",
                          (asked, state(cid)))

                    # --- 3. the real installer step of setup-ubuntu.sh creates and binds the system thread -------
                    steps = root / "canonical-state"
                    steps.mkdir(mode=0o700)
                    env = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}")
                    done = subprocess.run(["sh", str(FOUNDATION / "install-canonical-thread.sh"), str(sock), str(steps)],
                                          env=env, capture_output=True, text=True)
                    check(done.returncode == 0, "install-canonical-thread.sh (setup-ubuntu.sh step) succeeded",
                          done.stderr[-800:])
                    answer = login(cid)
                    after_first = state(cid)
                    print("EVIDENCE login 3 -> %r; bind=%r; launcher=%r; state=%s"
                          % (answer, binds[-1:], asked, after_first), flush=True)
                    check(binds[-1] == (cid, "bound"), "after the holder and the system thread: bound", binds[-1:])
                    check(after_first.startswith("1|"), "exactly one bridge_grok_launch row for the CID", after_first)
                    check(isinstance(answer, grok_holder_login.Unavailable) and str(answer) == "grok_holder_unavailable"
                          and asked == ["stav"],
                          "bound: R6a.2 holder login asks the (unavailable) launcher first for 'stav', as today", (answer, asked))

                    # --- 4. a repeated login changes nothing; the bridge is in place, so it binds nothing -------
                    # R6a-CX poistka (architekt 11. 12.): with a bridge thread the card skips owner_grok_bridge_bind.
                    sel = selected()
                    answer = login(cid)
                    print("EVIDENCE login 4 -> %r; bind=%r; state=%s" % (answer, binds[-1:], state(cid)), flush=True)
                    check(len(binds) == 3 and state(cid) == after_first and selected() == sel,
                          "repeated login with the bridge in place: no bind, nothing changed",
                          (binds, after_first, state(cid)))
                    check(isinstance(answer, grok_holder_login.Unavailable) and asked == ["stav", "stav"],
                          "repeated login: same R6a.2 answer", (answer, asked))
            finally:
                server.terminate()
                server.wait(30)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mariadb-prefix", type=Path, default=Path("/usr"))
    run(parser.parse_args().mariadb_prefix)
    print("RESULT PASS=%d FAIL=%d" % (RESULTS["PASS"], RESULTS["FAIL"]))
    sys.exit(1 if RESULTS["FAIL"] else 0)
