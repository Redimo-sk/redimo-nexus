#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Skuska od konca po koniec (v5): most (sqlite) + brana na volnych portoch 127.0.0.1, vsetko v docasnom priecinku.

Spustenie (vzdy so stropom pamate):
  systemd-run --user --scope -q -p MemoryMax=4G -p MemorySwapMax=0 -p CPUQuota=400% -- \
      <venv>/bin/python balik/testy/skuska_e2e.py
Nevola ziadnu vonkajsiu sluzbu ani model. Tokeny a texty sa generuju nahodne za behu.
Vypise riadok OK/ZLE (pripadne NESKUSANE) na kazdy bod a na konci sucet; navratovy kod 1 pri akomkolvek ZLE.
Body [Rn] overuju nalez n posudku R7 k v4 (r7-v4.txt).

Tok bez cloveka: manazerska uroven zalozi pripojenie (nexus-bot pripoj; o urovni rozhoduje jadro = most) -> jednorazova
adresa <verejna>/p/<kod>/mcp -> registracia klienta (alebo vopred urceny verejny klient) -> authorize (hned kod) -> token.
Skusobne urovne: L0 (nadradena L1 a L2), L1, L2, LX (bez vazby) - za vsetky smie konat uid skusky; LY - nesmie.
"""
import asyncio, base64, hashlib, json, os, re, secrets, shutil, socket, sqlite3, stat, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urlparse

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

BALIK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable
REDIRECT = "https://www.cursor.com/agents/mcp/oauth/callback"   # povolena cez NEXUS_BRANA_REDIRECT; skuska na nu nikdy nejde
ODSTRANENE = ("ekosystem_katalog", "memory_search", "memory_write", "db_query", "idrac_stav", "serena_tools", "serena_call",
              "agenthub_tools", "agenthub_call")
OCAKAVANE = {"brana_navod", "hub_inbox", "hub_thread", "hub_send", "hub_reply", "hub_ack", "hub_agents", "hub_projects",
             "tasks_list", "task_get", "task_create", "task_action", "bots_list", "bot_register"}
POCTY = {"OK": 0, "ZLE": 0, "NESKUSANE": 0}
PROCESY = []
ADRESY = []   # vsetky adresy pripojeni vydane v skuske - ich kody nesmu ostat v stave, audite ani logoch


def bod(kod, popis, ok, detail=""):
    stav = "OK" if ok is True else ("NESKUSANE" if ok is None else "ZLE")
    POCTY[stav] += 1
    print("%-9s %-5s %s%s" % (stav, kod, popis, (" :: " + str(detail)[:2500]) if (detail and stav != "OK") else ""), flush=True)
    return ok is True


def volny_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def prostredie(**kw):
    e = {k: v for k, v in os.environ.items() if not k.startswith("NEXUS_") and "proxy" not in k.lower()}
    e.update({k: str(v) for k, v in kw.items()})
    e["PYTHONDONTWRITEBYTECODE"] = "1"   # skuska nenechava v baliku __pycache__
    return e


def spusti(skript, env, log):
    p = subprocess.Popen([PY, os.path.join(BALIK, skript)], env=env, cwd=BALIK, stdout=open(log, "ab"), stderr=subprocess.STDOUT)
    PROCESY.append(p)
    return p


def zastav(p):
    if p.poll() is None:
        p.terminate()
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait(5)


def cakaj_zdravie(url, p, sekund=30):
    koniec = time.time() + sekund
    while time.time() < koniec:
        if p.poll() is not None:
            return False
        try:
            if httpx.get(url + "/zdravie", timeout=2).status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    return False


def nexus_bot(sock, *args, vstup=None):
    r = subprocess.run([PY, os.path.join(BALIK, "nexus-bot"), "--socket", sock, *args], input=vstup, capture_output=True, text=True,
                       timeout=45, env=prostredie())
    return r.returncode, r.stdout, r.stderr


def socket_raw(sock, poziadavka):
    """Priama poziadavka na riadiaci socket (ina ako vie poslat nexus-bot)."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(30)
        s.connect(sock)
        s.sendall(json.dumps(poziadavka).encode() + b"\n")
        b = b""
        while not b.endswith(b"\n"):
            k = s.recv(65536)
            if not k:
                break
            b += k
    return json.loads(b.decode())


KATALOG = ("spravy.citat", "spravy.pisat", "spravy.potvrdit", "ulohy.citat", "ulohy.zalozit", "ulohy.accept", "ulohy.start",
           "ulohy.report", "ulohy.note", "ulohy.submit", "ulohy.return", "ulohy.approve", "ulohy.cancel", "pripojenie.connect",
           "pripojenie.renew")


def most_cli(env, *args):
    r = subprocess.run([PY, os.path.join(BALIK, "most.py"), *args], capture_output=True, text=True, timeout=30, env=env, cwd=BALIK)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def pkce():
    v = secrets.token_urlsafe(48)
    return v, base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).decode().rstrip("=")


def H(n):
    """Hlavicka s adresou klienta pre branu, ktora ma tuto hlavicku nastavenu (adresy z rozsahu urceneho na dokumentaciu)."""
    return {"X-Skuska-Adresa": "203.0.113.%d" % n}


ADRESA_RE = re.compile(r"^\s*(https?://\S+/p/[A-Za-z0-9_-]{43,}/mcp)$", re.M)


# ---- adresa pripojenia <verejna>/p/<kod>/mcp ----
def pripoj(sock, uroven, identita, platnost=None, verejny=False):
    """nexus-bot pripoj -> (adresa, client_id verejneho klienta); pri odmietnuti ('', '')."""
    rc, out, err = nexus_bot(sock, "pripoj", "--uroven", uroven, "--identita", identita, *(["--platnost", str(platnost)] if platnost else []),
                             *(["--verejny-klient"] if verejny else []))
    m = ADRESA_RE.search(out)
    if rc != 0 or not m:
        return ("", "") if verejny else ""
    ADRESY.append(m.group(1))
    if verejny:
        c = re.search(r"client_id (nxc_[0-9a-f]+)", out)
        return m.group(1), c.group(1) if c else ""
    return m.group(1)


def kod_adresy(adresa):
    return adresa.rsplit("/", 2)[1]


def zb(adresa):
    """Zaklad pripojenia <verejna>/p/<kod> (pod nim su /mcp, /authorize, /token, /register)."""
    return adresa[:-len("/mcp")]


def presun(adresa, stara, nova):
    """Ta ista cesta na inej brane (ina adresa a port, ten isty stav)."""
    return nova + adresa[len(stara):]


def wk_as(adresa):
    u = urlparse(adresa)
    return "%s://%s/.well-known/oauth-authorization-server/p/%s" % (u.scheme, u.netloc, kod_adresy(adresa))


def wk_pr(adresa):
    u = urlparse(adresa)
    return "%s://%s/.well-known/oauth-protected-resource/p/%s/mcp" % (u.scheme, u.netloc, kod_adresy(adresa))


def registruj(adresa, redirect, meno, hlavicky=None):
    return httpx.post(zb(adresa) + "/register", headers=hlavicky, timeout=15,
                      json={"redirect_uris": [redirect], "client_name": meno, "grant_types": ["authorization_code", "refresh_token"],
                            "response_types": ["code"], "token_endpoint_auth_method": "none"})


def autorizuj(adresa, client_id, challenge, state, resource=None, hlavicky=None):
    par = {"response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT, "scope": "mcp",
           "code_challenge": challenge, "code_challenge_method": "S256", "state": state}
    if resource:
        par["resource"] = resource
    return httpx.get(zb(adresa) + "/authorize", params=par, headers=hlavicky, follow_redirects=False, timeout=15)


def kod_z(r):
    """Z presmerovania na navratovu adresu klienta: (kod, state, chyba). Skuska na navratovu adresu nikdy nejde."""
    kam = r.headers.get("location", "")
    q = parse_qs(urlparse(kam).query)
    na_klienta = r.status_code == 302 and kam.startswith(REDIRECT + "?")
    return (q.get("code", [""])[0] if na_klienta else ""), q.get("state", [""])[0], q.get("error", [""])[0]


def vymen(adresa, client_id, kod, verifier, hlavicky=None, resource=None):
    d = {"grant_type": "authorization_code", "code": kod, "redirect_uri": REDIRECT, "client_id": client_id, "code_verifier": verifier}
    if resource:
        d["resource"] = resource
    return httpx.post(zb(adresa) + "/token", headers=hlavicky, timeout=15, data=d)


def obnov_token(adresa, client_id, refresh, hlavicky=None, resource=None):
    d = {"grant_type": "refresh_token", "refresh_token": refresh, "client_id": client_id}
    if resource:
        d["resource"] = resource
    return httpx.post(zb(adresa) + "/token", headers=hlavicky, timeout=15, data=d)


def surove(adresa, token, nastroj="hub_agents", args=None, hlavicky=None):
    """Volanie nastroja surovou poziadavkou JSON-RPC (bez klienta MCP) - na overenie kodu HTTP."""
    h = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    h.update(hlavicky or {})
    if token:
        h["Authorization"] = "Bearer " + token
    return httpx.post(adresa, headers=h, timeout=30,
                      json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": nastroj, "arguments": args or {}}})


async def s_klientom(adresa, token, akcia):
    async with streamablehttp_client(adresa, headers={"Authorization": "Bearer " + token}) as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            return await akcia(s)


async def nastroj(s, meno, **args):
    res = await s.call_tool(meno, args)
    text = "\n".join(getattr(c, "text", "") for c in res.content or [])
    if res.isError:
        raise RuntimeError("%s: %s" % (meno, text[:300]))
    try:
        return json.loads(text)
    except ValueError:
        return text


async def skus(s, meno, **args):
    """Volanie, pri ktorom sa caka odmietnutie: vrati text chyby, inak 'neodmietnute'."""
    try:
        await nastroj(s, meno, **args)
        return "neodmietnute"
    except RuntimeError as e:
        return str(e)


def kod_pre(adresa, meno, resource=None, hlavicky=None):
    """Tok PKCE az po vydanie kodu (bez cloveka). Vrati (kod, verifier, client_id)."""
    cid = registruj(adresa, REDIRECT, meno, hlavicky).json()["client_id"]
    ver, ch = pkce()
    return kod_z(autorizuj(adresa, cid, ch, "s2", resource, hlavicky))[0], ver, cid


def ziskaj_token(adresa, meno, resource=None, hlavicky=None):
    """Cely tok PKCE na adrese pripojenia. Vrati (odpoved tokenu, client_id)."""
    kod, ver, cid = kod_pre(adresa, meno, resource, hlavicky)
    r = vymen(adresa, cid, kod, ver, hlavicky)
    return (r.json() if r.status_code == 200 else {}), cid


def znamy_klient(adresa, client_id, hlavicky=None):
    """Brana klienta na tomto pripojeni pozna = authorize mu vyda kod (pripojenie musi byt v stave nove)."""
    return bool(kod_z(autorizuj(adresa, client_id, pkce()[1], "sk", hlavicky=hlavicky))[0])


async def klient_z_kniznice(adresa):
    """Klient OAuth z kniznice mcp prejde cely tok sam (metadata zdroja a vydavatela, registracia, autorizacia, token).
    Presmerovanie na autorizaciu sa len precita (kod je v hlavicke Location); na navratovu adresu sa nejde."""
    from mcp.client.auth import OAuthClientProvider
    from mcp.shared.auth import OAuthClientMetadata

    class Sklad:
        tokeny = klient = None

        async def get_tokens(self):
            return self.tokeny

        async def set_tokens(self, t):
            self.tokeny = t

        async def get_client_info(self):
            return self.klient

        async def set_client_info(self, k):
            self.klient = k

    navrat, sklad = {}, Sklad()

    async def presmeruj(url):
        async with httpx.AsyncClient(timeout=15) as c:
            q = parse_qs(urlparse((await c.get(url, follow_redirects=False)).headers.get("location", "")).query)
        navrat["kod"], navrat["state"] = q.get("code", [""])[0], q.get("state", [None])[0]

    async def dokonci():
        return navrat["kod"], navrat["state"]

    auth = OAuthClientProvider(server_url=adresa, storage=sklad, redirect_handler=presmeruj, callback_handler=dokonci,
                               client_metadata=OAuthClientMetadata(client_name="Klient z kniznice", redirect_uris=[REDIRECT], scope="mcp"))
    async with streamablehttp_client(adresa, auth=auth) as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            naz = sorted(t.name for t in (await s.list_tools()).tools)
    return naz, (sklad.tokeny.access_token if sklad.tokeny else ""), (sklad.tokeny.refresh_token if sklad.tokeny else "")


def chyba_z(e):
    return "%s: %s" % (e.__class__.__name__, str(getattr(e, "exceptions", [e])[0])[:300])


def skusky(tmp):
    run, stavd = os.path.join(tmp, "run"), os.path.join(tmp, "stav")
    sock, token_subor = os.path.join(run, "vlastnik.sock"), os.path.join(run, "most.token")
    p_most, p_brana = volny_port(), volny_port()
    most_url, base = "http://127.0.0.1:%d" % p_most, "http://127.0.0.1:%d" % p_brana
    env_most = prostredie(NEXUS_MOST_PORT=p_most, NEXUS_MOST_SQLITE=os.path.join(tmp, "most.sqlite"), NEXUS_MOST_TOKEN_SUBOR=token_subor,
                          NEXUS_MOST_DALSIA_KONTROLA_S=600)
    env_brana = dict(NEXUS_BRANA_PORT=p_brana, NEXUS_BRANA_URL=base, NEXUS_BRANA_MOST=most_url, NEXUS_BRANA_ZLE_LIMIT=200,
                     NEXUS_BRANA_STAV=stavd, NEXUS_BRANA_VLASTNIK_SOCK=sock, NEXUS_BRANA_MOST_TOKEN_SUBOR=token_subor,
                     NEXUS_BRANA_REDIRECT=REDIRECT)
    db_brany = os.path.join(stavd, "brana.sqlite")

    def dotaz(sql, par=()):
        with sqlite3.connect(db_brany, timeout=15) as db:
            db.row_factory = sqlite3.Row
            return [dict(r) for r in db.execute(sql, par)]

    def stav_text():
        """Cely obsah uloziska brany ako text (na hladanie tajomstiev)."""
        with sqlite3.connect(db_brany, timeout=15) as db:
            return "\n".join(repr(r) for t in ("pripojenia", "klienti", "kody", "tokeny", "pouzite_rt", "audit") for r in db.execute("SELECT * FROM " + t))

    def audit(udalost=None):
        return [dict(json.loads(r["zaznam"]), _pripojenie=r["pripojenie"], _udalost=r["udalost"])
                for r in dotaz("SELECT * FROM audit" + (" WHERE udalost = ?" if udalost else "") + " ORDER BY id", (udalost,) if udalost else ())]

    most = spusti("most.py", env_most, os.path.join(tmp, "most.log"))
    if not bod("0a", "most bezi (/zdravie)", cakaj_zdravie(most_url, most)):
        return
    # urovne: L0 je nadradena L1 a L2; LX nema s nikym vazbu; za LY smie konat len cudzie uid
    ja_uid = str(os.getuid())
    vys = [most_cli(env_most, "uroven", "--meno", m, "--nadradena", n, "--projekty", p, "--uid", u)
           for m, n, p, u in (("L0", "", "projekt-l0", ja_uid), ("L1", "L0", "skusobny-projekt,prazdny-projekt", ja_uid),
                              ("L2", "L0", "projekt-l2", ja_uid), ("LX", "", "projekt-lx", ja_uid), ("LY", "", "projekt-ly", "99999"))]
    rc, out, err = most_cli(env_most, "urovne")
    tab = {u["meno"]: u for u in json.loads(out)["urovne"]} if rc == 0 else {}
    LID = {m: tab.get(m, {}).get("id") for m in ("L0", "L1", "L2", "LX", "LY")}
    # v6: bez vyslovneho povolenia sa nikto nepripoji; skusobne identity dostanu plnu rolu na svojej urovni
    rp_ = [most_cli(env_most, "rola", "--meno", "skuska-plna", "--operacie", ",".join(KATALOG))]
    zn = "bot-skuska-1,bot-skuska-2,bot-skuska-3,bot-skuska-4,bot-skuska-5,bot-skuska-9,bot-skuska-kniznica,bot-skuska-p,bot-skuska-r,bot-skuska-verejny"
    rp_ += [most_cli(env_most, "povolenie", "--identita", i, "--uroven", "L1", "--rola", "skuska-plna", "--projekty",
                     "skusobny-projekt,prazdny-projekt", "--zname-identity", zn) for i in ("bot-skuska-1", "bot-skuska-2", "bot-skuska-4", "bot-skuska-5",
                                                               "bot-skuska-9", "bot-skuska-kniznica", "bot-skuska-p", "bot-skuska-r",
                                                               "bot-skuska-verejny")]
    rp_ += [most_cli(env_most, "povolenie", "--identita", "bot-skuska-3", "--uroven", "L2", "--rola", "skuska-plna", "--projekty", "projekt-l2",
                      "--zname-identity", zn)]
    bod("0e", "most.py rola/povolenie: plna rola a vazby skusobnych identit zapisane", [x[0] for x in rp_] == [0] * len(rp_), rp_)
    bod("0d", "most.py uroven/urovne: stabilne id lvl_<hex>, nadradena podla id, projekty, uid principalov",
        [v[0] for v in vys] == [0] * 5 and all(re.fullmatch(r"lvl_[0-9a-f]{16}", x or "") for x in LID.values())
        and tab["L1"]["nadradena"] == LID["L0"] and tab["L2"]["projekty"] == ["projekt-l2"] and tab["LY"]["uid"] == [99999], out + err)
    brana = spusti("brana_boti.py", prostredie(**env_brana), os.path.join(tmp, "brana.log"))
    if not bod("0b", "brana bezi (/zdravie)", cakaj_zdravie(base, brana)):
        return
    bod("0c", "[R1] prava: riadiaci socket 0660, token mosta 0600, ulozisko brany 0600 v adresari 0700",
        stat.S_IMODE(os.stat(sock).st_mode) == 0o660 and stat.S_IMODE(os.stat(token_subor).st_mode) == 0o600
        and stat.S_IMODE(os.stat(db_brany).st_mode) == 0o600 and stat.S_IMODE(os.stat(stavd).st_mode) == 0o700,
        "%o %o %o %o" % tuple(stat.S_IMODE(os.stat(x).st_mode) for x in (sock, token_subor, db_brany, stavd)))

    # ---- a) mimo predpony pripojenia nie je nic ----
    mimo = [httpx.post(base + "/mcp", json={}, timeout=10).status_code, httpx.post(base + "/register", json={}, timeout=10).status_code,
            httpx.get(base + "/authorize", timeout=10).status_code, httpx.post(base + "/token", data={"a": "b"}, timeout=10).status_code,
            httpx.get(base + "/.well-known/oauth-authorization-server", timeout=10).status_code,
            httpx.get(base + "/.well-known/oauth-protected-resource/mcp", timeout=10).status_code,
            httpx.get(base + "/schvalenie", timeout=10).status_code, httpx.get(base + "/", timeout=10).status_code]
    bod("a0", "mimo predpony pripojenia 404 na vsetko (MCP, OAuth, metadata); /zdravie 200",
        mimo == [404] * 8 and httpx.get(base + "/zdravie", timeout=10).status_code == 200, mimo)
    cudzia = base + "/p/" + secrets.token_urlsafe(32) + "/mcp"
    kody = [surove(cudzia, "").status_code, httpx.get(wk_as(cudzia), timeout=10).status_code, httpx.get(wk_pr(cudzia), timeout=10).status_code,
            registruj(cudzia, REDIRECT, "Cudzi").status_code]
    bod("a0b", "neplatna predpona (nahodny kod) -> 404 na MCP, metadata aj registraciu", kody == [404] * 4, kody)

    # ---- c0) pripojenie zaklada manazerska uroven; o urovni rozhoduje jadro ----
    A1 = pripoj(sock, "L1", "bot-skuska-1")
    kod1 = kod_adresy(A1) if A1 else ""
    st = stav_text() if A1 else ""
    rp = dotaz("SELECT * FROM pripojenia") if A1 else []
    bod("c0", "nexus-bot pripoj: adresa <verejna>/p/<kod>/mcp, kod >= 32 bajtov, v ulozisku len sha256, stav nove, stabilne id urovne aj identity",
        A1.startswith(base + "/p/") and len(base64.urlsafe_b64decode(kod1 + "=" * (-len(kod1) % 4))) >= 32 and kod1 not in st
        and hashlib.sha256(kod1.encode()).hexdigest() in st and len(rp) == 1 and rp[0]["stav"] == "nove" and rp[0]["uroven_id"] == LID["L1"]
        and bool(re.fullmatch(r"idt_[0-9a-f]{16}", rp[0]["identita_id"] or "")) and bool(re.fullmatch(r"con_[0-9a-f]{16}", rp[0]["id"])), A1[:60])
    if not A1:
        return
    CON1 = rp[0]["id"]
    o1, o2, o3, o4 = (nexus_bot(sock, "pripoj", "--uroven", "L9", "--identita", "bot-skuska-1"),
                      nexus_bot(sock, "pripoj", "--uroven", "L2", "--identita", "bot-skuska-1"),
                      nexus_bot(sock, "pripoj", "--uroven", "L1", "--identita", "Zla_Identita"),
                      nexus_bot(sock, "pripoj", "--uroven", "LY", "--identita", "bot-skuska-y"))
    bod("c0b", "[R2] pripoj odmietnute jadrom: neznama uroven; identita inej urovne; zly tvar identity; uroven, za ktoru uid nesmie konat",
        o1[0] != 0 and "nepozná" in o1[2] and o2[0] != 0 and "iná úroveň" in o2[2] and o3[0] != 0 and o4[0] != 0 and "nesmie konať" in o4[2]
        and "/p/" not in o1[1] + o2[1] + o3[1] + o4[1], [o1, o2, o3, o4])
    pl = [socket_raw(sock, {"op": "pripoj", "uroven": "L1", "identita": "bot-skuska-p", "platnost": x}).get("chyba") for x in (True, 0, 1.5, "60", 86401)]
    bod("c0c", "[R14] platnost len cele cislo 1-86400 (true, 0, 1.5, text aj 86401 odmietnute)", pl == ["zla-platnost"] * 5, pl)

    # ---- a) metadata OAuth pod predponou, bezpecnostne hlavicky, /mcp bez tokenu ----
    r = httpx.get(wk_as(A1), timeout=15)
    meta = r.json() if r.status_code == 200 else {}
    bod("a1", "[R12] metadata OAuth pod predponou (vydavatel aj koncove body), S256; no-store, no-referrer, nosniff",
        r.status_code == 200 and meta.get("issuer") == zb(A1) and meta.get("authorization_endpoint") == zb(A1) + "/authorize"
        and meta.get("token_endpoint") == zb(A1) + "/token" and meta.get("registration_endpoint") == zb(A1) + "/register"
        and meta.get("revocation_endpoint") == zb(A1) + "/revoke" and "S256" in (meta.get("code_challenge_methods_supported") or [])
        and r.headers.get("cache-control") == "no-store" and r.headers.get("referrer-policy") == "no-referrer"
        and r.headers.get("x-content-type-options") == "nosniff", "%s %s %s" % (r.status_code, dict(r.headers), r.text[:300]))
    r = httpx.get(wk_pr(A1), timeout=15)
    pm = r.json() if r.status_code == 200 else {}
    bod("a1b", "metadata zdroja pod predponou: zdroj = adresa pripojenia, vydavatel = predpona pripojenia",
        pm.get("resource") == A1 and pm.get("authorization_servers") == [zb(A1)], "%s %s" % (r.status_code, r.text[:300]))
    r = surove(A1, "")
    bod("a2", "/mcp bez tokenu -> 401 a WWW-Authenticate (z explicitnych poli) ukazuje na metadata zdroja pod predponou",
        r.status_code == 401 and ('resource_metadata="%s"' % wk_pr(A1)) in r.headers.get("www-authenticate", "")
        and r.headers.get("www-authenticate", "").count("Bearer") == 1, "%s %s" % (r.status_code, r.headers.get("www-authenticate", "")[:200]))
    u = urlparse(A1)
    cesty = ["%s/p/%s/mcp/" % (base, kod1), "%s//p/%s/mcp" % (base, kod1), "%s/p/%s/%%6dcp" % (base, kod1), "%s/p/%s/mcp/x" % (base, kod1)]
    kody = [httpx.post(c, json={}, timeout=10).status_code for c in cesty]
    hosty = [httpx.get(wk_as(A1), headers={"Host": "zly.example"}, timeout=10).status_code,
             httpx.post(A1, json={}, headers={"Origin": "https://zly.example"}, timeout=10).status_code,
             httpx.get(wk_as(A1), headers={"Host": u.netloc}, timeout=10).status_code]
    bod("a3", "[R11] presne cesty (koncova lomka, zdvojena lomka, %%-kodovanie, pridana cast -> 404); zly Host 404, zly Origin 403",
        kody == [404] * 4 and hosty == [404, 403, 200], "%s %s" % (kody, hosty))
    r1 = httpx.post(A1, content=b"x" * (1024 * 1024 + 10), headers={"Content-Type": "application/json"}, timeout=30)
    bod("a4", "[R11] /mcp s telom nad 1 MiB -> 413 (podla Content-Length, pred aplikaciou)", r1.status_code == 413, r1.status_code)
    r3 = httpx.post(zb(A1) + "/register", content=(b"y" * 1024 for _ in range(80)), headers={"Content-Type": "application/json"}, timeout=30)
    bod("a4b", "[R11] OAuth telo 80 KiB po kuskoch bez Content-Length -> 413", r3.status_code == 413, r3.status_code)

    # ---- b) dynamicka registracia (len na adrese pripojenia) ----
    r = registruj(A1, REDIRECT, "Skusobny klient")
    cid = r.json().get("client_id") if r.status_code in (200, 201) else None
    bod("b1", "registracia klienta s povolenou navratovou adresou", bool(cid), "%s %s" % (r.status_code, r.text[:200]))
    r = registruj(A1, "https://nepovolene.example/callback", "Cudzi klient")
    bod("b2", "registracia s nepovolenou navratovou adresou odmietnuta", r.status_code == 400 and "client_id" not in r.text, "%s %s" % (r.status_code, r.text[:200]))

    # ---- c) tok PKCE bez cloveka; kod sa spotrebuje az pri uspesnej vymene ----
    ver, ch = pkce()
    state = secrets.token_urlsafe(8)
    r = autorizuj(A1, cid, ch, state, resource=A1)
    kod, stt, _ = kod_z(r)
    bod("c1", "authorize na novej adrese prejde bez cloveka: hned kod a navrat na callback klienta (state sedi)",
        bool(kod) and stt == state and "schvalenie" not in r.headers.get("location", ""), "%s %s" % (r.status_code, r.headers.get("location", "")[:80]))
    ver_z, ch_z = pkce()
    kod_z2 = kod_z(autorizuj(A1, cid, ch_z, "sz"))[0]
    r = vymen(A1, cid, kod_z2, pkce()[0])
    bod("c10", "vymena kodu s nespravnym verifierom odmietnuta", bool(kod_z2) and r.status_code == 400 and "access_token" not in r.text, "%s %s" % (r.status_code, r.text[:200]))
    nespotr = len(dotaz("SELECT 1 FROM kody WHERE hash = ?", (hashlib.sha256(kod_z2.encode()).hexdigest(),)))
    r = vymen(A1, cid, kod_z2, ver_z, resource="https://iny-server.example/mcp")
    zly_res = r.status_code
    r = vymen(A1, cid, kod_z2, ver_z, resource=A1)
    tok = r.json() if r.status_code == 200 else {}
    T1 = tok.get("access_token", "")
    bod("n5", "[R5] zla PKCE ani zly resource kod NESPOTREBUJU; potom spravny verifier a resource -> token",
        nespotr == 1 and zly_res == 400 and bool(T1) and bool(tok.get("refresh_token")), "%s %s %s %s" % (nespotr, zly_res, r.status_code, r.text[:200]))
    kody = [vymen(A1, cid, kod_z2, ver_z).status_code, vymen(A1, cid, kod, ver).status_code]
    bod("c12", "[R5] kod je jednorazovy; po spojeni neplatia ani ostatne kody pripojenia", kody == [400, 400], kody)
    if not T1:
        return
    k9, _, chyba9 = kod_z(autorizuj(A1, cid, pkce()[1], "s9"))
    r2 = registruj(A1, REDIRECT, "Neskory klient")
    rc, out, err = nexus_bot(sock, "stav")
    bod("c13", "po vymene je pripojenie spojene: dalsia autorizacia aj registracia na tej istej adrese odmietnuta; stav ukaze klienta",
        not k9 and chyba9 == "access_denied" and r2.status_code == 400 and "client_id" not in r2.text and "spojené od" in out
        and cid in out, "%s %s %s %s" % (k9[:6], chyba9, r2.status_code, out + err))

    # sucasna vymena toho isteho kodu (pretek) na novom pripojeni: prave jedna uspesna
    Ap = pripoj(sock, "L1", "bot-skuska-p")
    kp, verp, cidp = kod_pre(Ap, "Pretek")
    with ThreadPoolExecutor(6) as ex:
        kody = sorted(ex.map(lambda _: vymen(Ap, cidp, kp, verp).status_code, range(6)))
    bod("c13b", "[R1] 6 sucasnych vymen toho isteho kodu: prave jedna 200 (transakcia)", kody == [200] + [400] * 5, kody)

    # druhe pripojenie tej istej identity pod tou istou urovnou; na nom kontrola adresy servera (resource)
    A1b = pripoj(sock, "L1", "bot-skuska-1")
    cid_b = registruj(A1b, REDIRECT, "Klient druheho pripojenia").json().get("client_id", "")
    ine = [kod_z(autorizuj(A1b, cid_b, pkce()[1], "s4", resource="https://iny-server.example/mcp")),
           kod_z(autorizuj(A1b, cid_b, pkce()[1], "s5", resource=A1)), kod_z(autorizuj(A1b, cid_b, pkce()[1], "s6", resource=base + "/mcp"))]
    ver_b, ch_b = pkce()
    kod_b = kod_z(autorizuj(A1b, cid_b, ch_b, "s7", resource=A1b + "/"))[0]
    r = vymen(A1b, cid_b, kod_b, ver_b, resource=A1b)
    tok_b = r.json() if r.status_code == 200 else {}
    T1b = tok_b.get("access_token", "")
    bod("n4a", "[R4] authorize pre adresu ineho servera, ineho pripojenia aj holej brany odmietnute; pre adresu tohto pripojenia prijate",
        bool(A1b) and [(bool(k), e) for k, _s, e in ine] == [(False, "invalid_request")] * 3 and bool(T1b), "%s %s" % (ine, r.status_code))
    bod("c14", "klient zaregistrovany na jednom pripojeni na adrese ineho pripojenia neplati",
        autorizuj(A1b, cid, pkce()[1], "s8").status_code == 400 and autorizuj(A1, cid_b, pkce()[1], "s8").status_code == 400)

    A9 = pripoj(sock, "L1", "bot-skuska-9", platnost=1)
    pred = httpx.get(wk_as(A9), timeout=10).status_code if A9 else 0
    time.sleep(1.4)
    po = [httpx.get(wk_as(A9), timeout=10).status_code, surove(A9, "").status_code, registruj(A9, REDIRECT, "Neskoro").status_code] if A9 else []
    rc, out, err = nexus_bot(sock, "stav")
    bod("c15", "adresa po vyprsani platnosti bez spojenia prestane platit: pred 200, po 404; stav ukaze vyprsane",
        pred == 200 and po == [404] * 3 and "vypršané bez pripojenia" in out, "%s %s" % (pred, po))

    A_k = pripoj(sock, "L1", "bot-skuska-kniznica")
    try:
        naz_k, T_k, R_k = asyncio.run(klient_z_kniznice(A_k))
        chyba_k = ""
    except BaseException as e:   # aj ExceptionGroup z klienta
        naz_k, T_k, R_k, chyba_k = [], "", "", chyba_z(e)
    bod("c16", "klient OAuth z kniznice mcp prejde cely tok sam (metadata pod predponou, registracia, autorizacia, token) a vola nastroje",
        set(naz_k) == OCAKAVANE and bool(T_k) and surove(A_k, T_k).status_code == 200, chyba_k or naz_k)

    A_v, cid_v = pripoj(sock, "L1", "bot-skuska-verejny", verejny=True)
    ver_v, ch_v = pkce()
    k_v = kod_z(autorizuj(A_v, cid_v or "-", ch_v, "sv"))[0] if A_v else ""
    r = vymen(A_v, cid_v, k_v, ver_v) if k_v else None
    T_v = r.json().get("access_token", "") if r is not None and r.status_code == 200 else ""
    bod("c17", "[R15] vopred urceny verejny klient (--verejny-klient): bez registracie, PKCE, token funguje",
        bool(cid_v) and bool(T_v) and surove(A_v, T_v).status_code == 200, "%s %s %s" % (cid_v, bool(k_v), r.status_code if r is not None else "-"))

    # ---- d) klient MCP: nastroje, spravy, tri stavy; opravnenie z urovne; vazba na projekt a vlakno ----
    n1, n2 = secrets.token_hex(6), secrets.token_hex(6)
    text1 = "Prvá skúšobná správa vlastníka %s: koľko je 2 + 2? " % n1 + "ľščťžýáíé " * 300 + "KONIEC-" + n1
    text2 = "Druhá skúšobná správa vlastníka %s: aké je hlavné mesto Slovenska? KONIEC-%s" % (n2, n2)
    odp1, odp2 = "Odpoveď na prvú (%s): štyri." % n1, "Odpoveď na druhú (%s): Bratislava." % n2
    n3 = secrets.token_hex(6)
    d = {}

    def vloz(pre, projekt, vlakno, text):
        rc, out, err = most_cli(env_most, "vloz", "--od", "vlastnik", "--pre", pre, "--projekt", projekt, "--vlakno", vlakno, "--text", text)
        return out if rc == 0 else ""

    async def cast_d(s):
        d["nastroje"] = sorted(t.name for t in (await s.list_tools()).tools)
        d["navod"] = await nastroj(s, "brana_navod")
        d["reg"] = await nastroj(s, "bot_register", tag="skuska", name="Skúšobný bot", dispatcher=True)
        d["m1"], d["m2"] = vloz("bot-skuska-1", "skusobny-projekt", "skuska", text1), vloz("bot-skuska-1", "skusobny-projekt", "skuska", text2)
        d["m5"] = vloz("bot-skuska-1", "skusobny-projekt", "ine-vlakno", "INE-VLAKNO-" + n3)
        # sprava pre toho isteho bota v projekte, ktory patri len urovni L2 (bot bezi pod L1), a sprava pre bota urovne L2
        d["m3"], d["m4"] = vloz("bot-skuska-1", "projekt-l2", "cudzie", "CUDZIA-" + n3), vloz("bot-skuska-3", "projekt-l2", "cudzie", "PRE-L2-" + n3)
        d["inbox"] = await nastroj(s, "hub_inbox", bot="skuska")
        d["str1"] = await nastroj(s, "hub_inbox", bot="skuska", limit=2)
        d["str2"] = await nastroj(s, "hub_inbox", bot="skuska", limit=2, cursor=d["str1"].get("dalsia_strana") or "x")
        # odpovede zamerne v opacnom poradi (najprv na druhu spravu), aby sa ukazala pripadna zamena
        d["r2"] = await nastroj(s, "hub_reply", bot="skuska", message_id=d["m2"], text=odp2)
        d["r1"] = await nastroj(s, "hub_reply", bot="skuska", message_id=d["m1"][:12], text=odp1)   # skratene id msg_xxxxxxxx
        d["inbox_po"] = await nastroj(s, "hub_inbox", bot="skuska")
        # odpoved cez hub_send s reply_to: vlakno a projekt z povodnej spravy; ine vlakno alebo projekt = chyba
        d["s_ine"] = await skus(s, "hub_send", bot="skuska", to=["vlastnik"], project="skusobny-projekt", thread="skuska", text="x", reply_to=d["m5"])
        d["s_proj"] = await skus(s, "hub_send", bot="skuska", to=["vlastnik"], project="prazdny-projekt", text="x", reply_to=d["m5"])
        d["s_ok"] = await nastroj(s, "hub_send", bot="skuska", to=["vlastnik"], project="", text="Odpoveď " + n3[:3], reply_to=d["m5"])
        d["bez_vl"] = await skus(s, "hub_send", bot="skuska", to=["vlastnik"], project="skusobny-projekt", text="x")
        kluc = "idem-" + secrets.token_hex(8)
        d["i1"] = await nastroj(s, "hub_send", bot="skuska", to=["vlastnik"], project="skusobny-projekt", thread="skuska", text="IDEM", idempotency_key=kluc)
        d["i2"] = await nastroj(s, "hub_send", bot="skuska", to=["vlastnik"], project="skusobny-projekt", thread="skuska", text="IDEM", idempotency_key=kluc)
        d["i3"] = await skus(s, "hub_send", bot="skuska", to=["vlastnik"], project="skusobny-projekt", thread="skuska", text="INY", idempotency_key=kluc)
        d["vlakno"] = await nastroj(s, "hub_thread", thread="skuska", project="skusobny-projekt")
        d["projekty"] = await nastroj(s, "hub_projects")
        d["uloha"] = await nastroj(s, "task_create", bot="skuska", project="skusobny-projekt", title="Skúšobná úloha", description="Opis")
        d["ulohy"] = await nastroj(s, "tasks_list")
        d["akcia"] = await nastroj(s, "task_action", bot="skuska", task_id=d["uloha"]["uloha"], action="accept")
        d["detail"] = await nastroj(s, "task_get", task_id=d["uloha"]["uloha"])
        # odmietnutia mostom: projekt mimo urovne, neznamy adresat, projekt urovne, ktory este nikto nezalozil, projekt inej urovne
        for k, par in (("odm", dict(project="neznamy-projekt-" + n3, to=["vlastnik"])), ("odm2", dict(project="skusobny-projekt", to=["nikto-" + n3])),
                       ("odm3", dict(project="prazdny-projekt", to=["vlastnik"])), ("odm4", dict(project="projekt-l2", to=["vlastnik"]))):
            d[k] = await skus(s, "hub_send", bot="skuska", thread="t-" + n3, text="OBSAH-ODMIETNUTEJ-" + n3, **par)
        d["vl2"] = await skus(s, "hub_thread", thread="cudzie", project="projekt-l2")
        d["ack3"] = await skus(s, "hub_ack", bot="skuska", message_id=d["m3"])
        d["rep3"] = await skus(s, "hub_reply", bot="skuska", message_id=d["m3"], text="x")
        d["ack4"] = await skus(s, "hub_ack", bot="skuska", message_id=d["m4"])
        d["ul2"] = await skus(s, "task_create", bot="skuska", project="projekt-l2", title="Cudzia", description="x")

    try:
        asyncio.run(s_klientom(A1, T1, cast_d))
        chyba_d = ""
    except BaseException as e:   # aj ExceptionGroup z klienta
        chyba_d = chyba_z(e)
    naz = set(d.get("nastroje") or [])
    bod("d1", "list_tools: presne 14 ponechanych nastrojov, ziadny odstraneny ani nastroj na zakladanie pripojeni", naz == OCAKAVANE
        and not [x for x in naz if x in ODSTRANENE or x.startswith(("serena_", "agenthub_", "eko_")) or "pripoj" in x], chyba_d or sorted(naz ^ OCAKAVANE))
    bod("d2", "brana_navod (identita a uroven z tokenu) a bot_register", "bot-skuska-1" in str(d.get("navod")) and "úroveň L1" in str(d.get("navod"))
        and (d.get("reg") or {}).get("registrovany") == "bot-skuska-1:skuska", chyba_d or d.get("reg"))
    spr = {m["id"]: m for m in (d.get("inbox") or {}).get("spravy", [])}
    bod("d4", "hub_inbox vrati tri spravy urovne s celym textom (sprava v projekte L2 nie)", len(spr) == 3 and spr.get(d.get("m1"), {}).get("text") == text1
        and spr.get(d.get("m2"), {}).get("text") == text2 and spr[d["m1"]].get("od") == "vlastnik", chyba_d or {k: len(v.get("text") or "") for k, v in spr.items()})
    s1, s2 = d.get("str1") or {}, d.get("str2") or {}
    bod("d5", "[R10] hub_inbox strankuje (limit 2: dve spravy a dalsia_strana, potom zvysna jedna bez dalsej strany); dalsia_kontrola_s 600",
        s1.get("pocet") == 2 and bool(s1.get("dalsia_strana")) and s2.get("pocet") == 1 and not s2.get("dalsia_strana")
        and {m["id"] for m in s1.get("spravy", []) + s2.get("spravy", [])} == set(spr) and (d.get("inbox") or {}).get("dalsia_kontrola_s") == 600,
        chyba_d or [s1, s2])
    bod("d6", "hub_reply na kazdu (aj so skratenym id) spravu aj potvrdi (bez hub_ack)", bool((d.get("r1") or {}).get("odoslane"))
        and bool((d.get("r2") or {}).get("odoslane")) and (d.get("r1") or {}).get("povodna") == d.get("m1")
        and (d.get("r1") or {}).get("ack_povodnej") is True and (d.get("r2") or {}).get("ack_povodnej") is True, chyba_d or [d.get("r1"), d.get("r2")])
    st = {}
    for i in ("m1", "m2"):
        rc, out, err = most_cli(env_most, "stav-spravy", d.get(i) or "-")
        st[i] = (json.loads(out)["dorucenia"] or [{}])[0] if rc == 0 else {}
    bod("d7", "stav-spravy: tri stavy vyplnene pri oboch spravach", all(st[i].get(k) for i in st for k in ("prevzate", "odpovedane", "potvrdene")), st)
    bod("d8", "odpoved priradena k SPRAVNEJ vstupnej sprave (nie zamenene)",
        odp1 in (st["m1"].get("odpoved_text") or "") and odp2 in (st["m2"].get("odpoved_text") or "")
        and odp2 not in (st["m1"].get("odpoved_text") or "") and odp1 not in (st["m2"].get("odpoved_text") or "")
        and st["m1"].get("odpoved_id") == (d.get("r1") or {}).get("odoslane") and st["m2"].get("odpoved_id") == (d.get("r2") or {}).get("odoslane"), st)
    so = d.get("s_ok") or {}
    rc, out, err = most_cli(env_most, "stav-spravy", so.get("odoslane") or "-")
    s_ok = json.loads(out)["sprava"] if rc == 0 else {}
    bod("n8", "[R8] reply_to: ine vlakno -> ine_vlakno, iny projekt -> iny_projekt; bez vlakna a reply_to chyba vlakno; "
        "s reply_to sa vlakno a projekt vezmu z povodnej spravy",
        "Vlákno nesedí" in str(d.get("s_ine")) and "Projekt nesedí" in str(d.get("s_proj")) and "Chýba vlákno" in str(d.get("bez_vl"))
        and s_ok.get("threadId") == "ine-vlakno" and s_ok.get("projectId") == "skusobny-projekt" and so.get("ack_povodnej") is True,
        chyba_d or [d.get("s_ine"), d.get("s_proj"), d.get("bez_vl"), so, s_ok])
    bod("n9", "[R9] idempotency_key: opakovanie vrati to iste id (opakovane), iny obsah s tym istym klucom odmietnuty (409)",
        bool((d.get("i1") or {}).get("odoslane")) and (d.get("i1") or {}).get("odoslane") == (d.get("i2") or {}).get("odoslane")
        and (d.get("i2") or {}).get("opakovane") is True and "konflikt_idempotencie" in str(d.get("i3")), chyba_d or [d.get("i1"), d.get("i2"), d.get("i3")])
    bod("d9", "po odpovediach je inbox bez m1 a m2; vlakno skuska ma 2 spravy, 2 odpovede a 1 idempotentny zapis",
        {m["id"] for m in (d.get("inbox_po") or {}).get("spravy", [])} == {d.get("m5")} and len((d.get("vlakno") or {}).get("spravy", [])) == 5,
        chyba_d or [d.get("inbox_po"), len((d.get("vlakno") or {}).get("spravy", []))])
    bod("d10", "projekty z mosta a ulohy (create, list, accept, task_get podla id)", [p["id"] for p in (d.get("projekty") or {}).get("projekty", [])] == ["skusobny-projekt"]
        and (d.get("ulohy") or {}).get("neprevzate") == 1 and (d.get("akcia") or {}).get("stav") == "accepted"
        and (d.get("detail") or {}).get("status") == "accepted", chyba_d or [d.get("projekty"), d.get("akcia"), d.get("detail")])

    odm = [z for z in audit("nastroj") if z.get("nastroj") == "hub_send" and z.get("ok") is False and z.get("kod") in
           ("mimo_urovne", "neznamy_adresat", "neznamy_projekt")]
    bod("n6", "[6] most odmietol zapis: bot dostane kratky kod dovodu, v audite je ten isty kod bez argumentov a bez textu spravy",
        "mimo_urovne" in str(d.get("odm")) and "neznamy_adresat" in str(d.get("odm2")) and "neznamy_projekt" in str(d.get("odm3"))
        and [z.get("kod") for z in odm] == ["mimo_urovne", "neznamy_adresat", "neznamy_projekt", "mimo_urovne"]
        and all("args" not in z for z in odm) and n3 not in stav_text() and n3 not in str(d.get("odm")), chyba_d or [d.get("odm"), d.get("odm2"), d.get("odm3"), odm])
    nen = [z for z in audit("nastroj") if z.get("kod") == "nenajdene"]
    bod("u1", "[R8] bot L1 nevidi projekt urovne L2: sprava nie je v inboxe ani projekt v zozname; citanie vlakna, ACK, odpoved a ACK cudzej spravy "
        "-> nenajdene (dovod len v audite); zapis spravy aj ulohy -> mimo_urovne",
        bool(d.get("m3")) and d.get("m3") not in spr and "projekt-l2" not in str(d.get("projekty")) and "projekt-l2" not in str(d.get("inbox"))
        and all("Nenájdené" in str(d.get(k)) for k in ("vl2", "ack3", "rep3", "ack4")) and all("mimo_urovne" in str(d.get(k)) for k in ("odm4", "ul2"))
        and any(z.get("nastroj") == "hub_thread" and z.get("dovod") == "mimo_urovne" for z in nen)
        and all("mimo_urovne" not in str(d.get(k)) for k in ("vl2", "ack3", "rep3", "ack4")),
        chyba_d or [d.get(k) for k in ("odm4", "vl2", "ack3", "rep3", "ack4", "ul2")])

    A3 = pripoj(sock, "L2", "bot-skuska-3")
    T3 = ziskaj_token(A3, "Klient urovne L2")[0].get("access_token", "") if A3 else ""
    d3 = {}

    async def cast_l2(s):
        d3["navod"] = await nastroj(s, "brana_navod")
        d3["inbox"] = await nastroj(s, "hub_inbox")
        d3["projekty"] = await nastroj(s, "hub_projects")
        d3["cudzie"] = await skus(s, "hub_thread", thread="skuska", project="skusobny-projekt")
        d3["cudzia_uloha"] = await skus(s, "task_get", task_id=d["uloha"]["uloha"] if d.get("uloha") else "task_0")

    try:
        asyncio.run(s_klientom(A3, T3, cast_l2))
        chyba_3 = ""
    except BaseException as e:
        chyba_3 = chyba_z(e)
    bod("u2", "bot L2 vidi svoj projekt a spravu v nom; vlakno a uloha urovne L1 su pre neho nenajdene",
        "úroveň L2" in str(d3.get("navod")) and [m.get("id") for m in (d3.get("inbox") or {}).get("spravy", [])] == [d.get("m4")]
        and [p["id"] for p in (d3.get("projekty") or {}).get("projekty", [])] == ["projekt-l2"] and "Nenájdené" in str(d3.get("cudzie"))
        and "Nenájdené" in str(d3.get("cudzia_uloha")), chyba_3 or [d3.get("inbox"), d3.get("projekty"), d3.get("cudzie"), d3.get("cudzia_uloha")])

    # ---- e) dve pripojenia sucasne, odvolanie a obnova urovnou ----
    A2 = pripoj(sock, "L1", "bot-skuska-2")
    tok2, cid2 = ziskaj_token(A2, "Druhy klient", resource=A2)
    T2 = tok2.get("access_token", "")
    with ThreadPoolExecutor(6) as ex:
        kody = list(ex.map(lambda x: surove(*x).status_code, [(A1, T1), (A1b, T1b), (A2, T2)] * 3))
    bod("u3", "viac pripojeni jednej urovne funguje subezne (dvaja boti L1 aj dve pripojenia tej istej identity)", bool(T2) and kody == [200] * 9, kody)
    kody = [surove(A2, T1).status_code, surove(A1, T2).status_code, surove(A1b, T1).status_code]
    bod("n4d", "[R4] token plati len na adrese svojho pripojenia (na adrese ineho pripojenia 401)", kody == [401] * 3, kody)

    CON2 = (dotaz("SELECT id FROM pripojenia WHERE kod_hash = ?", (hashlib.sha256(kod_adresy(A2).encode()).hexdigest(),)) or [{}])[0].get("id")
    pred = surove(A2, T2)
    c1, c2 = nexus_bot(sock, "odvolaj", "--uroven", "L2", "bot-skuska-2"), nexus_bot(sock, "odvolaj", "--uroven", "LX", "bot-skuska-2")
    c3 = nexus_bot(sock, "odvolaj", "--uroven", "LY", "bot-skuska-2")
    stale = surove(A2, T2).status_code
    bod("e1a", "[R2] odvolanie cudzou urovnou (L2, LX) aj urovnou, za ktoru uid nesmie konat (LY), odmietnute jadrom; pripojenie funguje dalej",
        c1[0] != 0 and "Odmietnuté" in c1[2] and c2[0] != 0 and c3[0] != 0 and "nesmie konať" in c3[2] and stale == 200, "%s %s %s %s" % (c1, c2, c3, stale))
    rc, out, err = nexus_bot(sock, "odvolaj", "--uroven", "L0", "bot-skuska-2")
    po, ine = surove(A2, T2), surove(A1, T1)
    bod("e1", "[R3] odvolanie nadradenou urovnou (L0) prijate a oznamene jadru: pred 200, po odvolani adresa neplati (404); ina identita 200",
        bool(T2) and pred.status_code == 200 and '"isError":true' not in pred.text.replace(" ", "") and rc == 0 and "Upozornenie" not in err
        and po.status_code == 404 and ine.status_code == 200, "%s %s %s %s %s" % (pred.status_code, rc, po.status_code, ine.status_code, out + err))
    cak = dotaz("SELECT COUNT(*) AS n FROM cakajuce_odvolania")[0]["n"]
    with sqlite3.connect(os.path.join(tmp, "most.sqlite"), timeout=15) as m:
        jadro_gen = m.execute("SELECT generacia FROM odvolania WHERE pripojenie = ?", (CON2,)).fetchone()
    od = [z for z in audit("odvolanie-jadru") if z.get("_pripojenie") == CON2]
    bod("e1c", "[N1] potvrdene odvolanie: front cakajucich odvolani prazdny, jadro ma odvolanu generaciu, audit oznamenia ok",
        cak == 0 and jadro_gen is not None and [z.get("ok") for z in od] == [True], [cak, jadro_gen, od])
    kody = [obnov_token(A2, cid2, tok2.get("refresh_token", "")).status_code, autorizuj(A2, cid2, pkce()[1], "s3").status_code,
            registruj(A2, REDIRECT, "Treti klient").status_code]
    bod("e2", "odvolane pripojenie: obnovovaci token, nova autorizacia ani registracia neprejdu (404)", kody == [404] * 3, kody)
    rc, out, err = nexus_bot(sock, "stav")
    rc2, out2, err2 = nexus_bot(sock, "stav", "--uroven", "L2")
    bod("e3", "nexus-bot stav: pripojenia s identitou, urovnou, stavom, generaciou a poslednym volanim; filter podla urovne (podriadene)",
        rc == 0 and base in out and "bot-skuska-1 · úroveň L1 · spojené od" in out and "hub_agents" in out and "ODVOLANÉ úrovňou L0" in out
        and "generácia 2" in out and re.search(r"posledné volanie: 20\d\d-\d\d-\d\dT\S+ hub_agents", out) is not None and rc2 == 0 and "bot-skuska-3" in out2 and "bot-skuska-1" not in out2
        and not [a for a in ADRESY if kod_adresy(a) in out], out + err)
    rc, out, err = nexus_bot(sock, "texty", "--adresa", A1, "--identita", "bot-skuska-1")
    rc2, out2, err2 = nexus_bot(sock, "texty", "--adresa", base + "/mcp", "--identita", "bot-skuska-1")
    casti = out.split("=====")
    bod("e4", "[R15] nexus-bot texty: tri texty; adresa len v texte 1 (nie v trvalych pokynoch); bez adresy pripojenia odmietne",
        rc == 0 and out.count("=====") == 6 and A1 in out and out.count(A1) == 1 and "hub_inbox" in out and rc2 != 0
        and len(casti) == 7 and A1 in casti[2] and A1 not in casti[4], out[:300] + err)

    # most priamo: autorita hlaviciek bota a register odvolani
    mt = open(token_subor, encoding="utf-8").read().strip()
    rmost = json.loads(most_cli(env_most, "urovne")[1])
    IDT = {i["meno"]: i["id"] for i in rmost["identity"]}
    h = {"X-Nexus-Most-Token": mt, "X-Nexus-Identity": "bot-skuska-1", "X-Nexus-Identity-Id": IDT.get("bot-skuska-1", ""), "X-Nexus-Uroven": "L1",
         "X-Nexus-Uroven-Id": LID["L1"], "X-Nexus-Pripojenie": CON1, "X-Nexus-Generacia": "1"}

    def bez(*k):
        return {a: b for a, b in h.items() if a not in k}
    kody = [httpx.get(most_url + "/api/state", headers=dict(h, **{"X-Nexus-Most-Token": "zly-" + secrets.token_urlsafe(16)}), timeout=10).status_code,
            httpx.get(most_url + "/api/state", headers=bez("X-Nexus-Most-Token"), timeout=10).status_code,
            httpx.get(most_url + "/api/state", headers=bez("X-Nexus-Identity-Id"), timeout=10).status_code,
            httpx.get(most_url + "/api/state", headers=dict(h, **{"X-Nexus-Uroven": "L2"}), timeout=10).status_code,
            httpx.get(most_url + "/api/state", headers=dict(h, **{"X-Nexus-Uroven-Id": LID["L2"], "X-Nexus-Uroven": "L2"}), timeout=10).status_code,
            httpx.get(most_url + "/api/state", headers=dict(h, **{"X-Nexus-Identity": "bot-skuska-3", "X-Nexus-Identity-Id": IDT.get("bot-skuska-3", "")}), timeout=10).status_code,
            httpx.get(most_url + "/api/state", headers=bez("X-Nexus-Pripojenie"), timeout=10).status_code,
            httpx.get(most_url + "/api/agents/bot-skuska-2/inbox", headers=h, timeout=10).status_code,
            httpx.post(most_url + "/api/messages", headers=h, timeout=10, json={"agentId": "vlastnik", "to": ["bot-skuska-2"], "text": "podvrh", "threadId": "t"}).status_code,
            httpx.get(most_url + "/api/state", headers=h, timeout=10).status_code,
            httpx.get(most_url + "/api/state", headers=dict(h, **{"X-Nexus-Identity": "bot-skuska-2", "X-Nexus-Identity-Id": IDT.get("bot-skuska-2", ""),
                                                                    "X-Nexus-Pripojenie": CON2 or "con_0", "X-Nexus-Generacia": "1"}), timeout=10).status_code,
            httpx.post(most_url + "/api/messages", headers=h, timeout=10, content=b"{" + b" " * (1024 * 1024 + 5) + b"}").status_code]
    az = [httpx.post(most_url + "/api/levels/authorize", json={"principal": {"uid": int(ja_uid)}, "operation": "list", "level": "L1"}, timeout=10).status_code,
          httpx.post(most_url + "/api/levels/authorize", headers={"X-Nexus-Most-Token": mt}, timeout=10,
                     json={"principal": {"uid": 4242}, "operation": "list", "level": "L1"}).json().get("allowed"),
          httpx.post(most_url + "/api/levels/authorize", headers={"X-Nexus-Most-Token": mt}, timeout=10,
                     json={"principal": {"uid": int(ja_uid)}, "operation": "list", "level": "L0"}).json().get("visible_level_ids")]
    bod("e5", "[R2][R3] most: zly/bez tokenu 401; chybajuce id identity, cudzia uroven, identita inej urovne, bez pripojenia 403; cudzi inbox 404; "
        "cudzie agentId 403; spravne 200; odvolane pripojenie (generacia 1) 403; telo nad 1 MiB 413; authorize bez tokenu 401, cudzie uid zamietnute, "
        "L0 vidi L0, L1, L2",
        kody == [401, 401, 403, 403, 403, 403, 403, 404, 403, 200, 403, 413] and az[0] == 401 and az[1] is False
        and sorted(az[2] or []) == sorted([LID["L0"], LID["L1"], LID["L2"]]), "%s %s" % (kody, az))

    c1 = nexus_bot(sock, "obnov", "--uroven", "LX", "bot-skuska-2")
    nic = surove(A2, T2).status_code
    rc, out, err = nexus_bot(sock, "obnov", "--uroven", "L1", "bot-skuska-2")
    m = ADRESA_RE.search(out)
    A2n = m.group(1) if m else ""
    if A2n:
        ADRESY.append(A2n)
    stary = [surove(A2, T2).status_code, httpx.get(wk_as(A2), timeout=10).status_code]
    tok2b, cid2b = ziskaj_token(A2n, "Stvrty klient") if A2n else ({}, "")
    T2b = tok2b.get("access_token", "")
    kody = [surove(A2n, T2b).status_code, surove(A2n, T2).status_code] if A2n else []
    rn = dotaz("SELECT * FROM pripojenia WHERE nahrada_za = ?", (CON2,)) if CON2 else []
    bod("e8", "[R3] obnova cudzou urovnou odmietnuta; zakladajucou prijata: NOVA adresa, stara ostava 404; novy riadok s generaciou 3 a nahrada_za; "
        "stary token na novej adrese 401",
        c1[0] != 0 and nic == 404 and rc == 0 and bool(A2n) and A2n != A2 and stary == [404, 404] and bool(T2b) and kody == [200, 401]
        and len(rn) == 1 and rn[0]["generacia"] == 3 and "nahrádza" in out, "%s %s %s %s %s %s" % (c1[0], nic, rc, stary, kody, rn))

    # druha brana nad tym istym stavom (ta ista verejna adresa): zoznam povolenych identit bez nasich, riadiace UID len cudzie, nizky limit
    zastav(brana)
    p_b2 = volny_port()
    adr2 = "http://127.0.0.1:%d" % p_b2
    cudzie_uid = 0 if os.getuid() != 0 else None
    env2 = dict(env_brana, NEXUS_BRANA_PORT=p_b2, NEXUS_BRANA_IDENTITY="bot-iny", NEXUS_BRANA_LIMIT=5, NEXUS_BRANA_HOSTY="127.0.0.1:%d" % p_b2)
    if cudzie_uid is not None:
        env2["NEXUS_BRANA_VLASTNIK_UID"] = cudzie_uid
    brana2 = spusti("brana_boti.py", prostredie(**env2), os.path.join(tmp, "brana2.log"))
    if not bod("e6a", "druha brana bezi (zoznam povolenych identit bez nasich)", cakaj_zdravie(adr2, brana2)):
        return
    r = surove(presun(A1, base, adr2), T1)
    bod("e6", "token identity, ktora nie je v zozname NEXUS_BRANA_IDENTITY -> 401", r.status_code == 401, r.status_code)
    if cudzie_uid is None:
        bod("e7", "riadiaci socket odmietne nepovolene UID (bezi ako root, neda sa vyskusat)", None)
    else:
        rc, out, err = nexus_bot(sock, "stav")
        rc2, out2, err2 = nexus_bot(sock, "pripoj", "--uroven", "L1", "--identita", "bot-iny")
        bod("e7", "riadiaci socket odmietne nepovolene UID (SO_PEERCRED): stav ani pripoj", rc != 0 and "nepovažuje za oprávnený" in err
            and rc2 != 0 and "/p/" not in out + out2, "%s %s %s" % (rc, rc2, out + err))

    # ---- f) limit poziadaviek ----
    meta2 = presun(wk_as(A1), base, adr2)
    kody = [httpx.get(meta2, timeout=10).status_code for _ in range(8)]
    bod("f1", "Straz: po prekroceni limitu (5/min na pripojenie+adresu; jednu poziadavku minul e6) -> 429", kody == [200] * 4 + [429] * 4, kody)
    bod("f2", "/zdravie je mimo limitu", httpx.get(adr2 + "/zdravie", timeout=10).status_code == 200)
    r = httpx.get(meta2, headers={"X-Forwarded-For": "203.0.113.200", "X-Skuska-Adresa": "203.0.113.201"}, timeout=10)
    bod("f3", "[3] bez nastavenej hlavicky a doveryhodnej proxy sa adresa klienta z hlavicky neberie (limit sa nou neda obist)", r.status_code == 429, r.status_code)
    zastav(brana2)

    # ---- tretia brana nad tym istym stavom: ta ista verejna adresa, doveryhodna proxy 127.0.0.1 s hlavickou adresy klienta ----
    p_b3 = volny_port()
    adr3 = "http://127.0.0.1:%d" % p_b3
    env3 = dict(env_brana, NEXUS_BRANA_PORT=p_b3, NEXUS_BRANA_ADRESA_HLAVICKA="X-Skuska-Adresa", NEXUS_BRANA_PROXY="127.0.0.1",
                NEXUS_BRANA_LIMIT=8, NEXUS_BRANA_ZLE_LIMIT=5, NEXUS_BRANA_ZLE_PRIPOJENIE=14, NEXUS_BRANA_MAX_KLIENTOV=8,
                NEXUS_BRANA_HOSTY="127.0.0.1:%d" % p_b3)
    brana3 = spusti("brana_boti.py", prostredie(**env3), os.path.join(tmp, "brana3.log"))
    if not bod("h0", "tretia brana bezi (ta ista verejna adresa)", cakaj_zdravie(adr3, brana3)):
        return
    P = lambda a: presun(a, base, adr3)
    meta_url = P(wk_as(A1))
    r = surove(P(A1), T1, hlavicky=H(1))
    bod("n4b", "[R4] token vydany pre tuto adresu servera plati (kontrola k n4c)", r.status_code == 200, r.status_code)

    # [1] registracia klientov: len na adrese pripojenia, strop 8 klientov na pripojenie (pri strope odmietnutie)
    A4 = pripoj(sock, "L1", "bot-skuska-4")
    kody, zap = [], []
    for i in range(12):
        r = registruj(P(A4), REDIRECT, "Zaplava %d" % i, hlavicky=H(10 + i))
        kody.append(r.status_code)
        zap.append(r.json().get("client_id") if r.status_code == 201 else "")
    znami = [znamy_klient(P(A4), zap[0] or "-", H(100)), znamy_klient(P(A4), zap[7] or "-", H(101)), znamy_klient(P(A4), cid, H(102))]
    mimo = httpx.post(adr3 + "/register", headers=H(103), timeout=10, json={"redirect_uris": [REDIRECT], "client_name": "Anonym"}).status_code
    bod("n1a", "[R1] 12 registracii pri strope 8: prvych 8 prejde, dalsie odmietnute (nikto nevypadne); klient ineho pripojenia tu neplati; "
        "registracia mimo adresy pripojenia 404", bool(A4) and kody == [201] * 8 + [400] * 4 and znami == [True, True, False] and mimo == 404,
        "%s %s %s" % (kody, znami, mimo))
    ver4, ch4 = pkce()
    k4 = kod_z(autorizuj(P(A4), zap[7] or "-", ch4, "s7", hlavicky=H(104)))[0]
    r = vymen(P(A4), zap[7] or "-", k4, ver4, hlavicky=H(105))
    T4 = r.json().get("access_token", "") if r.status_code == 200 else ""
    po = [autorizuj(P(A4), zap[6] or "-", pkce()[1], "s8", hlavicky=H(106)).status_code, registruj(P(A4), REDIRECT, "Po spojeni", hlavicky=H(107)).status_code,
          surove(P(A4), T4, hlavicky=H(108)).status_code]
    kl = {x["client_id"] for x in dotaz("SELECT client_id FROM klienti")}
    bod("n1b", "[R1] po spojeni ostava len klient s tokenom: ostatni klienti pripojenia zo stavu zmizli a neplatia, nova registracia odmietnuta",
        bool(T4) and po == [400, 400, 200] and zap[7] in kl and zap[6] not in kl and zap[0] not in kl, "%s %s" % (r.status_code, po))

    # [3] limit poziadaviek (8 za minutu): pred overenim tokenu na pripojenie + adresu klienta, po overeni na identitu
    kody = [httpx.get(meta_url, headers=H(200), timeout=10).status_code for _ in range(9)]
    ine = [httpx.get(meta_url, headers=H(201), timeout=10).status_code, surove(P(A1), T1, hlavicky=H(200)).status_code,
           httpx.get(P(wk_as(A1b)), headers=H(200), timeout=10).status_code]
    bod("n3a", "[R13] limit na pripojenie+adresu: 9. poziadavka 429; ina adresa, platny token z tej istej adresy aj ine pripojenie z nej 200",
        kody == [200] * 8 + [429] and ine == [200, 200, 200], "%s %s" % (kody, ine))
    kody = [surove(P(A2n), T2b, hlavicky=H(210 + i)).status_code for i in range(9)]
    ina = surove(P(A1), T1, hlavicky=H(220)).status_code
    bod("n3b", "[R13] limit na identitu: 9. volanie identity 429 aj z novej adresy; ina identita 200", kody == [200] * 8 + [429] and ina == 200, "%s %s" % (kody, ina))

    # [2] neuspesne prihlasenia (5 na povodcu za 10 min, 14 na pripojenie); ine pripojenie neovplyvnene
    zly = "zly-" + secrets.token_urlsafe(24)
    kody = [surove(P(A1), zly, hlavicky=H(230)).status_code for _ in range(6)]
    ine = [surove(P(A1), zly, hlavicky=H(231)).status_code, surove(P(A1), T1, hlavicky=H(230)).status_code,
           httpx.get(meta_url, headers=H(230), timeout=10).status_code]
    bod("n2a", "[2] neuspechy na povodcu: adresa po 5 neuspechoch 429; ina adresa 401, platny token z blokovanej adresy 200, metadata 200",
        kody == [401] * 5 + [429] and ine == [401, 200, 200], "%s %s" % (kody, ine))
    zly_kod = lambda: "zly-" + secrets.token_urlsafe(16)
    kody = [vymen(P(A1), cid, zly_kod(), pkce()[0], hlavicky=H(240)).status_code for _ in range(6)]
    ine = [vymen(P(A2n), cid2b, zly_kod(), pkce()[0], hlavicky=H(240)).status_code, vymen(P(A1), cid, zly_kod(), pkce()[0], hlavicky=H(241)).status_code]
    bod("n2b", "[2] pri znamom klientovi adresa + client_id: klient po 5 neuspechoch 429; ine pripojenie z tej adresy a ten isty z inej adresy 400",
        kody == [400] * 5 + [429] and ine == [400, 400], "%s %s" % (kody, ine))
    dalsie = []
    for i in range(20):
        dalsie.append(surove(P(A1), zly, hlavicky=H(150 + i)).status_code)
        if dalsie[-1] == 429:
            break
    po = [surove(P(A1), zly, hlavicky=H(180)).status_code, surove(P(A1b), zly, hlavicky=H(181)).status_code, surove(P(A1), T1, hlavicky=H(182)).status_code]
    r = obnov_token(P(A1), cid, tok.get("refresh_token", ""), hlavicky=H(183))
    tok1b = r.json() if r.status_code == 200 else {}
    bod("n2c", "[R13] poistka pripojenia (14 neuspechov): neprihlaseni na TOMTO pripojeni 429, ine pripojenie 401; platny pristupovy aj obnovovaci token prejdu",
        dalsie[-1] == 429 and 1 < len(dalsie) < 20 and po == [429, 401, 200] and bool(tok1b.get("access_token")), "%s %s %s" % (dalsie, po, r.status_code))
    # opakovane pouzitie spotrebovaneho obnovovacieho tokenu zneplatni celu seriu (nove pripojenie s vlastnou identitou: limity
    # identit bot-skuska-1 a bot-skuska-2 su po n3 vycerpane)
    Ar = pripoj(sock, "L1", "bot-skuska-r")
    tok_b, _ = ziskaj_token(P(Ar), "Rotacia", hlavicky=H(190)) if Ar else ({}, "")
    cid_r = (dotaz("SELECT client_id FROM klienti WHERE pripojenie = (SELECT id FROM pripojenia WHERE kod_hash = ?)",
                   (hashlib.sha256(kod_adresy(Ar).encode()).hexdigest(),)) or [{}])[0].get("client_id", "") if Ar else ""
    r = obnov_token(P(Ar), cid_r, tok_b.get("refresh_token", ""), hlavicky=H(184))
    tok_b2 = r.json() if r.status_code == 200 else {}
    re1 = obnov_token(P(Ar), cid_r, tok_b.get("refresh_token", ""), hlavicky=H(185))
    po = [surove(P(Ar), tok_b2.get("access_token", ""), hlavicky=H(186)).status_code, surove(P(Ar), tok_b.get("access_token", ""), hlavicky=H(187)).status_code,
          obnov_token(P(Ar), cid_r, tok_b2.get("refresh_token", ""), hlavicky=H(188)).status_code, surove(P(A4), T4, hlavicky=H(189)).status_code]
    bod("n7", "[R7] rotacia obnovovacieho tokenu; opakovany stary: 400 a cela seria zneplatnena (novy aj povodny pristupovy, novy obnovovaci); "
        "ine pripojenie 200", bool(tok_b2.get("access_token")) and re1.status_code == 400 and po == [401, 401, 400, 200]
        and any(z.get("kod") == "opakovany_obnovovaci_token" for z in audit("oauth-obnova")), "%s %s %s" % (r.status_code, re1.status_code, po))
    zastav(brana3)

    # ---- stvrta brana nad tym istym stavom: INA verejna adresa; jadro nedostupne (fail-closed) ----
    p_b4 = volny_port()
    base4 = "http://127.0.0.1:%d" % p_b4
    brana4 = spusti("brana_boti.py", prostredie(**dict(env_brana, NEXUS_BRANA_PORT=p_b4, NEXUS_BRANA_URL=base4, NEXUS_BRANA_MOST="http://127.0.0.1:%d" % volny_port())),
                    os.path.join(tmp, "brana4.log"))
    if not bod("h1", "stvrta brana bezi (ina verejna adresa, ten isty stav, jadro nedostupne)", cakaj_zdravie(base4, brana4)):
        return
    A1_4 = presun(A1, base, base4)
    kody = [httpx.get(wk_as(A1_4), timeout=10).status_code, surove(A1_4, T1).status_code,
            obnov_token(A1_4, cid, tok1b.get("refresh_token", "")).status_code]
    bod("n4c", "[R4] token vydany pre inu adresu servera neprejde ani na platnej predpone: pristupovy 401, obnovovaci 400", kody == [200, 401, 400], kody)
    rc, out, err = nexus_bot(sock, "pripoj", "--uroven", "L1", "--identita", "bot-skuska-5")
    rc2, out2, err2 = nexus_bot(sock, "stav")
    bod("n2", "[R2] jadro nedostupne: pripoj aj stav odmietnute (fail-closed), ziadna adresa", rc != 0 and rc2 != 0 and "/p/" not in out + out2
        and "most neodpovedá" in err, "%s %s %s" % (rc, rc2, err + err2))
    zastav(brana4)

    # ---- g) ziadne tokeny ani kody adries v ulozenom stave, audite ani logoch ----
    tajne = [("pristupovy", T1), ("obnovovaci", tok.get("refresh_token", "")), ("pristupovy2", T2), ("most", mt), ("kod", kod), ("kod-z2", kod_z2),
             ("pristupovy2b", T2b), ("pristupovy1b", tok1b.get("access_token", "")), ("obnovovaci1b", tok1b.get("refresh_token", "")),
             ("pristupovy-1b", T1b), ("obnovovaci-1b", tok_b.get("refresh_token", "")), ("pristupovy-r", tok_b.get("access_token", "")), ("pristupovy-1b2", tok_b2.get("access_token", "")),
             ("pristupovy3", T3), ("pristupovy4", T4), ("kniznica", T_k), ("kniznica-obnovovaci", R_k), ("verejny", T_v)]
    tajne += [("kod adresy %d" % i, kod_adresy(a)) for i, a in enumerate(ADRESY)]
    najdene = []
    for koren, _, subory in os.walk(tmp):
        for s in subory:
            c = os.path.join(koren, s)
            if c == token_subor or os.path.islink(c) or not os.path.isfile(c):
                continue
            b = open(c, "rb").read()
            najdene += ["%s v %s" % (meno, s) for meno, hodnota in tajne if hodnota and hodnota.encode() in b]
    bod("g1", "tokeny, kody, kody adries pripojeni ani token mosta nie su v ulozisku (aj WAL), audite ani logoch (len sha256)",
        not najdene and len(ADRESY) == 11 and all(ADRESY), najdene or len(ADRESY))
    zaznamy = audit()
    odv = [z for z in audit("riadenie") if z.get("operacia") == "odvolaj" and z.get("identita_ziadana") == "bot-skuska-2"]
    bod("g2", "[R6] audit: nastroje s identitou, urovnou (stabilne id), pripojenim a generaciou; riadenie s overenym subjektom (uid), "
        "kto zalozil, odvolal a obnovil; odmietnutia jadrom",
        any(z.get("nastroj") == "hub_reply" and z.get("identita") == "bot-skuska-1" and z.get("uroven_id") == LID["L1"] and z.get("_pripojenie") == CON1
            and z.get("generacia") == 1 and z.get("op") for z in zaznamy)
        and any(z.get("operacia") == "pripoj" and z.get("ok") and z.get("uroven_id") == LID["L2"] and (z.get("subjekt") or {}).get("uid") == int(ja_uid)
                for z in zaznamy)
        and [(z.get("ok"), z.get("uroven_ziadana"), z.get("kod")) for z in odv if not z.get("ok")]
        == [(False, "L2", "cudzia-uroven"), (False, "LX", "cudzia-uroven"), (False, "LY", "nepovolena-uroven")]
        and any(z.get("ok") and z.get("uroven_id") == LID["L0"] and z.get("zalozila_uroven_id") == LID["L1"] for z in odv)
        and any(z.get("operacia") == "obnov" and z.get("ok") and z.get("nahrada_za") == CON2 for z in zaznamy)
        and any(z.get("udalost") == "oauth-token" and z.get("ok") for z in zaznamy)
        and any(z.get("nastroj") == "hub_inbox" and z.get("vratene_ids") for z in zaznamy), odv)
    at = stav_text()
    bod("g3", "audit neobsahuje text odpovedi botov (volny text len ako dlzka); smerovacie udaje ostavaju",
        odp1 not in at and odp2 not in at and '"message_id"' in at and " zn>" in at)


def hlavna():
    tmp = tempfile.mkdtemp(prefix="nexus-brana-skuska-")
    try:
        try:
            skusky(tmp)
        except Exception as e:
            bod("X", "skuska spadla na vynimke", False, "%s: %s" % (e.__class__.__name__, e))
            import traceback
            traceback.print_exc()
    finally:
        for p in PROCESY:
            zastav(p)
        if POCTY["ZLE"]:
            for meno in ("most.log", "brana.log", "brana2.log", "brana3.log", "brana4.log"):
                c = os.path.join(tmp, meno)
                if os.path.exists(c):
                    print("--- %s (koniec) ---\n%s" % (meno, open(c, encoding="utf-8", errors="replace").read()[-3000:]))
        if "--nechaj" in sys.argv:
            print("docasny priecinok ponechany: " + tmp)
        else:
            shutil.rmtree(tmp, ignore_errors=True)
    print("SPOLU: OK %d, ZLE %d, NESKUSANE %d" % (POCTY["OK"], POCTY["ZLE"], POCTY["NESKUSANE"]))
    return 1 if POCTY["ZLE"] else 0


if __name__ == "__main__":
    sys.exit(hlavna())
