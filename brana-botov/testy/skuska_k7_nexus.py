# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""K7 on disposable MariaDB, with the console, the v6 bridge HTTP API and the gateway control socket."""
import asyncio
from contextlib import ExitStack, contextmanager, nullcontext
import hashlib
import json
import os
from pathlib import Path
import pwd
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
import uuid
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
BRANA = ROOT / "brana-botov"
LEVEL = "K7-skuska"
PROJECT = "k7-skuska"
# R324: "history" names the key of a stored message row that keeps its selection.
FIELDS = dict(agent="agent_id", connection="connection_id", provider="provider", roster="recipients",
              selected="recipients", history="recipients", selectable="selectable")
# Seconds the disposable services get to start; a cold container needs more than ten.
START_S = float(os.environ.get("K7_START_S", "90"))
OPEN = build_opener(ProxyHandler({}))


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def api(base, path, body=None, headers=None, status=200):
    data = json.dumps(body).encode() if body is not None else None
    request = Request(base + path, data=data, headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with OPEN.open(request, timeout=10) as response:
            got, result = response.status, json.load(response)
    except HTTPError as error:
        got, result = error.code, json.load(error)
    assert got in ((status,) if isinstance(status, int) else status), (path, got, status)
    return {"status": got, "body": result}


def control(path, data):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(10)
        sock.connect(str(path))
        sock.sendall(json.dumps(data).encode() + b"\n")
        with sock.makefile("rb") as stream:
            return json.loads(stream.readline())


def trace_message(state, mid):
    return next(row for row in state["body"]["message"] if row["id"] == mid)


def identity(row):
    return {key: row[key] for key in ("agent_id", "connection_id")}


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def source_commit():
    commit = os.environ.get("K7_SOURCE_COMMIT", "")
    if not commit:
        try:
            commit = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], timeout=10,
                                             stderr=subprocess.DEVNULL).decode().strip()
        except (OSError, subprocess.SubprocessError):
            commit = ""
    return commit


def check(owner, bridge, work):
    trace = {"fields": FIELDS, "steps": {}}
    steps = trace["steps"]
    # R324 acceptance record: every console call in real order, plus what the synthetic receivers saw.
    seq = [0]
    http = {}
    worker = {"complete": False, "recorded_by": "test-receivers", "deliveries": []}

    def rec(label, path, method, result, request=None):
        seq[0] += 1
        http[label] = {"path": path, "method": method, "seq": seq[0], "status": result["status"],
                       "request": request, "response": result["body"]}
        return result
    secret = (work / "bridge/most.token").read_text().strip()
    internal = {"X-Nexus-Most-Token": secret}
    ticket = subprocess.check_output(
        [sys.executable, __file__, "--ticket", str(work / "owner/owner.sock")],
        user="nobody", group="nogroup", extra_groups=[], timeout=10).decode().strip()
    session = api(owner, "/pair", {}, {"X-Nexus-Key": ticket})["body"]["session"]
    auth = {"X-Nexus-Key": session}
    notice = api(owner, "/consent", headers=auth)["body"]
    api(owner, "/consent", {"version": notice["version"], "sequence": notice["sequence"], "decision": "accept"}, auth)
    steps["anonymous_state"] = api(owner, "/state", status=(401,403))
    assert "item" not in steps["anonymous_state"]["body"]
    denied = api(bridge, "/api/levels/authorize", dict(principal={"uid":65534}, operation="connect",
                 level=LEVEL, identity="iris"), internal)["body"]
    assert denied == {"allowed":False, "code":"nepovolene-uid"}

    bot_headers = {}
    cli = work / "bridge/control.sock"
    for name in ("iris", "eunomia"):
        connection = control(cli, dict(op="pripoj", uroven=LEVEL, identita=name))
        assert connection["ok"]
        authority = api(bridge, "/api/levels/authorize", dict(principal={"uid":0}, operation="connect",
                        level=LEVEL, identity=name), internal)["body"]
        bot_headers[name] = dict(internal, **{
            "X-Nexus-Identity":name, "X-Nexus-Identity-Id":authority["identity"]["id"],
            "X-Nexus-Uroven":LEVEL, "X-Nexus-Uroven-Id":authority["level"]["id"],
            "X-Nexus-Pripojenie":connection["pripojenie"], "X-Nexus-Generacia":"1",
            "X-Nexus-Operacia":str(uuid.uuid4()),
        })
        # A synthetic bot starts at the trusted v6 boundary after issuing a real invitation.
        state = api(bridge, "/api/state", headers=bot_headers[name])["body"]
        assert [p["id"] for p in state["projects"]] == [PROJECT]
        assert api(bridge, "/api/tasks", headers=bot_headers[name], status=403)["body"]["code"] == "nepovolena_operacia"

    def state(label=None):
        result = api(owner, "/state", headers=auth)
        return rec(label, "/state", "GET", result) if label else result

    def roster(snapshot):
        return next(row for row in snapshot["body"]["item"] if row.get("bot_gateway"))["recipients"]

    steps["state_before"] = state("before")
    items = steps["state_before"]["body"]["item"]
    thread = next(row["id"] for row in items if row.get("bot_gateway"))
    rows = {r["display_name"]:r for r in roster(steps["state_before"])}
    assert set(rows) == {"Iris","Eunomia"}
    iris, eunomia = map(identity, (rows["Iris"],rows["Eunomia"]))
    assert iris["agent_id"] != eunomia["agent_id"] and iris["connection_id"] != eunomia["connection_id"]
    assert all(r["provider"] == "grokbot" and r["selectable"] for r in rows.values())

    def send(text, recipients):
        return dict(action="message", thread=thread, request_id=str(uuid.uuid4()), body=text, recipients=recipients)

    def inbox(name, **kwargs):
        return api(bridge, f"/api/agents/{name}/inbox", headers=bot_headers[name], **kwargs)["body"]

    def targets(mid, dest=thread, status=200, label=None):
        request = dict(action="team_targets", thread=dest, message=mid)
        result = api(owner, "/manager-message", request, auth, status)
        return rec(label, "/manager-message", "POST", result, request) if label else result

    def delivered(name, message_id, incoming_text, reply_text):
        # What the synthetic receiver itself got and answered, independent of the console's receipts.
        who = {"iris": iris, "eunomia": eunomia}[name]
        worker["deliveries"].append({"thread": thread, "message": message_id, "agent": who["agent_id"],
                                     "connection": who["connection_id"], "input_sha256": sha(incoming_text),
                                     "reply_sha256": sha(reply_text)})

    steps["send_both"] = {"request":send("Synthetic K7 question", [iris,eunomia])}
    steps["send_both"]["response"] = first = api(owner, "/change", steps["send_both"]["request"], auth)
    rec("both", "/change", "POST", first, steps["send_both"]["request"])
    mid = first["body"]["message_id"]
    parent = None
    for name in bot_headers:
        hdr = bot_headers[name]
        incoming = inbox(name)
        assert incoming["nextCursor"] is None and len(incoming["messages"]) == 1
        msg, = incoming["messages"]
        parent = msg["id"] if parent is None else parent
        assert parent == msg["id"] and set(msg["to"]) == set(bot_headers)
        assert msg == api(bridge, f"/api/messages/{msg['id'][:12]}", headers=hdr)["body"]["message"]
        answer = dict(agentId=name, text=f"Synthetic reply from {name}", to=["ceo"], projectId=PROJECT,
                      threadId=PROJECT, replyToMessageId=parent)
        hdr["Idempotency-Key"] = str(uuid.uuid4())
        reply = api(bridge, "/api/messages", answer, hdr)["body"]
        assert reply["replayed"] is False
        replay = api(bridge, "/api/messages", answer, hdr)["body"]
        assert replay["messageId"] == reply["messageId"] and replay["replayed"] is True
        assert api(bridge, "/api/messages", dict(answer,text="Conflict"), hdr, 409)["body"]["code"] == "konflikt_idempotencie"
        api(bridge, f"/api/messages/{parent}/ack", {"agentId":name}, hdr)
        assert inbox(name)["messages"] == []
        assert api(bridge, f"/api/messages?thread={PROJECT}&project=other", headers=hdr, status=404)["body"]["code"] == "nenajdene"
        assert msg["text"] == steps["send_both"]["request"]["body"]
        delivered(name, mid, msg["text"], answer["text"])

    steps["first_receipts"] = targets(mid, label="both_receipts")
    receipts = steps["first_receipts"]["body"]["delivery_receipts"]["grokbot"]
    assert {r["agent_id"]: (r["connection_id"],r["state"],r["reply"]) for r in receipts} == {
        iris["agent_id"]:(iris["connection_id"],"answered","Synthetic reply from iris"),
        eunomia["agent_id"]:(eunomia["connection_id"],"answered","Synthetic reply from eunomia"),
    }
    foreign = next(row["id"] for row in items if row["id"] != thread)
    steps["foreign_thread_targets"] = targets(mid, foreign, 409)
    assert steps["foreign_thread_targets"]["body"] == {"error":"message_unavailable","code":"message_unavailable"}

    subprocess.run([sys.executable,str(BRANA/"nexus-bot"),"--socket",str(cli),
                    "odvolaj","--uroven",LEVEL,"iris","--pripojenie",iris["connection_id"]],
                   stdout=subprocess.DEVNULL, check=True, timeout=12)
    assert inbox("iris", status=403)["code"] == "pripojenie_odvolane"
    # The cut receiver is refused and the remaining one still reads: recorded by the receivers.
    assert inbox("eunomia")["messages"] == []
    seq[0] += 1
    worker["disconnect"] = {"seq": seq[0], "agent": iris["agent_id"], "connection": iris["connection_id"],
                            "remaining_agent": eunomia["agent_id"], "remaining_connection": eunomia["connection_id"]}
    steps["state_after_disconnect"] = state("after_disconnect")
    after = {r["display_name"]:r for r in roster(steps["state_after_disconnect"])}
    assert after["Iris"]["selectable"] is False and after["Eunomia"] == rows["Eunomia"]
    steps["send_stale"] = {"request":send("Synthetic stale draft",[iris,eunomia])}
    steps["send_stale"]["response"] = api(owner,"/change",steps["send_stale"]["request"],auth,409)
    assert steps["send_stale"]["response"]["body"] == {"error":"recipient_unavailable"}
    assert api(owner,"/change",steps["send_both"]["request"],auth) == first
    steps["send_second"] = {"request":send("Synthetic second question",[eunomia])}
    steps["send_second"]["response"] = second = api(owner,"/change",steps["send_second"]["request"],auth)
    rec("remaining", "/change", "POST", second, steps["send_second"]["request"])
    next_message, = inbox("eunomia")["messages"]
    assert next_message["text"] == steps["send_second"]["request"]["body"]
    bot_headers["eunomia"]["Idempotency-Key"] = str(uuid.uuid4())
    follow_up = "Synthetic follow-up from eunomia"
    api(bridge, "/api/messages", dict(agentId="eunomia",text=follow_up,
        to=["ceo"],projectId=PROJECT,threadId=PROJECT,replyToMessageId=next_message["id"]),bot_headers["eunomia"])
    second_mid = second["body"]["message_id"]
    delivered("eunomia", second_mid, next_message["text"], follow_up)
    steps["second_receipts"] = targets(second_mid, label="remaining_receipt")
    assert [identity(r) for r in steps["second_receipts"]["body"]["delivery_receipts"]["grokbot"]] == [eunomia]
    steps["state_reloaded"] = state("after_reload")
    assert [identity(r) for r in trace_message(steps["state_reloaded"],second_mid)["recipients"]] == [eunomia]
    assert {r["agent_id"] for r in trace_message(steps["state_reloaded"],mid)["recipients"]} == {iris["agent_id"],eunomia["agent_id"]}
    replies = [r for r in steps["state_reloaded"]["body"]["message"] if r.get("origin",{}).get("reply_to_message_id") == mid]
    assert {r["origin"]["display_name"] for r in replies} == {"Iris","Eunomia"}
    steps["first_receipts_reloaded"] = targets(mid, label="old_receipts_after_reload")
    assert steps["first_receipts_reloaded"] == steps["first_receipts"]
    # Boundaries once more after the whole conversation, so the record keeps the real call order.
    rec("anonymous_state", "/state", "GET", api(owner, "/state", status=(401,403)))
    assert "item" not in http["anonymous_state"]["response"]
    targets(mid, foreign, 409, label="other_thread_receipts")
    assert http["other_thread_receipts"]["response"] == {"error":"message_unavailable","code":"message_unavailable"}
    worker["complete"] = True
    trace.update(scope="synthetic-only", source_commit=source_commit(), thread=thread, http=http,
                 worker_evidence=worker,
                 actors=[dict(agent=iris["agent_id"], connection=iris["connection_id"], provider="grokbot"),
                         dict(agent=eunomia["agent_id"], connection=eunomia["connection_id"], provider="grokbot")])

    page = f"/api/messages?thread={PROJECT}&project={PROJECT}&limit=1"
    result = api(bridge,page,headers=bot_headers["eunomia"])["body"]
    older = api(bridge,page+"&before="+result["olderCursor"],headers=bot_headers["eunomia"])["body"]
    assert result["messages"][0]["id"] != older["messages"][0]["id"]
    # Trim unrelated legacy state from the synthetic trace, keeping the foreign-scope response.
    for key in ("state_before","state_after_disconnect","state_reloaded"):
        data = steps[key]["body"]
        steps[key]["body"] = {"item":[i for i in data["item"] if i["id"]==thread],
                              "message":[r for r in data["message"] if r["thread"]==thread]}
    return trace


@contextmanager
def process(args, username, env):
    account = pwd.getpwnam(username)
    with subprocess.Popen([sys.executable, "-B", __file__, *args], env=env, user=account.pw_uid,
                          group=account.pw_gid, extra_groups=[], stdout=subprocess.DEVNULL) as child:
        try:
            yield child
        finally:
            child.terminate()
            child.wait(timeout=10)


def run(db_socket):
    with tempfile.TemporaryDirectory(prefix="nexus-k7-", dir="/run") as tmp, ExitStack() as stack:
        work = Path(tmp)
        work.chmod(0o711)
        for directory, username in (("owner","nobody"),("bridge","redimo-nexus-brana")):
            folder = work / directory
            folder.mkdir(mode=0o700)
            account = pwd.getpwnam(username)
            os.chown(folder,account.pw_uid,account.pw_gid)
        flag = work / "messages"
        flag.write_text("on\n")
        flag.chmod(0o644)
        owner_port, bridge_port = port(), port()
        owner, bridge = f"http://127.0.0.1:{owner_port}", f"http://127.0.0.1:{bridge_port}"
        env = dict(os.environ, NEXUS_MOST_ULOZISKO="nexus", NEXUS_MOST_PORT=str(bridge_port),
                   NEXUS_MOST_MARIADB_SOCKET=db_socket, NEXUS_MOST_TOKEN_SUBOR=str(work/"bridge/most.token"),
                   NEXUS_BRANA_URL="https://k7.invalid",NEXUS_BRANA_MOST=bridge,
                   NEXUS_BRANA_MOST_TOKEN_SUBOR=str(work/"bridge/most.token"),
                   NEXUS_BRANA_VLASTNIK_SOCK=str(work/"bridge/control.sock"),NEXUS_BRANA_VLASTNIK_UID="0",
                   NEXUS_BRANA_IDENTITY="iris,eunomia",NEXUS_BRANA_STAV=str(work/"bridge"))
        children = [
            stack.enter_context(process(["--owner",db_socket,str(owner_port),str(work)],"nobody",env)),
            stack.enter_context(process(["--bridge"],"redimo-nexus-brana",env)),
            stack.enter_context(process(["--gateway"],"redimo-nexus-brana",env)),
        ]
        for _ in range(int(START_S * 10)):
            assert all(child.poll() is None for child in children)
            if all((work/path).exists() for path in ("owner/owner.sock","bridge/most.token","bridge/control.sock")):
                try:
                    api(bridge,"/zdravie")
                    break
                except OSError:
                    pass
            time.sleep(.1)
        else:
            raise RuntimeError("K7 services did not start")
        trace = check(owner,bridge,work)
        target = os.environ.get("K7_TRACE")
        if target:
            Path(target).write_text(json.dumps(trace,ensure_ascii=False,indent=2)+"\n")
        print("PASS K7: identity routing, v6 replies and replay, control-socket revocation, stable history and scope.")


if __name__ == "__main__":
    sys.path[:0] = [str(ROOT/"foundation"),str(BRANA)]
    if sys.argv[1] == "--owner":
        import lan_tls
        import maria_owner
        import nexus
        db, port_in, tmp = sys.argv[2:]
        maria_owner.AI_MANAGER_MESSAGES = Path(tmp)/"messages"
        sys.argv = ["nexus","--mariadb-socket",db,"--owner-socket",str(Path(tmp)/"owner/owner.sock"),"--port",port_in]
        with patch.object(lan_tls,"listener",return_value=nullcontext()):
            nexus.main()
    elif sys.argv[1] == "--bridge":
        from most import sluzba
        sluzba()
    elif sys.argv[1] == "--gateway":
        import brana_boti
        from ulozisko_brany import Ulozisko
        async def gateway():
            brana_boti.UL = Ulozisko(str(Path(brana_boti.STAV)/"brana.sqlite"))
            async with await brana_boti.vlastnik_server() as server:
                await server.serve_forever()
        asyncio.run(gateway())
    elif sys.argv[1] == "--ticket":
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(5)
            sock.connect(sys.argv[2])
            sock.shutdown(socket.SHUT_WR)
            with sock.makefile("r") as stream:
                print(stream.readline().strip())
    else:
        run(sys.argv[1])
