# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""B1 "Grok v Nexuse" on disposable MariaDB (run only through tools/test-b1-grok-nexus.sh, as root in unshare --net).

Real: the console (nexus.py, owner nobody), the bridge (most.py, nexus mode), the gateway (brana_boti.py without a
public address, control socket and B1 socket), the B1 launcher (grok_nexus_spustac.Launcher under nexus-grok-nexus with
CAP_SETUID/SETGID/SETPCAP and seccomp) and the bot process (grok_nexus_bot.py under the Grok holder's uid via setpriv and
bridge_child_guard). Replaced only at the model boundary: grok_nexus_model.odpovedz answers "Odpoveď <bot>" and
grok_nexus_model.meraj (0090) reads the QA control file b1-qa-meranie.json in the holder's state (none: a failed reading).

Checks: P1 two bots answer their own message (answered in the console); P2 revoking iris does not touch grok-bot,
iris answers again after refresh, a repeated message gets no second answer, after a restart of the services both
answer without a new login; a bot cannot use another bot's grant under the same uid; limits (total, per bot, 80 %,
95 %, share 0 %, no measurement) start no bot and the card says why; rule 132 (no private Redimo network)."""
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import pwd
import socket
import subprocess
import sys
import tempfile
import time
import uuid

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import skuska_bot_connect as k7  # noqa: E402  (api, ok, port, process: the K7 console, bridge and gateway entries)

ok, api = k7.ok, k7.api
LAUNCHER, HOLDER = "nexus-grok-nexus", "nx-b1-holder"
STUB = ("import os,runpy,sys\nscript=sys.argv.pop(1)\nsys.path.insert(0,os.path.dirname(script))\n"
        "import grok_nexus_model as m\nm.odpovedz=lambda setup,prompt:'Odpoveď '+setup['identita']\n"
        "def _meraj(setup):\n    import json,pathlib\n"
        "    p=pathlib.Path(setup['model']['owner_state'])/'b1-qa-meranie.json'\n"
        "    if not p.exists():\n        raise m.Failure('meranie_qa')\n"
        "    import time\n    return dict(json.loads(p.read_text()),measured_ms=int(time.time()*1000))\nm.meraj=_meraj\n"
        "runpy.run_path(script,run_name='__main__')")


class Env:
    def __init__(self, db, client, work, owner_state):
        self.db, self.client, self.work, self.owner_state = db, client, work, owner_state
        self.control = lambda used: control_file(self, used)
        self.reset = (datetime.now(timezone.utc) + timedelta(days=3)).strftime("%Y-%m-%d %H:%M:%S.000")

    def sql(self, statement):
        out = subprocess.run([self.client, "--no-defaults", "-uroot", "--socket=" + self.db, "-N", "-B", "nexus", "-e", statement],
                             capture_output=True, text=True, timeout=60, check=True).stdout
        return [line.split("\t") for line in out.splitlines()]

    def idle(self, seconds=120):
        """Wait until the current launcher has no bot run in flight (bot_started == bot_finished since launcher_ready).

        A delivery receipt reads answered while the run still goes on; its usage (and, since 0090, the launcher's own
        measurement after it) is recorded only when the bot process ends. A test measurement inserted in between would
        be charged to that run."""
        log = self.work / "logs/launcher.log"
        end = time.monotonic() + seconds
        last = None
        while time.monotonic() < end:
            text = log.read_text(errors="replace") if log.exists() else ""
            # R7 0090 (7): only a launcher that has said it is ready counts, and the counts must hold for two reads
            if '"event":"launcher_ready"' in text:
                text = text.rsplit('"event":"launcher_ready"', 1)[-1]
                counts = (text.count('"event":"bot_started"'), text.count('"event":"bot_finished"'))
                if counts[0] == counts[1] and counts == last:
                    return
                last = counts
            time.sleep(.5)
        raise AssertionError("launcher run did not end")

    def measure(self, used, error=None):
        """A device-app measurement of the Grok subscription (same reset, so the same weekly window).

        The launcher's own reading (QA control file, grok_nexus_model.meraj) answers the same values, so that every
        run is charged with a measurement taken after it (R7 0090 kolo 2, 2); an invalid measurement removes it (the
        reading fails)."""
        self.idle()
        self.control(None if error else used)
        time.sleep(0.01)
        self.sql("INSERT INTO seat_limit_window(seat_id,window_kind,used_pct,resets_at,window_absent,measured_at,measure_method,"
                 "source,error_code) SELECT id,'credits',%s,'%s',0,UTC_TIMESTAMP(3),'b1-qa','device_app',%s FROM seat "
                 "WHERE seat_key='b1-qa-grok-seat'" % (used, self.reset, "'%s'" % error if error else "NULL"))


def control_file(e, used):
    """Write (or remove with None) the QA control file of the launcher's own measuring run in the holder's state."""
    path = Path(e.owner_state) / "b1-qa-meranie.json"
    if used is None:
        path.unlink(missing_ok=True)
        return
    reset_epoch = int(datetime.strptime(e.reset[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp())
    path.write_text(json.dumps({"used_pct": float(used), "resets_at": reset_epoch}))
    holder = pwd.getpwnam(HOLDER)
    os.chown(path, holder.pw_uid, holder.pw_gid)
    path.chmod(0o600)


def session(work):
    ticket = subprocess.check_output([sys.executable, "-B", k7.__file__, "--ticket", str(work / "owner/owner.sock")],
                                     user="nobody", group="nogroup", extra_groups=[], timeout=10).decode().strip()
    auth = {"X-Nexus-Key": api(OWNER[0], "/pair", {}, {"X-Nexus-Key": ticket})[1]["session"]}
    # the console answers the owner only after the risk consent (as skuska_bot_connect); accepted once per owner
    _, notice, _ = api(OWNER[0], "/consent", headers=auth)
    if not notice.get("accepted"):
        api(OWNER[0], "/consent", {"version": notice["version"], "sequence": notice["sequence"], "decision": "accept"}, auth)
    return auth


OWNER = [""]


def roster(auth):
    status, snapshot, _ = api(OWNER[0], "/state", headers=auth)
    thread = next(r for r in snapshot["item"] if r.get("bot_gateway"))
    return thread["id"], {r["display_name"]: r for r in thread["recipients"]}


def send(auth, name, text, rid=None):
    thread, members = roster(auth)
    target = {k: members[name][k] for k in ("agent_id", "connection_id")}
    body = {"action": "message", "thread": thread, "request_id": rid or str(uuid.uuid4()), "body": text, "recipients": [target]}
    status, sent, _ = api(OWNER[0], "/change", body, auth)
    return status, (sent or {}).get("message_id"), thread, target, body


def receipt(auth, thread, mid, agent):
    status, receipts, _ = api(OWNER[0], "/manager-message", {"action": "team_targets", "thread": thread, "message": mid}, auth)
    for rows in (receipts or {}).get("delivery_receipts", {}).values():
        for row in rows:
            if row["agent_id"] == agent:
                return row
    return {}


def answered(auth, thread, mid, agent, seconds=60):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        row = receipt(auth, thread, mid, agent)
        if row.get("state") == "answered":
            return row
        time.sleep(1)
    return receipt(auth, thread, mid, agent)


def bots(auth):
    return {b["name"]: b for b in api(OWNER[0], "/bot-connect?lang=sk", headers=auth)[1]["bots"]}


def launcher_process(env, work, db, log):
    """The real Launcher under nexus-grok-nexus with exactly the unit's three capabilities (setpriv as the unit does)."""
    uid = pwd.getpwnam(LAUNCHER).pw_uid
    caps = "-all,+setuid,+setgid,+setpcap"
    out = open(log, "ab")
    return subprocess.Popen(["/usr/bin/setpriv", "--reuid=%d" % uid, "--regid=65534", "--clear-groups", "--inh-caps=" + caps,
                             "--ambient-caps=" + caps, "--bounding-set=" + caps, "--no-new-privs", sys.executable, "-B", __file__,
                             "--spustac", str(work / "launcher.json"), db, str(work / "gw/b1.sock")],
                            env=env, stdout=out, stderr=subprocess.STDOUT, cwd="/")


def start_services(stack, env, work, db, logs):
    # sockets left by the previous start: without this the ACL below could land on the old b1.sock before the
    # gateway binds a new one (the product waits for a listening socket in grokbot-console-socket.py)
    for stale in ("gw/control.sock", "gw/b1.sock"):
        (work / stale).unlink(missing_ok=True)
    children = [stack.enter_context(k7.process(["--bridge"], "redimo-nexus-brana", env, logs / "bridge.log")),
                stack.enter_context(k7.process(["--gateway"], "redimo-nexus-brana", env, logs / "gateway.log"))]
    for _ in range(900):
        if all((work / p).exists() for p in ("bridge/most.token", "gw/control.sock", "gw/b1.sock")):
            try:
                api("http://127.0.0.1:%s" % env["NEXUS_MOST_PORT"], "/zdravie")
                break
            except OSError:
                pass
        if not all(c.poll() is None for c in children):
            raise AssertionError([c.poll() for c in children])
        time.sleep(.1)
    else:
        raise RuntimeError("services did not start")
    # as grokbot-console-socket.py does after each gateway start: only the launcher account may use b1.sock
    subprocess.run(["setfacl", "-m", "u:%s:rw-" % LAUNCHER, str(work / "gw/b1.sock")], check=True)
    launcher = launcher_process(env, work, db, logs / "launcher.log")
    stack.callback(lambda: (launcher.terminate(), launcher.wait(10)))
    return children + [launcher]


def check(e, work, auth):
    status, listing, _ = api(OWNER[0], "/bot-connect", headers=auth)
    # doplnok 3: each part separately, and what the console answered when a part fails
    seen = {"status": status, "gateway": listing.get("gateway"), "types": [t.get("id") for t in listing.get("types") or []],
            "error": listing.get("error")} if isinstance(listing, dict) else {"status": status, "body": type(listing).__name__}
    if status != 200 or seen.get("types") != ["grok-bot", "mcp", "grok-nexus"] or seen.get("gateway") != {"public": False}:
        print("b0 konzola odpovedala:", json.dumps(seen, ensure_ascii=False), flush=True)
    ok("b0a", "GET /bot-connect: 200", status == 200)
    ok("b0b", "GET: typy grok-bot, mcp, grok-nexus", seen["types"] == ["grok-bot", "mcp", "grok-nexus"])
    ok("b0c", "GET: brana bez verejnej adresy", listing["gateway"] == {"public": False})
    ok("b0d", "GET: grok-nexus nepotrebuje verejnu adresu", listing["types"][2]["needs_public_address"] is False)
    level = listing["levels"][0]["level_id"]
    create = {"action": "create", "request_id": str(uuid.uuid4()), "type": "grok-nexus", "name": "iris", "level_id": level}
    status, iris, _ = api(OWNER[0], "/bot-connect", create, auth)
    ok("b1", "zalozit iris bez verejnej adresy: 201, hned pripojeny, bez textov",
       status == 201 and iris["state"] == "connected" and iris["generation"] == 1 and "texts" not in iris)
    status, again, _ = api(OWNER[0], "/bot-connect", create, auth)
    ok("b2", "to iste request_id: ten isty bot a pripojenie", status == 200 and again["connection_id"] == iris["connection_id"])
    status, grok, _ = api(OWNER[0], "/bot-connect", dict(create, request_id=str(uuid.uuid4()), name="grok-bot"), auth)
    ok("b3", "zalozit grok-bot", status == 201 and grok["state"] == "connected")
    status, body, _ = api(OWNER[0], "/bot-connect", dict(create, request_id=str(uuid.uuid4()), name="vonku", type="mcp"), auth)
    ok("b4", "bot zvonku bez verejnej adresy -> 409 no_public_address", (status, body) == (409, {"error": "no_public_address"}))
    ok("b5", "jeden bot na jedno request_id (jadro)",
       e.sql("SELECT COUNT(*) FROM k7_bot_console_identity WHERE bot_type='grok-nexus'") == [["2"]])
    _, members = roster(auth)
    ok("b6", "obaja boti sa daju vybrat v rozhovore botov", members["iris"]["selectable"] and members["grok-bot"]["selectable"])

    # ---- P1: one message each, each bot answers its own ----
    e.measure(10)
    sent = {}
    for name in ("iris", "grok-bot"):
        status, mid, thread, target, _ = send(auth, name, "Synthetic question for " + name)
        sent[name] = (mid, thread, target)
    for name in ("iris", "grok-bot"):
        mid, thread, target = sent[name]
        row = answered(auth, thread, mid, target["agent_id"])
        ok("p1-" + name, "%s odpovie pri svojej sprave (answered v konzole)" % name,
           row.get("state") == "answered" and ("Odpoveď " + name) in (row.get("reply") or ""))

    # ---- negative: a bot cannot use another bot's grant, also under the same uid ----
    probe = [sys.executable, "-B", __file__, "--b1", str(work / "gw/b1.sock")]
    holder = subprocess.run(probe + ['{"op":"zoznam"}'], user=HOLDER, group="nogroup", extra_groups=[], capture_output=True,
                            text=True, timeout=30)
    ok("n1", "UID drzitela (proces bota) sa na socket B1 nepripoji", holder.returncode != 0 or '"ok": true' not in holder.stdout)
    as_root = json.loads(subprocess.check_output(probe + ['{"op":"zoznam"}'], timeout=30))
    ok("n2", "iny ucet ako spustac (root) -> nepovolene-uid", as_root == {"ok": False, "chyba": "nepovolene-uid"})

    def launcher_call(request):
        return json.loads(subprocess.check_output(probe + [json.dumps(request)], user=LAUNCHER, group="nogroup", extra_groups=[],
                                                  timeout=30))
    live = {c["identita"]: c for c in launcher_call({"op": "zoznam"})["pripojenia"]}
    ta = launcher_call({"op": "grant", "pripojenie": live["iris"]["pripojenie"], "generacia": 1})["token"]
    tb = launcher_call({"op": "grant", "pripojenie": live["grok-bot"]["pripojenie"], "generacia": 1})["token"]
    foreign = launcher_call({"op": "nastroj", "pripojenie": live["iris"]["pripojenie"], "generacia": 1, "token": tb,
                             "nazov": "hub_inbox", "args": {}})
    ok("n3", "grant bota grok-bot na pripojeni iris -> cudzi-grant", foreign == {"ok": False, "chyba": "cudzi-grant"})
    status, only_b, thread, target_b, body_b = send(auth, "grok-bot", "Message only for grok-bot")
    stolen = launcher_call({"op": "nastroj", "pripojenie": live["iris"]["pripojenie"], "generacia": 1, "token": ta,
                            "nazov": "hub_ack", "args": {"bot": "nexus", "message_id": "msg_" + body_b["request_id"]}})
    ok("n4", "iris nepotvrdi cudziu spravu", stolen.get("ok") is False)
    tool = launcher_call({"op": "nastroj", "pripojenie": live["iris"]["pripojenie"], "generacia": 1, "token": ta,
                          "nazov": "task_create", "args": {}})
    ok("n5", "iris nema nastroje mimo roly bot-zakladny", tool == {"ok": False, "chyba": "nepovoleny-nastroj"})
    row = answered(auth, thread, only_b, target_b["agent_id"])
    ok("n6", "grok-bot po skuske odpovie (spustac si vzal novy grant)", row.get("state") == "answered")

    # ---- P2: revoking iris does not touch grok-bot; repeat; refresh ----
    iris_now = bots(auth)["iris"]
    status, gone, _ = api(OWNER[0], "/bot-connect", {"action": "disconnect", "request_id": str(uuid.uuid4()),
                          "connection_id": iris_now["connection_id"], "generation": iris_now["generation"]}, auth)
    ok("p2-revoke", "odvolat iris: 200 revoked, jadro oznamene", status == 200 and gone["state"] == "revoked" and gone["core"] == "notified")
    status, mid, thread, target, body = send(auth, "grok-bot", "After iris was revoked")
    row = answered(auth, thread, mid, target["agent_id"])
    ok("p2-other", "grok-bot dostane novu spravu a odpovie", row.get("state") == "answered")
    status, replay, _ = api(OWNER[0], "/change", body, auth)
    time.sleep(6)
    count = e.sql("SELECT COUNT(*) FROM k7_bot_message a JOIN k7_bot_message q ON q.message_id=a.reply_to "
                  "WHERE q.public_id='msg_%s'" % body["request_id"])
    ok("p2-repeat", "opakovanie tej istej spravy (to iste request_id): ziadna druha odpoved",
       status == 200 and replay.get("message_id") == mid and count == [["1"]])
    _, members = roster(auth)
    ok("p2-iris-off", "odvolanu iris sa neda vybrat", not members["iris"]["selectable"])
    status, renewed, _ = api(OWNER[0], "/bot-connect", {"action": "refresh", "request_id": str(uuid.uuid4()),
                             "connection_id": iris_now["connection_id"], "generation": iris_now["generation"] + 1}, auth)
    ok("p2-refresh", "obnovit iris: 201, nove pripojenie, generacia +1, hned pripojene",
       status == 201 and renewed["generation"] == iris_now["generation"] + 2 and renewed["state"] == "connected")
    status, mid, thread, target, _ = send(auth, "iris", "Iris after refresh")
    row = answered(auth, thread, mid, target["agent_id"])
    ok("p2-iris-again", "iris po obnove znova odpovie", row.get("state") == "answered" and "Odpoveď iris" in (row.get("reply") or ""))
    return level


PROBE = r"""
import errno, json, socket, sys
out = {}
for name in sys.argv[1:]:
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(2)
            s.connect(name)
        out[name] = "connected"
    except OSError as e:
        out[name] = errno.errorcode.get(e.errno, str(e.errno))
try:
    a, b = socket.socketpair(); a.close(); b.close(); out["pair_stream"] = "ok"
except OSError as e:
    out["pair_stream"] = errno.errorcode.get(e.errno, str(e.errno))
try:
    out["dns"] = "ok" if socket.getaddrinfo("localhost", 443, type=socket.SOCK_STREAM) else "empty"
except OSError as e:
    out["dns"] = type(e).__name__
print(json.dumps(out, sort_keys=True))
"""


def check_isolation(db, work):
    """Doplnok 2: a bot process under the holder's uid reaches no unix socket (the real launcher setpriv options)."""
    import grok_nexus_spustac as spustac
    holder = pwd.getpwnam(HOLDER)
    targets = [Path("/run/mysqld/mysqld.sock"), Path(holder.pw_dir) / ".nexus-mcp/mcp.sock"]
    listeners = []
    try:
        for path, owner in zip(targets, (0, holder.pw_uid)):
            path.parent.mkdir(mode=0o755, exist_ok=True)
            os.chown(path.parent, owner, -1)
            listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            listener.bind(str(path))
            os.chmod(path, 0o777)
            listener.listen(8)
            listeners.append(listener)
        names = [str(p) for p in targets] + [db]   # + the test's real MariaDB socket (mode 0777)

        def probe(filtered):
            cmd = ["/usr/bin/setpriv", "--reuid=%d" % holder.pw_uid, "--regid=%d" % holder.pw_gid, "--clear-groups",
                   "--inh-caps=-all", "--ambient-caps=-all", "--bounding-set=-all", "--no-new-privs", "--"]
            cmd += (spustac.SECCOMP if filtered else []) + [spustac.PYTHON, "-I", "-B", "-c", PROBE] + names
            done = subprocess.run(cmd, capture_output=True, timeout=30, cwd="/", env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"})
            if done.returncode:
                print(done.stderr.decode(errors="replace")[-400:], flush=True)
            return json.loads(done.stdout) if done.returncode == 0 else {}

        open_ = probe(False)
        ok("i1", "kontrola: bez filtra sa UID drzitela pripoji na mysqld.sock, MCP soket aj DB skusky",
           [open_.get(n) for n in names] == ["connected"] * 3)
        closed = probe(True)
        print("i2 vysledok:", json.dumps(closed, sort_keys=True), flush=True)
        ok("i2", "proces bota pod UID drzitela: mysqld.sock, MCP soket aj DB skusky -> EACCES",
           [closed.get(n) for n in names] == ["EACCES"] * 3)
        ok("i3", "proces bota: socketpair(SOCK_STREAM) a getaddrinfo funguju", (closed.get("pair_stream"), closed.get("dns")) == ("ok", "ok"))
    finally:
        for listener in listeners:
            listener.close()
        for path in targets:
            path.unlink(missing_ok=True)


def check_after_restart(e, auth):
    e.measure(10)
    for name in ("iris", "grok-bot"):
        status, mid, thread, target, _ = send(auth, name, "After restart, " + name)
        row = answered(auth, thread, mid, target["agent_id"])
        ok("p2-restart-" + name, "%s po restarte sluzieb odpovie bez noveho prihlasenia" % name, row.get("state") == "answered")


def unanswered(auth, name, seconds=10):
    status, mid, thread, target, _ = send(auth, name, "Limit probe for " + name)
    time.sleep(seconds)
    return receipt(auth, thread, mid, target["agent_id"]).get("state") != "answered", (mid, thread, target)


def check_limits(e, auth):
    rid = lambda: str(uuid.uuid4())  # noqa: E731
    e.measure(96)
    blocked, pending = unanswered(auth, "grok-bot")
    card = bots(auth)["grok-bot"].get("limit", {})
    ok("l1", "od 95 %: bot sa nespusti, karta: veta s casom obnovy a jeden krok",
       blocked and card.get("code") == "zastavene" and "UTC" in card.get("message", "") and card.get("step"))
    e.reset = (datetime.now(timezone.utc) + timedelta(days=6)).strftime("%Y-%m-%d %H:%M:%S.000")   # 85 < 96: a new window
    e.measure(85)
    row = answered(auth, pending[1], pending[0], pending[2]["agent_id"])
    ok("l2", "80-95 %: priama sprava vlastnika sa spracuje", row.get("state") == "answered")
    ok("l2-card", "karta: len priame spravy", bots(auth)["grok-bot"].get("limit", {}).get("code") == "len_priame")
    e.reset = (datetime.now(timezone.utc) + timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S.000")   # 50 < 85: a new window
    e.measure(50)
    status, _, _ = api(OWNER[0], "/bot-connect", {"action": "limits", "request_id": rid(), "share_pct": 0, "split_mode": "equal"}, auth)
    blocked, pending = unanswered(auth, "grok-bot")
    ok("l3", "podiel botov 0 %: bot sa nespusti, karta to povie",
       status == 200 and blocked and bots(auth)["grok-bot"].get("limit", {}).get("code") == "vypnute")
    api(OWNER[0], "/bot-connect", {"action": "limits", "request_id": rid(), "share_pct": 40, "split_mode": "equal"}, auth)
    answered(auth, pending[1], pending[0], pending[2]["agent_id"])
    # per bot: 40 % / 2 bots = 20 % each; iris has used 25 points of this window
    e.sql("INSERT INTO b1_bot_usage(identity_id,window_reset,started_at,ended_at,before_pct,after_pct,delta_pct,turns) "
          "SELECT identity_id,'%s',UTC_TIMESTAMP(3),UTC_TIMESTAMP(3),25,50,25,1 FROM b1_active_bots WHERE agent_key='iris'" % e.reset)
    blocked, _ = unanswered(auth, "iris")
    ok("l4", "strop bota: iris sa nespusti, karta strop_bota", blocked and bots(auth)["iris"].get("limit", {}).get("code") == "strop_bota")
    status, mid, thread, target, _ = send(auth, "grok-bot", "grok-bot under its own cap")
    ok("l5", "druhy bot ma vlastny strop a odpovie", answered(auth, thread, mid, target["agent_id"]).get("state") == "answered")
    e.sql("INSERT INTO b1_bot_usage(identity_id,window_reset,started_at,ended_at,before_pct,after_pct,delta_pct,turns) "
          "SELECT identity_id,'%s',UTC_TIMESTAMP(3),UTC_TIMESTAMP(3),25,40,15,1 FROM b1_active_bots WHERE agent_key='grok-bot'" % e.reset)
    blocked, _ = unanswered(auth, "grok-bot")
    ok("l6", "suhrnny strop botov (40 %): ziadny bot sa nespusti, karta strop_botov",
       blocked and bots(auth)["grok-bot"].get("limit", {}).get("code") == "strop_botov")
    e.measure(50, error="device_offline")
    blocked, _ = unanswered(auth, "grok-bot")
    ok("l7", "bez platneho merania: bezpecna strana, bot sa nespusti (bez_merania)",
       blocked and bots(auth)["grok-bot"].get("limit", {}).get("code") == "bez_merania")


def check_profile(e, auth):
    rid = lambda: str(uuid.uuid4())  # noqa: E731
    status, read, _ = api(OWNER[0], "/bot-connect", {"action": "profile_read", "request_id": rid(), "name": "grok-bot"}, auth)
    current = next(v for v in read["versions"] if v["current"])
    status, saved, _ = api(OWNER[0], "/bot-connect", {"action": "profile", "request_id": rid(), "name": "grok-bot",
                           "version": current["version"], "role": "Asistent", "instructions": "Odpovedaj stručne."}, auth)
    ok("f1", "vlastnik zmeni pokyny: nova verzia v DB", status == 200 and saved["version"] == current["version"] + 1)
    status, body, _ = api(OWNER[0], "/bot-connect", {"action": "profile", "request_id": rid(), "name": "grok-bot",
                          "version": current["version"], "role": "X", "instructions": ""}, auth)
    ok("f2", "zmena zo starej verzie -> 409 stale_version", (status, body) == (409, {"error": "stale_version"}))
    e.reset = (datetime.now(timezone.utc) + timedelta(days=4)).strftime("%Y-%m-%d %H:%M:%S.000")   # a new weekly window
    e.measure(10)
    status, mid, thread, target, _ = send(auth, "grok-bot", "With new instructions")
    answered(auth, thread, mid, target["agent_id"])
    loaded = e.sql("SELECT l.version,l.sha256=p.sha256 FROM b1_bot_profile_loaded l JOIN b1_bot_profile p "
                   "ON p.identity_id=l.identity_id AND p.valid_to IS NULL JOIN b1_active_bots a ON a.identity_id=l.identity_id "
                   "WHERE a.agent_key='grok-bot'")
    ok("f3", "bot nacital novu verziu; jej hash je ulozeny", loaded == [[str(saved["version"]), "1"]])


def check_measure(e, auth):
    """0090: the launcher measures Grok itself (real launcher, MariaDB, b1_grok_window and its grant)."""
    control = Path(e.owner_state) / "b1-qa-meranie.json"
    holder = pwd.getpwnam(HOLDER)
    own = lambda: e.sql("SELECT COUNT(*) FROM seat_limit_window WHERE measure_method='b1:spustac'")[0][0]  # noqa: E731
    e.reset = (datetime.now(timezone.utc) + timedelta(days=5)).strftime("%Y-%m-%d %H:%M:%S.000")   # a new weekly window
    reset_epoch = int(datetime.strptime(e.reset[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp())
    e.measure(50, error="device_offline")   # the newest measurement is invalid (and the own reading fails)
    before = own()
    blocked, pending = unanswered(auth, "grok-bot")
    ok("m1", "bez vlastneho merania (citanie zlyha): bot sa nespusti a nic sa nezapise", blocked and own() == before)
    control.write_text(json.dumps({"used_pct": 30.0, "resets_at": reset_epoch}))
    os.chown(control, holder.pw_uid, holder.pw_gid)
    control.chmod(0o600)
    row = answered(auth, pending[1], pending[0], pending[2]["agent_id"], seconds=150)
    ok("m2", "spustac si sam zmeria Groka (b1_grok_window) a bot odpovie", row.get("state") == "answered")
    # the answer is stored during the run; the measurement after it follows when the bot process has ended
    end = time.monotonic() + 90
    while True:
        rows = e.sql("SELECT used_pct,resets_at,source,window_kind FROM seat_limit_window WHERE measure_method='b1:spustac' "
                     "AND resets_at='%s' ORDER BY id" % e.reset)
        if len(rows) >= 2 or time.monotonic() > end:
            break
        time.sleep(1)
    ok("m3", "meranie pred behom a po nom: zaznamy b1:spustac (credits, device_app, 30.0, cas obnovy)",
       len(rows) >= 2 and all(r == ["30.0", e.reset, "device_app", "credits"] for r in rows))
    lines = [json.loads(x) for x in (e.work / "logs/launcher.log").read_text(errors="replace").splitlines()
             if x.startswith("{") and '"grok_measure' in x]
    measured = [x for x in lines if x["event"] == "grok_measured"]
    ok("m4", "dennik: len vysledok a cas merania (grok_measured), chyba len kodom",
       measured and all(set(x) == {"event", "used_pct", "measured"} for x in measured)
       and all(set(x) == {"event", "code"} for x in lines if x["event"] != "grok_measured"))
    # R7 0090 (2): the procedure itself refuses an older reading and a lower percentage of the same window
    e.idle()
    newest = e.sql("SELECT DATE_FORMAT(MAX(measured_at),'%Y-%m-%d %H:%i:%s.%f') FROM seat_limit_window "
                   "WHERE source='device_app' AND error_code IS NULL AND window_absent=0")[0][0]

    def refused(used, observed):
        try:
            e.sql("CALL b1_grok_window(%s,'%s','%s')" % (used, e.reset, observed))
        except subprocess.CalledProcessError as problem:
            return problem.stderr
        return ""
    older = refused(31, (datetime.strptime(newest[:23], "%Y-%m-%d %H:%M:%S.%f") - timedelta(seconds=1))
                    .strftime("%Y-%m-%d %H:%M:%S.%f")[:23])
    lower = refused(20, datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")[:23])
    ok("m5", "starsie meranie (stare_meranie) a nizsie percento v tom istom okne (regres) procedura odmietne",
       "stare_meranie" in older and "regres" in lower)
    # R7 0090 (3): every run is recorded before it starts and charged once after it
    runs = e.sql("SELECT COUNT(*),SUM(closed_at IS NULL),SUM(ended_at IS NULL) FROM b1_bot_run")[0]
    ok("m6", "kazdy beh bota je v b1_bot_run, skonceny a zapocitany (ziadny otvoreny)",
       int(runs[0]) >= 1 and runs[1] == "0" and runs[2] == "0")
    control.unlink()


def check_accounting(e):
    """R7 0090 bod 1 (architect's conditions): the charge of a run with the launcher stopped, so nothing else touches the
    runs. Procedures as the launcher calls them; the native session's measurement is a b1-qa row (another source)."""
    open_runs = e.sql("SELECT COUNT(*) FROM b1_bot_run WHERE closed_at IS NULL")[0][0]
    aid = e.sql("SELECT identity_id FROM b1_active_bots ORDER BY identity_id LIMIT 1")[0][0]
    lid = uuid.uuid4().hex   # the launcher instance these runs belong to
    now = "UTC_TIMESTAMP(3)"

    def native(used, reset):
        time.sleep(0.02)
        e.sql("INSERT INTO seat_limit_window(seat_id,window_kind,used_pct,resets_at,window_absent,measured_at,measure_method,"
              "source,error_code) SELECT id,'credits',%s,'%s',0,%s,'b1-qa','device_app',NULL FROM seat "
              "WHERE seat_key='b1-qa-grok-seat'" % (used, reset, now))

    def own(used, reset):
        time.sleep(0.02)
        e.sql("CALL b1_grok_window(%s,'%s',%s)" % (used, reset, now))

    def charge(rid):
        time.sleep(0.02)
        e.sql("CALL b1_bot_run_close('%s')" % rid)
        return e.sql("SELECT r.overlap,u.before_pct,u.after_pct,u.delta_pct,u.window_reset FROM b1_bot_run r "
                     "JOIN b1_bot_usage u ON u.id=r.usage_id WHERE r.run_id='%s'" % rid)[0]

    # overlap with the manager: before 30, the manager uses 5 during the run (35), the bot itself 5 (40)
    own(30, e.reset)
    rid = uuid.uuid4().hex
    e.sql("CALL b1_bot_run_open('%s','%s','%s',30,'%s')" % (rid, aid, e.reset, lid))
    native(35, e.reset)
    e.sql("CALL b1_bot_run_end('%s',1)" % rid)
    own(40, e.reset)
    overlap, before, after, delta, _ = charge(rid)
    bot_own = 40 - 35
    ok("m7", "prekryv s manazerom: priznak overlap=1, rozdiel %s >= vlastna spotreba bota %s (chyba len nahor)" % (delta, bot_own),
       overlap == "1" and float(delta) == 10.0 and float(delta) >= bot_own and (before, after) == ("30.0", "40.0"))
    again = e.sql("CALL b1_bot_run_close('%s')" % rid) or e.sql("SELECT COUNT(*) FROM b1_bot_usage u JOIN b1_bot_run r "
                                                                 "ON r.usage_id=u.id WHERE r.run_id='%s'" % rid)
    ok("m7b", "druhe uzavretie toho isteho behu nezapocita nic znova", again == [["1"]])
    # window change (kolo 2, 3): before 90 in the old window, the bot uses 5 there and 2 in the new one (own usage 7)
    new_reset = (datetime.now(timezone.utc) + timedelta(days=12)).strftime("%Y-%m-%d %H:%M:%S.000")
    rid2 = uuid.uuid4().hex
    e.sql("CALL b1_bot_run_open('%s','%s','%s',90,'%s')" % (rid2, aid, e.reset, lid))
    e.sql("CALL b1_bot_run_end('%s',1)" % rid2)
    own(2, new_reset)
    overlap2, before2, after2, delta2, window2 = charge(rid2)
    crossed = e.sql("SELECT reset_crossed FROM b1_bot_run WHERE run_id='%s'" % rid2) == [["1"]]
    ok("m8", "zmena okna: (100-90)+2 = %s >= vlastna spotreba 7 na oboch stranach resetu, beh oznaceny reset_crossed; "
       "nie zaporne, bez prekryvu" % delta2,
       overlap2 == "0" and crossed and float(delta2) == 12.0 and float(delta2) >= 7 and window2 == new_reset
       and before2 == "90.0")
    # an older reading and a lower percentage of the same window, against the newest measurement of this check
    def refused(used, reset, observed):
        try:
            e.sql("CALL b1_grok_window(%s,'%s',%s)" % (used, reset, observed))
        except subprocess.CalledProcessError as problem:
            return problem.stderr
        return "zapisane"
    older = refused(3, new_reset, "UTC_TIMESTAMP(3) - INTERVAL 1 SECOND")
    lower = refused(1, new_reset, now)
    ok("m9", "starsia vzorka -> stare_meranie, nizsie percento v tom istom okne -> regres; nic sa nezapise",
       "stare_meranie" in older and "regres" in lower
       and e.sql("SELECT COUNT(*) FROM seat_limit_window WHERE resets_at='%s'" % new_reset) == [["1"]])
    # kolo 2 (2): no charge with a measurement from before the run's end; the run stays open until one after it
    rid3 = uuid.uuid4().hex
    e.sql("CALL b1_bot_run_open('%s','%s','%s',2,'%s')" % (rid3, aid, new_reset, lid))
    time.sleep(0.02)
    e.sql("CALL b1_bot_run_end('%s',1)" % rid3)
    early = ""
    try:
        e.sql("CALL b1_bot_run_close('%s')" % rid3)
    except subprocess.CalledProcessError as problem:
        early = problem.stderr
    still_open = e.sql("SELECT closed_at IS NULL FROM b1_bot_run WHERE run_id='%s'" % rid3) == [["1"]]
    own(5, new_reset)
    overlap3, before3, after3, delta3, _ = charge(rid3)
    ok("m11", "meranie spred konca behu beh nezapocita (bez_merania, ostane otvoreny); az meranie po nom: rozdiel 3.0",
       "bez_merania" in early and still_open and float(delta3) == 3.0)
    # kolo 2 (1): two connections; a concurrent newer sample committed while this call waits for the seat lock is seen
    holder = subprocess.Popen([e.client, "--no-defaults", "-uroot", "--socket=" + e.db, "-N", "-B", "nexus", "-e",
                               "START TRANSACTION; SELECT id FROM seat WHERE seat_key='b1-qa-grok-seat' FOR UPDATE; "
                               "DO SLEEP(2); INSERT INTO seat_limit_window(seat_id,window_kind,used_pct,resets_at,"
                               "window_absent,measured_at,measure_method,source,error_code) SELECT id,'credits',6,'%s',0,"
                               "UTC_TIMESTAMP(3),'b1-qa','device_app',NULL FROM seat WHERE seat_key='b1-qa-grok-seat'; "
                               "COMMIT;" % new_reset], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    time.sleep(0.5)
    started = time.monotonic()
    waited = refused(5.5, new_reset, now)
    waited_s = time.monotonic() - started
    holder.communicate(timeout=60)
    ok("m12", "suzbezna novsia vzorka (druhe spojenie drzi zamok miesta): volanie pocka (%.1f s) a odmietne ju "
       "(stare_meranie), nic nezapise" % waited_s,
       holder.returncode == 0 and "stare_meranie" in waited and waited_s >= 1.0
       and e.sql("SELECT COUNT(*) FROM seat_limit_window WHERE resets_at='%s' AND used_pct=5.5" % new_reset) == [["0"]])
    # kolo 2 (4): two runs overlapping in time are both marked, even without a foreign measurement
    ra, rb = uuid.uuid4().hex, uuid.uuid4().hex
    e.sql("CALL b1_bot_run_open('%s','%s','%s',5,'%s')" % (ra, aid, new_reset, lid))
    time.sleep(0.02)
    e.sql("CALL b1_bot_run_open('%s','%s','%s',5,'%s')" % (rb, aid, new_reset, uuid.uuid4().hex))
    time.sleep(0.02)
    e.sql("CALL b1_bot_run_end('%s',1)" % ra)
    e.sql("CALL b1_bot_run_end('%s',1)" % rb)
    own(7, new_reset)
    charged_a = charge(ra)
    charge(rb)
    both = e.sql("SELECT overlap FROM b1_bot_run WHERE run_id IN ('%s','%s') ORDER BY run_id" % (ra, rb))
    ok("m13", "dva casovo prekryte behy bez cudzej vzorky: overlap=1 pri oboch", both == [["1"], ["1"]])
    audit = e.sql("SELECT run_id,other_run_id,reason,marked_at IS NOT NULL FROM b1_bot_run_audit WHERE run_id IN ('%s','%s') "
                  "ORDER BY id" % (ra, rb))
    ok("m13b", "auditna stopa prekryvu (cas, dovod, druhy beh); uzavretemu behu sa nezmenila namerana hodnota",
       [ra, rb, "prekryv_behov", "1"] in audit and [rb, ra, "prekryv_behov", "1"] in audit
       and [ra, rb, "prekryv_po_uzavreti", "1"] in audit and charge(ra)[1:] == charged_a[1:])
    # kolo 2 (5, 6): the process record and the stuck mark of a run
    rs = uuid.uuid4().hex
    e.sql("CALL b1_bot_run_open('%s','%s','%s',7,'%s')" % (rs, aid, new_reset, lid))
    e.sql("CALL b1_bot_run_proc('%s',4242,123456)" % rs)
    e.sql("CALL b1_bot_run_stuck('%s')" % rs)
    seen = e.sql("SELECT pid,proc_start,stuck_at IS NOT NULL,ended_at IS NULL FROM b1_bot_run WHERE run_id='%s'" % rs)
    listed = [x for x in e.sql("CALL b1_bot_runs_open()") if x[0] == rs]
    e.sql("CALL b1_bot_run_end('%s',0)" % rs)
    own(8, new_reset)
    charge(rs)
    ok("m14", "beh so zapisanym procesom (pid, cas startu) a stavom zaseknuty ostane bez konca, kym ho niekto neukonci",
       seen == [["4242", "123456", "1", "1"]] and len(listed) == 1 and listed[0][1:] == ["0", lid, "4242", "123456", "1"])
    ok("m10", "pred skuskou ziadny otvoreny beh spustaca; po nej vsetky behy uzavrete",
       open_runs == "0" and e.sql("SELECT COUNT(*) FROM b1_bot_run WHERE closed_at IS NULL") == [["0"]])


def run(db, client, owner_state):
    with tempfile.TemporaryDirectory(prefix="nexus-b1-", dir="/run") as tmp, ExitStack() as stack:
        work = Path(tmp)
        work.chmod(0o711)
        for directory, username, mode in (("owner", "nobody", 0o700), ("bridge", "redimo-nexus-brana", 0o700),
                                          ("gwstate", "redimo-nexus-brana", 0o700), ("gw", "redimo-nexus-brana", 0o750),
                                          ("logs", "root", 0o777)):
            folder = work / directory
            folder.mkdir(mode=mode)
            folder.chmod(mode)
            account = pwd.getpwnam(username)
            os.chown(folder, account.pw_uid, 65534 if directory == "gw" else account.pw_gid)
        (work / "messages").write_text("on\n")
        (work / "messages").chmod(0o644)
        config = {"holders": [{"name": HOLDER, "provider": "grok", "connection": str(uuid.uuid4()), "thread": 1, "account": 1,
                               "owner_state": owner_state}], "worker_uid_range": [61000, 61999]}
        (work / "launcher.json").write_text(json.dumps(config))
        (work / "launcher.json").chmod(0o644)
        owner_port, bridge_port, gw_port = k7.port(), k7.port(), k7.port()
        OWNER[0] = "http://127.0.0.1:%d" % owner_port
        env = dict(os.environ, NEXUS_MOST_ULOZISKO="nexus", NEXUS_MOST_PORT=str(bridge_port), NEXUS_MOST_MARIADB_SOCKET=db,
                   NEXUS_MOST_TOKEN_SUBOR=str(work / "bridge/most.token"), NEXUS_BRANA_URL="", NEXUS_BRANA_BEZ_ADRESY="1",
                   NEXUS_BRANA_PORT=str(gw_port), NEXUS_BRANA_MOST="http://127.0.0.1:%d" % bridge_port,
                   NEXUS_BRANA_MOST_TOKEN_SUBOR=str(work / "bridge/most.token"),
                   NEXUS_BRANA_VLASTNIK_SOCK=str(work / "gw/control.sock"), NEXUS_BRANA_VLASTNIK_UID="0",
                   NEXUS_BRANA_KONZOLA_UID="65534", NEXUS_BRANA_STAV=str(work / "gwstate"),
                   NEXUS_BRANA_B1_SOCK=str(work / "gw/b1.sock"), NEXUS_BRANA_B1_SPUSTAC_UID=str(pwd.getpwnam(LAUNCHER).pw_uid))
        logs = work / "logs"
        e = Env(db, client, work, owner_state)
        try:
            stack.enter_context(k7.process(["--owner", db, str(owner_port), str(work)], "nobody", env, logs / "owner.log"))
            for _ in range(900):
                if (work / "owner/owner.sock").exists():
                    break
                time.sleep(.1)
            check_isolation(db, work)
            with ExitStack() as services:
                start_services(services, env, work, db, logs)
                auth = session(work)
                check(e, work, auth)
            # restart of the bridge, the gateway and the launcher; the gateway state and the core stay
            with ExitStack() as services:
                start_services(services, env, work, db, logs)
                check_after_restart(e, auth)
                check_limits(e, auth)
                check_profile(e, auth)
                check_measure(e, auth)
            check_accounting(e)   # the launcher has stopped: only this check touches the runs
            try:
                socket.create_connection(("192.168.3.230", 3306), timeout=2).close()  # check-public: allow private-ip (rule 132 probe: the Redimo host must be unreachable)
                reached = True
            except OSError:
                reached = False
            ok("z1", "pravidlo 132: sukromna siet Redima je nedostupna (unshare --net) a test prejde bez nej", not reached)
        except BaseException:
            for log in sorted(logs.iterdir()):
                print("--- %s (koniec)" % log.name)
                print("\n".join(log.read_text(errors="replace").splitlines()[-25:]))
            raise
        print("PASS B1 grok-nexus: %d bodov" % len(k7.RESULTS), flush=True)


if __name__ == "__main__":
    sys.path[:0] = [str(ROOT / "foundation"), str(ROOT / "brana-botov")]
    if sys.argv[1] == "--spustac":
        import grok_nexus_spustac as spustac
        import bridge_launcher_seccomp as seccomp
        config, db, gateway = sys.argv[2:]
        entry, grok = spustac.holder(Path(config))
        seccomp.install([entry.pw_uid], [entry.pw_gid])
        work = spustac.Launcher(entry, grok, spustac.Database(db), gateway_path=Path(gateway),
                                runner=spustac.SECCOMP + [spustac.PYTHON, "-I", "-B", "-c", STUB,
                                                                        str(ROOT / "foundation/grok_nexus_bot.py")])
        spustac.log("launcher_ready", holder_uid=entry.pw_uid)
        while True:
            try:
                ran = work.cycle()
            except Exception as problem:
                spustac.log("cycle_unavailable", code=getattr(problem, "code", None) or type(problem).__name__)
                ran = False
            if not ran:
                time.sleep(1)
    elif sys.argv[1] == "--b1":
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(60)
            sock.connect(sys.argv[2])
            sock.sendall(sys.argv[3].encode() + b"\n")
            with sock.makefile("rb") as stream:
                print(stream.readline().decode().strip())
    else:
        run(*sys.argv[1:4])
