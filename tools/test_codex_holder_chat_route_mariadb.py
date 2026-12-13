#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Where the owner's Codex work session is after the holder login, and which route an ordinary message takes there
(architect 12. 12., confirmation for the CEO step on R6f4).

Disposable, unnetworked MariaDB (Unix socket only, --default-time-zone=+00:00); the real clean installation; the
console account as init-owner-db.sh creates it. The owner's terms and setup with provider=codex, the card's login
(Onboarding.invoke codex chatgpt_device), the holder row and install-canonical-thread.sh as in
test_codex_ready_holder_mariadb.py, until owner_codex_bridge_bind answers 'bound'. Then, through the console's real
OwnerStore and the same owner_input the HTTP layer builds (nexus.py /change):
- the conversation: the bridge row's thread is the canonical manager thread (project_id NULL, not 'first'), the owner
  sees it in /state under its title, and only there Codex is marked grok_bridge_ready;
- an ordinary message to Codex alone in that thread is captured for the holder bridge (bridge_grok_delivery, the
  selection's CID), not for the reviewed route A (no candidate, no effect), and team_targets shows it as
  manual_work_session / bridge_queued;
- the same message in the 'first' thread is not captured and has no manual_work_session row;
- Grok selected too (grok_device, owner_grok_bridge_bind): a message to Grok alone in the canonical thread goes over
  the holder bridge; one message to Codex and Grok is recorded as it is (today: refused as a whole, RecipientUnavailable).
No network, no credentials, no native application.
Run as an ordinary (non-root) user: python3 -B tools/test_codex_holder_chat_route_mariadb.py [--mariadb-prefix /usr]"""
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
sys.path.insert(0, str(TOOLS))
import test_codex_ready_holder_mariadb as base  # noqa: E402  (shared fixture helpers, unchanged)
from test_codex_ready_holder_mariadb import FOUNDATION, UNITS, HOLDER, CARD, SLOT, check, binary, unit_text, FakeLauncher  # noqa: E402


def run(prefix):
    import maria_owner
    from maria_owner import OwnerStore, OwnerChatInput, AUDIT_ACTOR
    from onboarding import Onboarding
    from owner_setup import OwnerSetup, SetupConflict
    import agent_readiness
    import grok_holder_login
    import manager_message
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
                import json
                listed = {entry["file"] for entry in json.loads((pkg / "schema-migrations.json").read_text())["units"]}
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
                launcher = FakeLauncher(root / "login.sock", stav="OVERENE")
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
                        patch("codex_adapter.begin", side_effect=forbidden), \
                        patch("codex_adapter.login_state", side_effect=forbidden), \
                        patch("codex_adapter.disconnect", side_effect=forbidden), \
                        patch("codex_adapter.plan", side_effect=forbidden), \
                        patch("codex_adapter.execute_public_pilot", side_effect=forbidden):
                    ob = Onboarding(store)
                    ob.codex_holder_login = grok_holder_login.HolderLogin(launcher.path, provider="codex")
                    ob.holder_login = grok_holder_login.HolderLogin(launcher.path)
                    cid = ob.invoke(dict(CARD), owner_session="owner-a").get("connection_id")
                    sql(f"USE nexus; INSERT INTO bridge_grok_holder(login_name) VALUES('{HOLDER}')")
                    steps = root / "canonical-state"
                    steps.mkdir(mode=0o700)
                    env = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}")
                    done = subprocess.run(["sh", str(FOUNDATION / "install-canonical-thread.sh"), str(sock), str(steps)],
                                          env=env, capture_output=True, text=True)
                    check(done.returncode == 0, "install-canonical-thread.sh succeeded", done.stderr[-800:])
                    # 3f9cd5e7: a login for an existing selection names it (else agent_connection_changed).
                    answer = ob.invoke(dict(CARD, connection_id=cid), owner_session="owner-a")
                    check(binds[-1:] == [("codex", "bound")] and answer.get("connection_id") == cid,
                          "holder login: owner_codex_bridge_bind bound for the card's selection", (binds, answer))

                    # As on R6f4 after the holder login: the console takes the verified selection over (roster).
                    ob.dispatch.sessions.clear()
                    ob._codex_holder_cache.clear()
                    roster = ob.roster()
                    taken = ob.dispatch.sessions.get("codex")
                    print(f"EVIDENCE roster: codex session={taken!r}; agents={[(a['provider'], a['state'], a['reason']) for a in roster['agents']]}", flush=True)
                    check(taken is not None, "roster(): the console took the Codex holder selection over", roster.get("agents"))

                    # --- 1. the conversation of the work session ---------------------------------------------------
                    row = sql(f"""USE nexus; SELECT CONCAT(a.thread_id,'|',COALESCE(t.project_id,'NULL'),'|',t.thread_key,'|',t.title,'|',
                        (SELECT COUNT(*) FROM owner_canonical_project_thread v WHERE v.thread_id=a.thread_id))
                        FROM bridge_grok_launch a JOIN owner_thread t ON t.id=a.thread_id WHERE a.connection_id='{cid}'""")
                    canon, project_id, key, title, mapped = row.split("|")
                    canon = int(canon)
                    first = int(sql("USE nexus; SELECT id FROM owner_thread WHERE thread_key='first'"))
                    print(f"EVIDENCE bridge row thread={canon} project_id={project_id} key={key} title={title!r} canonical_map={mapped}", flush=True)
                    check(project_id == "NULL" and key != "first" and mapped == "1" and canon != first,
                          "the work session's thread is the canonical manager thread (project_id NULL, not 'first')", row)
                    coordination = sql(f"USE nexus; SELECT thread_id FROM owner_coordination_thread")
                    check(coordination == str(canon), "the canonical thread is the owner's coordination thread", coordination)
                    state = store.state()
                    items = {item["id"]: item for item in state.get("item", [])}
                    shown = items.get(canon, {})
                    print(f"EVIDENCE /state item for the canonical thread: name={shown.get('name')!r} kind={shown.get('kind')!r} "
                          f"recipients={[r.get('provider_key') for r in shown.get('recipients') or []]}", flush=True)
                    check(bool(shown) and shown.get("name") == title,
                          f"the owner sees the canonical thread in /state under its title {title!r}", shown)
                    members = sql(f"""USE nexus; SELECT GROUP_CONCAT(CONCAT(thread_id,':',provider_key,':',grok_bridge_ready) ORDER BY thread_id)
                        FROM owner_console_thread_members WHERE provider_key='codex'""")
                    print(f"EVIDENCE codex members (thread:provider:bridge_ready) = {members}", flush=True)
                    ready = {int(part.split(":")[0]) for part in members.split(",") if part.endswith(":1")}
                    check(ready == {canon}, "Codex is bridge-ready only in the canonical thread", members)

                    # --- 2. an ordinary message to Codex alone, as nexus.py /change builds it -------------------------
                    def post(thread, recipients, body):
                        data = dict(action="message", request_id=str(uuid.uuid4()), thread=thread, body=body,
                                    attachments=[], recipients=recipients)
                        token = AUDIT_ACTOR.set(principal)
                        try:
                            owner_input = (OwnerChatInput.from_request(principal, data)
                                           or OwnerChatInput.from_request(principal, data, grok=True)
                                           or OwnerChatInput.from_request(principal, data, bridge="codex"))
                            assert owner_input is not None
                            return store.post_addressed(data, owner_input=owner_input)["message_id"]
                        finally:
                            AUDIT_ACTOR.reset(token)

                    def route(mid):
                        return sql(f"""USE nexus; SELECT CONCAT(
                            (SELECT COUNT(*) FROM bridge_grok_delivery WHERE message_id={mid} AND connection_id='{cid}'),'|',
                            (SELECT COUNT(*) FROM bridge_grok_delivery WHERE message_id={mid}),'|',
                            (SELECT COUNT(*) FROM owner_manager_pair_candidate WHERE message={mid}),'|',
                            (SELECT COUNT(*) FROM manager_pair_effect WHERE message_id={mid}),'|',
                            (SELECT COUNT(*) FROM manager_message_effect))""")

                    def targets(thread, mid):
                        return manager_message.handle(ob, dict(action="team_targets", thread=thread, message=mid))["targets"]
                    with patch("manager_message.ai_manager_messages_enabled", return_value=True), \
                            patch("maria_owner.ai_manager_messages_enabled", return_value=True):
                        mid = post(canon, ["codex"], "Synthetic ordinary message for the canonical thread.")
                        r = route(mid)
                        print(f"EVIDENCE canonical message {mid}: bridge(cid)|bridge(all)|candidate|pair_effect|message_effect = {r}", flush=True)
                        check(r == "1|1|0|0|0", "canonical thread: captured for the holder bridge (selection's CID), "
                              "no reviewed-route candidate, no effect", r)
                        seen = targets(canon, mid)
                        print(f"EVIDENCE team_targets canonical: {seen}", flush=True)
                        check(any(t.get("provider") == "codex" and t.get("transport") == "manual_work_session"
                                  and t.get("connection_id") == cid and t.get("state") == "bridge_queued" for t in seen),
                              "canonical thread: team_targets shows Codex as manual_work_session / bridge_queued", seen)
                        before = sql("USE nexus; SELECT COUNT(*) FROM bridge_grok_delivery")
                        try:
                            other = post(first, ["codex"], "Synthetic ordinary message for the first thread.")
                        except maria_owner.RecipientUnavailable:
                            other = None
                        after = sql("USE nexus; SELECT COUNT(*) FROM bridge_grok_delivery")
                        if other is None:
                            print(f"EVIDENCE first-thread message to Codex: RecipientUnavailable (not stored), bridge rows {before}->{after}", flush=True)
                            check(before == after, "'first' thread: Codex is not an available recipient there; nothing reaches the bridge",
                                  (before, after))
                        else:
                            r = route(other)
                            seen = targets(first, other)
                            print(f"EVIDENCE first-thread message {other}: route={r} team_targets={seen}", flush=True)
                            check(r.split("|")[:2] == ["0", "0"] and not any(t.get("transport") == "manual_work_session" for t in seen),
                                  "'first' thread: not captured for the bridge, no manual_work_session row", (r, seen))

                    # --- 3. Grok selected through the same holder -----------------------------------------------------
                    try:
                        g = ob.invoke(dict(grok_card), owner_session="owner-a")
                    except Exception as exc:  # evidence only: the Codex part above stands on its own
                        g = {"error": repr(exc)}
                    gcid = g.get("connection_id")
                    print(f"EVIDENCE grok login -> {g}; binds={binds[-2:]}", flush=True)
                    grow = sql(f"USE nexus; SELECT COALESCE(GROUP_CONCAT(thread_id),'-') FROM bridge_grok_launch WHERE connection_id='{gcid}'") if gcid else "-"
                    check(grow == str(canon), "Grok's bridge row is in the same canonical thread", (grow, canon, g))
                    if grow == str(canon):
                        with patch("manager_message.ai_manager_messages_enabled", return_value=True), \
                                patch("maria_owner.ai_manager_messages_enabled", return_value=True):
                            gm = post(canon, ["grok"], "Synthetic message for Grok alone.")
                            gr = sql(f"USE nexus; SELECT COALESCE(GROUP_CONCAT(connection_id),'-') FROM bridge_grok_delivery WHERE message_id={gm}")
                            seen = targets(canon, gm)
                            print(f"EVIDENCE grok-only message {gm}: bridge connection={gr} team_targets={seen}", flush=True)
                            check(gr == gcid and any(t.get("provider") == "grok" and t.get("transport") == "registered_grok" for t in seen),
                                  "canonical thread: a message to Grok alone goes over the holder bridge (registered_grok)", (gr, seen))
                            before = sql("USE nexus; SELECT CONCAT((SELECT COUNT(*) FROM owner_message),'/',(SELECT COUNT(*) FROM bridge_grok_delivery))")
                            try:
                                both = post(canon, ["codex", "grok"], "Synthetic message for Codex and Grok.")
                            except maria_owner.RecipientUnavailable:
                                both = None
                            after = sql("USE nexus; SELECT CONCAT((SELECT COUNT(*) FROM owner_message),'/',(SELECT COUNT(*) FROM bridge_grok_delivery))")
                            if both is None:
                                print(f"EVIDENCE codex+grok message: RecipientUnavailable, nothing stored; messages/bridge rows {before}->{after}", flush=True)
                                check(before == after, "one message to Codex and Grok: refused as a whole (RecipientUnavailable), "
                                      "nothing stored or bridged", (before, after))
                            else:
                                br = sql(f"USE nexus; SELECT COALESCE(GROUP_CONCAT(connection_id),'-') FROM bridge_grok_delivery WHERE message_id={both}")
                                seen = targets(canon, both)
                                print(f"EVIDENCE codex+grok message {both}: bridge connection={br} team_targets={seen}", flush=True)
                                check(br == gcid and not any(t.get("provider") == "codex" and t.get("transport") == "manual_work_session" for t in seen),
                                      "one message to Codex and Grok: the bridge carries Grok only, Codex has no work-session row", (br, seen))
            finally:
                if launcher:
                    launcher.close()
                server.terminate()
                server.wait(timeout=60)
    print(f"RESULT PASS={base.RESULTS['PASS']} FAIL={base.RESULTS['FAIL']}", flush=True)
    return 1 if base.RESULTS["FAIL"] else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mariadb-prefix", default="/usr")
    sys.exit(run(Path(parser.parse_args().mariadb_prefix)))
