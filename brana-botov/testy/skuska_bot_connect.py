# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""/bot-connect on disposable MariaDB: the real console (nexus.py), the real bridge (most.py, nexus mode) and the whole
gateway (brana_boti.py: control socket, OAuth and MCP over HTTP). Synthetic owner and bots only.

Path: console -> gateway (za_uid) -> core (owner_create_bot) -> one-time address -> OAuth (DCR + PKCE) -> MCP tool
call -> owner message -> bot reply -> receipt in the console. Refusals, idempotency, refresh, disconnect, rate limit,
and a scan that the one-time addresses are in no log, gateway state or database dump."""
import asyncio
import base64
from contextlib import ExitStack, contextmanager, nullcontext
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import ProxyHandler, Request, build_opener
import uuid
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
BRANA = ROOT / "brana-botov"
PUBLIC = "https://bots.k7.test"
REDIRECT = "https://bot.k7.test/oauth/callback"   # 2001161: no default; the owner sets it (sprievodca) before the first bot
START_S = float(os.environ.get("K7_START_S", "90"))
OPEN = build_opener(ProxyHandler({}))
RESULTS = []


def ok(code, text, cond):
    RESULTS.append((code, bool(cond)))
    print(("PASS " if cond else "FAIL ") + code + " " + text, flush=True)
    if not cond:
        raise AssertionError(code)


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def api(base, path, body=None, headers=None, method=None):
    data = json.dumps(body).encode() if body is not None else None
    request = Request(base + path, data=data, method=method,
                      headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with OPEN.open(request, timeout=60) as response:
            return response.status, json.load(response), dict(response.headers)
    except HTTPError as error:
        raw = error.read()
        return error.code, (json.loads(raw) if raw else {}), dict(error.headers)


def control(path, data, user=None):
    """One request on the gateway control socket, optionally as another account (SO_PEERCRED)."""
    if user:
        out = subprocess.check_output([sys.executable, "-B", __file__, "--control", str(path), json.dumps(data)],
                                      user=user, group="nogroup", extra_groups=[], timeout=60)
        return json.loads(out)
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(60)
        sock.connect(str(path))
        sock.sendall(json.dumps(data).encode() + b"\n")
        with sock.makefile("rb") as stream:
            return json.loads(stream.readline())


# ---- OAuth and MCP against the gateway: requests go to 127.0.0.1 with the public Host (as behind a tunnel) ----
def local(address, gw):
    u = urlparse(address)
    return "http://127.0.0.1:%d%s" % (gw, u.path)


def oauth_token(httpx, address, gw, client_id=None):
    host = {"Host": urlparse(PUBLIC).netloc}
    base = local(address, gw)[:-len("/mcp")]
    if client_id is None:
        r = httpx.post(base + "/register", headers=host, timeout=20, json={
            "redirect_uris": [REDIRECT], "client_name": "Synthetic bot", "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"], "token_endpoint_auth_method": "none"})
        if r.status_code != 201:
            return None
        client_id = r.json()["client_id"]
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    r = httpx.get(base + "/authorize", headers=host, follow_redirects=False, timeout=20, params={
        "response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT, "scope": "mcp",
        "code_challenge": challenge, "code_challenge_method": "S256", "state": "s1", "resource": address})
    location = r.headers.get("location", "")
    if r.status_code != 302 or not location.startswith(REDIRECT + "?"):
        return None
    code = parse_qs(urlparse(location).query).get("code", [""])[0]
    r = httpx.post(base + "/token", headers=host, timeout=20, data={
        "grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT, "client_id": client_id,
        "code_verifier": verifier, "resource": address})
    return r.json()["access_token"] if r.status_code == 200 else None


def tool(httpx, address, gw, token, nazov, /, **args):
    """Raw JSON-RPC tools/call. Returns (HTTP status, parsed tool result or None, is_error)."""
    h = {"Host": urlparse(PUBLIC).netloc, "Accept": "application/json, text/event-stream",
         "Content-Type": "application/json", "Authorization": "Bearer " + token}
    r = httpx.post(local(address, gw), headers=h, timeout=60,
                   json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": nazov, "arguments": args}})
    if r.status_code != 200:
        return r.status_code, None, True
    result = r.json().get("result") or {}
    text = "\n".join(c.get("text", "") for c in result.get("content") or [])
    try:
        parsed = json.loads(text)
    except ValueError:
        parsed = text
    return 200, parsed, bool(result.get("isError"))


def code_of(address):
    return address.rsplit("/", 2)[1]


def check(owner, bridge, gw, work, dump):
    import httpx
    secret = (work / "bridge/most.token").read_text().strip()
    internal = {"X-Nexus-Most-Token": secret}
    cli = work / "gw/control.sock"
    codes = []          # every one-time address code the test sees; none may be stored or logged anywhere

    ticket = subprocess.check_output([sys.executable, "-B", __file__, "--ticket", str(work / "owner/owner.sock")],
                                     user="nobody", group="nogroup", extra_groups=[], timeout=10).decode().strip()
    status, body, _ = api(owner, "/pair", {}, {"X-Nexus-Key": ticket})
    auth = {"X-Nexus-Key": body["session"]}
    _, notice, _ = api(owner, "/consent", headers=auth)
    api(owner, "/consent", {"version": notice["version"], "sequence": notice["sequence"], "decision": "accept"}, auth)

    # ---- guard: same as /setup ----
    status, _, _ = api(owner, "/bot-connect")
    ok("g1", "GET /bot-connect bez relacie vlastnika -> 403", status == 403)
    status, _, _ = api(owner, "/bot-connect", {"action": "create"})
    ok("g2", "POST /bot-connect bez relacie vlastnika -> 403", status == 403)
    status, _, _ = api(owner, "/bot-connect", headers=dict(auth, Host="evil.example"))
    ok("g3", "cudzi Host -> 403", status == 403)

    status, listing, headers = api(owner, "/bot-connect", headers=auth)
    ok("l1", "GET: 200, verejna adresa, uroven rozhovoru botov, typy, ziadny bot bez pripojenia",
       status == 200 and listing["version"] == 1 and listing["gateway"] == {"public": True}
       and [t["id"] for t in listing["types"]] == ["grok-bot", "mcp", "grok-nexus"] and len(listing["levels"]) == 1
       and listing["levels"][0]["default"] is True and listing["bots"] == [])
    ok("l2", "odpoved no-store a nosniff", headers.get("Cache-Control") == "no-store"
       and headers.get("X-Content-Type-Options") == "nosniff")
    level = listing["levels"][0]["level_id"]

    # ---- 2001161: return addresses (env ∪ sprievodca), set by the owner through the console identity (za_uid) ----
    stav = control(cli, {"op": "redirect_stav", "za_uid": 65534}, user="nobody")
    ok("k1", "redirect_stav: ziadna predvolena adresa, revizia", stav.get("ok") is True and stav["redirect"] == []
       and re.fullmatch(r"[0-9a-f]{16}", stav["revizia"]))
    answer = control(cli, {"op": "zaloz", "za_uid": 65534, "poziadavka": str(uuid.uuid4()), "meno": "nova-0", "typ": "grok-bot",
                           "uroven_id": level, "verejny_klient": True}, user="nobody")
    status, listing, _ = api(owner, "/bot-connect", headers=auth)
    ok("k2", "Grok Bot bez adresy navratu -> bot_redirect_missing, bot v jadre nevznikne",
       answer == {"ok": False, "chyba": "bot_redirect_missing"} and listing["bots"] == [])
    answer = control(cli, {"op": "redirect_nastav", "za_uid": 4242, "redirect": [REDIRECT], "revizia": stav["revizia"]},
                     user="nobody")
    ok("k3", "konzola za inu osobu -> nepovolene-uid", answer == {"ok": False, "chyba": "nepovolene-uid"})
    answer = control(cli, {"op": "redirect_nastav", "redirect": [REDIRECT], "revizia": stav["revizia"]})
    ok("k4", "priamy socket (spravca) -> nepovolene-uid", answer == {"ok": False, "chyba": "nepovolene-uid"})
    answer = control(cli, {"op": "redirect_nastav", "za_uid": 65534, "redirect": [REDIRECT], "revizia": stav["revizia"]},
                     user="nobody")
    ok("k5", "vlastnik cez konzolu nastavi adresu: skuska pred zapisom ok, plati hned",
       answer.get("ok") is True and answer["redirect"] == [{"adresa": REDIRECT, "zdroj": "sprievodca"}] and answer["skuska"] == "ok")

    # ---- create ----
    rid = str(uuid.uuid4())
    create = {"action": "create", "request_id": rid, "type": "grok-bot", "name": "nova-1", "level_id": level}
    status, made, _ = api(owner, "/bot-connect", create, auth)
    ok("c1", "create Grok Bot: 201, cakajuce pripojenie, tri texty, prvy tajny s adresou",
       status == 201 and made["state"] == "waiting" and made["generation"] == 1 and made["type"] == "grok-bot"
       and [t["n"] for t in made["texts"]] == [1, 2, 3] and [t["secret"] for t in made["texts"]] == [True, False, False])
    address = re.search(r"(https://\S+/p/[A-Za-z0-9_-]{43,}/mcp)", made["texts"][0]["value"]).group(1)
    codes.append(code_of(address))
    ok("c2", "text 1 nesie adresu na verejnej adrese brany aj verejneho klienta; text 2 identitu, bez uloh",
       address.startswith(PUBLIC + "/p/") and re.search(r"nxc_[0-9a-f]+", made["texts"][0]["value"])
       and "nova-1" in made["texts"][1]["value"] and "tasks_list" not in made["texts"][1]["value"])
    public_client = re.search(r"(nxc_[0-9a-f]+)", made["texts"][0]["value"]).group(1)
    status, again, _ = api(owner, "/bot-connect", create, auth)
    ok("c3", "ta ista poziadavka znova: 200, texty uz vydane, adresa sa nevrati",
       status == 200 and again.get("texts_already_issued") is True and "texts" not in again
       and again["connection_id"] == made["connection_id"] and codes[0] not in json.dumps(again))
    status, body, _ = api(owner, "/bot-connect", dict(create, name="ina-meno"), auth)
    ok("c4", "to iste request_id s inym obsahom -> 409 request_mismatch", status == 409 and body == {"error": "request_mismatch"})
    status, body, _ = api(owner, "/bot-connect", dict(create, request_id=str(uuid.uuid4()), name="iris"), auth)
    ok("c5", "obsadene meno (skusobny bot iris) -> 409 name_taken", status == 409 and body == {"error": "name_taken"})
    status, body, _ = api(owner, "/bot-connect", dict(create, request_id=str(uuid.uuid4()), name="Zle Meno"), auth)
    ok("c6", "zle meno -> 422 invalid_name", status == 422 and body == {"error": "invalid_name"})
    status, body, _ = api(owner, "/bot-connect", dict(create, request_id=str(uuid.uuid4()), type="iny"), auth)
    ok("c7", "zly typ -> 422 invalid_type", status == 422 and body == {"error": "invalid_type"})
    status, body, _ = api(owner, "/bot-connect", dict(create, request_id=str(uuid.uuid4()), name="dalsi",
                                                      level_id="lvl_0000000000000000"), auth)
    ok("c8", "neznama uroven -> 422 invalid_level", status == 422 and body == {"error": "invalid_level"})
    status, body, _ = api(owner, "/bot-connect", dict(create, request_id=str(uuid.uuid4()), name="dalsi", extra=1), auth)
    ok("c9", "nezname pole -> 400", status == 400)

    # ---- the gateway accepts za_uid only from the console service; the core checks it again ----
    answer = control(cli, {"op": "stav", "za_uid": 65534})
    ok("s1", "za_uid od spravcu (UID 0) -> nepovolene-uid", answer == {"ok": False, "chyba": "nepovolene-uid"})
    answer = control(cli, {"op": "stav"}, user="nobody")
    ok("s2", "konzola bez za_uid -> nepovolene-uid", answer == {"ok": False, "chyba": "nepovolene-uid"})
    answer = control(cli, {"op": "zaloz", "za_uid": 0, "poziadavka": str(uuid.uuid4()), "meno": "x1", "typ": "mcp",
                           "uroven_id": level}, user="nobody")
    ok("s3", "konzola so za_uid 0 -> nepovolene-uid", answer == {"ok": False, "chyba": "nepovolene-uid"})
    answer = control(cli, {"op": "zaloz", "poziadavka": str(uuid.uuid4()), "meno": "x1", "typ": "mcp", "uroven_id": level})
    ok("s4", "zaloz od spravcu (nie konzola) -> nepovolene-uid", answer == {"ok": False, "chyba": "nepovolene-uid"})
    answer = control(cli, {"op": "zaloz", "za_uid": 4242, "poziadavka": str(uuid.uuid4()), "meno": "x2", "typ": "mcp",
                           "uroven_id": level}, user="nobody")
    ok("s5", "konzola za ineho ako viazaneho vlastnika -> jadro odmietne (nepovolene-uid)",
       answer == {"ok": False, "chyba": "nepovolene-uid"})
    answer = control(cli, {"op": "pripoj", "za_uid": 65534, "uroven": "K7-skuska", "identita": "iris"}, user="nobody")
    ok("s6", "konzola smie len stav, zaloz, odvolaj, obnov a adresy navratu", answer == {"ok": False, "chyba": "neznama-operacia"})
    for principal, label in (({"uid": 65534}, "bez cez"), ({"uid": 0, "cez": "konzola"}, "UID 0")):
        status, body, _ = api(bridge, "/api/bots/create", {"principal": principal, "request_id": str(uuid.uuid4()),
                              "name": "x3", "type": "mcp", "level_id": level}, internal)
        ok("m1-" + label.replace(" ", ""), "most: zalozenie %s -> 403 nepovolene_uid" % label,
           status == 403 and body.get("code") == "nepovolene_uid")
    status, _, _ = api(bridge, "/api/bots/create", {"principal": {"uid": 65534, "cez": "konzola"}}, {})
    ok("m2", "most: zalozenie bez tokenu mosta -> 401", status == 401)

    # ---- 2001161: exact match at /register and /authorize, PKCE S256 at /token ----
    host = {"Host": urlparse(PUBLIC).netloc}
    base = local(address, gw)[:-len("/mcp")]
    r = httpx.post(base + "/register", headers=host, timeout=20, json={"redirect_uris": [REDIRECT + "x"], "client_name": "x",
                   "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"], "token_endpoint_auth_method": "none"})
    ok("k6", "/register s adresou o znak inou -> 400 invalid_redirect_uri", r.status_code == 400
       and r.json().get("error") == "invalid_redirect_uri")
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    params = {"response_type": "code", "client_id": public_client, "redirect_uri": REDIRECT + "x", "scope": "mcp",
              "code_challenge": challenge, "code_challenge_method": "S256", "state": "s0", "resource": address}
    r = httpx.get(base + "/authorize", headers=host, follow_redirects=False, timeout=20, params=params)
    ok("k7", "/authorize s adresou o znak inou -> 400 invalid_request bez presmerovania",
       r.status_code == 400 and "location" not in r.headers and r.json().get("error") == "invalid_request")
    upper = REDIRECT.replace("bot.k7.test", "BOT.k7.test")
    r = httpx.post(base + "/register", headers=host, timeout=20, json={"redirect_uris": [upper], "client_name": "x",
                   "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"], "token_endpoint_auth_method": "none"})
    ok("k6b", "/register s adresou, ktoru SDK znormalizuje na povolenu (velke pismena) -> 400 invalid_redirect_uri",
       r.status_code == 400 and r.json().get("error") == "invalid_redirect_uri")
    for variant in (upper, REDIRECT.replace("bot.k7.test", "bot.k7.test:443")):
        r = httpx.get(base + "/authorize", headers=host, follow_redirects=False, timeout=20, params=dict(params, redirect_uri=variant))
        ok("k7b", "/authorize s adresou, ktoru SDK znormalizuje na povolenu -> 400 invalid_request",
           r.status_code == 400 and "location" not in r.headers and r.json().get("error") == "invalid_request")
    r = httpx.get(base + "/authorize", headers=host, follow_redirects=False, timeout=20, params=dict(params, redirect_uri=REDIRECT))
    q = parse_qs(urlparse(r.headers.get("location", "")).query)
    ok("k8", "/authorize s presnou adresou: 302, kod a state raz", r.status_code == 302
       and r.headers["location"].startswith(REDIRECT + "?") and len(q.get("code", [])) == 1 and q.get("state") == ["s0"])
    r = httpx.post(base + "/token", headers=host, timeout=20, data={"grant_type": "authorization_code", "code": q["code"][0],
                   "redirect_uri": REDIRECT, "client_id": public_client, "code_verifier": verifier + "x", "resource": address})
    ok("k9", "/token so zlym verifierom -> 400 invalid_grant", r.status_code == 400 and r.json().get("error") == "invalid_grant")
    # odobratie adresy zneplatni aj vydany, este nevymeneny kod
    r = httpx.get(base + "/authorize", headers=host, follow_redirects=False, timeout=20, params=dict(params, redirect_uri=REDIRECT, state="s1"))
    code1 = parse_qs(urlparse(r.headers.get("location", "")).query).get("code", [""])[0]
    stav = control(cli, {"op": "redirect_stav", "za_uid": 65534}, user="nobody")
    zmena = control(cli, {"op": "redirect_nastav", "za_uid": 65534, "redirect": [], "revizia": stav["revizia"]}, user="nobody")
    r = httpx.post(base + "/token", headers=host, timeout=20, data={"grant_type": "authorization_code", "code": code1,
                   "redirect_uri": REDIRECT, "client_id": public_client, "code_verifier": verifier, "resource": address})
    ok("k10", "kod vydany pred odobratim adresy sa po odobrati nevymeni (spravny verifier) -> 400 invalid_grant",
       bool(code1) and zmena.get("ok") is True and r.status_code == 400 and r.json().get("error") == "invalid_grant")
    stav = control(cli, {"op": "redirect_stav", "za_uid": 65534}, user="nobody")
    zmena = control(cli, {"op": "redirect_nastav", "za_uid": 65534, "redirect": [REDIRECT], "revizia": stav["revizia"]}, user="nobody")
    ok("k11", "adresa sa vrati (dalsie body s nou pocitaju)", zmena.get("ok") is True)
    r = httpx.post(base + "/token", headers=host, timeout=20, data={"grant_type": "authorization_code", "code": code1,
                   "redirect_uri": REDIRECT, "client_id": public_client, "code_verifier": verifier, "resource": address})
    ok("k12", "kod vydany pred odobratim adresy ostane neplatny aj po jej vrateni (spravny verifier) -> 400 invalid_grant",
       r.status_code == 400 and r.json().get("error") == "invalid_grant")
    # R7 kolo 2, H1: SDK cita pri POST telo cez form() (aj multipart, prva hlavicka Content-Type), pri HEAD tiez telo;
    # adresa, ktoru SDK znormalizuje na povolenu, by bez kontroly brany presla na 302
    bnd = "k7hranica"
    mp = "".join("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % (bnd, k_, v_)
                 for k_, v_ in dict(params, redirect_uri=upper).items()) + "--%s--\r\n" % bnd
    for kod_k, popis, hlav in (("k13", "multipart", [("Content-Type", "multipart/form-data; boundary=" + bnd)]),
                               ("k14", "dve hlavicky Content-Type (prva multipart)", [("Content-Type", "multipart/form-data; boundary=" + bnd),
                                                                                      ("Content-Type", "application/x-www-form-urlencoded")])):
        r = httpx.post(base + "/authorize", headers=list(host.items()) + hlav, content=mp.encode(), follow_redirects=False, timeout=20)
        ok(kod_k, "POST /authorize %s s adresou, ktoru SDK znormalizuje -> 400 pred SDK bez presmerovania" % popis,
           r.status_code == 400 and "location" not in r.headers and r.json().get("error_description") == "unsupported authorization request")
    r = httpx.request("HEAD", base + "/authorize", headers=dict(host, **{"Content-Type": "application/x-www-form-urlencoded"}),
                      content=urlencode(dict(params, redirect_uri=upper)).encode(), follow_redirects=False, timeout=20)
    ok("k15", "HEAD /authorize s telom -> 400 pred SDK bez presmerovania", r.status_code == 400 and "location" not in r.headers)
    r = httpx.post(base + "/authorize", headers=dict(host, **{"Content-Type": "application/x-www-form-urlencoded"}),
                   content=urlencode(dict(params, redirect_uri=REDIRECT, state="s2")).encode(), follow_redirects=False, timeout=20)
    ok("k16", "POST /authorize urlencoded s presnou adresou: 302 (podporovany tvar ostava)", r.status_code == 302
       and r.headers.get("location", "").startswith(REDIRECT + "?"))

    # ---- OAuth and MCP with the issued address; message from the owner and the bot's reply ----
    token = oauth_token(httpx, address, gw)
    ok("o1", "adresa z konzoly: DCR, authorize (PKCE) a token bez cloveka", bool(token))
    status, inbox, err = tool(httpx, address, gw, token, "hub_inbox")
    ok("o2", "prve volanie nastroja hub_inbox cez branu a most -> prazdna schranka", status == 200 and not err)
    status, reg, err = tool(httpx, address, gw, token, "bot_register", tag="nova", name="Nova", dispatcher=True)
    ok("o3", "bot_register", status == 200 and not err)
    status, tasks, err = tool(httpx, address, gw, token, "tasks_list")
    ok("o4", "rola bot-zakladny nema ulohy: tasks_list odmietnute", err)
    status, listing, _ = api(owner, "/bot-connect", headers=auth)
    row = next(b for b in listing["bots"] if b["name"] == "nova-1")
    ok("o5", "GET: nova-1 pripojeny", row["state"] == "connected" and row["connection_id"] == made["connection_id"])

    status, snapshot, _ = api(owner, "/state", headers=auth)
    thread_row = next(r for r in snapshot["item"] if r.get("bot_gateway"))
    roster = {r["display_name"]: r for r in thread_row["recipients"]}
    ok("o6", "nova-1 je v zozname adresatov rozhovoru botov a da sa vybrat", roster.get("nova-1", {}).get("selectable") is True)
    target = {k: roster["nova-1"][k] for k in ("agent_id", "connection_id")}
    question = {"action": "message", "thread": thread_row["id"], "request_id": str(uuid.uuid4()),
                "body": "Synthetic question for nova-1", "recipients": [target]}
    status, sent, _ = api(owner, "/change", question, auth)
    ok("o7", "vlastnik posle spravu botovi nova-1", status == 200)
    status, inbox, err = tool(httpx, address, gw, token, "hub_inbox", bot="nova")
    messages = (inbox or {}).get("spravy") or (inbox or {}).get("messages") or []
    ok("o8", "bot spravu dostane cez hub_inbox", status == 200 and not err and len(messages) == 1)
    status, reply, err = tool(httpx, address, gw, token, "hub_reply", bot="nova", message_id=messages[0]["id"],
                              text="Synthetic reply from nova-1")
    ok("o9", "bot odpovie cez hub_reply", status == 200 and not err)
    status, receipts, _ = api(owner, "/manager-message", {"action": "team_targets", "thread": thread_row["id"],
                                                         "message": sent["message_id"]}, auth)
    got = {r["agent_id"]: r["state"] for r in receipts["delivery_receipts"].get("grokbot", [])}
    ok("o10", "v konzole: odpoved bota nova-1 (answered)", got.get(target["agent_id"]) == "answered")

    # ---- refresh: the old connection stops, a new address works ----
    status, body, _ = api(owner, "/bot-connect", {"action": "refresh", "request_id": str(uuid.uuid4()),
                          "connection_id": made["connection_id"], "generation": 7}, auth)
    ok("r1", "obnovit so starou generaciou -> 409 stale_generation", status == 409 and body == {"error": "stale_generation"})
    status, renewed, _ = api(owner, "/bot-connect", {"action": "refresh", "request_id": str(uuid.uuid4()),
                             "connection_id": made["connection_id"], "generation": 1, "lang": "en"}, auth)
    ok("r2", "obnovit pripojeneho bota: 201, nova adresa, nahradza stare, texty v anglictine",
       status == 201 and renewed["replaces"] == made["connection_id"] and renewed["connection_id"] != made["connection_id"]
       and renewed["texts"][0]["label"].startswith("1. Add the Nexus server"))
    new_address = re.search(r"(https://\S+/p/[A-Za-z0-9_-]{43,}/mcp)", renewed["texts"][0]["value"]).group(1)
    codes.append(code_of(new_address))
    status, _, err = tool(httpx, address, gw, token, "hub_inbox", bot="nova")
    ok("r3", "stary token po obnove odmietnuty", status in (401, 403) or err)
    token2 = oauth_token(httpx, new_address, gw)
    status, _, err = tool(httpx, new_address, gw, token2, "hub_inbox", bot="nova") if token2 else (0, None, True)
    ok("r4", "nova adresa: prihlasenie a volanie prejde", bool(token2) and status == 200 and not err)
    ok("r5", "stara adresa uz nevyda kod", oauth_token(httpx, address, gw, client_id=public_client) is None)

    # ---- another MCP bot (one text), Czech texts, disconnect ----
    status, other, _ = api(owner, "/bot-connect", {"action": "create", "request_id": str(uuid.uuid4()), "type": "mcp",
                           "name": "pomocnik", "level_id": level, "lang": "cs"}, auth)
    ok("p1", "create ineho bota s MCP: jeden tajny text s adresou (cestina)",
       status == 201 and len(other["texts"]) == 1 and other["texts"][0]["secret"] is True
       and other["texts"][0]["label"].startswith("Adresa serveru MCP") and other["texts"][0]["value"].startswith(PUBLIC + "/p/"))
    codes.append(code_of(other["texts"][0]["value"]))
    status, gone, _ = api(owner, "/bot-connect", {"action": "disconnect", "request_id": str(uuid.uuid4()),
                          "connection_id": other["connection_id"], "generation": 1}, auth)
    ok("p2", "odpojit vybrane pripojenie: 200 revoked, jadro oznamene",
       status == 200 and gone == {"connection_id": other["connection_id"], "state": "revoked", "core": "notified"})
    ok("p3", "odvolana adresa nevyda kod", oauth_token(httpx, other["texts"][0]["value"], gw) is None)
    status, listing, _ = api(owner, "/bot-connect", headers=auth)
    states = {b["name"]: b["state"] for b in listing["bots"]}
    ok("p4", "GET: nova-1 caka na nove pripojenie, pomocnik odpojeny, ostatne nedotknute",
       states == {"nova-1": "waiting", "pomocnik": "revoked"} or states == {"nova-1": "connected", "pomocnik": "revoked"})
    status, _, err = tool(httpx, new_address, gw, token2, "hub_inbox", bot="nova")
    ok("p5", "odpojenie ineho bota nezasiahne nova-1", status == 200 and not err)
    return codes


def scan(codes, work, dump, socket_path):
    """The one-time codes are nowhere: process logs, gateway state and the database dump."""
    places = {path: path.read_bytes() for path in (work / "logs").iterdir()}
    for path in (work / "gwstate").iterdir():
        places[path] = path.read_bytes()
    out = subprocess.run([dump, "--no-defaults", "-uroot", "--socket=" + socket_path, "--skip-dump-date",
                          "--single-transaction", "--routines", "nexus"], capture_output=True, timeout=120, check=True).stdout
    places["mariadb-dump"] = out
    found = [str(name) for name, data in places.items() for c in codes if c.encode() in data]
    ok("t1", "jednorazove adresy nie su v logoch, stave brany ani v dumpe DB (%d miest, %d kodov)" % (len(places), len(codes)),
       not found and len(codes) == 3)


@contextmanager
def process(args, username, env, log):
    account = pwd.getpwnam(username)
    with open(log, "wb") as out, subprocess.Popen([sys.executable, "-B", __file__, *args], env=env, user=account.pw_uid,
                                                  group=account.pw_gid, extra_groups=[], stdout=out,
                                                  stderr=subprocess.STDOUT) as child:
        try:
            yield child
        finally:
            child.terminate()
            child.wait(timeout=10)


def run(db_socket, dump):
    with tempfile.TemporaryDirectory(prefix="nexus-bot-connect-", dir="/run") as tmp, ExitStack() as stack:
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
        flag = work / "messages"
        flag.write_text("on\n")
        flag.chmod(0o644)
        owner_port, bridge_port, gw_port = port(), port(), port()
        owner, bridge = f"http://127.0.0.1:{owner_port}", f"http://127.0.0.1:{bridge_port}"
        env = dict(os.environ, NEXUS_MOST_ULOZISKO="nexus", NEXUS_MOST_PORT=str(bridge_port),
                   NEXUS_MOST_MARIADB_SOCKET=db_socket, NEXUS_MOST_TOKEN_SUBOR=str(work / "bridge/most.token"),
                   NEXUS_BRANA_URL=PUBLIC, NEXUS_BRANA_PORT=str(gw_port), NEXUS_BRANA_MOST=bridge,
                   NEXUS_BRANA_MOST_TOKEN_SUBOR=str(work / "bridge/most.token"),
                   NEXUS_BRANA_VLASTNIK_SOCK=str(work / "gw/control.sock"), NEXUS_BRANA_VLASTNIK_UID="0,65534",
                   NEXUS_BRANA_KONZOLA_UID="65534", NEXUS_BRANA_STAV=str(work / "gwstate"))
        logs = work / "logs"
        children = [
            stack.enter_context(process(["--owner", db_socket, str(owner_port), str(work)], "nobody", env, logs / "owner.log")),
            stack.enter_context(process(["--bridge"], "redimo-nexus-brana", env, logs / "bridge.log")),
        ]
        gw_ctx = process(["--gateway"], "redimo-nexus-brana", env, logs / "gateway.log")
        gw_child = gw_ctx.__enter__()
        children.append(gw_child)
        try:
            for _ in range(int(START_S * 10)):
                if not all(child.poll() is None for child in children):
                    for log in sorted(logs.iterdir()):
                        print("--- %s (koniec)" % log.name)
                        print("\n".join(log.read_text(errors="replace").splitlines()[-15:]))
                    raise AssertionError([c.poll() for c in children])
                if all((work / path).exists() for path in ("owner/owner.sock", "bridge/most.token", "gw/control.sock")):
                    try:
                        api(bridge, "/zdravie")
                        socket.create_connection(("127.0.0.1", gw_port), timeout=1).close()
                        break
                    except OSError:
                        pass
                time.sleep(.1)
            else:
                raise RuntimeError("services did not start")
            codes = check(owner, bridge, gw_port, work, dump)
        finally:
            gw_ctx.__exit__(None, None, None)
        # gateway stopped: the console shows no public address and creates nothing
        ticket = subprocess.check_output([sys.executable, "-B", __file__, "--ticket", str(work / "owner/owner.sock")],
                                         user="nobody", group="nogroup", extra_groups=[], timeout=10).decode().strip()
        session = api(owner, "/pair", {}, {"X-Nexus-Key": ticket})[1]["session"]
        status, listing, _ = api(owner, "/bot-connect", headers={"X-Nexus-Key": session})
        ok("x1", "brana zastavena: GET 200, public false", status == 200 and listing["gateway"] == {"public": False})
        level = listing["levels"][0]["level_id"]
        status, body, _ = api(owner, "/bot-connect", {"action": "create", "request_id": str(uuid.uuid4()), "type": "mcp",
                              "name": "bez-adresy", "level_id": level}, {"X-Nexus-Key": session})
        ok("x2", "brana zastavena: create -> 409 no_public_address", status == 409 and body == {"error": "no_public_address"})
        # rate limit last: the console keeps its per-minute window for the rest of the run
        hits = [api(owner, "/bot-connect", {"action": "nic"}, {"X-Nexus-Key": session})[0] for _ in range(25)]
        ok("q1", "privela POST za minutu -> 429 rate_limited", 429 in hits)
        scan(codes, work, dump, db_socket)
        print("PASS /bot-connect: %d bodov" % len(RESULTS), flush=True)


if __name__ == "__main__":
    sys.path[:0] = [str(ROOT / "foundation"), str(BRANA)]
    if sys.argv[1] == "--owner":
        import lan_tls
        import maria_owner
        import nexus
        db, port_in, tmp = sys.argv[2:]
        maria_owner.AI_MANAGER_MESSAGES = Path(tmp) / "messages"
        sys.argv = ["nexus", "--mariadb-socket", db, "--owner-socket", str(Path(tmp) / "owner/owner.sock"), "--port", port_in]
        with patch.object(lan_tls, "listener", return_value=nullcontext()):
            nexus.main()
    elif sys.argv[1] == "--bridge":
        from most import sluzba
        sluzba()
    elif sys.argv[1] == "--gateway":
        import brana_boti
        asyncio.run(brana_boti.hlavna())
    elif sys.argv[1] == "--ticket":
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(5)
            sock.connect(sys.argv[2])
            sock.shutdown(socket.SHUT_WR)
            with sock.makefile("r") as stream:
                print(stream.readline().strip())
    elif sys.argv[1] == "--control":
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(60)
            sock.connect(sys.argv[2])
            sock.sendall(sys.argv[3].encode() + b"\n")
            with sock.makefile("rb") as stream:
                print(stream.readline().decode().strip())
    else:
        run(sys.argv[1], sys.argv[2])
