#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Skuska od konca po koniec: most (sqlite) + brana na volnych portoch 127.0.0.1, vsetko v docasnom priecinku.

Spustenie (vzdy so stropom pamate):
  systemd-run --user --scope -q -p MemoryMax=4G -p MemorySwapMax=0 -p CPUQuota=400% -- \
      <venv>/bin/python balik/testy/skuska_e2e.py
Nevola ziadnu vonkajsiu sluzbu ani model. Tokeny a texty sa generuju nahodne za behu.
Vypise riadok OK/ZLE (pripadne NESKUSANE) na kazdy bod a na konci sucet; navratovy kod 1 pri akomkolvek ZLE.

Tok bez cloveka: manazerska uroven zalozi pripojenie (nexus-bot pripoj) -> jednorazova adresa <verejna>/p/<kod>/mcp ->
registracia klienta -> authorize (hned kod) -> token. Skusobne urovne: L0 (nadradena L1 a L2), L1, L2, LX (bez vazby).
"""
import asyncio, base64, hashlib, json, os, re, secrets, shutil, socket, stat, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urlparse

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

BALIK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable
REDIRECT = "https://www.cursor.com/agents/mcp/oauth/callback"   # predvolena povolena adresa; skuska na nu nikdy nejde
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
    print("%-9s %-4s %s%s" % (stav, kod, popis, (" :: " + str(detail)[:400]) if (detail and stav != "OK") else ""), flush=True)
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


def most_cli(env, *args):
    r = subprocess.run([PY, os.path.join(BALIK, "most.py"), *args], capture_output=True, text=True, timeout=30, env=env, cwd=BALIK)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def pkce():
    v = secrets.token_urlsafe(48)
    return v, base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).decode().rstrip("=")


def H(n):
    """Hlavicka s adresou klienta pre branu, ktora ma tuto hlavicku nastavenu (adresy z rozsahu urceneho na dokumentaciu)."""
    return {"X-Skuska-Adresa": "203.0.113.%d" % n}


# ---- adresa pripojenia <verejna>/p/<kod>/mcp ----
def pripoj(sock, uroven, identita, platnost=None):
    """nexus-bot pripoj -> adresa pripojenia; pri odmietnuti ''."""
    rc, out, err = nexus_bot(sock, "pripoj", "--uroven", uroven, "--identita", identita, *(["--platnost", str(platnost)] if platnost else []))
    m = re.search(r"^(https?://\S+/p/[A-Za-z0-9_-]{43,}/mcp)$", out, re.M)
    if rc != 0 or not m:
        return ""
    ADRESY.append(m.group(1))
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


def vymen(adresa, client_id, kod, verifier, hlavicky=None):
    return httpx.post(zb(adresa) + "/token", headers=hlavicky, timeout=15,
                      data={"grant_type": "authorization_code", "code": kod, "redirect_uri": REDIRECT, "client_id": client_id, "code_verifier": verifier})


def obnov_token(adresa, client_id, refresh, hlavicky=None):
    return httpx.post(zb(adresa) + "/token", headers=hlavicky, timeout=15,
                      data={"grant_type": "refresh_token", "refresh_token": refresh, "client_id": client_id})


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
    run, stavd, logd = os.path.join(tmp, "run"), os.path.join(tmp, "stav"), os.path.join(tmp, "log")
    sock, token_subor = os.path.join(run, "vlastnik.sock"), os.path.join(run, "most.token")
    p_most, p_brana = volny_port(), volny_port()
    most_url, base = "http://127.0.0.1:%d" % p_most, "http://127.0.0.1:%d" % p_brana
    env_most = prostredie(NEXUS_MOST_PORT=p_most, NEXUS_MOST_SQLITE=os.path.join(tmp, "most.sqlite"), NEXUS_MOST_TOKEN_SUBOR=token_subor,
                          NEXUS_MOST_DALSIA_KONTROLA_S=600)
    env_brana = dict(NEXUS_BRANA_PORT=p_brana, NEXUS_BRANA_URL=base, NEXUS_BRANA_MOST=most_url, NEXUS_BRANA_ZLE_LIMIT=200,
                     NEXUS_BRANA_STAV=stavd, NEXUS_BRANA_LOG=logd, NEXUS_BRANA_VLASTNIK_SOCK=sock, NEXUS_BRANA_MOST_TOKEN_SUBOR=token_subor)
    stav_subor = os.path.join(stavd, "oauth.json")
    most = spusti("most.py", env_most, os.path.join(tmp, "most.log"))
    if not bod("0a", "most bezi (/zdravie)", cakaj_zdravie(most_url, most)):
        return
    # tabulka urovni: L0 je nadradena L1 a L2; LX nema s nikym vazbu
    vys = [most_cli(env_most, "uroven", "--id", i, "--nadradena", n, "--projekty", p)[0]
           for i, n, p in (("L0", "", "projekt-l0"), ("L1", "L0", "skusobny-projekt,prazdny-projekt"), ("L2", "L0", "projekt-l2"), ("LX", "", "projekt-lx"))]
    rc, out, err = most_cli(env_most, "urovne")
    tab = {u["id"]: u for u in json.loads(out)} if rc == 0 else {}
    bod("0d", "most.py uroven/urovne: tabulka urovni (id, nadradena, projekty)", vys == [0] * 4 and len(tab) == 4
        and tab["L1"]["parent"] == "L0" and tab["L2"]["projects"] == ["projekt-l2"] and tab["LX"]["parent"] is None, out + err)
    brana = spusti("brana_boti.py", prostredie(**env_brana), os.path.join(tmp, "brana.log"))
    if not bod("0b", "brana bezi (/zdravie)", cakaj_zdravie(base, brana)):
        return
    bod("0c", "prava: riadiaci socket 0660, token mosta 0600",
        stat.S_IMODE(os.stat(sock).st_mode) == 0o660 and stat.S_IMODE(os.stat(token_subor).st_mode) == 0o600,
        "%o %o" % (stat.S_IMODE(os.stat(sock).st_mode), stat.S_IMODE(os.stat(token_subor).st_mode)))

    # ---- a) mimo predpony pripojenia nie je nic ----
    mimo = [httpx.post(base + "/mcp", json={}, timeout=10).status_code, httpx.post(base + "/register", json={}, timeout=10).status_code,
            httpx.get(base + "/authorize", timeout=10).status_code, httpx.post(base + "/token", data={"a": "b"}, timeout=10).status_code,
            httpx.get(base + "/.well-known/oauth-authorization-server", timeout=10).status_code,
            httpx.get(base + "/.well-known/oauth-protected-resource/mcp", timeout=10).status_code,
            httpx.get(base + "/schvalenie", timeout=10).status_code, httpx.get(base + "/", timeout=10).status_code]
    bod("a0", "mimo predpony pripojenia 404 na vsetko (MCP, OAuth, metadata, byvala stranka schvalenia); /zdravie 200",
        mimo == [404] * 8 and httpx.get(base + "/zdravie", timeout=10).status_code == 200, mimo)
    cudzia = base + "/p/" + secrets.token_urlsafe(32) + "/mcp"
    kody = [surove(cudzia, "").status_code, httpx.get(wk_as(cudzia), timeout=10).status_code, httpx.get(wk_pr(cudzia), timeout=10).status_code,
            registruj(cudzia, REDIRECT, "Cudzi").status_code]
    bod("a0b", "neplatna predpona (nahodny kod) -> 404 na MCP, metadata aj registraciu", kody == [404] * 4, kody)

    # ---- c0) pripojenie zaklada manazerska uroven ----
    A1 = pripoj(sock, "L1", "bot-skuska-1")
    kod1 = kod_adresy(A1) if A1 else ""
    stav_json = open(stav_subor, encoding="utf-8").read() if os.path.exists(stav_subor) else ""
    bod("c0", "nexus-bot pripoj: adresa <verejna>/p/<kod>/mcp, kod ma aspon 32 bajtov, v stave je len jeho sha256, stav nove",
        A1.startswith(base + "/p/") and len(base64.urlsafe_b64decode(kod1 + "=" * (-len(kod1) % 4))) >= 32 and kod1 not in stav_json
        and hashlib.sha256(kod1.encode()).hexdigest() in stav_json and '"stav": "nove"' in stav_json and '"uroven": "L1"' in stav_json, A1[:60])
    if not A1:
        return
    o1, o2, o3 = (nexus_bot(sock, "pripoj", "--uroven", "L9", "--identita", "bot-skuska-1"),
                  nexus_bot(sock, "pripoj", "--uroven", "L2", "--identita", "bot-skuska-1"),
                  nexus_bot(sock, "pripoj", "--uroven", "L1", "--identita", "Zla_Identita"))
    bod("c0b", "pripoj odmietnute: uroven, ktoru most nepozna; identita pripojena inou urovnou; zly tvar identity",
        o1[0] != 0 and "nepozná" in o1[2] and o2[0] != 0 and "iná úroveň" in o2[2] and o3[0] != 0 and "/p/" not in o1[1] + o2[1] + o3[1], [o1, o2, o3])

    # ---- a) metadata OAuth pod predponou a /mcp bez tokenu ----
    r = httpx.get(wk_as(A1), timeout=15)
    meta = r.json() if r.status_code == 200 else {}
    bod("a1", "metadata OAuth pod predponou: vydavatel aj koncove body nesu predponu pripojenia, S256, neukladaju sa",
        r.status_code == 200 and meta.get("issuer") == zb(A1) and meta.get("authorization_endpoint") == zb(A1) + "/authorize"
        and meta.get("token_endpoint") == zb(A1) + "/token" and meta.get("registration_endpoint") == zb(A1) + "/register"
        and "S256" in (meta.get("code_challenge_methods_supported") or []) and r.headers.get("cache-control") == "no-store",
        "%s %s %s" % (r.status_code, r.headers.get("cache-control"), r.text[:300]))
    r = httpx.get(wk_pr(A1), timeout=15)
    pm = r.json() if r.status_code == 200 else {}
    bod("a1b", "metadata zdroja pod predponou: zdroj = adresa pripojenia, vydavatel = predpona pripojenia",
        pm.get("resource") == A1 and pm.get("authorization_servers") == [zb(A1)], "%s %s" % (r.status_code, r.text[:300]))
    r = surove(A1, "")
    bod("a2", "/mcp bez tokenu -> 401 a WWW-Authenticate ukazuje na metadata zdroja pod predponou",
        r.status_code == 401 and ('resource_metadata="%s"' % wk_pr(A1)) in r.headers.get("www-authenticate", ""),
        "%s %s" % (r.status_code, r.headers.get("www-authenticate", "")[:60]))

    # ---- b) dynamicka registracia (len na adrese pripojenia) ----
    r = registruj(A1, REDIRECT, "Skusobny klient")
    cid = r.json().get("client_id") if r.status_code in (200, 201) else None
    bod("b1", "registracia klienta s povolenou navratovou adresou", bool(cid), "%s %s" % (r.status_code, r.text[:200]))
    r = registruj(A1, "https://nepovolene.example/callback", "Cudzi klient")
    bod("b2", "registracia s nepovolenou navratovou adresou odmietnuta", r.status_code == 400 and "client_id" not in r.text, "%s %s" % (r.status_code, r.text[:200]))

    # ---- c) tok PKCE bez cloveka ----
    ver, ch = pkce()
    state = secrets.token_urlsafe(8)
    r = autorizuj(A1, cid, ch, state, resource=A1)
    kod, st, _ = kod_z(r)
    bod("c1", "authorize na novej adrese prejde bez cloveka: hned kod a navrat na callback klienta (state sedi)",
        bool(kod) and st == state and "schvalenie" not in r.headers.get("location", ""), "%s %s" % (r.status_code, r.headers.get("location", "")[:80]))
    # nespravny verifier sa skusa na samostatnom kode: kod po neuspesnej vymene hned neplati
    ver_z, ch_z = pkce()
    kod_zly = kod_z(autorizuj(A1, cid, ch_z, "sz"))[0]
    r = vymen(A1, cid, kod_zly, pkce()[0])
    bod("c10", "vymena kodu s nespravnym verifierom odmietnuta", bool(kod_zly) and r.status_code == 400 and "access_token" not in r.text, "%s %s" % (r.status_code, r.text[:200]))
    r = vymen(A1, cid, kod_zly, ver_z)
    bod("n5", "[5] kod po vymene s nespravnym verifierom hned neplati (ani so spravnym verifierom)",
        r.status_code == 400 and "access_token" not in r.text, "%s %s" % (r.status_code, r.text[:120]))
    r = vymen(A1, cid, kod, ver)
    tok = r.json() if r.status_code == 200 else {}
    T1 = tok.get("access_token", "")
    bod("c11", "vymena kodu so spravnym verifierom -> token", bool(T1) and bool(tok.get("refresh_token")), "%s %s" % (r.status_code, r.text[:200]))
    r = vymen(A1, cid, kod, ver)
    bod("c12", "kod je jednorazovy (druha vymena odmietnuta)", r.status_code == 400, r.status_code)
    if not T1:
        return
    k9, _, chyba9 = kod_z(autorizuj(A1, cid, pkce()[1], "s9"))
    r2 = registruj(A1, REDIRECT, "Neskory klient")
    rc, out, err = nexus_bot(sock, "stav")
    bod("c13", "po prvej vymene je pripojenie spojene: dalsia autorizacia aj registracia na tej istej adrese odmietnuta",
        not k9 and chyba9 == "access_denied" and r2.status_code == 400 and "client_id" not in r2.text and "spojené od" in out
        and "Skusobny klient" in out, "%s %s %s %s" % (k9[:6], chyba9, r2.status_code, out + err))

    # druhe pripojenie tej istej identity pod tou istou urovnou; na nom kontrola adresy servera (resource)
    A1b = pripoj(sock, "L1", "bot-skuska-1")
    cid_b = registruj(A1b, REDIRECT, "Klient druheho pripojenia").json().get("client_id", "")
    ine = [kod_z(autorizuj(A1b, cid_b, pkce()[1], "s4", resource="https://iny-server.example/mcp")),
           kod_z(autorizuj(A1b, cid_b, pkce()[1], "s5", resource=A1)), kod_z(autorizuj(A1b, cid_b, pkce()[1], "s6", resource=base + "/mcp"))]
    ver_b, ch_b = pkce()
    kod_b = kod_z(autorizuj(A1b, cid_b, ch_b, "s7", resource=A1b + "/"))[0]
    r = vymen(A1b, cid_b, kod_b, ver_b)
    T1b = r.json().get("access_token", "") if r.status_code == 200 else ""
    bod("n4a", "[4] authorize pre adresu ineho servera, ineho pripojenia aj holej brany odmietnute; pre adresu tohto pripojenia prijate",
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

    # ---- d) klient MCP: nastroje, spravy, tri stavy; opravnenie z urovne ----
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
        # sprava pre toho isteho bota v projekte, ktory patri len urovni L2 (bot bezi pod L1), a sprava pre bota urovne L2
        d["m3"], d["m4"] = vloz("bot-skuska-1", "projekt-l2", "cudzie", "CUDZIA-" + n3), vloz("bot-skuska-3", "projekt-l2", "cudzie", "PRE-L2-" + n3)
        d["inbox"] = await nastroj(s, "hub_inbox", bot="skuska")
        # odpovede zamerne v opacnom poradi (najprv na druhu spravu), aby sa ukazala pripadna zamena
        d["r2"] = await nastroj(s, "hub_reply", bot="skuska", message_id=d["m2"], text=odp2)
        d["r1"] = await nastroj(s, "hub_reply", bot="skuska", message_id=d["m1"][:12], text=odp1)   # skratene id msg_xxxxxxxx
        d["a1"] = await nastroj(s, "hub_ack", bot="skuska", message_id=d["m1"])
        d["a2"] = await nastroj(s, "hub_ack", bot="skuska", message_id=d["m2"])
        d["inbox_po"] = await nastroj(s, "hub_inbox", bot="skuska")
        d["vlakno"] = await nastroj(s, "hub_thread", thread="skuska", project="skusobny-projekt")
        d["projekty"] = await nastroj(s, "hub_projects")
        d["uloha"] = await nastroj(s, "task_create", bot="skuska", project="skusobny-projekt", title="Skúšobná úloha", description="Opis")
        d["ulohy"] = await nastroj(s, "tasks_list")
        d["akcia"] = await nastroj(s, "task_action", bot="skuska", task_id=d["uloha"]["uloha"], action="accept")
        # odmietnutia mostom: projekt mimo urovne, neznamy adresat, projekt urovne, ktory este nikto nezalozil, projekt inej urovne
        for kluc, par in (("odm", dict(project="neznamy-projekt-" + n3, to=["vlastnik"])), ("odm2", dict(project="skusobny-projekt", to=["nikto-" + n3])),
                          ("odm3", dict(project="prazdny-projekt", to=["vlastnik"])), ("odm4", dict(project="projekt-l2", to=["vlastnik"]))):
            d[kluc] = await skus(s, "hub_send", bot="skuska", text="OBSAH-ODMIETNUTEJ-" + n3, **par)
        d["vl2"] = await skus(s, "hub_thread", thread="cudzie", project="projekt-l2")
        d["ack3"] = await skus(s, "hub_ack", bot="skuska", message_id=d["m3"])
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
    bod("d3", "most.py vloz vlozil dve rozne spravy vlastnika", bool(d.get("m1")) and bool(d.get("m2")) and d.get("m1") != d.get("m2"), chyba_d)
    spr = {m["id"]: m for m in (d.get("inbox") or {}).get("spravy", [])}
    bod("d4", "hub_inbox vrati obe spravy s celym textom", len(spr) == 2 and spr.get(d.get("m1"), {}).get("text") == text1
        and spr.get(d.get("m2"), {}).get("text") == text2 and spr[d["m1"]].get("od") == "vlastnik", chyba_d or {k: len(v.get("text") or "") for k, v in spr.items()})
    bod("d5", "hub_inbox nesie dalsia_kontrola_s z mosta (600)", (d.get("inbox") or {}).get("dalsia_kontrola_s") == 600, chyba_d or (d.get("inbox") or {}).get("dalsia_kontrola_s"))
    bod("d6", "hub_reply na kazdu (aj so skratenym id) a hub_ack", bool((d.get("r1") or {}).get("odoslane")) and bool((d.get("r2") or {}).get("odoslane"))
        and (d.get("r1") or {}).get("povodna") == d.get("m1") and (d.get("a1") or {}).get("ack") is True and (d.get("a2") or {}).get("ack") is True,
        chyba_d or [d.get("r1"), d.get("r2"), d.get("a1"), d.get("a2")])
    st = {}
    for i in ("m1", "m2"):
        rc, out, err = most_cli(env_most, "stav-spravy", d.get(i) or "-")
        st[i] = (json.loads(out)["dorucenia"] or [{}])[0] if rc == 0 else {}
    bod("d7", "stav-spravy: tri stavy vyplnene pri oboch spravach", all(st[i].get(k) for i in st for k in ("prevzate", "odpovedane", "potvrdene")), st)
    bod("d8", "odpoved priradena k SPRAVNEJ vstupnej sprave (nie zamenene)",
        odp1 in (st["m1"].get("odpoved_text") or "") and odp2 in (st["m2"].get("odpoved_text") or "")
        and odp2 not in (st["m1"].get("odpoved_text") or "") and odp1 not in (st["m2"].get("odpoved_text") or "")
        and st["m1"].get("odpoved_id") == (d.get("r1") or {}).get("odoslane") and st["m2"].get("odpoved_id") == (d.get("r2") or {}).get("odoslane"), st)
    bod("d9", "po potvrdeni je inbox prazdny; vlakno ma 4 spravy", (d.get("inbox_po") or {}).get("pocet") == 0
        and len((d.get("vlakno") or {}).get("spravy", [])) == 4, chyba_d or d.get("inbox_po"))
    bod("d10", "projekty z mosta a ulohy (create, list, accept)", [p["id"] for p in (d.get("projekty") or {}).get("projekty", [])] == ["skusobny-projekt"]
        and (d.get("ulohy") or {}).get("neprevzate") == 1 and (d.get("akcia") or {}).get("stav") == "accepted", chyba_d or [d.get("projekty"), d.get("akcia")])

    zaznamy = [json.loads(l) for l in open(os.path.join(logd, "audit.jsonl"), encoding="utf-8") if l.strip()]
    odm = [z for z in zaznamy if z.get("nastroj") == "hub_send" and z.get("ok") is False]
    bod("n6", "[6] most odmietol zapis: bot dostane kratky kod dovodu, v audite je ten isty kod bez argumentov a bez textu spravy",
        "mimo_urovne" in str(d.get("odm")) and "neznamy_adresat" in str(d.get("odm2")) and "neznamy_projekt" in str(d.get("odm3"))
        and [z.get("kod") for z in odm] == ["mimo_urovne", "neznamy_adresat", "neznamy_projekt", "mimo_urovne"]
        and all("args" not in z for z in odm) and n3 not in open(os.path.join(logd, "audit.jsonl"), encoding="utf-8").read()
        and n3 not in str(d.get("odm")), chyba_d or [d.get("odm"), d.get("odm2"), d.get("odm3"), odm])
    bod("u1", "bot urovne L1 nevidi projekt, ktory patri len urovni L2: sprava v nom nie je v inboxe, projekt nie je v zozname; "
        "citanie vlakna, zapis spravy, potvrdenie aj uloha v nom -> mimo_urovne",
        bool(d.get("m3")) and d.get("m3") not in spr and "projekt-l2" not in str(d.get("projekty")) and "projekt-l2" not in str(d.get("inbox"))
        and all("mimo_urovne" in str(d.get(k)) for k in ("odm4", "vl2", "ack3", "ul2")), chyba_d or [d.get(k) for k in ("odm4", "vl2", "ack3", "ul2")])

    A3 = pripoj(sock, "L2", "bot-skuska-3")
    T3 = ziskaj_token(A3, "Klient urovne L2")[0].get("access_token", "") if A3 else ""
    d3 = {}

    async def cast_l2(s):
        d3["navod"] = await nastroj(s, "brana_navod")
        d3["inbox"] = await nastroj(s, "hub_inbox")
        d3["projekty"] = await nastroj(s, "hub_projects")
        d3["cudzie"] = await skus(s, "hub_thread", thread="skuska", project="skusobny-projekt")

    try:
        asyncio.run(s_klientom(A3, T3, cast_l2))
        chyba_3 = ""
    except BaseException as e:
        chyba_3 = chyba_z(e)
    bod("u2", "bot urovne L2 vidi svoj projekt a spravu v nom; projekt urovne L1 nevidi (mimo_urovne)",
        "úroveň L2" in str(d3.get("navod")) and [m.get("id") for m in (d3.get("inbox") or {}).get("spravy", [])] == [d.get("m4")]
        and [p["id"] for p in (d3.get("projekty") or {}).get("projekty", [])] == ["projekt-l2"] and "mimo_urovne" in str(d3.get("cudzie")),
        chyba_3 or [d3.get("inbox"), d3.get("projekty"), d3.get("cudzie")])

    # ---- e) dve pripojenia sucasne, odvolanie a obnova urovnou ----
    A2 = pripoj(sock, "L1", "bot-skuska-2")
    tok2, cid2 = ziskaj_token(A2, "Druhy klient", resource=A2)
    T2 = tok2.get("access_token", "")
    with ThreadPoolExecutor(6) as ex:
        kody = list(ex.map(lambda x: surove(*x).status_code, [(A1, T1), (A1b, T1b), (A2, T2)] * 3))
    bod("u3", "viac pripojeni jednej urovne funguje subezne (dvaja boti L1 aj dve pripojenia tej istej identity)", bool(T2) and kody == [200] * 9, kody)
    kody = [surove(A2, T1).status_code, surove(A1, T2).status_code, surove(A1b, T1).status_code]
    bod("n4d", "[4] token plati len na adrese svojho pripojenia (na adrese ineho pripojenia 401)", kody == [401] * 3, kody)

    pred = surove(A2, T2)
    c1, c2 = nexus_bot(sock, "odvolaj", "--uroven", "L2", "bot-skuska-2"), nexus_bot(sock, "odvolaj", "--uroven", "LX", "bot-skuska-2")
    stale = surove(A2, T2).status_code
    bod("e1a", "odvolanie cudzou urovnou (L2, LX) odmietnute; pripojenie funguje dalej",
        c1[0] != 0 and "Odmietnuté" in c1[2] and c2[0] != 0 and stale == 200, "%s %s %s" % (c1, c2, stale))
    rc, out, err = nexus_bot(sock, "odvolaj", "--uroven", "L0", "bot-skuska-2")
    po, ine = surove(A2, T2), surove(A1, T1)
    bod("e1", "odvolanie nadradenou urovnou (L0) prijate: pred 200, po odvolani adresa neplati (404); ina identita dalej 200",
        bool(T2) and pred.status_code == 200 and '"isError":true' not in pred.text.replace(" ", "") and rc == 0 and po.status_code == 404 and ine.status_code == 200,
        "%s %s %s %s %s" % (pred.status_code, rc, po.status_code, ine.status_code, out + err))
    kody = [obnov_token(A2, cid2, tok2.get("refresh_token", "")).status_code, autorizuj(A2, cid2, pkce()[1], "s3").status_code,
            registruj(A2, REDIRECT, "Treti klient").status_code]
    bod("e2", "odvolane pripojenie: obnovovaci token, nova autorizacia ani registracia neprejdu (404)", kody == [404] * 3, kody)
    rc, out, err = nexus_bot(sock, "stav")
    rc2, out2, err2 = nexus_bot(sock, "stav", "--uroven", "L2")
    bod("e3", "nexus-bot stav: pripojenia s identitou, urovnou, stavom a poslednym volanim; filter podla urovne",
        rc == 0 and base in out and "bot-skuska-1 · úroveň L1 · spojené od" in out and "hub_agents" in out and "ODVOLANÉ úrovňou L0" in out
        and rc2 == 0 and "bot-skuska-3" in out2 and "bot-skuska-1" not in out2 and not [a for a in ADRESY if kod_adresy(a) in out], out + err)
    rc, out, err = nexus_bot(sock, "texty", "--adresa", A1, "--identita", "bot-skuska-1")
    rc2, out2, err2 = nexus_bot(sock, "texty", "--adresa", base + "/mcp", "--identita", "bot-skuska-1")
    bod("e4", "nexus-bot texty: tri texty s adresou pripojenia; bez adresy pripojenia odmietne",
        rc == 0 and out.count("=====") == 6 and A1 in out and "hub_inbox" in out and rc2 != 0, out[:300] + err)
    h = {"X-Nexus-Identity": "bot-skuska-1", "X-Nexus-Uroven": "L1"}
    mt = open(token_subor, encoding="utf-8").read().strip()
    hm = dict(h, **{"X-Nexus-Most-Token": mt})
    kody = [httpx.get(most_url + "/api/state", headers=dict(h, **{"X-Nexus-Most-Token": "zly-" + secrets.token_urlsafe(16)}), timeout=10).status_code,
            httpx.get(most_url + "/api/state", headers=h, timeout=10).status_code,
            httpx.get(most_url + "/api/state", headers={"X-Nexus-Most-Token": mt, "X-Nexus-Uroven": "L1"}, timeout=10).status_code,
            httpx.get(most_url + "/api/state", headers={"X-Nexus-Most-Token": mt, "X-Nexus-Identity": "bot-skuska-1"}, timeout=10).status_code,
            httpx.get(most_url + "/api/state", headers=dict(hm, **{"X-Nexus-Uroven": "L9"}), timeout=10).status_code,
            httpx.get(most_url + "/api/agents/bot-skuska-2/inbox", headers=hm, timeout=10).status_code,
            httpx.post(most_url + "/api/messages", headers=hm, timeout=10, json={"agentId": "vlastnik", "to": ["bot-skuska-2"], "text": "podvrh"}).status_code,
            httpx.get(most_url + "/api/state", headers=hm, timeout=10).status_code,
            httpx.get(most_url + "/api/levels/L1", headers={"X-Nexus-Most-Token": mt}, timeout=10).status_code,
            httpx.get(most_url + "/api/levels/L1", timeout=10).status_code,
            httpx.get(most_url + "/api/levels/L9", headers={"X-Nexus-Most-Token": mt}, timeout=10).status_code]
    bod("e5", "most: zly token 401, bez tokenu 401, bez identity 403, bez urovne 403, neznama uroven 403, cudzi inbox 403, cudzie agentId 403, "
        "spravne 200; uroven s tokenom 200, bez tokenu 401, neznama 404", kody == [401, 401, 403, 403, 403, 403, 403, 200, 200, 401, 404], kody)

    c1 = nexus_bot(sock, "obnov", "--uroven", "LX", "bot-skuska-2")
    nic = surove(A2, T2).status_code
    rc, out, err = nexus_bot(sock, "obnov", "--uroven", "L1", "bot-skuska-2")
    stary = surove(A2, T2).status_code
    tok2b, cid2b = ziskaj_token(A2, "Stvrty klient") if rc == 0 else ({}, "")
    T2b = tok2b.get("access_token", "")
    kody = [surove(A2, T2b).status_code, surove(A2, T2).status_code]
    bod("e8", "obnova cudzou urovnou odmietnuta, zakladajucou prijata: bot sa na povodnej adrese pripoji znova; stary token dalej neplati",
        c1[0] != 0 and nic == 404 and rc == 0 and stary == 401 and bool(T2b) and kody == [200, 401], "%s %s %s %s %s" % (c1[0], nic, rc, stary, kody))

    # druha brana nad tym istym stavom (ta ista verejna adresa): zoznam povolenych identit bez nasich, riadiace UID len cudzie, nizky limit
    zastav(brana)
    p_b2 = volny_port()
    adr2 = "http://127.0.0.1:%d" % p_b2
    cudzie_uid = 0 if os.getuid() != 0 else None
    env2 = dict(env_brana, NEXUS_BRANA_PORT=p_b2, NEXUS_BRANA_IDENTITY="bot-iny", NEXUS_BRANA_LIMIT=5)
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
    bod("f1", "Straz: po prekroceni limitu (5/min) -> 429", kody[:4] == [200] * 4 and kody[-1] == 429 and 429 in kody, kody)
    bod("f2", "/zdravie je mimo limitu", httpx.get(adr2 + "/zdravie", timeout=10).status_code == 200)
    r = httpx.get(meta2, headers={"X-Forwarded-For": "203.0.113.200", "X-Skuska-Adresa": "203.0.113.201"}, timeout=10)
    bod("f3", "[3] bez nastavenej hlavicky sa adresa klienta z hlavicky neberie (limit sa nou neda obist)", r.status_code == 429, r.status_code)
    zastav(brana2)

    # ---- tretia brana nad tym istym stavom: ta ista verejna adresa, nastavena hlavicka s adresou klienta, nizke stropy ----
    p_b3 = volny_port()
    adr3 = "http://127.0.0.1:%d" % p_b3
    env3 = dict(env_brana, NEXUS_BRANA_PORT=p_b3, NEXUS_BRANA_ADRESA_HLAVICKA="X-Skuska-Adresa", NEXUS_BRANA_LIMIT=8, NEXUS_BRANA_ZLE_LIMIT=5,
                NEXUS_BRANA_ZLE_SPOLU=14, NEXUS_BRANA_MAX_KLIENTOV=8)
    brana3 = spusti("brana_boti.py", prostredie(**env3), os.path.join(tmp, "brana3.log"))
    if not bod("h0", "tretia brana bezi (ta ista verejna adresa)", cakaj_zdravie(adr3, brana3)):
        return
    P = lambda a: presun(a, base, adr3)
    meta_url = P(wk_as(A1))
    r = surove(P(A1), T1, hlavicky=H(1))
    bod("n4b", "[4] token vydany pre tuto adresu servera plati (kontrola k n4c)", r.status_code == 200, r.status_code)

    # [1] registracia klientov: len na adrese pripojenia, strop 8 klientov na pripojenie
    A4 = pripoj(sock, "L1", "bot-skuska-4")
    kody, zap = [], []
    for i in range(60):
        r = registruj(P(A4), REDIRECT, "Zaplava %d" % i, hlavicky=H(10 + i))
        kody.append(r.status_code)
        zap.append(r.json().get("client_id") if r.status_code == 201 else "")
    znami = [znamy_klient(P(A4), zap[0] or "-", H(100)), znamy_klient(P(A4), zap[59] or "-", H(101)), znamy_klient(P(A4), cid, H(102))]
    mimo = httpx.post(adr3 + "/register", headers=H(103), timeout=10, json={"redirect_uris": [REDIRECT], "client_name": "Anonym"}).status_code
    bod("n1a", "[1] 60 registracii na jednom pripojeni pri strope 8: vsetky prejdu, najstarsi vypadnu; klient ineho pripojenia tu neplati; "
        "registracia mimo adresy pripojenia 404", bool(A4) and kody == [201] * 60 and znami == [False, True, False] and mimo == 404,
        "%s %s %s" % (sorted(set(kody)), znami, mimo))
    ver4, ch4 = pkce()
    k4 = kod_z(autorizuj(P(A4), zap[59] or "-", ch4, "s7", hlavicky=H(104)))[0]
    r = vymen(P(A4), zap[59] or "-", k4, ver4, hlavicky=H(105))
    T4 = r.json().get("access_token", "") if r.status_code == 200 else ""
    po = [autorizuj(P(A4), zap[58] or "-", pkce()[1], "s8", hlavicky=H(106)).status_code, registruj(P(A4), REDIRECT, "Po spojeni", hlavicky=H(107)).status_code,
          surove(P(A4), T4, hlavicky=H(108)).status_code]
    stav_json = open(stav_subor, encoding="utf-8").read()
    bod("n1b", "[1] po spojeni ostava len klient s tokenom: ostatni klienti pripojenia zo stavu zmizli a neplatia, nova registracia odmietnuta",
        bool(T4) and po == [400, 400, 200] and bool(zap[59]) and zap[59] in stav_json and bool(zap[58]) and zap[58] not in stav_json
        and zap[52] not in stav_json, "%s %s" % (r.status_code, po))

    # [3] limit poziadaviek (8 za minutu): pred overenim tokenu na adresu klienta, po overeni na identitu
    kody = [httpx.get(meta_url, headers=H(200), timeout=10).status_code for _ in range(9)]
    ine = [httpx.get(meta_url, headers=H(201), timeout=10).status_code, surove(P(A1), T1, hlavicky=H(200)).status_code]
    bod("n3a", "[3] limit na adresu klienta: 9. poziadavka adresy 429; ina adresa aj platny token z tej istej adresy 200",
        kody == [200] * 8 + [429] and ine == [200, 200], "%s %s" % (kody, ine))
    kody = [surove(P(A2), T2b, hlavicky=H(210 + i)).status_code for i in range(9)]
    ina = surove(P(A1), T1, hlavicky=H(220)).status_code
    bod("n3b", "[3] limit na identitu: 9. volanie identity 429 aj z novej adresy; ina identita 200", kody == [200] * 8 + [429] and ina == 200, "%s %s" % (kody, ina))

    # [2] neuspesne prihlasenia (5 na povodcu za 10 min, spolocna poistka 14)
    zly = "zly-" + secrets.token_urlsafe(24)
    kody = [surove(P(A1), zly, hlavicky=H(230)).status_code for _ in range(6)]
    ine = [surove(P(A1), zly, hlavicky=H(231)).status_code, surove(P(A1), T1, hlavicky=H(230)).status_code,
           httpx.get(meta_url, headers=H(230), timeout=10).status_code, httpx.get(meta_url, headers=H(232), timeout=10).status_code]
    bod("n2a", "[2] neuspechy na povodcu: adresa po 5 neuspechoch 429; ina adresa 401, platny token z blokovanej adresy 200, bez tokenu 429/200",
        kody == [401] * 5 + [429] and ine == [401, 200, 429, 200], "%s %s" % (kody, ine))
    zly_kod = lambda: "zly-" + secrets.token_urlsafe(16)
    kody = [vymen(P(A1), cid, zly_kod(), pkce()[0], hlavicky=H(240)).status_code for _ in range(6)]
    ine = [vymen(P(A2), cid2b, zly_kod(), pkce()[0], hlavicky=H(240)).status_code, vymen(P(A1), cid, zly_kod(), pkce()[0], hlavicky=H(241)).status_code]
    bod("n2b", "[2] pri znamom klientovi adresa + client_id: klient po 5 neuspechoch 429; iny klient z tej adresy a ten isty z inej adresy 400",
        kody == [400] * 5 + [429] and ine == [400, 400], "%s %s" % (kody, ine))
    k14 = surove(P(A1), zly, hlavicky=H(250)).status_code   # 14. neuspech spolu
    po = [surove(P(A1), zly, hlavicky=H(251)).status_code, httpx.get(meta_url, headers=H(252), timeout=10).status_code,
          surove(P(A1), T1, hlavicky=H(251)).status_code]
    r = obnov_token(P(A1), cid, tok.get("refresh_token", ""), hlavicky=H(253))
    tok1b = r.json() if r.status_code == 200 else {}
    bod("n2c", "[2] spolocna poistka (14 neuspechov): neprihlaseni 429, platny pristupovy aj obnovovaci token prejdu",
        k14 == 401 and po == [429, 429, 200] and bool(tok1b.get("access_token")), "%s %s %s" % (k14, po, r.status_code))
    zastav(brana3)

    # ---- stvrta brana nad tym istym stavom: INA verejna adresa ----
    p_b4 = volny_port()
    base4 = "http://127.0.0.1:%d" % p_b4
    brana4 = spusti("brana_boti.py", prostredie(**dict(env_brana, NEXUS_BRANA_PORT=p_b4, NEXUS_BRANA_URL=base4)), os.path.join(tmp, "brana4.log"))
    if not bod("h1", "stvrta brana bezi (ina verejna adresa, ten isty stav)", cakaj_zdravie(base4, brana4)):
        return
    A1_4 = presun(A1, base, base4)
    kody = [httpx.get(wk_as(A1_4), timeout=10).status_code, surove(A1_4, T1).status_code, surove(A1_4, tok1b.get("access_token", "")).status_code,
            obnov_token(A1_4, cid, tok1b.get("refresh_token", "")).status_code]
    bod("n4c", "[4] token vydany pre inu adresu servera neprejde ani na platnej predpone: pristupovy 401, obnovovaci 400", kody == [200, 401, 401, 400], kody)
    zastav(brana4)

    # ---- g) ziadne tokeny ani kody adries v ulozenom stave, audite ani logoch ----
    tajne = [("pristupovy", T1), ("obnovovaci", tok.get("refresh_token", "")), ("pristupovy2", T2), ("most", mt), ("kod", kod), ("pristupovy2b", T2b),
             ("pristupovy1b", tok1b.get("access_token", "")), ("obnovovaci1b", tok1b.get("refresh_token", "")), ("pristupovy-1b", T1b),
             ("pristupovy3", T3), ("pristupovy4", T4), ("kniznica", T_k), ("kniznica-obnovovaci", R_k)]
    tajne += [("kod adresy %d" % i, kod_adresy(a)) for i, a in enumerate(ADRESY)]
    najdene = []
    for koren, _, subory in os.walk(tmp):
        for s in subory:
            c = os.path.join(koren, s)
            if c == token_subor or s.endswith(("-wal", "-shm")) or os.path.islink(c) or not os.path.isfile(c):
                continue
            b = open(c, "rb").read()
            najdene += ["%s v %s" % (meno, s) for meno, hodnota in tajne if hodnota and hodnota.encode() in b]
    bod("g1", "tokeny, kody, kody adries pripojeni ani token mosta nie su v stave, audite ani logoch (len sha256)",
        not najdene and len(ADRESY) == 7 and all(ADRESY), najdene or len(ADRESY))
    audit = open(os.path.join(logd, "audit.jsonl"), encoding="utf-8").read()
    zaznamy = [json.loads(l) for l in audit.splitlines() if l.strip()]
    odv = [z for z in zaznamy if z.get("nastroj") == "uroven-odvolaj"]
    bod("g2", "audit: nastroje s identitou, urovnou a pripojenim; ktora uroven pripojenie zalozila, odvolala a obnovila; odmietnutie cudzej urovne",
        any(z.get("nastroj") == "hub_reply" and z.get("identita") == "bot-skuska-1" and z.get("uroven") == "L1" and len(z.get("pripojenie") or "") == 12 for z in zaznamy)
        and any(z.get("nastroj") == "uroven-pripoj" and z.get("ok") and z.get("uroven") == "L2" and z.get("identita") == "bot-skuska-3" for z in zaznamy)
        and [(z.get("ok"), z.get("uroven"), z.get("chyba"), z.get("zalozila")) for z in odv]
        == [(False, "L2", "cudzia-uroven", None), (False, "LX", "cudzia-uroven", None), (True, "L0", None, ["L1"])]
        and any(z.get("nastroj") == "uroven-obnov" and z.get("ok") and z.get("uroven") == "L1" and z.get("zalozila") == ["L1"] for z in zaznamy), odv)
    bod("g3", "audit neobsahuje text odpovedi botov (volny text len ako dlzka); smerovacie udaje ostavaju",
        odp1 not in audit and odp2 not in audit and '"message_id"' in audit and " zn>" in audit)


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
