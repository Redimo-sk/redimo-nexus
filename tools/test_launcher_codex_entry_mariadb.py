#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""2001313 (R6a-CX): install-grok-bridge.sh gives the owner's bridge holder its own Codex object after 0087.

Runs as root inside a disposable container only (it creates Unix accounts and /etc/redimo-nexus): a MariaDB on
/run/mysqld/mysqld.sock without networking, the real clean installation (0086 and 0087 included) and the real
release steps install-canonical-thread.sh and install-grok-bridge.sh (with bridge-accounts.sh). Every part runs
under the identity it has in the product:
- the console (an ordinary account, unix_socket, role nexus_owner_console) selects one Grok (grok_device) and one
  Codex (chatgpt_device) connection through the real Onboarding; both bind to the holder ("bound");
- the Grok launcher code runs as nexus-grok-bridge-registrar and asks bridge_grok_context of this database itself.
Proof:
- with only the Grok object (as on VM 119) the bound Codex CID has no holder slot (codex_holder_not_ready);
- install-grok-bridge.sh adds exactly one Codex object (account and owner_state of the Grok object, no connection),
  keeps the Grok object and every other entry, keeps a backup, restarts nothing; a repeated run changes nothing;
- the launcher then resolves the Grok CID to the Grok slot and the Codex CID to "<holder>+codex"; a third CID is
  refused; one cycle per slot takes exactly its own assignment from the database and starts only the Python
  starter, never a provider CLI (no sign-in exists);
- the Grok binding, both bridge_grok_launch rows and the Grok slot stay unchanged.
No network, no credentials, no native application. The launcher's spawn (setpriv) is replaced by a recorder.
  docker run --rm -v TREE:/w -w /w/tools IMAGE python3 -B test_launcher_codex_entry_mariadb.py"""
import argparse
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
SOCK = Path("/run/mysqld/mysqld.sock")
CONFIG = Path("/etc/redimo-nexus/bridge-launcher.json")
HOLDER = "nxvlastnik"   # the owner's Unix account (uid 1000..60999), holder of the Grok and Codex profiles
CONSOLE = "ubuntu"      # the console's ordinary account in this image (uid 1000)
REGISTRAR = "nexus-grok-bridge-registrar"
STATE = "/srv/nexus-fixture/owner-state"
GROK_CARD = dict(action="login", provider="grok", mode="subscription", access_method="grok_device")
CODEX_CARD = dict(action="login", provider="codex", mode="subscription", access_method="chatgpt_device")
SLOTS = [{"provider_key": "grok", "app_installed": True, "modes": ["subscription", "api"],
          "access": {"methods": [{"id": "grok_device", "nexus_mode": "subscription", "flow": "device",
                                  "app_installed": True}]}},
         {"provider_key": "codex", "app_installed": True, "modes": ["subscription"],
          "access": {"methods": [{"id": "chatgpt_device", "nexus_mode": "subscription", "app_installed": True,
                                  "flow": "device"}]}}]
RESULTS = {"PASS": 0, "FAIL": 0}


def check(condition, label, detail=""):
    RESULTS["PASS" if condition else "FAIL"] += 1
    print(("PASS " if condition else "FAIL ") + label + (("  " + str(detail)) if detail and not condition else ""),
          flush=True)
    return condition


# ------------------------------------------------------------------ phases under their own identity

class FakeLoginSocket:
    """The console's login.sock peer: 'stav' answers OVERENE (no launcher, no profile in this phase)."""

    def __init__(self, path):
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(str(path))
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
                conn.sendall(b'{"stav": "OVERENE", "dovod": "fixture"}\n')


def phase_console_setup():
    from maria_owner import OwnerStore
    from owner_setup import OwnerSetup
    store = OwnerStore(str(SOCK))
    principal = f"unix:{os.getuid()}:{CONSOLE}"
    with store.cursor() as cur:
        cur.execute("CALL risk_owner_decide(%s,SHA2(%s,256),%s,1,0)", (principal, "terms", "terms"))
    setup = OwnerSetup(store)
    with patch("owner_setup.provider_states", return_value={}):
        for n, (step, value, extra) in enumerate((("manager_count", 2, {}),
                                                  ("manager_slot", 1, {"provider": "grok"}),
                                                  ("manager_slot", 2, {"provider": "codex"}),
                                                  ("nodes", 1, {}), ("path", "migration", {}))):
            setup.change(dict(step=step, expected_revision=n, value=value, request_id=str(uuid.uuid4()), **extra))
    return {"schema": store.schema_status()["state"]}


def phase_console_bind():
    from maria_owner import OwnerStore
    from onboarding import Onboarding
    import agent_readiness
    import grok_holder_login
    store = OwnerStore(str(SOCK))
    work = Path(tempfile.mkdtemp())
    FakeLoginSocket(work / "login.sock")
    grok_holder_login.CODEX_LOGIN_SOCKET = str(work / "no-codex-quota.sock")
    grok_holder_login.LOGIN_SOCKET = str(work / "no-grok-quota.sock")
    binds = []
    real_bind = agent_readiness.bridge_bind

    def recording_bind(cur, cid, provider="grok"):
        result = real_bind(cur, cid, provider)
        binds.append([provider, result])
        return result
    with patch("onboarding.catalogue", return_value=SLOTS), \
            patch("onboarding.agent_readiness.bridge_bind", recording_bind), \
            patch("grok_account.begin", side_effect=AssertionError("console Grok account login")), \
            patch("codex_adapter.begin", side_effect=AssertionError("codex_adapter.begin")), \
            patch("codex_adapter.login_state", side_effect=AssertionError("codex_adapter.login_state")):
        ob = Onboarding(store)
        ob.holder_login = grok_holder_login.HolderLogin(str(work / "login.sock"))
        ob.codex_holder_login = grok_holder_login.HolderLogin(str(work / "login.sock"), provider="codex")
        grok = ob.invoke(dict(GROK_CARD), owner_session="owner-a").get("connection_id")
        codex = ob.invoke(dict(CODEX_CARD), owner_session="owner-a").get("connection_id")
    return {"grok": grok, "codex": codex, "binds": binds}


def phase_launcher(args):
    import nexus_bridge_launcher as L
    out = {"uid": os.getuid(), "login": pwd.getpwuid(os.getuid()).pw_name}
    spawned = []

    def no_spawn(*a, **kw):
        spawned.append(repr(a))
        raise AssertionError("spawn")
    cfg = L.Config.load(CONFIG, provider="grok")
    out["slots"] = sorted(cfg.holders)
    out["grok_slot"] = cfg.grok.get(HOLDER)
    login = L.HolderLogin(cfg, {n: threading.Event() for n in cfg.holders}, pwd.getpwnam(CONSOLE).pw_uid)
    resolved = {}
    with patch.object(L, "spawn", no_spawn):
        for key, cid in (("grok", args.grok), ("codex", args.codex), ("third", str(uuid.uuid4()))):
            try:
                resolved[key] = login.holder(cid)
            except L.LoginRefused as refused:
                resolved[key] = "refused:" + str(refused)
    out["resolved"], out["spawned_by_holder"] = resolved, spawned
    if args.cycles:
        starts = []
        work = Path(tempfile.mkdtemp())

        def recording_spawn(entry, argv, env):
            target = work / ("setup-%d.json" % len(starts))
            starts.append({"user": entry.pw_name, "argv": list(argv), "file": str(target)})
            return subprocess.Popen(["sh", "-c", 'head -n 1 > "$0"', str(target)], stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        outcomes = {}
        with patch.object(L, "spawn", recording_spawn):
            for slot in sorted(cfg.holders, reverse=True):  # "<holder>+codex" first, then the Grok slot
                outcomes[slot] = L.cycle(cfg, slot)
        for start in starts:
            path = Path(start["file"])
            for _ in range(50):
                if path.exists() and path.read_text().endswith("\n"):
                    break
                time.sleep(.1)
            start["setup"] = json.loads(path.read_text())
        out["cycles"], out["starts"], out["python"] = outcomes, starts, L.PYTHON
    return out


def as_user(user, phase, *extra):
    entry = pwd.getpwnam(user)
    done = subprocess.run(["setpriv", f"--reuid={entry.pw_uid}", f"--regid={entry.pw_gid}", "--clear-groups",
                           "env", "HOME=/tmp", sys.executable, "-B", str(Path(__file__).resolve()),
                           "--phase", phase, *extra], capture_output=True, text=True)
    assert done.returncode == 0, (phase, done.stdout[-1500:], done.stderr[-2500:])
    return json.loads(done.stdout.strip().splitlines()[-1])


# ------------------------------------------------------------------ root orchestration

def run():
    assert os.getuid() == 0 and Path("/.dockerenv").exists(), "run as root inside a disposable container only"
    if subprocess.run(["id", HOLDER], capture_output=True).returncode != 0:
        subprocess.run(["useradd", "--create-home", "--uid", "1001", "--shell", "/usr/sbin/nologin", HOLDER], check=True)
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        root.chmod(0o755)
        data = root / "db"
        SOCK.parent.mkdir(parents=True, exist_ok=True)
        shim = root / "admin-client"
        shim.write_text('#!/bin/sh\n[ "$1" = --no-defaults ] && shift\nexec /usr/bin/mariadb --no-defaults --user=root "$@"\n')
        shim.chmod(0o755)
        bindir = root / "bin"
        bindir.mkdir()
        (bindir / "mariadb").symlink_to(shim)
        with (root / "db.log").open("wb") as log:
            subprocess.run(["mariadb-install-db", "--no-defaults", "--user=root", "--auth-root-authentication-method=normal",
                            "--skip-test-db", "--datadir=" + str(data)], stdout=log, stderr=log, check=True)
            server = subprocess.Popen(["mariadbd", "--no-defaults", "--user=root", "--skip-networking",
                                       "--default-time-zone=+00:00", "--datadir=" + str(data), "--socket=" + str(SOCK),
                                       "--pid-file=" + str(root / "pid")], stdout=log, stderr=log)
            try:
                for _ in range(300):
                    if SOCK.is_socket():
                        break
                    time.sleep(.1)

                def sql(query):
                    done = subprocess.run([str(shim), "--no-defaults", "--socket=" + str(SOCK), "--batch",
                                           "--skip-column-names"], input=query, text=True, capture_output=True)
                    assert done.returncode == 0, done.stderr[-1500:]
                    return done.stdout.strip()
                assert sql("SELECT @@skip_networking") == "1"
                pkg = root / "pkg"
                shutil.copytree(FOUNDATION, pkg, ignore=shutil.ignore_patterns("__pycache__"))
                pkg.chmod(0o755)
                subprocess.run(["sha256sum", "--strict", "-c", "SHA256SUMS"], cwd=pkg, check=True,
                               stdout=subprocess.DEVNULL)
                release = subprocess.run(["sha256sum", "SHA256SUMS"], cwd=pkg, check=True, capture_output=True,
                                         text=True).stdout.split()[0]
                done = subprocess.run([sys.executable, "-I", "-B", "nexus_migrate.py", "apply", "--clean", "--socket",
                                       str(SOCK), "--release", release, "--client", str(shim)], cwd=pkg,
                                      capture_output=True, text=True)
                assert done.returncode == 0, (done.stdout[-1500:], done.stderr[-1500:])
                applied = sql("USE nexus; SELECT GROUP_CONCAT(unit_id ORDER BY seq) FROM schema_migration "
                              "WHERE unit_id IN ('0086','0087') AND state='applied'")
                check(applied == "0086,0087", "clean installation applied 0086 and 0087", applied)
                uid = pwd.getpwnam(CONSOLE).pw_uid
                sql(f"""CREATE USER '{CONSOLE}'@'localhost' IDENTIFIED VIA unix_socket;
                        GRANT nexus_owner_console TO '{CONSOLE}'@'localhost';
                        SET DEFAULT ROLE nexus_owner_console FOR '{CONSOLE}'@'localhost';
                        USE nexus;
                        INSERT INTO risk_owner_install(singleton,instance_id,owner_id,principal)
                        SELECT 1,UUID(),owner_id,'unix:{uid}:{CONSOLE}' FROM owner_thread WHERE thread_key='first'""")
                check(as_user(CONSOLE, "console-setup")["schema"] == "ok", "console: terms and setup (Grok + Codex)")
                steps = root / "canonical-state"
                steps.mkdir(mode=0o700)
                env = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}")
                done = subprocess.run(["sh", str(pkg / "install-canonical-thread.sh"), str(SOCK), str(steps)],
                                      env=env, capture_output=True, text=True)
                check(done.returncode == 0, "install-canonical-thread.sh", done.stderr[-800:])
                env_root = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}")

                def install_step(*extra):
                    done = subprocess.run(["bash", str(pkg / "install-grok-bridge.sh"), *extra], env=env_root,
                                          capture_output=True, text=True)
                    return done.returncode, done.stdout.strip(), done.stderr.strip()
                # Clean installation, no launcher configuration yet: the holder row, registrar and workers.
                rc, out, err = install_step("--holder", HOLDER)
                print("EVIDENCE install-grok-bridge.sh --holder (no config): rc=%s out=%r err=%r" % (rc, out, err),
                      flush=True)
                check(rc == 0 and "codex_holder_entry" not in out and "not written" in err,
                      "install step without bridge-launcher.json: holder row only, no Codex object", (rc, out, err))
                bound = as_user(CONSOLE, "console-bind")
                grok_cid, codex_cid = bound["grok"], bound["codex"]
                print("EVIDENCE binds=%r grok=%s codex=%s" % (bound["binds"], grok_cid, codex_cid), flush=True)
                check(["grok", "bound"] in bound["binds"] and bound["binds"][-1] == ["codex", "bound"],
                      "0086 and 0087: both selections bound to the holder", bound["binds"])

                def launch(cid):
                    return sql(f"USE nexus; SELECT CONCAT_WS('|',login_name,provider_key,connection_id,generation,"
                               f"thread_id,agent_id,issuer_lock) FROM bridge_grok_launch WHERE connection_id='{cid}'")
                grok_launch, codex_launch = launch(grok_cid), launch(codex_cid)
                print("EVIDENCE bridge_grok_launch grok=%s codex=%s" % (grok_launch, codex_launch), flush=True)
                check("\n" not in grok_launch and grok_launch.startswith(f"{HOLDER}-grok|grok|{grok_cid}|"),
                      "exactly one bridge_grok_launch row for the Grok CID", grok_launch)
                check("\n" not in codex_launch and codex_launch.startswith(f"{HOLDER}-codex|codex|{codex_cid}|"),
                      "exactly one bridge_grok_launch row for the Codex CID", codex_launch)
                check(sql("USE nexus; SELECT COUNT(*) FROM bridge_grok_launch") == "2", "no other launch row")

                # VM 119 before the fix: the Grok object only (written by hand, assigned shape).
                grok_obj = {"name": HOLDER, "provider": "grok", "account": 1, "owner_state": STATE}
                original = {"holders": [HOLDER, grok_obj], "worker_uid_range": [61000, 61999]}
                CONFIG.parent.mkdir(mode=0o755, exist_ok=True)
                CONFIG.write_text(json.dumps(original) + "\n")
                CONFIG.chmod(0o644)
                before = CONFIG.read_bytes()
                ids = ["--grok", grok_cid, "--codex", codex_cid]
                old = as_user(REGISTRAR, "launcher", *ids)
                print("EVIDENCE launcher before (uid %s %s): %r" % (old["uid"], old["login"], old["resolved"]), flush=True)
                check(old["slots"] == [HOLDER], "before: only the Grok slot", old["slots"])
                check(old["resolved"]["codex"] == "refused:nepripravene",
                      "before: the bound Codex CID has no holder slot (codex_holder_not_ready)", old["resolved"])
                check(old["resolved"]["grok"] == HOLDER, "before: the Grok CID resolves to the Grok slot", old["resolved"])

                rc, out, err = install_step()
                print("EVIDENCE install-grok-bridge.sh (upgrade): rc=%s out=%r err=%r" % (rc, out, err), flush=True)
                check(rc == 0 and f"codex_holder_entry added {HOLDER}" in out and "Restart " in out,
                      "install step adds the Codex object and restarts nothing", (rc, out, err))
                backups = sorted(CONFIG.parent.glob("bridge-launcher.json.pred-*"))
                check(len(backups) == 1 and backups[0].read_bytes() == before
                      and backups[0].stat().st_uid == 0 and (backups[0].stat().st_mode & 0o777) == 0o644,
                      "backup bridge-launcher.json.pred-<UTC> (root 0644) holds the previous bytes", backups)
                written = json.loads(CONFIG.read_text())
                codex_obj = {"name": HOLDER, "provider": "codex", "account": 1, "owner_state": STATE}
                check(written == {"holders": [HOLDER, grok_obj, codex_obj], "worker_uid_range": [61000, 61999]},
                      "Grok object and every entry unchanged, exactly one Codex object after it", written)
                st = CONFIG.stat()
                check(st.st_uid == 0 and st.st_gid == 0 and (st.st_mode & 0o777) == 0o644, "file stays root:root 0644")
                after = CONFIG.read_bytes()
                rc, out, err = install_step()
                check(rc == 0 and f"codex_holder_entry present {HOLDER}" in out and CONFIG.read_bytes() == after
                      and len(list(CONFIG.parent.glob("bridge-launcher.json.pred-*"))) == 1,
                      "repeated run: present, nothing changed, no second backup", (rc, out, err))

                new = as_user(REGISTRAR, "launcher", *ids, "--cycles")
                print("EVIDENCE launcher after: slots=%r resolved=%r cycles=%r" % (new["slots"], new["resolved"],
                                                                                 new.get("cycles")), flush=True)
                check(new["slots"] == [HOLDER, HOLDER + "+codex"] and new["grok_slot"] == old["grok_slot"],
                      "after: Grok slot identical, Codex slot <holder>+codex", new["slots"])
                check(new["resolved"]["grok"] == HOLDER, "after: the Grok CID resolves to the Grok slot")
                check(new["resolved"]["codex"] == HOLDER + "+codex", "after: the Codex CID resolves to the Codex slot")
                check(new["resolved"]["third"] == "refused:nepripravene", "after: a third CID is refused",
                      new["resolved"])
                check(new["spawned_by_holder"] == [] and old["spawned_by_holder"] == [],
                      "holder resolution started no process")
                starts = new["starts"]
                check(len(starts) == 2 and all(s["user"] == HOLDER and s["argv"][0] == new["python"]
                                               and s["argv"][1:3] == ["-I", "-B"] and len(s["argv"]) == 4
                                               and s["argv"][3].endswith("/bridge_grok_start.py") for s in starts),
                      "each cycle started only the Python starter under the holder, never a provider CLI", starts)
                codex_setup, grok_setup = starts[0]["setup"], starts[1]["setup"]
                check(codex_setup.get("provider") == "codex" and codex_setup["context"]["connection"] == codex_cid
                      and codex_setup["account"] == 1 and codex_setup["owner_state"] == STATE,
                      "Codex cycle: its own assignment from the database, provider codex", codex_setup)
                check("provider" not in grok_setup and grok_setup["context"]["connection"] == grok_cid,
                      "Grok cycle: its own assignment with the unchanged call (no provider key)", grok_setup)
                check(launch(grok_cid) == grok_launch and launch(codex_cid) == codex_launch,
                      "both bridge_grok_launch rows unchanged by the step and the cycles")
                import bridge_launcher_codex as BC
                for bad, reason in (([grok_obj, dict(codex_obj, name="daemon")], "other_codex_holder"),
                                    ([grok_obj, codex_obj, dict(codex_obj)], "other_codex_holder"),
                                    ([dict(grok_obj, name="daemon")], "no_single_grok_holder"),
                                    ([grok_obj, dict(grok_obj, name="daemon")], "no_single_grok_holder"),
                                    ([dict(grok_obj, account=0)], "grok_holder_incomplete"),
                                    ([dict(grok_obj, owner_state="relative/state")], "grok_holder_incomplete")):
                    try:
                        BC.plan(dict(original, holders=bad), HOLDER)
                        got = "accepted"
                    except BC.Refused as refused:
                        got = str(refused)
                    check(got == reason, "check refuses %s before any change" % reason, got)
            finally:
                server.terminate()
                server.wait(timeout=60)
    print("RESULT PASS=%d FAIL=%d" % (RESULTS["PASS"], RESULTS["FAIL"]), flush=True)
    return 1 if RESULTS["FAIL"] else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("console-setup", "console-bind", "launcher"))
    parser.add_argument("--grok")
    parser.add_argument("--codex")
    parser.add_argument("--cycles", action="store_true")
    a = parser.parse_args()
    if a.phase is None:
        sys.exit(run())
    result = {"console-setup": phase_console_setup, "console-bind": phase_console_bind,
              "launcher": lambda: phase_launcher(a)}[a.phase]()
    print(json.dumps(result))
