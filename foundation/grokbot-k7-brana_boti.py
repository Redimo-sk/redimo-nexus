# -*- coding: utf-8 -*-
"""
brana_boti - MCP brana cloudovych botov pre REDIMO Nexus (v5).

Cloudovy bot sa pripoji LEN adresou pripojenia <verejna adresa>/p/<kod>/mcp (OAuth 2.1: DCR alebo vopred urceny verejny
klient, vzdy PKCE). Pripojenie zaklada, odvolava a obnovuje manazerska uroven cez miestny riadiaci socket; o tom, za ktoru
uroven a identitu smie volajuci konat, rozhoduje JADRO Nexusu (POST /api/levels/authorize) - pri odmietnuti alebo
nedostupnosti jadra brana nic nepovoli. Clovek nic nepotvrdzuje.

Stav je v transakcnom ulozisku (ulozisko_brany.py, SQLite): ziadny stav v pamati, kazda zmena aj jej auditna udalost
v jednej transakcii. Kod adresy, autorizacne kody aj tokeny su v stave len ako sha256. Obnova vyda NOVU adresu, stara
ostava odvolana. Kazde volanie nastroja overi aktualny stav a generaciu pripojenia a nesie ich do mosta, ktory ich
porovna s odvolaniami. Pocuva len 127.0.0.1 (verejny tunel/proxy -> localhost). Povod kodu a zoznam zmien: POVOD.md.
"""
import asyncio, base64, contextvars, hashlib, ipaddress, json, logging, os, re, secrets, socket, struct, sys, time, uuid
from collections import OrderedDict, deque
from datetime import datetime, timezone
from urllib.parse import parse_qs, parse_qsl, quote, unquote, urlencode, urlparse

os.umask(0o077)   # vsetky subory a adresare brany su sukromne nezavisle od umask sluzby

import httpx
from pydantic import AnyHttpUrl, AnyUrl, TypeAdapter
from mcp.server.fastmcp import FastMCP

from texty import t as _t, texty_pre_bota, JAZYKY_TEXTOV
from ulozisko_brany import Ulozisko, Odmietnutie, sha as _sha, nove_id, sukromny_adresar


# ---------- konfiguracia: len z prostredia (predpona NEXUS_BRANA_) ----------
def _cele(meno, predvolene, od, do):
    hodnota = os.environ.get(meno, str(predvolene)).strip()
    if not re.fullmatch(r"[0-9]{1,9}", hodnota) or not od <= int(hodnota) <= do:
        sys.exit("%s musi byt cele cislo %d-%d." % (meno, od, do))
    return int(hodnota)


PORT = _cele("NEXUS_BRANA_PORT", 8766, 1, 65535)
VEREJNA = os.environ.get("NEXUS_BRANA_URL", "").strip().rstrip("/")
# B1 (boti grok-nexus v Nexuse) verejnu adresu nepotrebuju. S NEXUS_BRANA_BEZ_ADRESY=1 brana bezi bez verejneho HTTP
# (len riadiaci socket a socket B1); botov grok-bot a mcp vtedy nezalozi ani neobnovi (bez-adresy).
BEZ_ADRESY = not VEREJNA and os.environ.get("NEXUS_BRANA_BEZ_ADRESY") == "1"
if not VEREJNA and not BEZ_ADRESY:
    sys.exit("NEXUS_BRANA_URL (verejna adresa brany) je povinna.")
if BEZ_ADRESY:
    VEREJNA = "https://brana-bez-adresy.invalid"   # len vnutorne (SDK); von sa nikdy nehlasi ani nepocuva
try:
    VEREJNA = str(AnyHttpUrl(VEREJNA)).rstrip("/")
except Exception:
    sys.exit("NEXUS_BRANA_URL nie je platna adresa http(s).")
_vu = urlparse(VEREJNA)
if _vu.path not in ("", "/") or _vu.query or _vu.fragment or _vu.username or _vu.password:
    sys.exit("NEXUS_BRANA_URL musi byt bez cesty a udajov (adresy pripojeni su <verejna adresa>/p/<kod>/mcp).")
POVOD_VEREJNEJ = "%s://%s" % (_vu.scheme, _vu.netloc)
# povolene hodnoty Host (verejny vstup) a Origin (prehliadace); predvolene len verejna adresa
HOSTY = {x.strip().lower() for x in os.environ.get("NEXUS_BRANA_HOSTY", _vu.netloc).split(",") if x.strip()}
ORIGINY = {x.strip().rstrip("/").lower() for x in os.environ.get("NEXUS_BRANA_ORIGINY", POVOD_VEREJNEJ).split(",") if x.strip()}
IDENTITA_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
UROVEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+._-]{0,39}$")
STABILNE_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")
IDENTITY = sorted({x.strip() for x in os.environ.get("NEXUS_BRANA_IDENTITY", "").split(",") if x.strip()})
if [x for x in IDENTITY if not IDENTITA_RE.match(x)]:
    sys.exit("NEXUS_BRANA_IDENTITY: zla identita (male pismena, cislice, pomlcka; 2-64 znakov).")
HUB_URL = os.environ.get("NEXUS_BRANA_MOST", "http://127.0.0.1:8770").rstrip("/")
LIMIT_ZA_MIN = _cele("NEXUS_BRANA_LIMIT", 240, 1, 100000)
STAV = os.environ.get("NEXUS_BRANA_STAV", "/var/lib/redimo-nexus-brana-boti").rstrip("/")
VLASTNIK_SOCK = os.environ.get("NEXUS_BRANA_VLASTNIK_SOCK", "/run/redimo-nexus-brana-boti/vlastnik.sock")


def uid_zoznam(text):
    """NEXUS_BRANA_VLASTNIK_UID -> mnozina UID. Cisla oddelene ciarkou; okrajove medzery a tabulatory polozky a prazdne
    polozky sa ignoruju; iny tvar = ValueError. Rovnaku funkciu ma install_grokbot.py (skuska zhody)."""
    vys = set()
    for x in text.split(","):
        x = x.strip(" \t")
        if not x:
            continue
        if not (x.isascii() and x.isdigit()) or int(x) > 2147483647:
            raise ValueError("uid")
        vys.add(int(x))
    return vys


try:
    VLASTNIK_UID_VYSLOVNE = uid_zoznam(os.environ.get("NEXUS_BRANA_VLASTNIK_UID", ""))
except ValueError:
    sys.exit("NEXUS_BRANA_VLASTNIK_UID: len cisla UID oddelene ciarkou.")
VLASTNIK_UID = VLASTNIK_UID_VYSLOVNE or {os.getuid(), 0}
# V rezime jadra Nexusu o identitach rozhoduje len jadro (zoznam povoleni a odvolania); NEXUS_BRANA_IDENTITY sa nepouziva.
JADRO_NEXUS = os.environ.get("NEXUS_MOST_ULOZISKO") == "nexus"
# Sluzba konzoly Nexusu. Len od nej brana prijme pole za_uid (UID vlastnika overene z relacie konzoly); jadro ho znova
# overi voci vlastnikovi viazanemu na konzolu. Predvolene v rezime jadra ucet nexus-console, ak existuje; "off" = vypnute.
_konzola = os.environ.get("NEXUS_BRANA_KONZOLA_UID", "").strip()
if not _konzola and JADRO_NEXUS:
    import pwd
    try:
        _konzola = str(pwd.getpwnam("nexus-console").pw_uid)
    except KeyError:
        _konzola = ""
if _konzola == "off":
    _konzola = ""
if _konzola and (not re.fullmatch(r"[0-9]{1,10}", _konzola) or not 0 < int(_konzola) < 2 ** 32):
    sys.exit("NEXUS_BRANA_KONZOLA_UID: UID sluzby konzoly (cele cislo, nie 0) alebo off.")
KONZOLA_UID = int(_konzola) if _konzola else None
MOST_TOKEN_SUBOR = os.environ.get("NEXUS_BRANA_MOST_TOKEN_SUBOR", "/run/redimo-nexus-brana-boti/most.token")
# B1: spustac botov grok-nexus (ucet nexus-grok-nexus). Len on sa pripoji na socket B1 (SO_PEERCRED); grant bota drzi on
# a brana, proces bota ho nikdy nedostane. "off" = vypnute; predvolene v rezime jadra ucet nexus-grok-nexus, ak existuje.
TYP_B1 = "grok-nexus"
B1_SOCK = os.environ.get("NEXUS_BRANA_B1_SOCK", "/run/redimo-nexus-brana-boti/b1.sock")
_spustac = os.environ.get("NEXUS_BRANA_B1_SPUSTAC_UID", "").strip()
if not _spustac and JADRO_NEXUS:
    import pwd
    try:
        _spustac = str(pwd.getpwnam("nexus-grok-nexus").pw_uid)
    except KeyError:
        _spustac = ""
if _spustac == "off":
    _spustac = ""
if _spustac and (not re.fullmatch(r"[0-9]{1,10}", _spustac) or not 0 < int(_spustac) < 2 ** 32
                 or int(_spustac) == os.getuid() or int(_spustac) == KONZOLA_UID):
    sys.exit("NEXUS_BRANA_B1_SPUSTAC_UID: UID spustaca B1 (cele cislo, nie 0, nie brana ani konzola) alebo off.")
B1_SPUSTAC_UID = int(_spustac) if _spustac else None
# nastroje, ktore smie bot grok-nexus volat (rola bot-zakladny: spravy citat, pisat, potvrdit; vlastna znacka)
B1_NASTROJE = ("hub_inbox", "hub_reply", "hub_ack", "bot_register", "brana_navod")
B1_MAX_RIADOK = 256 * 1024
# adresa klienta: z hlavicky LEN ak priame spojenie prislo od doveryhodnej proxy (zoznam IP/sieti) a hlavicka je nastavena
ADRESA_HLAVICKA = os.environ.get("NEXUS_BRANA_ADRESA_HLAVICKA", "").strip().lower()
try:
    PROXY = [ipaddress.ip_network(x.strip(), strict=False) for x in os.environ.get("NEXUS_BRANA_PROXY", "").split(",") if x.strip()]
except ValueError:
    sys.exit("NEXUS_BRANA_PROXY: zoznam adries alebo sieti IP oddeleny ciarkou.")
ZLE_LIMIT = _cele("NEXUS_BRANA_ZLE_LIMIT", 30, 1, 100000)              # neuspechy jedneho povodcu na jednom pripojeni za 10 min
ZLE_PRIPOJENIE = _cele("NEXUS_BRANA_ZLE_PRIPOJENIE", 300, 1, 1000000)  # neuspechy na jednom pripojeni spolu za 10 min
MAX_KLUCOV = _cele("NEXUS_BRANA_MAX_KLUCOV", 50000, 100, 10000000)     # strop sledovanych povodcov (pamat)
MAX_TELO_OAUTH, MAX_TELO_MCP = 64 * 1024, 1024 * 1024
CAS_NA_TELO = 15
# strop sucasne spracuvanych poziadaviek (pred citanim tela): pamat tiel je najviac SUBEZNE x 1 MiB (N2)
SUBEZNE = _cele("NEXUS_BRANA_SUBEZNE", 64, 1, 10000)
SUBEZNE_PRIPOJENIE = _cele("NEXUS_BRANA_SUBEZNE_PRIPOJENIE", 8, 1, 1000)
DALSIA_KONTROLA_S = 900
ZNACKA_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")
AT_TTL, RT_TTL, KOD_TTL, POUZITE_RT_TTL = 3600, 90 * 86400, 300, 90 * 86400
PLATNOST_S = _cele("NEXUS_BRANA_PLATNOST", 1800, 1, 86400)
MAX_KLIENTOV = _cele("NEXUS_BRANA_MAX_KLIENTOV", 10, 1, 1000)
MAX_KODOV = 5
# Adresy navratu OAuth (2001161): povolene = env ∪ sprievodca. Predvolene ziadna. Cast env je NEXUS_BRANA_REDIRECT pri starte
# (len na citanie, zdroj "env"); cast sprievodcu je v ulozisku brany (tabulka redirect_sprievodca, operacia redirect_nastav).
REDIRECT_MAX = 5
_URL = TypeAdapter(AnyUrl)


def redirect_chyba(a):
    """None = adresa sa smie povolit; inak kratky dovod. Presna zhoda bez normalizacie: adresa musi byt uz v tvare, v akom
    ju porovnava SDK (AnyUrl), aby ulozena hodnota bola presne ta, s ktorou sa porovnava pri /register a /authorize."""
    if not isinstance(a, str) or not a or len(a) > 2048:
        return "dlzka"
    if any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in a) or "*" in a or "#" in a:
        return "znaky"
    try:
        p = urlparse(a)
        if p.scheme != "https" or not p.hostname or "@" in p.netloc or p.username is not None or p.password is not None:
            return "tvar"
        p.port
        if str(_URL.validate_python(a)) != a:
            return "nekanonicka"
    except (ValueError, TypeError):
        return "tvar"
    return None


def redirect_dotaz_zachovany(adresa, kod="k" * 43, state="s" * 22):
    """Ostre presmerovanie SDK (construct_redirect_uri, to iste volanie ako authorize brany) rozlozi dotaz adresy a znova ho
    zakoduje (napr. zahodi parameter s prazdnou hodnotou). Adresa plati, len ak sa povodny dotaz zachova bajtovo presne,
    za nim pribudnu presne code a state (kazdy raz) a zvysok adresy sa nezmeni. Rovnaka kontrola pre env pri starte aj pre
    skusku sprievodcu (R7 kolo 2, M1). Ocakava adresu, ktora presla redirect_chyba."""
    from mcp.server.auth.provider import construct_redirect_uri as _skladaj
    try:
        cesta = _skladaj(adresa, code=kod, state=state)
        p, o = urlparse(cesta), urlparse(adresa)
    except (ValueError, TypeError):
        return False
    if (p.scheme, p.netloc, p.path, p.params) != (o.scheme, o.netloc, o.path, o.params) or p.fragment:
        return False
    if p.query != o.query + ("&" if o.query else "") + urlencode([("code", kod), ("state", state)]):
        return False
    q = [k for k, _ in parse_qsl(p.query, keep_blank_values=True)]
    return q.count("code") == 1 and q.count("state") == 1


_REDIRECT_SUROVE = os.environ.get("NEXUS_BRANA_REDIRECT", "")
_REDIRECT_POLOZKY = _REDIRECT_SUROVE.split(",") if _REDIRECT_SUROVE else []
# povodne polozky sa kontroluju presne tak, ako su (medzera, prazdna polozka aj duplicita = chyba), az potom zoznam;
# kazda adresa musi prejst aj zachovanim dotazu pri ostrom presmerovani (ako skuska sprievodcu)
if (len(_REDIRECT_POLOZKY) > REDIRECT_MAX or len(set(_REDIRECT_POLOZKY)) != len(_REDIRECT_POLOZKY)
        or any(redirect_chyba(x) or not redirect_dotaz_zachovany(x) for x in _REDIRECT_POLOZKY)):
    sys.exit("NEXUS_BRANA_REDIRECT: najviac 5 roznych adries oddelenych ciarkou bez medzier, kazda absolutna https:// "
             "v presnom tvare, bez fragmentu, prihlasovacich udajov a hviezdicky, s dotazom, ktory presmerovanie zachova.")
REDIRECT_ENV = sorted(_REDIRECT_POLOZKY)


def redirect_navrh(a):
    """Navrh kanonickeho tvaru pre sprievodcu (doplnok Konzoly): presne ten isty vypocet ako kontrola (AnyUrl). Vrati
    navrh, len ak sa lisi od zadanej adresy a sam prejde redirect_chyba; inak None. Nic neuklada ani neprepisuje."""
    if not isinstance(a, str) or len(a) > 2048:
        return None
    try:
        n = str(_URL.validate_python(a))
    except Exception:
        return None
    return n if n != a and redirect_chyba(n) is None else None
RESOURCE_POVINNY = os.environ.get("NEXUS_BRANA_RESOURCE_POVINNY", "0") == "1"
# ako casto brana znova oznamuje jadru odvolania, ktore jadro este nepotvrdilo (N1)
ODVOLANIA_KOLO_S = max(1, int(os.environ.get("NEXUS_BRANA_ODVOLANIA_S", "30")))
ZDROJ = VEREJNA + "/mcp"   # vnutorna adresa zdroja pre SDK; vazba tokenu na pripojenie je zdroj_hash kanonickej adresy pripojenia


def kanon(kod):
    """Kanonicka verejna adresa zdroja pripojenia (RFC 8707 resource)."""
    return "%s/p/%s/mcp" % (VEREJNA, kod)


def u8(v):
    """Platne UTF-8 pred kazdym zapisom: osamotene surrogates -> U+FFFD, NUL prec; rekurzivne."""
    if isinstance(v, str):
        s = re.sub(r"[\ud800-\udfff]", "\ufffd", v).replace("\x00", "")
        s.encode("utf-8")
        return s
    if isinstance(v, dict):
        return {u8(k): u8(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [u8(x) for x in v]
    return v


def teraz():
    return datetime.now(timezone.utc).isoformat()


def cas_utc(v):
    """Cas z mosta ako okamih UTC. Len text ISO 8601 s casovym pasmom; neplatny cas alebo cas bez pasma je chybna
    odpoved mosta (neplatna_odpoved), nie potichu najmensi cas (v6, R15)."""
    if not isinstance(v, str) or not 10 <= len(v) <= 40:
        raise MostOdmietol("neplatna_odpoved", 200)
    try:
        d = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        raise MostOdmietol("neplatna_odpoved", 200) from None
    if d.tzinfo is None or d.utcoffset() is None:
        raise MostOdmietol("neplatna_odpoved", 200)
    return d.astimezone(timezone.utc)


def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


class ChybaBrany(ValueError):
    """Chyba so stabilnym kodom. Bot dostane text, audit len kod."""

    def __init__(self, kod, text=None):
        super().__init__(text or _t("chyba." + kod))
        self.kod = kod


class MostOdmietol(ValueError):
    """Most poziadavku odmietol: stabilny kod (pole code), HTTP stav a interny dovod pre audit (pole audit_reason)."""

    def __init__(self, kod, http, dovod=""):
        super().__init__(_t("chyba.nenajdene") if kod == "nenajdene" else _t("chyba.most", kod=kod, http=http))
        self.kod, self.http, self.dovod = kod, http, dovod


# ---------- kontext poziadavky ----------
# pripojenie, pod ktoreho predponou bezi poziadavka: {"id", "kod", "ip", "kanon"}; formular /token: {"resource", ...}
PRIPOJENIE = contextvars.ContextVar("nexus_pripojenie", default=None)
FORMULAR = contextvars.ContextVar("nexus_formular", default=None)
OPERACIA = contextvars.ContextVar("nexus_operacia", default="")
# B1: overeny kontext vnutorneho pripojenia (nastroj cez socket B1 od spustaca); inak kontext dava token OAuth
VNUTORNY = contextvars.ContextVar("nexus_b1", default=None)
UL = None   # Ulozisko (vytvori sa pri spusteni)


def povolena(identita):
    return bool(IDENTITA_RE.match(identita or "")) and (JADRO_NEXUS or not IDENTITY or identita in IDENTITY)


def _token():
    from mcp.server.auth.middleware.auth_context import get_access_token
    return get_access_token()


def kontext():
    """Overeny kontext volajuceho z tokenu: pripojenie, generacia, identita a uroven (mena aj stabilne id)."""
    c = VNUTORNY.get()
    if c is None:
        t = _token()
        c = (t.claims or {}) if t else {}
    if not c.get("pripojenie") or not povolena(c.get("identita")):
        raise ChybaBrany("bez_pripojenia")
    return c


def ja():
    return kontext()["identita"]


def over_pripojenie(k=None):
    """Pred kazdym zapisom aj citanim: pripojenie je stale spojene a ma tu istu generaciu (odvolanie zastavi aj rozpracovane)."""
    k = k or kontext()
    with UL.citaj() as db:
        r = db.execute("SELECT stav, generacia FROM pripojenia WHERE id = ?", (k["pripojenie"],)).fetchone()
    if not r or r["stav"] != "spojene" or r["generacia"] != k["generacia"]:
        raise ChybaBrany("pripojenie_odvolane")
    return k


def token_mosta():
    try:
        with open(MOST_TOKEN_SUBOR, encoding="utf-8") as f:
            k = f.read().strip()
    except OSError:
        k = ""
    if not k:
        raise ChybaBrany("most_nedostupny")
    return k


# ---------- audit: len overene id a pevne kody, nikdy volny text ani adresa ----------
AUDIT_HODNOTY = frozenset(("project", "thread", "to", "type", "action", "owner", "limit", "only_open", "len_priame", "tag", "dispatcher"))
AUDIT_ID = frozenset(("message_id", "reply_to", "task_id"))
ID_OBJEKTU_RE = re.compile(r"^(?:msg|task)_[0-9a-f]{8}(?:-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})?$")
SMEROVANIE_RE = re.compile(r"^[A-Za-z0-9_.:@+-]{1,80}$")


OVERENE_ID_RE = re.compile(r"^(?:idt|lvl|con)_[0-9a-f]{16,32}$")
AUDIT_ZNAME = frozenset(("update", "question", "reply", "handoff", "decision", "blocker", "info", "ack",
                         "accept", "start", "report", "note", "submit", "return", "approve", "cancel", "ja"))


def _smer(v):
    """Smerovacia hodnota do auditu (v6, R3 a R12). Priamo ide len hodnota overeneho tvaru: id objektu (msg_, task_),
    stabilne id (idt_, lvl_, con_) alebo znama hodnota z pevneho zoznamu (typ spravy, akcia ulohy). Vsetko ostatne
    (projekt, vlakno, adresat, ...) len ako odtlacok h:<16 hex>/<dlzka>: tajny retazec vlozeny do smerovacieho pola
    sa tak do auditu nedostane a odtlacok (sha256 tej istej hodnoty) staci na sparovanie."""
    if isinstance(v, bool) or isinstance(v, int):
        return v
    if isinstance(v, list):
        return [_smer(x) for x in v[:20]]
    s = str(v)
    if ID_OBJEKTU_RE.match(s) or OVERENE_ID_RE.match(s) or s in AUDIT_ZNAME:
        return s
    return "h:%s/%d" % (_sha(s)[:16], len(s))


def args_audit(kw):
    out = {}
    for k, v in kw.items():
        if k in ("bot", "idempotency_key"):
            continue
        if k in AUDIT_ID:
            out[k] = v if isinstance(v, str) and ID_OBJEKTU_RE.match(v) else "<%d zn>" % len(str(v))
        elif k in AUDIT_HODNOTY:
            out[k] = _smer(v)
        else:
            out[k] = "<%d zn>" % len(v if isinstance(v, str) else json.dumps(v, ensure_ascii=False))
    return out


# ---------- register botov a evidencia odoslanych (v ulozisku, podla stabilneho id identity) ----------
def boti():
    k = kontext()
    with UL.citaj() as db:
        reg = {r["tag"]: json.loads(r["data"]) for r in db.execute("SELECT tag, data FROM boti WHERE identita_id = ?", (k["identita_id"],))}
        d = db.execute("SELECT tag FROM dispecer WHERE identita_id = ?", (k["identita_id"],)).fetchone()
    return {"dispecer": d["tag"] if d else "", "boti": reg}


def over_bot(bot):
    if not bot or not ZNACKA_RE.match(bot):
        raise ChybaBrany("zla_znacka")
    if bot not in boti()["boti"]:
        raise ChybaBrany("neznamy_bot")
    return "%s:%s" % (ja(), bot)


def oznac(text, znacka):
    h = "[od: %s]" % znacka
    return text if text.startswith(h) else h + "\n" + text


def zakl_id(x):
    return (x or "").split("#")[0]


def zapis_odoslane(msg_id, bot, projekt, vlakno):
    k = kontext()
    with UL.transakcia() as db:
        db.execute("INSERT OR IGNORE INTO odoslane (msg, identita_id, bot, projekt, vlakno, ts) VALUES (?, ?, ?, ?, ?, ?)",
                   (zakl_id(msg_id), k["identita_id"], bot, projekt, vlakno, time.time()))


def ciel_spravy(m):
    """Komu z botov identity patri sprava: znacka [pre: identita:bot], adresat identita:bot, odpoved na nasu spravu,
    alebo jediny bot, ktory vo vlakne (projekt, vlakno) pisal."""
    k = kontext()
    i = k["identita"]
    x = re.search(r"\[pre:\s*" + re.escape(i) + r":([a-z0-9][a-z0-9-]{1,39})(?=[\],;\s])[^\]]*\]", m.get("text") or "")
    if x:
        return x.group(1)
    for adresat in m.get("to") or []:
        if isinstance(adresat, str) and adresat.startswith(i + ":") and ZNACKA_RE.match(adresat[len(i) + 1:]):
            return adresat[len(i) + 1:]
    with UL.citaj() as db:
        r = zakl_id(m.get("replyToMessageId"))
        if r:
            x = db.execute("SELECT bot FROM odoslane WHERE msg = ? AND identita_id = ?", (r, k["identita_id"])).fetchone()
            if x:
                return x["bot"]
        v = m.get("threadId")
        if v:
            b = [x["bot"] for x in db.execute("SELECT DISTINCT bot FROM odoslane WHERE identita_id = ? AND projekt IS ? AND vlakno = ?",
                                               (k["identita_id"], m.get("projectId"), v))]
            if len(b) == 1:
                return b[0]
    return ""


def pre_mna(m):
    """Priama sprava identity: adresat je identita alebo identita:znacka."""
    i = ja()
    return any(isinstance(a, str) and (a == i or a.startswith(i + ":")) for a in (m.get("to") or []))


# ---------- most Nexusu ----------
KOD_RE = re.compile(r"^[a-z0-9_]{1,40}$")
MAX_ODPOVED_MOSTA = 8 * 1024 * 1024


def _hlavicky_mosta(k, idem=None):
    h = {"X-Nexus-Identity": k["identita"], "X-Nexus-Identity-Id": k["identita_id"], "X-Nexus-Uroven": k["uroven"],
         "X-Nexus-Uroven-Id": k["uroven_id"], "X-Nexus-Pripojenie": k["pripojenie"], "X-Nexus-Generacia": str(k["generacia"]),
         "X-Nexus-Operacia": OPERACIA.get() or "-", "X-Nexus-Most-Token": token_mosta(), "Content-Type": "application/json; charset=utf-8"}
    if idem:
        h["Idempotency-Key"] = idem
    return h


async def _poziadavka_mosta(metoda, cesta, hlavicky, telo=None, timeout=40):
    """Poziadavka na most. Odpoved sa cita streamovane a citanie sa ukonci hned po prekroceni MAX_ODPOVED_MOSTA (strop
    chrani pamat uz pri prijimani, v6 N7). Kompresia sa nepyta ani neprijima. Uspech je len presne 200 s JSON objektom
    (v6 N6); polia overuju schemy nizsie."""
    obsah = None if telo is None else json.dumps(u8(telo), ensure_ascii=False).encode("utf-8")
    hl = dict(hlavicky, **{"Accept-Encoding": "identity"})
    strop = MAX_ODPOVED_MOSTA
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as c:
            async with c.stream(metoda, HUB_URL + cesta, content=obsah, headers=hl) as r:
                stav = r.status_code
                typ = r.headers.get("content-type", "").split(";")[0].strip().lower()
                if r.headers.get("content-encoding", "identity").strip().lower() not in ("", "identity"):
                    raise MostOdmietol("neplatna_odpoved", stav)
                dl = r.headers.get("content-length")
                if dl is not None and (not dl.strip().isdigit() or int(dl) > strop):
                    raise MostOdmietol("neplatna_odpoved", stav)
                buf = bytearray()
                async for kus in r.aiter_raw():
                    buf += kus
                    if len(buf) > strop:
                        raise MostOdmietol("neplatna_odpoved", stav)
    except httpx.HTTPError:
        raise MostOdmietol("most_nedostupny", 0)
    d = None
    if typ == "application/json":
        try:
            d = json.loads(bytes(buf).decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            d = None
    if stav >= 400:
        kod = str((d or {}).get("code") or "") if isinstance(d, dict) else ""
        dovod = str((d or {}).get("audit_reason") or "") if isinstance(d, dict) else ""
        raise MostOdmietol(kod if KOD_RE.match(kod) else "http_%d" % stav, stav, dovod if KOD_RE.match(dovod) else "")
    if stav != 200 or not isinstance(d, dict):
        raise MostOdmietol("neplatna_odpoved", stav)
    return d


async def hub(metoda, cesta, telo=None, idem=None):
    k = over_pripojenie()
    return await _poziadavka_mosta(metoda, cesta, _hlavicky_mosta(k, idem), telo)


def pole(d, kluc, typ, povinne=True):
    """Validacia odpovede mosta: pole daneho typu, inak stabilny kod neplatna_odpoved."""
    v = d.get(kluc)
    if v is None and not povinne:
        return None
    if not isinstance(v, typ) or isinstance(v, bool) and typ is not bool:
        raise MostOdmietol("neplatna_odpoved", 200)
    return v


KURZOR_RE = re.compile(r"^[A-Za-z0-9_.:+-]{1,200}$")


def _neplatna():
    return MostOdmietol("neplatna_odpoved", 200)


def _text_ok(v, prazdny=True):
    return isinstance(v, str) and (prazdny or v != "")


def _text_alebo_null(d, *kluce):
    return all(d.get(k) is None or isinstance(d.get(k), str) for k in kluce)


def _sprava_ok(m):
    """Schema spravy (TVAR-API, Sprava): id msg_, odosielatel, projekt a vlakno ako neprazdny text, text, adresati ako
    zoznam textov, nepovinne polia text alebo null, createdAt cas UTC s pasmom. Inak neplatna_odpoved (v6 N6, R15)."""
    if not isinstance(m, dict) or not isinstance(m.get("id"), str) or not ID_OBJEKTU_RE.match(zakl_id(m["id"])) \
            or not zakl_id(m["id"]).startswith("msg_"):
        raise _neplatna()
    if not all(_text_ok(m.get(k), False) for k in ("agentId", "projectId", "threadId")) or not _text_ok(m.get("text")) \
            or not _text_alebo_null(m, "sessionId", "type", "subject", "replyToMessageId"):
        raise _neplatna()
    if not isinstance(m.get("to"), list) or not all(isinstance(a, str) for a in m["to"]):
        raise _neplatna()
    cas_utc(m.get("createdAt"))
    return m


def _spravy(d, kluc="messages"):
    return [_sprava_ok(m) for m in pole(d, kluc, list)]


def _uloha_ok(t):
    """Schema ulohy (TVAR-API, GET /api/tasks): id task_, projekt, vlastnik a stav ako neprazdny text, nazov text,
    zadavatel a popis text alebo null, historia zoznam objektov, casy UTC s pasmom (acceptedAt aj null) (v6 N6, R15)."""
    if not isinstance(t, dict) or not isinstance(t.get("id"), str) or not ID_OBJEKTU_RE.match(t["id"]) or not t["id"].startswith("task_"):
        raise _neplatna()
    if not all(_text_ok(t.get(k), False) for k in ("projectId", "ownerAgentId", "status")) or not _text_ok(t.get("title")) \
            or not _text_alebo_null(t, "creatorAgentId", "description"):
        raise _neplatna()
    if not isinstance(t.get("history"), list) or not all(isinstance(h, dict) for h in t["history"]):
        raise _neplatna()
    cas_utc(t.get("createdAt"))
    cas_utc(t.get("updatedAt"))
    if t.get("acceptedAt") is not None:
        cas_utc(t["acceptedAt"])
    return t


def _kurzor_odpovede(d, kluc):
    """Pokracovaci kurzor: kluc musi v odpovedi byt (chybajuci kurzor nie je koniec zoznamu), hodnota je null alebo
    nepriehladny text v abecede kurzora (v6 N6). Vrati text alebo ''."""
    if kluc not in d:
        raise _neplatna()
    v = d[kluc]
    if v is not None and not (isinstance(v, str) and KURZOR_RE.match(v)):
        raise _neplatna()
    return v or ""


def _zapis_ok(r, kluc, predpona):
    """Odpoved zapisu: ok je presne true, id daneho druhu v tvare objektu, replayed je bool (v6 N6). Vrati (id, replayed)."""
    if r.get("ok") is not True or not isinstance(r.get("replayed"), bool):
        raise _neplatna()
    v = r.get(kluc)
    if not isinstance(v, str) or not ID_OBJEKTU_RE.match(v) or not v.startswith(predpona):
        raise _neplatna()
    return v, r["replayed"]


def _potvrdene(r):
    """Potvrdenie (ACK, akcia): ok musi byt presne true, inak neplatna_odpoved (v6 N6)."""
    if r.get("ok") is not True:
        raise _neplatna()
    return True


def _kontrola(v):
    try:
        v = int(v)
    except (TypeError, ValueError, OverflowError):
        return DALSIA_KONTROLA_S
    return v if 60 <= v <= 86400 else DALSIA_KONTROLA_S


async def nacitaj_spravu(message_id):
    """Sprava podla plneho id alebo jednoznacneho zaciatku msg_xxxxxxxx; jadro ju vrati len ak ju identita smie vidiet."""
    hl = zakl_id(message_id).strip().lower()
    if not ID_OBJEKTU_RE.match(hl) or not hl.startswith("msg_"):
        raise ChybaBrany("nenajdene")
    d = await hub("GET", "/api/messages/" + quote(hl, safe=""))   # mimo dosahu: most vrati 404 nenajdene, dovod ide do auditu
    m = pole(d, "message", dict)
    _spravy({"messages": [m]})
    return m


async def potvrd_po_odoslani(vys, msg_id):
    """ACK povodnej spravy po odoslani odpovede; vysledok ACK je oddeleny od vysledku zapisu."""
    vys["povodna"] = msg_id
    try:
        a = await hub("POST", "/api/messages/%s/ack" % quote(msg_id, safe=""), {"agentId": ja()})
        vys["ack_povodnej"] = _potvrdene(a)
    except (MostOdmietol, ChybaBrany) as e:
        vys["ack_povodnej"] = False
        vys["ack_chyba"] = e.kod
    return vys


def _evidencia(vys, msg_id, bot, projekt, vlakno):
    try:
        zapis_odoslane(msg_id, bot, projekt, vlakno)
        vys["evidencia"] = "ok"
    except Exception:
        vys["evidencia"] = "chyba"   # sprava JE ulozena v jadre; evidencia sluzi len na priradenie odpovedi botovi


class BranaMCP(FastMCP):
    async def list_tools(self):
        vlastne = await super().list_tools()
        return [x.model_copy(update={"description": x.description[:1000]}) if x.description and len(x.description) > 1000 else x
                for x in vlastne]


# ---------- OAuth 2.1 pod predponou pripojenia ----------
from mcp.server.auth.provider import (OAuthAuthorizationServerProvider, AuthorizationCode, RefreshToken, AccessToken,
                                      construct_redirect_uri, RegistrationError, AuthorizeError, TokenError)
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

# stropy dynamickej registracie (pole po poli), aby jeden klient nezaplnil stav
DCR_MAX_JSON, DCR_MAX_POLE, DCR_MAX_URI = 8192, 200, 5


def _url(x):
    try:
        return str(AnyHttpUrl(str(x or ""))).removesuffix("/")
    except Exception:
        return ""


def stav_riadku(r, t=None):
    """nove | spojene | odvolane | vyprsane."""
    if r["stav"] == "nove" and r["plati_do"] < (t or time.time()):
        return "vyprsane"
    return r["stav"]


def odmietnutia(fn):
    """Metoda OAuth: Odmietnutie z transakcie (zmena a audit uz su potvrdene) -> povodna chyba SDK."""
    import functools

    @functools.wraps(fn)
    async def obal(*a, **kw):
        try:
            return await fn(*a, **kw)
        except Odmietnutie as e:
            raise e.chyba
    return obal


class BranaOAuth(OAuthAuthorizationServerProvider):
    """Vsetko sa viaze na pripojenie, pod ktoreho predponou poziadavka prisla. Kazda zmena = jedna transakcia s auditom."""

    @staticmethod
    def podla_kodu(kod):
        """Riadok pripojenia, ktoreho adresa plati (nove v lehote alebo spojene), inak None."""
        with UL.citaj() as db:
            r = db.execute("SELECT * FROM pripojenia WHERE kod_hash = ?", (_sha(kod),)).fetchone()
        return r if r and stav_riadku(r) in ("nove", "spojene") else None

    @staticmethod
    def _akt(db, stavy=("nove", "spojene")):
        akt = PRIPOJENIE.get()
        if not akt:
            return None
        r = db.execute("SELECT * FROM pripojenia WHERE id = ?", (akt["id"],)).fetchone()
        return r if r and stav_riadku(r) in stavy else None

    @staticmethod
    def _audit_z(udalost, ok, **kw):
        akt = PRIPOJENIE.get() or {}
        z = {"udalost": udalost, "ok": ok, "op": OPERACIA.get() or "-", "pripojenie": akt.get("id"), "ip": akt.get("ip")}
        z.update(kw)
        return z

    def audit(self, udalost, ok, **kw):
        akt = PRIPOJENIE.get() or {}
        UL.audit(udalost, self._audit_z(udalost, ok, **kw), akt.get("id"))

    @staticmethod
    def _zahod(db, pid, okrem_klienta=None):
        """Kody, tokeny a klienti pripojenia prec (okrem jedneho klienta a jeho tokenov). Vrati pocet zahodenych tokenov."""
        db.execute("DELETE FROM kody WHERE pripojenie = ?", (pid,))
        n = db.execute("DELETE FROM tokeny WHERE pripojenie = ? AND client_id IS NOT ?", (pid, okrem_klienta)).rowcount
        db.execute("DELETE FROM klienti WHERE pripojenie = ? AND client_id IS NOT ?", (pid, okrem_klienta))
        return n

    # ----- klienti -----
    async def get_client(self, client_id):
        akt = PRIPOJENIE.get()
        if not akt or not isinstance(client_id, str) or len(client_id) > 200:
            return None
        with UL.citaj() as db:
            r = db.execute("SELECT data, verejny FROM klienti WHERE client_id = ? AND pripojenie = ?", (client_id, akt["id"])).fetchone()
            povolene = redirect_povolene(db) if r else set()
        if not r:
            return None
        c = OAuthClientInformationFull.model_validate(json.loads(r["data"]))
        # Adresy navratu podla aktualneho zjednotenia env ∪ sprievodca: verejny klient ma cele zjednotenie, klient DCR len
        # svoje registrovane adresy, ktore su este povolene. Odobrata adresa tak prestane platit aj pre /authorize (SDK
        # vrati 400 bez presmerovania).
        uri = sorted(povolene) if r["verejny"] else [str(u) for u in (c.redirect_uris or []) if str(u) in povolene]
        return c.model_copy(update={"redirect_uris": [_URL.validate_python(u) for u in uri] or None})

    @odmietnutia
    async def register_client(self, client_info):
        data = client_info.model_dump(mode="json", exclude_none=True)
        uri = [str(u) for u in (client_info.redirect_uris or [])]
        if (len(json.dumps(data)) > DCR_MAX_JSON or len(uri) > DCR_MAX_URI
                or any(isinstance(v, str) and len(v) > DCR_MAX_POLE and k not in ("client_secret",) for k, v in data.items())):
            self.audit("oauth-registracia", False, kod="metadata_privelke")
            raise RegistrationError(error="invalid_client_metadata", error_description="client metadata too large")
        with UL.transakcia() as db:
            povolene = redirect_povolene(db)
            if redirect_mimo(uri, povolene):
                UL.audit_v(db, "oauth-registracia", self._audit_z("oauth-registracia", False, kod="redirect_nenastaveny" if not povolene
                                                                  else "redirect_mimo_zoznamu"), (PRIPOJENIE.get() or {}).get("id"))
                raise Odmietnutie(RegistrationError(error="invalid_redirect_uri", error_description="redirect_uri not allowed"))
            r = self._akt(db, ("nove",))
            if not r:
                UL.audit_v(db, "oauth-registracia", self._audit_z("oauth-registracia", False, kod="pripojenie_nie_je_nove"), (PRIPOJENIE.get() or {}).get("id"))
                raise Odmietnutie(RegistrationError(error="invalid_client_metadata", error_description="connection already established"))
            n = db.execute("SELECT COUNT(*) FROM klienti WHERE pripojenie = ?", (r["id"],)).fetchone()[0]
            if n >= MAX_KLIENTOV:
                UL.audit_v(db, "oauth-registracia", self._audit_z("oauth-registracia", False, kod="strop_klientov"), r["id"])
                raise Odmietnutie(RegistrationError(error="invalid_client_metadata", error_description="client limit reached for this connection"))
            db.execute("INSERT INTO klienti (client_id, pripojenie, data, ts, verejny) VALUES (?, ?, ?, ?, 0)",
                       (client_info.client_id, r["id"], json.dumps(data), time.time()))
            UL.audit_v(db, "oauth-registracia", self._audit_z("oauth-registracia", True, klient=client_info.client_id), r["id"])

    # ----- autorizacia -----
    @odmietnutia
    async def authorize(self, client, params):
        akt = PRIPOJENIE.get() or {}
        resource = params.resource
        if (RESOURCE_POVINNY and not resource) or (resource and _url(resource) != _url(akt.get("kanon"))):
            self.audit("oauth-autorizacia", False, kod="zly_resource", klient=client.client_id)
            raise AuthorizeError(error="invalid_request", error_description="resource is not this connection")
        with UL.transakcia() as db:
            r = self._akt(db, ("nove",))
            if not r:
                UL.audit_v(db, "oauth-autorizacia", self._audit_z("oauth-autorizacia", False, kod="pripojenie_nie_je_nove", klient=client.client_id), akt.get("id"))
                raise Odmietnutie(AuthorizeError(error="access_denied", error_description="connection already established"))
            stare = [x["hash"] for x in db.execute("SELECT hash FROM kody WHERE pripojenie = ? ORDER BY exp", (r["id"],))]
            for h in stare[:max(0, len(stare) + 1 - MAX_KODOV)]:
                db.execute("DELETE FROM kody WHERE hash = ?", (h,))
            kod = secrets.token_urlsafe(32)
            data = {"scopes": params.scopes or ["mcp"], "code_challenge": params.code_challenge, "redirect_uri": str(params.redirect_uri),
                    "explicit": params.redirect_uri_provided_explicitly}
            db.execute("INSERT INTO kody (hash, pripojenie, generacia, client_id, data, exp) VALUES (?, ?, ?, ?, ?, ?)",
                       (_sha(kod), r["id"], r["generacia"], client.client_id, json.dumps(data), time.time() + KOD_TTL))
            UL.audit_v(db, "oauth-autorizacia", self._audit_z("oauth-autorizacia", True, klient=client.client_id, generacia=r["generacia"]), r["id"])
        return construct_redirect_uri(str(params.redirect_uri), code=kod, state=params.state)

    async def load_authorization_code(self, client, authorization_code):
        """Len nacitanie: kod sa NESPOTREBUJE (SDK potom overi redirect_uri a PKCE); spotrebuje sa az v exchange_authorization_code."""
        with UL.citaj() as db:
            r = self._akt(db, ("nove",))
            d = db.execute("SELECT * FROM kody WHERE hash = ?", (_sha(authorization_code),)).fetchone()
        if not r or not d or d["pripojenie"] != r["id"] or d["client_id"] != client.client_id or d["exp"] < time.time() \
                or d["generacia"] != r["generacia"]:
            return None
        x = json.loads(d["data"])
        if x["redirect_uri"] not in redirect_povolene():
            return None
        return AuthorizationCode(code=authorization_code, scopes=x["scopes"], expires_at=d["exp"], client_id=d["client_id"],
                                 code_challenge=x["code_challenge"], redirect_uri=x["redirect_uri"],
                                 redirect_uri_provided_explicitly=x["explicit"], resource=ZDROJ)

    def _resource_formulara(self, akt):
        f = FORMULAR.get() or {}
        res = f.get("resource")
        return not res or _url(res) == _url(akt.get("kanon"))

    def _vydaj(self, db, r, client_id, scopes, seria=None):
        at, rt = secrets.token_urlsafe(32), secrets.token_urlsafe(40)
        seria = seria or nove_id("ser_")
        t = time.time()
        for druh, tok, ttl in (("at", at, AT_TTL), ("rt", rt, RT_TTL)):
            db.execute("INSERT INTO tokeny (hash, druh, pripojenie, generacia, client_id, seria, scopes, zdroj_hash, exp) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (_sha(tok), druh, r["id"], r["generacia"], client_id, seria, json.dumps(scopes), r["zdroj_hash"], t + ttl))
        return OAuthToken(access_token=at, token_type="Bearer", expires_in=AT_TTL, refresh_token=rt, scope=" ".join(scopes)), seria

    @odmietnutia
    async def exchange_authorization_code(self, client, authorization_code):
        """Jedna transakcia: kod este existuje a sedi (klient, pripojenie, generacia, lehota, resource) -> spotrebuje sa,
        pripojenie sa spoji, ostatne kody, klienti a tokeny pripojenia idu prec, vyda sa jedina dvojica tokenov."""
        akt = PRIPOJENIE.get() or {}
        if not self._resource_formulara(akt):
            self.audit("oauth-token", False, kod="zly_resource", klient=client.client_id)
            raise TokenError(error="invalid_request", error_description="resource is not this connection")
        with UL.transakcia() as db:
            r = self._akt(db, ("nove",))
            h = _sha(authorization_code.code)
            d = db.execute("SELECT * FROM kody WHERE hash = ?", (h,)).fetchone()
            if not r or not d or d["pripojenie"] != r["id"] or d["client_id"] != client.client_id or d["exp"] < time.time() \
                    or d["generacia"] != r["generacia"] or not povolena(r["identita"]) or r["zdroj_hash"] != _sha(akt.get("kanon") or "") \
                    or json.loads(d["data"])["redirect_uri"] not in redirect_povolene(db):
                UL.audit_v(db, "oauth-token", self._audit_z("oauth-token", False, kod="vymena_neplati", klient=client.client_id), akt.get("id"))
                raise Odmietnutie(TokenError(error="invalid_grant", error_description="code or connection no longer valid"))
            db.execute("DELETE FROM kody WHERE hash = ?", (h,))
            db.execute("UPDATE pripojenia SET stav = 'spojene', spojene = ?, klient = ?, ip = ? WHERE id = ?",
                       (time.time(), client.client_id, (akt.get("ip") or "")[:64], r["id"]))
            self._zahod(db, r["id"], okrem_klienta=client.client_id)
            tok, seria = self._vydaj(db, r, client.client_id, authorization_code.scopes)
            UL.audit_v(db, "oauth-token", self._audit_z("oauth-token", True, klient=client.client_id, generacia=r["generacia"], seria=seria,
                                                        identita_id=r["identita_id"], uroven_id=r["uroven_id"]), r["id"])
        if os.environ.get("NEXUS_MOST_ULOZISKO") == "nexus":
            # Publish the connection only after OAuth's local commit. The first MCP call retries
            # presence if the bridge was temporarily unavailable. No credential is sent as data.
            k = {key: r[key] for key in ("identita", "identita_id", "uroven", "uroven_id", "generacia")}
            k["pripojenie"] = r["id"]
            try:
                await _poziadavka_mosta("GET", "/api/state", _hlavicky_mosta(k), timeout=3)
            except (MostOdmietol, ChybaBrany):
                pass
        return tok

    def _token_plati(self, db, d, r, client_id=None):
        """Token plati: nevyprsal, patri k pripojeniu tejto predpony, ktore je spojene, ma rovnaku generaciu a kanonicku adresu."""
        akt = PRIPOJENIE.get() or {}
        if not d or not r or d["exp"] < time.time() or (client_id is not None and d["client_id"] != client_id):
            return False
        return (d["pripojenie"] == r["id"] and r["stav"] == "spojene" and d["generacia"] == r["generacia"] and povolena(r["identita"])
                and d["zdroj_hash"] == r["zdroj_hash"] == _sha(akt.get("kanon") or ""))

    def identita_obnovovacieho(self, refresh_token, client_id):
        """Stabilne id identity platneho obnovovacieho tokenu (pre straz), inak ''."""
        if not refresh_token:
            return ""
        with UL.citaj() as db:
            r = self._akt(db, ("spojene",))
            d = db.execute("SELECT * FROM tokeny WHERE hash = ? AND druh = 'rt'", (_sha(refresh_token),)).fetchone()
            return r["identita_id"] if self._token_plati(db, d, r, client_id) else ""

    @staticmethod
    def _pouzity_moj(u, r, client_id):
        """Zaznam spotrebovaneho RT patri tomuto klientovi a tomuto pripojeniu (rovnaka generacia aj zdroj)? (N4)"""
        akt = PRIPOJENIE.get() or {}
        return bool(u and r and u["client_id"] and u["client_id"] == client_id and u["pripojenie"] == r["id"] == akt.get("id")
                    and u["generacia"] == r["generacia"] and u["zdroj_hash"] == r["zdroj_hash"])

    async def load_refresh_token(self, client, refresh_token):
        with UL.citaj() as db:
            r = self._akt(db, ("spojene",))
            d = db.execute("SELECT * FROM tokeny WHERE hash = ? AND druh = 'rt'", (_sha(refresh_token),)).fetchone()
            if d is None:
                u = db.execute("SELECT * FROM pouzite_rt WHERE hash = ?", (_sha(refresh_token),)).fetchone()
                if self._pouzity_moj(u, r, client.client_id):
                    # opakovane pouzitie TYM ISTYM klientom na TOM ISTOM pripojeni: SDK by vratil chybu; seria sa zneplatni
                    # v exchange - preto vratime "platny" tvar. Cudzi klient alebo pripojenie dostane len neplatny token (N4).
                    return RefreshToken(token=refresh_token, client_id=u["client_id"], scopes=["mcp"], expires_at=int(time.time()) + 60)
            if not self._token_plati(db, d, r, client.client_id):
                return None
        return RefreshToken(token=refresh_token, client_id=d["client_id"], scopes=json.loads(d["scopes"]), expires_at=int(d["exp"]))

    @odmietnutia
    async def exchange_refresh_token(self, client, refresh_token, scopes):
        """Rotacia: stary obnovovaci token sa zapise medzi spotrebovane. Jeho opakovane predlozenie zneplatni celu seriu
        (aj prijatie pristupove tokeny). Vsetko v jednej transakcii."""
        akt = PRIPOJENIE.get() or {}
        h = _sha(refresh_token.token)
        if not self._resource_formulara(akt):
            self.audit("oauth-obnova", False, kod="zly_resource", klient=client.client_id)
            raise TokenError(error="invalid_request", error_description="resource is not this connection")
        with UL.transakcia() as db:
            u = db.execute("SELECT * FROM pouzite_rt WHERE hash = ?", (h,)).fetchone()
            if u and not self._pouzity_moj(u, self._akt(db, ("spojene",)), client.client_id):
                UL.audit_v(db, "oauth-obnova", self._audit_z("oauth-obnova", False, kod="cudzi_spotrebovany_token", klient=client.client_id),
                           akt.get("id"))
                raise Odmietnutie(TokenError(error="invalid_grant", error_description="refresh token not valid"))
            if u:
                n = db.execute("DELETE FROM tokeny WHERE seria = ?", (u["seria"],)).rowcount
                UL.audit_v(db, "oauth-obnova", self._audit_z("oauth-obnova", False, kod="opakovany_obnovovaci_token", klient=client.client_id,
                                                             seria=u["seria"], zneplatnenych=n), u["pripojenie"])
                raise Odmietnutie(TokenError(error="invalid_grant", error_description="refresh token reuse detected; session revoked"))
            r = self._akt(db, ("spojene",))
            d = db.execute("SELECT * FROM tokeny WHERE hash = ? AND druh = 'rt'", (h,)).fetchone()
            if not self._token_plati(db, d, r, client.client_id):
                UL.audit_v(db, "oauth-obnova", self._audit_z("oauth-obnova", False, kod="obnovovaci_token_neplati", klient=client.client_id), akt.get("id"))
                raise Odmietnutie(TokenError(error="invalid_grant", error_description="refresh token not valid"))
            db.execute("DELETE FROM tokeny WHERE hash = ?", (h,))
            db.execute("INSERT OR REPLACE INTO pouzite_rt (hash, seria, pripojenie, exp, client_id, generacia, zdroj_hash) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (h, d["seria"], d["pripojenie"], time.time() + POUZITE_RT_TTL, d["client_id"], d["generacia"], d["zdroj_hash"]))
            povodne = json.loads(d["scopes"])
            nove = [s for s in (scopes or povodne) if s in povodne] or povodne
            tok, _ = self._vydaj(db, r, client.client_id, nove, seria=d["seria"])
            UL.audit_v(db, "oauth-obnova", self._audit_z("oauth-obnova", True, klient=client.client_id, seria=d["seria"], generacia=r["generacia"]), r["id"])
        return tok

    async def load_access_token(self, token):
        with UL.citaj() as db:
            r = self._akt(db, ("spojene",))
            d = db.execute("SELECT * FROM tokeny WHERE hash = ? AND druh = 'at'", (_sha(token),)).fetchone()
            if not self._token_plati(db, d, r):
                return None
        return AccessToken(token=token, client_id=d["client_id"], scopes=json.loads(d["scopes"]), expires_at=int(d["exp"]), resource=ZDROJ,
                           subject="%s|%s" % (r["uroven_id"], r["identita_id"]),
                           claims={"pripojenie": r["id"], "generacia": r["generacia"], "identita": r["identita"], "identita_id": r["identita_id"],
                                   "uroven": r["uroven"], "uroven_id": r["uroven_id"], "seria": d["seria"], "klient": d["client_id"]})

    async def revoke_token(self, token):
        """Revokacia (RFC 7009) zneplatni celu seriu tokenu (pristupove aj obnovovacie) v jednej transakcii. Spotrebovany
        RT (uz nie je v tokeny) zneplatni svoju zivu seriu tiez, ak patri tomu istemu klientovi a pripojeniu (N4)."""
        with UL.transakcia() as db:
            d = db.execute("SELECT * FROM tokeny WHERE hash = ?", (_sha(token.token),)).fetchone()
            if d is None:
                u = db.execute("SELECT * FROM pouzite_rt WHERE hash = ?", (_sha(token.token),)).fetchone()
                if self._pouzity_moj(u, self._akt(db, ("spojene",)), getattr(token, "client_id", None)):
                    d = {"seria": u["seria"], "client_id": u["client_id"], "pripojenie": u["pripojenie"]}
            if d:
                n = db.execute("DELETE FROM tokeny WHERE seria = ?", (d["seria"],)).rowcount
                UL.audit_v(db, "oauth-revokacia", self._audit_z("oauth-revokacia", True, klient=d["client_id"], seria=d["seria"], zneplatnenych=n),
                           d["pripojenie"])


OAUTH = BranaOAuth()


# ---------- MCP server ----------
# v6 R3: kniznice HTTP nezapisuju URL poziadaviek. httpx na urovni INFO zapisuje celu adresu poziadavky na most
# (projekt, vlakno, kurzor, id identity v ceste); FastMCP nastavuje korenovy log na INFO, takze by to islo do journald.
# Pristupovy log Uvicornu je vypnuty v hlavna(); cesta pod /p/ nesie kod adresy.
for _kniznica in ("httpx", "httpcore", "uvicorn.access"):
    logging.getLogger(_kniznica).setLevel(logging.WARNING)

mcp = BranaMCP("nexus-brana-boti", auth_server_provider=OAUTH,
    auth=AuthSettings(issuer_url=VEREJNA, resource_server_url=ZDROJ, validate_token_resource=True, required_scopes=["mcp"],
                      client_registration_options=ClientRegistrationOptions(enabled=True, valid_scopes=["mcp"], default_scopes=["mcp"]),
                      revocation_options=RevocationOptions(enabled=True)),
    instructions=_t("mcp.pokyny"),
    host="127.0.0.1", port=PORT, stateless_http=True, json_response=True)


# ---------- jadro: autorita urovni a identit ----------
async def jadro_autorizuj(subjekt, operacia, uroven="", identita="", pripojenie=None):
    """POST /api/levels/authorize. Vrati odpoved jadra (allowed True/False). Nedostupne jadro, ina odpoved ako 200 JSON
    alebo zly tvar = vynimka (fail-closed: brana nic nepovoli)."""
    telo = {"principal": subjekt, "operation": operacia, "level": uroven, "identity": identita, "connection": pripojenie,
            "operation_id": OPERACIA.get() or "-"}
    d = await _poziadavka_mosta("POST", "/api/levels/authorize", {"X-Nexus-Most-Token": token_mosta(), "Content-Type": "application/json"},
                                telo, timeout=15)
    if not isinstance(d.get("allowed"), bool):
        raise MostOdmietol("neplatna_odpoved", 200)
    if d["allowed"]:
        if operacia == "list" and not uroven and d.get("level") is None:   # stav bez urovne: vsetky urovne principala
            d["level"] = {"id": "-", "name": "-"}
        for kluc in ("level",) + (("identity",) if operacia != "list" else ()):
            x = d.get(kluc)
            if not isinstance(x, dict) or not STABILNE_ID_RE.match(str(x.get("id") or "")) or not isinstance(x.get("name"), str):
                raise MostOdmietol("neplatna_odpoved", 200)
        if operacia == "list" and not (isinstance(d.get("visible_level_ids"), list) and all(isinstance(x, str) for x in d["visible_level_ids"])):
            raise MostOdmietol("neplatna_odpoved", 200)
    return d


async def jadro_odvolanie(pid, generacia):
    """Oznami jadru odvolanie pripojenia (zapisy s touto alebo starsou generaciou most odmietne). Oznamene je len po
    overenom potvrdeni jadra (200, JSON, ok == true); vsetko ostatne je neoznamene a ostava vo fronte (N1)."""
    try:
        d = await _poziadavka_mosta("POST", "/api/connections/revoke", {"X-Nexus-Most-Token": token_mosta(), "Content-Type": "application/json"},
                                    {"connection": pid, "revoked_generation": generacia}, timeout=15)
        return "oznamene" if isinstance(d, dict) and d.get("ok") is True else "neoznamene"
    except Exception:
        return "neoznamene"


async def dorucuj_odvolania(len_tieto=None):
    """Prejde trvaly front cakajuce_odvolania (vsetko alebo len dane pripojenia) a kazde odvolanie oznami jadru. Riadok
    sa zmaze az po overenom potvrdeni; neuspech zvysi pocet pokusov a ostava na dalsie kolo (aj po restarte).
    Vrati {pripojenie: oznamene|neoznamene}."""
    with UL.citaj() as db:
        riadky = [dict(r) for r in db.execute("SELECT pripojenie, generacia FROM cakajuce_odvolania ORDER BY zalozene LIMIT 200")]
    vys = {}
    for r in riadky:
        if len_tieto is not None and r["pripojenie"] not in len_tieto:
            continue
        v = await jadro_odvolanie(r["pripojenie"], r["generacia"])
        vys[r["pripojenie"]] = v
        with UL.transakcia() as db:
            if v == "oznamene":
                db.execute("DELETE FROM cakajuce_odvolania WHERE pripojenie = ? AND generacia = ?", (r["pripojenie"], r["generacia"]))
            else:
                db.execute("UPDATE cakajuce_odvolania SET pokusov = pokusov + 1, posledny = ?, kod = ? WHERE pripojenie = ?",
                           (time.time(), v, r["pripojenie"]))
            UL.audit_v(db, "odvolanie-jadru", {"ok": v == "oznamene", "pripojenie": r["pripojenie"], "generacia": r["generacia"]}, r["pripojenie"])
    return vys


# ---------- riadiaci socket: jeden riadok JSON poziadavka, jeden riadok JSON odpoved ----------
def _platnost(v):
    """Platnost adresy: chyba = predvolena; inak LEN cele cislo (nie bool, nie desatinne, nie text) 1-86400 s."""
    if v is None:
        return PLATNOST_S
    if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 86400:
        raise ChybaBrany("zla-platnost")
    return v


def _verejny_vypis(r, t, posl):
    st = stav_riadku(r, t)
    return {"pripojenie": r["id"], "identita": r["identita"], "uroven": r["uroven"], "stav": st, "generacia": r["generacia"],
            "zalozene": _iso(r["zalozene"]), "plati_do": _iso(r["plati_do"]) if st in ("nove", "vyprsane") else None,
            "spojene": _iso(r["spojene"]) if r["spojene"] else None, "klient": r["klient"], "ip": r["ip"],
            "odvolane": _iso(r["odvolane"]) if r["odvolane"] else None, "odvolal": json.loads(r["odvolal"]).get("uroven") if r["odvolal"] else None,
            "nahrada_za": r["nahrada_za"], "nahradene_cim": r["nahradene_cim"], "verejny_klient": r["verejny_klient"],
            "posledne_volanie": dict(posl[r["id"]], ts=_iso(posl[r["id"]]["ts"])) if r["id"] in posl else None}


def redirect_sprievodca(db):
    return sorted(r["adresa"] for r in db.execute("SELECT adresa FROM redirect_sprievodca"))


def redirect_zoznam(sprievodca):
    """Zjednoteny zoznam {adresa, zdroj}, zoradeny podla adresy; adresa v oboch zdrojoch raz, so zdrojom env."""
    z = {a: "env" for a in REDIRECT_ENV}
    for a in sprievodca:
        z.setdefault(a, "sprievodca")
    return [{"adresa": a, "zdroj": z[a]} for a in sorted(z)]


def redirect_revizia(zoznam, sprievodca):
    """Revizia = prvych 16 hex zo sha256 zjednoteneho zoznamu so zdrojmi a zoznamu sprievodcu (zmeni ju zmena env po
    restarte aj zmena sprievodcu, ktoru zjednoteny zoznam neukaze, lebo adresu prekryva env)."""
    return hashlib.sha256(json.dumps({"zoznam": zoznam, "sprievodca": sorted(sprievodca)}, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()[:16]


def redirect_povolene(db=None):
    if db is None:
        with UL.citaj() as d:
            return set(REDIRECT_ENV) | set(redirect_sprievodca(d))
    return set(REDIRECT_ENV) | set(redirect_sprievodca(db))


def redirect_mimo(uri, povolene):
    """Kontrola registracie klienta (register_client aj skuska pred zapisom): ziadna adresa alebo adresa mimo zoznamu."""
    return not uri or [u for u in uri if u not in povolene]


def pkce_s256(verifier):
    """Rovnaky vypocet ako SDK pri /token (mcp.server.auth.handlers.token): base64url(sha256(verifier)) bez '='."""
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")


class _SkuskaPoskytovatel:
    """Poskytovatel len pre skusku pred zapisom: jeden docasny klient a jeden kod v pamati, nic sa neuklada."""

    def __init__(self, klient, kod):
        self.klient, self.kod = klient, kod

    async def get_client(self, client_id):
        return self.klient if client_id == self.klient.client_id else None

    async def load_authorization_code(self, client, code):
        return self.kod if code == self.kod.code else None

    async def exchange_authorization_code(self, client, code):
        return OAuthToken(access_token="skuska", token_type="Bearer")


async def _skuska_token(poskytovatel, formular):
    """Ostry TokenHandler SDK (ten isty kod ako /token) nad formularom v pamati; vrati (status, telo JSON)."""
    from starlette.requests import Request
    from mcp.server.auth.handlers.token import TokenHandler
    from mcp.server.auth.middleware.client_auth import ClientAuthenticator
    telo = urlencode(formular).encode("ascii")
    vydane = False

    async def prijmi():
        nonlocal vydane
        if vydane:
            return {"type": "http.disconnect"}
        vydane = True
        return {"type": "http.request", "body": telo, "more_body": False}
    scope = {"type": "http", "method": "POST", "path": "/token", "raw_path": b"/token", "query_string": b"",
             "headers": [(b"content-type", b"application/x-www-form-urlencoded"), (b"content-length", str(len(telo)).encode())]}
    h = TokenHandler(provider=poskytovatel, client_authenticator=ClientAuthenticator(poskytovatel))
    odp = await h.handle(Request(scope, prijmi))
    return odp.status_code, json.loads(odp.body)


async def redirect_skuska(adresa, povolene):
    """Skuska pred zapisom (v pamati, bez siete, bez klienta, kodu a tokenu v ulozisku), tie iste funkcie ako ostry tok:
    register (kontrola docasneho klienta DCR), authorize (validate_redirect_uri a construct_redirect_uri SDK; povodny
    dotaz presne zachovany, code a state raz), token (ostry TokenHandler SDK: spravny verifier prejde, zly nie).
    True = presla. Klienta na adrese neoveruje: brana sa na cudziu adresu nepripaja (SSRF)."""
    try:
        info = OAuthClientInformationFull(client_id="nxc_skuska", redirect_uris=[adresa], grant_types=["authorization_code"],
                                          response_types=["code"], token_endpoint_auth_method="none", scope="mcp")
        if redirect_mimo([str(u) for u in (info.redirect_uris or [])], povolene):
            return False
        uri = str(info.validate_redirect_uri(_URL.validate_python(adresa)))
        if uri != adresa:
            return False
        kod, state = secrets.token_urlsafe(32), secrets.token_urlsafe(16)
        # povodny dotaz musi zostat bajtovo rovnaky (SDK ho rozlozi a znova zakoduje); za nim presne code a state
        if not redirect_dotaz_zachovany(uri, kod, state):
            return False
        verifier = secrets.token_urlsafe(48)
        posk = _SkuskaPoskytovatel(info, AuthorizationCode(
            code=kod, scopes=["mcp"], expires_at=time.time() + 60, client_id=info.client_id, code_challenge=pkce_s256(verifier),
            redirect_uri=_URL.validate_python(adresa), redirect_uri_provided_explicitly=True, resource=ZDROJ))
        zaklad = {"grant_type": "authorization_code", "code": kod, "redirect_uri": adresa, "client_id": info.client_id}
        dobre = await _skuska_token(posk, dict(zaklad, code_verifier=verifier))
        zle = await _skuska_token(posk, dict(zaklad, code_verifier=verifier[:-1] + ("A" if verifier[-1] != "A" else "B")))
        return dobre[0] == 200 and zle == (400, {"error": "invalid_grant", "error_description": "incorrect code_verifier"})
    except Exception:
        return False


def _verejny_klient(db, pid):
    """Vopred urceny verejny klient (bez tajomstva, PKCE povinne) pre pripojenie; vrati client_id. Adresy navratu sa
    berú pri kazdom citani klienta zo zjednoteneho zoznamu (get_client), tu len stav pri zalozeni."""
    povolene = redirect_povolene(db)
    if not povolene:
        # v tej istej zapisovej transakcii: bez adresy sa verejny klient ani pripojenie nezalozi (ROLLBACK)
        raise ChybaBrany("bot_redirect_missing")
    cid = nove_id("nxc_")
    data = {"client_id": cid, "client_name": "nexus-verejny-klient", "redirect_uris": sorted(povolene),
            "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"], "token_endpoint_auth_method": "none",
            "scope": "mcp", "client_id_issued_at": int(time.time())}
    db.execute("INSERT INTO klienti (client_id, pripojenie, data, ts, verejny) VALUES (?, ?, ?, ?, 1)", (cid, pid, json.dumps(data), time.time()))
    return cid


OPERACIE_RIADENIA = ("stav", "pripoj", "odvolaj", "obnov", "zaloz", "redirect_stav", "redirect_nastav")
OPERACIE_KONZOLY = ("stav", "zaloz", "odvolaj", "obnov", "redirect_stav", "redirect_nastav")
REVIZIA_RE = re.compile(r"^[0-9a-f]{16}$")
POZIADAVKA_RE = re.compile(r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
UROVEN_ID_RE = re.compile(r"^lvl_[0-9a-f]{16}$")
TYPY_BOTA = ("grok-bot", "mcp", TYP_B1)
# chyba mosta pri zalozeni bota -> stabilny kod riadenia
MOST_ZALOZ = {"request_conflict": "ina-poziadavka", "meno_obsadene": "meno-obsadene", "zle_meno": "zle-meno",
              "zly_typ": "zly-typ", "neznama_uroven": "neznama-uroven", "nepovolene_uid": "nepovolene-uid",
              "nepodporovane": "nepodporovane"}


def _jazyk(v):
    """Jazyk textov pre bota: None = bez textov; inak len sk | cs | en."""
    if v is None or v is False:
        return None
    if v not in JAZYKY_TEXTOV:
        raise ChybaBrany("zly-jazyk")
    return v


def _generacia(v):
    """Ocakavana generacia pripojenia od volajuceho (None = bez kontroly), inak cele cislo 1-999999999."""
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 999999999:
        raise ChybaBrany("zla-generacia")
    return v


async def redirect_nastav(p, subjekt, z, zle):
    """Mení len cast sprievodcu (0-5 adries), cast env nikdy. Autorizacia (variant A s poistkou): len cez konzolu,
    za_uid vo vyslovne nastavenej NEXUS_BRANA_VLASTNIK_UID, potom jadro (list bez urovne = vlastnik konzoly)."""
    if subjekt.get("cez") != "konzola":
        return zle("nepovolene-uid")
    if not VLASTNIK_UID_VYSLOVNE:
        return zle("vlastnik-nenastaveny")
    za_uid = subjekt.get("uid")
    if type(za_uid) is not int or za_uid <= 0 or za_uid not in VLASTNIK_UID_VYSLOVNE:
        return zle("nepovolene-uid")
    d = await jadro_autorizuj(subjekt, "list")
    if not d["allowed"]:
        return zle("cudzia-uroven", jadro=str(d.get("code") or "-"))
    nove, rev = p.get("redirect"), p.get("revizia")
    if not isinstance(nove, list):
        return zle("zla-poziadavka")
    if len(nove) > REDIRECT_MAX:
        return zle("vela-redirect")
    for i, a in enumerate(nove):
        if redirect_chyba(a) or a in nove[:i]:
            UL.audit("riadenie", dict(z, ok=False, kod="zly-redirect", index=i))
            vys = {"ok": False, "chyba": "zly-redirect", "index": i}
            navrh = None if a in nove[:i] else redirect_navrh(a)
            if navrh is not None:
                vys["navrh"] = navrh   # len v odpovedi, nikdy v audite
            return vys
    if not isinstance(rev, str) or not REVIZIA_RE.match(rev):
        return zle("zmena-medzitym")
    hash_z = lambda x: hashlib.sha256(json.dumps(sorted(x)).encode("utf-8")).hexdigest()
    with UL.citaj() as db:
        stare = redirect_sprievodca(db)
    # stara revizia vrati vzdy zmena-medzitym, este pred skuskou (rovnaky vysledok bez ohladu na novu adresu)
    if redirect_revizia(redirect_zoznam(stare), stare) != rev:
        return zle("zmena-medzitym")
    povolene = set(REDIRECT_ENV) | set(nove)
    for i, a in enumerate(nove):
        if a not in stare and not await redirect_skuska(a, povolene):
            UL.audit("riadenie", dict(z, ok=False, kod="skuska-neprela", index=i, skuska="index:%d" % i,
                                      stary_sha=hash_z(stare), novy_sha=hash_z(nove)))
            return {"ok": False, "chyba": "skuska-neprela", "index": i}
    with UL.transakcia() as db:
        stare = redirect_sprievodca(db)
        if redirect_revizia(redirect_zoznam(stare), stare) != rev:
            UL.audit_v(db, "riadenie", dict(z, ok=False, kod="zmena-medzitym"), None)
            return {"ok": False, "chyba": "zmena-medzitym"}
        db.execute("DELETE FROM redirect_sprievodca")
        t = time.time()
        for a in sorted(nove):
            db.execute("INSERT INTO redirect_sprievodca (adresa, zalozene) VALUES (?, ?)", (a, t))
        # R7 kolo 2, O1: vydany a nevymeneny kod na adresu, ktora po zmene nie je v zjednotenom zozname, sa v tej istej
        # transakcii zneplatni (vratenie adresy ho uz neobnovi); kod nie je tajomstvo vlastnika, v audite len pocet
        povolene_po, zneplatnene = set(REDIRECT_ENV) | set(nove), 0
        for k in db.execute("SELECT hash, data FROM kody").fetchall():
            try:
                adresa_kodu = json.loads(k["data"]).get("redirect_uri")
            except (ValueError, AttributeError):
                adresa_kodu = None
            if adresa_kodu not in povolene_po:
                db.execute("DELETE FROM kody WHERE hash = ?", (k["hash"],))
                zneplatnene += 1
        zoznam = redirect_zoznam(sorted(nove))
        UL.audit_v(db, "riadenie", dict(z, ok=True, stary_sha=hash_z(stare), novy_sha=hash_z(nove), pocet=len(nove),
                                        hostitelia=sorted({urlparse(a).hostname for a in nove}), skuska="ok",
                                        zneplatnene_kody=zneplatnene), None)
    return {"ok": True, "redirect": zoznam, "revizia": redirect_revizia(zoznam, nove), "skuska": "ok"}


async def riadenie_op(p, subjekt):
    op = p.get("op")
    ur, identita = p.get("uroven") or "", p.get("identita") or ""
    z = {"op": OPERACIA.get(), "operacia": op if op in OPERACIE_RIADENIA else "?", "subjekt": subjekt,
         "uroven_ziadana": ur if isinstance(ur, str) and UROVEN_RE.match(ur) else None,
         "identita_ziadana": identita if isinstance(identita, str) and IDENTITA_RE.match(identita) else None}

    def zle(kod, **kw):
        UL.audit("riadenie", dict(z, ok=False, kod=kod, **kw))
        return {"ok": False, "chyba": kod}

    async def zaloz_pripojenie(ur, identita, platnost, jazyk, typ):
        """Nove pripojenie identity pod urovnou (jadro autorizuje connect). Adresa a texty idu len do odpovede.
        Typ grok-nexus (B1): vnutorne pripojenie bez adresy, hned spojene; grant dostane len spustac B1."""
        vnutorne = typ == TYP_B1
        if BEZ_ADRESY and not vnutorne:
            return zle("bez-adresy")
        d = await jadro_autorizuj(subjekt, "connect", ur, identita)
        if not d["allowed"]:
            return zle(str(d.get("code") or "cudzia-uroven"))
        kod = secrets.token_urlsafe(32)
        pid, t = nove_id("con_"), time.time()
        with UL.transakcia() as db:
            db.execute("INSERT INTO pripojenia (id, kod_hash, identita, identita_id, uroven, uroven_id, stav, generacia, plati_do, zalozene, zalozil, "
                       "zdroj_hash, spojene, klient) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?)",
                       (pid, _sha(kod), d["identity"]["name"], d["identity"]["id"], d["level"]["name"], d["level"]["id"],
                        "spojene" if vnutorne else "nove", t + platnost, t,
                        json.dumps(dict(subjekt, uroven=d["level"]["name"])), _sha(kanon(kod)), t if vnutorne else None,
                        "nexus-b1" if vnutorne else None))
            cid = _verejny_klient(db, pid) if p.get("verejny_klient") is True and not vnutorne else None
            if cid:
                db.execute("UPDATE pripojenia SET verejny_klient = ? WHERE id = ?", (cid, pid))
            if vnutorne:
                db.execute("INSERT INTO b1_pripojenia (pripojenie, identita_id, zalozene) VALUES (?, ?, ?)", (pid, d["identity"]["id"], t))
            UL.audit_v(db, "riadenie", dict(z, ok=True, pripojenie=pid, generacia=1, uroven_id=d["level"]["id"], identita_id=d["identity"]["id"],
                                            platnost_s=platnost, verejny_klient=cid, vnutorne=vnutorne), pid)
        if vnutorne:
            with UL.citaj() as db:
                r = db.execute("SELECT * FROM pripojenia WHERE id = ?", (pid,)).fetchone()
            zverejnene = await b1_zverejni(r)
            return {"ok": True, "identita": d["identity"]["name"], "uroven": d["level"]["name"], "pripojenie": pid,
                    "identita_id": d["identity"]["id"], "uroven_id": d["level"]["id"], "generacia": 1, "stav": "spojene",
                    "plati_do": None, "vnutorne": True, "jadro": "oznamene" if zverejnene else "neoznamene"}
        vys = {"ok": True, "adresa": kanon(kod), "identita": d["identity"]["name"], "uroven": d["level"]["name"], "pripojenie": pid,
               "identita_id": d["identity"]["id"], "uroven_id": d["level"]["id"], "generacia": 1,
               "plati_do": _iso(t + platnost), "platnost_s": platnost}
        if cid:
            vys["client_id"] = cid
        if jazyk:
            vys["texty"] = texty_pre_bota(jazyk, typ, kanon(kod), d["identity"]["name"], cid)
        return vys

    if op not in OPERACIE_RIADENIA:
        return zle("neznama-operacia")
    if subjekt.get("cez") == "konzola" and op not in OPERACIE_KONZOLY:
        return zle("neznama-operacia")
    try:
        if op == "redirect_stav":
            with UL.citaj() as db:
                sprievodca = redirect_sprievodca(db)
            zoznam = redirect_zoznam(sprievodca)
            return {"ok": True, "redirect": zoznam, "revizia": redirect_revizia(zoznam, sprievodca)}
        if op == "redirect_nastav":
            return await redirect_nastav(p, subjekt, z, zle)
        # verejny klient (bot zvonku) potrebuje aspon jednu adresu navratu; bot B1 ju nepouziva. Rychla kontrola pred
        # jadrom (zaloz: identita v jadre nevznikne); zavazna kontrola je v zapisovej transakcii (_verejny_klient).
        if (op in ("pripoj", "zaloz") and p.get("verejny_klient") is True and not (op == "zaloz" and p.get("typ") == TYP_B1)
                and not redirect_povolene()):
            return zle("bot_redirect_missing")
        if op == "zaloz":
            # Bot vlastnika z konzoly: identitu zalozi jadro (owner_create_bot), potom jedno pripojenie s adresou.
            if subjekt.get("cez") != "konzola":
                return zle("nepovolene-uid")
            if not JADRO_NEXUS:
                return zle("nepodporovane")
            meno, typ, uroven_id, poz = p.get("meno"), p.get("typ"), p.get("uroven_id"), p.get("poziadavka")
            if not isinstance(poz, str) or not POZIADAVKA_RE.match(poz):
                return zle("zla-poziadavka")
            if not isinstance(meno, str) or not IDENTITA_RE.match(meno):
                return zle("zle-meno")
            if typ not in TYPY_BOTA:
                return zle("zly-typ")
            if not isinstance(uroven_id, str) or not UROVEN_ID_RE.match(uroven_id):
                return zle("neznama-uroven")
            jazyk, platnost = _jazyk(p.get("texty")), _platnost(p.get("platnost"))
            if typ == TYP_B1:
                jazyk = None   # bot v Nexuse nedostava ziadne texty ani adresu
            elif BEZ_ADRESY:
                return zle("bez-adresy")
            try:
                b = await _poziadavka_mosta("POST", "/api/bots/create",
                                            {"X-Nexus-Most-Token": token_mosta(), "Content-Type": "application/json"},
                                            {"principal": subjekt, "request_id": poz, "name": meno, "type": typ,
                                             "level_id": uroven_id, "operation_id": OPERACIA.get() or "-"}, timeout=15)
            except MostOdmietol as e:
                return zle(MOST_ZALOZ.get(e.kod, "most-nedostupny"), most=e.kod)
            i, u = b.get("identity"), b.get("level")
            if (not isinstance(i, dict) or not isinstance(u, dict) or not isinstance(b.get("replayed"), bool)
                    or not STABILNE_ID_RE.match(str(i.get("id") or "")) or i.get("name") != meno
                    or u.get("id") != uroven_id or not UROVEN_RE.match(str(u.get("name") or ""))):
                return zle("most-nedostupny", most="neplatna_odpoved")
            z.update(identita_ziadana=meno, uroven_ziadana=u["name"])
            if b["replayed"]:
                with UL.citaj() as db:
                    r = db.execute("SELECT * FROM pripojenia WHERE identita_id = ? ORDER BY zalozene DESC LIMIT 1", (i["id"],)).fetchone()
                if r:
                    # Ta ista poziadavka znova: adresa sa druhy raz nevydava.
                    UL.audit("riadenie", dict(z, ok=True, opakovanie=True, identita_id=i["id"], pripojenie=r["id"]))
                    return {"ok": True, "uz_vydane": True, "identita": meno, "identita_id": i["id"], "uroven": u["name"],
                            "uroven_id": u["id"], "pripojenie": r["id"], "generacia": r["generacia"], "stav": stav_riadku(r),
                            "plati_do": None if typ == TYP_B1 else _iso(r["plati_do"])}
            return await zaloz_pripojenie(u["name"], meno, platnost, jazyk, typ)

        if not isinstance(ur, str) or (ur and not UROVEN_RE.match(ur)) or (op != "stav" and not ur):
            return zle("zla-uroven")
        if op != "stav" and (not isinstance(identita, str) or not IDENTITA_RE.match(identita)):
            return zle("neznama-identita")

        if op == "stav":
            d = await jadro_autorizuj(subjekt, "list", ur)
            if not d["allowed"]:
                return zle(str(d.get("code") or "cudzia-uroven"))
            vidno, t, posl = set(d["visible_level_ids"]), time.time(), UL.posledne_volania()
            with UL.citaj() as db:
                riadky = [r for r in db.execute("SELECT * FROM pripojenia ORDER BY uroven, identita, zalozene") if r["uroven_id"] in vidno]
            UL.audit("riadenie", dict(z, ok=True, uroven_id=d["level"]["id"], pocet=len(riadky)))
            with UL.citaj() as db:
                vnutorne = {x["pripojenie"] for x in db.execute("SELECT pripojenie FROM b1_pripojenia")}
            vypis = []
            for r in riadky:
                v = _verejny_vypis(r, t, posl)
                if r["id"] in vnutorne:
                    v.update(vnutorne=True, plati_do=None)
                vypis.append(v)
            return {"ok": True, "verejna": "" if BEZ_ADRESY else VEREJNA, "pripojenia": vypis}

        if op == "pripoj":
            platnost = _platnost(p.get("platnost"))
            if not povolena(identita):
                return zle("neznama-identita")
            # vnutorne pripojenie B1 vznika len pri zalozeni bota z konzoly a pri obnove, nie cez pripoj
            return await zaloz_pripojenie(ur, identita, platnost, _jazyk(p.get("texty")),
                                          p.get("typ") if p.get("typ") in ("grok-bot", "mcp") else "grok-bot")

        # odvolaj / obnov: kazde pripojenie autorizuje jadro zvlast (overeny subjekt, uroven, stabilne id a generacia pripojenia)
        platnost = _platnost(p.get("platnost")) if op == "obnov" else None
        jazyk = _jazyk(p.get("texty")) if op == "obnov" else None
        gen = _generacia(p.get("generacia"))
        cielove = p.get("pripojenie") or ""
        with UL.citaj() as db:
            if op == "odvolaj":
                riadky = [r for r in db.execute("SELECT * FROM pripojenia WHERE identita = ? AND stav IN ('nove', 'spojene')", (identita,))
                          if stav_riadku(r) in ("nove", "spojene")]
            else:
                # obnovit sa da odvolane (este nenahradene) pripojenie; vybrane pripojenie (pole pripojenie, konzola) aj
                # cakajuce, vyprsane alebo spojene - to sa v tej istej transakcii najprv odvola. Bez vyberu len odvolane.
                stavy = "OR stav IN ('nove', 'spojene')" if cielove else ""
                riadky = list(db.execute("SELECT * FROM pripojenia WHERE identita = ? AND ((stav = 'odvolane' AND nahradene_cim IS NULL) "
                                         + stavy + ")", (identita,)))
        if cielove:
            riadky = [r for r in riadky if r["id"] == cielove]
        if not riadky:
            return zle("nezname-pripojenie")
        if gen is not None and any(r["generacia"] != gen for r in riadky):
            return zle("stara-generacia")
        povolene, kody = [], set()
        for r in riadky:
            d = await jadro_autorizuj(subjekt, "revoke" if op == "odvolaj" else "renew", ur, identita,
                                      {"id": r["id"], "generation": r["generacia"], "level_id": r["uroven_id"], "identity_id": r["identita_id"]})
            if d["allowed"]:
                povolene.append((r, d))
            else:
                kody.add(str(d.get("code") or "cudzia-uroven"))
        if not povolene:
            return zle(sorted(kody)[0] if kody else "cudzia-uroven")
        if op == "odvolaj":
            n, odvolane = 0, []
            with UL.transakcia() as db:
                for r, d in povolene:
                    # pred zapisom znova: stav a generacia sa medzitym nezmenili
                    x = db.execute("SELECT stav, generacia FROM pripojenia WHERE id = ?", (r["id"],)).fetchone()
                    if not x or x["stav"] not in ("nove", "spojene") or x["generacia"] != r["generacia"]:
                        continue
                    n += _odvolaj_v(db, r, d, subjekt)
                    odvolane.append((r["id"], r["generacia"]))
                    UL.audit_v(db, "riadenie", dict(z, ok=True, pripojenie=r["id"], generacia=r["generacia"] + 1, uroven_id=d["level"]["id"],
                                                    zalozila_uroven_id=r["uroven_id"], identita_id=r["identita_id"]), r["id"])
            if not odvolane:
                return zle("zmenene-pripojenie")
            dorucene = await dorucuj_odvolania({pid for pid, _ in odvolane})
            jadro = [dorucene.get(pid, "neoznamene") for pid, _ in odvolane]
            UL.audit("riadenie", dict(z, ok=True, jadro=jadro, pripojenia=[pid for pid, _ in odvolane]))
            return {"ok": True, "identita": identita, "pripojeni": len(odvolane), "zneplatnenych": n,
                    "jadro": "oznamene" if all(j == "oznamene" for j in jadro) else "neoznamene"}
        nove, odvolane, nove_b1, bez_adresy = [], [], [], False
        typ = p.get("typ") if p.get("typ") in TYPY_BOTA else "grok-bot"
        with UL.transakcia() as db:
            for r, d in povolene:
                x = db.execute("SELECT stav, generacia, nahradene_cim FROM pripojenia WHERE id = ?", (r["id"],)).fetchone()
                if not x or x["generacia"] != r["generacia"] or x["nahradene_cim"]:
                    continue
                # vnutorne (B1) je pripojenie podla zaznamu brany, nie podla typu od volajuceho
                b1 = db.execute("SELECT 1 FROM b1_pripojenia WHERE pripojenie = ?", (r["id"],)).fetchone() is not None
                if BEZ_ADRESY and not b1:
                    bez_adresy = True
                    continue
                if x["stav"] in ("nove", "spojene"):
                    # cakajuce, vyprsane alebo spojene pripojenie: odvolanie a nahrada v jednej transakcii
                    _odvolaj_v(db, r, d, subjekt)
                    odvolane.append(r["id"])
                    gen_nova = r["generacia"] + 2
                elif x["stav"] == "odvolane":
                    gen_nova = r["generacia"] + 1
                else:
                    continue
                kod, pid, t = secrets.token_urlsafe(32), nove_id("con_"), time.time()
                db.execute("INSERT INTO pripojenia (id, kod_hash, identita, identita_id, uroven, uroven_id, stav, generacia, plati_do, zalozene, zalozil, "
                           "nahrada_za, zdroj_hash, spojene, klient) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                           (pid, _sha(kod), r["identita"], r["identita_id"], r["uroven"], r["uroven_id"], "spojene" if b1 else "nove",
                            gen_nova, t + platnost, t, json.dumps(dict(subjekt, uroven=d["level"]["name"])), r["id"], _sha(kanon(kod)),
                            t if b1 else None, "nexus-b1" if b1 else None))
                db.execute("UPDATE pripojenia SET nahradene_cim = ? WHERE id = ?", (pid, r["id"]))
                # verejny klient podla poziadavky ALEBO podla obnovovaneho pripojenia (obnova ho neodoberie)
                cid = _verejny_klient(db, pid) if (p.get("verejny_klient") is True or r["verejny_klient"]) and not b1 else None
                if cid:
                    db.execute("UPDATE pripojenia SET verejny_klient = ? WHERE id = ?", (cid, pid))
                if b1:
                    db.execute("INSERT INTO b1_pripojenia (pripojenie, identita_id, zalozene) VALUES (?, ?, ?)", (pid, r["identita_id"], t))
                    nove_b1.append(pid)
                UL.audit_v(db, "riadenie", dict(z, ok=True, pripojenie=pid, nahrada_za=r["id"], generacia=gen_nova, uroven_id=d["level"]["id"],
                                                zalozila_uroven_id=r["uroven_id"], identita_id=r["identita_id"], platnost_s=platnost,
                                                odvolane_pred_obnovou=x["stav"] in ("nove", "spojene"), vnutorne=b1), pid)
                if b1:
                    nove.append({"pripojenie": pid, "nahrada_za": r["id"], "generacia": gen_nova, "plati_do": None, "client_id": None,
                                 "vnutorne": True})
                    continue
                n = {"adresa": kanon(kod), "pripojenie": pid, "nahrada_za": r["id"], "generacia": gen_nova, "plati_do": _iso(t + platnost),
                     "client_id": cid}
                if jazyk:
                    n["texty"] = texty_pre_bota(jazyk, typ, kanon(kod), r["identita"], cid)
                nove.append(n)
        if not nove:
            return zle("bez-adresy" if bez_adresy else "zmenene-pripojenie")
        if odvolane:
            await dorucuj_odvolania(set(odvolane))
        for pid in nove_b1:
            # az po oznameni odvolania predchodcu: jadro prijme novu generaciu len za odvolanou starou
            with UL.citaj() as db:
                riadok = db.execute("SELECT * FROM pripojenia WHERE id = ?", (pid,)).fetchone()
            await b1_zverejni(riadok)
        return {"ok": True, "identita": identita, "pripojeni": len(nove), "platnost_s": platnost, "nove": nove}
    except ChybaBrany as e:
        return zle(e.kod)
    except MostOdmietol as e:
        return zle("most-nedostupny", most=e.kod)


def _odvolaj_v(db, r, d, subjekt):
    """Odvolanie jedneho pripojenia v transakcii volajuceho: stav, generacia, kody a tokeny prec, front oznamenia jadru (N1).
    Vrati pocet zneplatnenych tokenov."""
    db.execute("UPDATE pripojenia SET stav = 'odvolane', generacia = generacia + 1, odvolane = ?, odvolal = ? WHERE id = ?",
               (time.time(), json.dumps(dict(subjekt, uroven=d["level"]["name"], uroven_id=d["level"]["id"])), r["id"]))
    n = self_zahod(db, r["id"])
    db.execute("DELETE FROM b1_granty WHERE pripojenie = ?", (r["id"],))   # grant bota B1 konci s pripojenim
    # oznamenie jadru je v tej istej transakcii ako lokalne odvolanie: po pade sa dorucuje znova (N1)
    db.execute("INSERT INTO cakajuce_odvolania (pripojenie, generacia, zalozene) VALUES (?, ?, ?) ON CONFLICT(pripojenie) "
               "DO UPDATE SET generacia = MAX(cakajuce_odvolania.generacia, excluded.generacia)",
               (r["id"], r["generacia"], time.time()))
    return n


def self_zahod(db, pid):
    return BranaOAuth._zahod(db, pid)


async def vlastnik_spojenie(reader, writer):
    """Overeny subjekt = SO_PEERCRED (pid, uid, gid). Prvy stupen: UID zo zoznamu; o urovni a identite rozhoduje jadro."""
    znacka = OPERACIA.set(str(uuid.uuid4()))
    try:
        try:
            s = writer.get_extra_info("socket")
            pid, uid, gid = struct.unpack("3i", s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
        except Exception:
            pid = uid = gid = None
        subjekt = {"uid": uid, "gid": gid, "pid": pid}
        konzola = uid is not None and KONZOLA_UID is not None and uid == KONZOLA_UID
        brana = uid is not None and uid == os.getuid()
        if brana:
            # Overenie pocuvania z grokbot-console-socket.py (ExecStartPost brany, uid brany): pripoji sa a bez dat
            # zavrie. Len taketo prazdne spojenie (EOF pred prvym bajtom) sa zahodi bez auditu a bez odpovede. Od uid brany
            # sa poziadavka nikdy nespracuje (ani ked je uid brany v zozname vlastnika alebo je to uid konzoly): prvy bajt
            # aj 10 s bez dat = auditovane nepovolene-uid (kontrakt, R7 kolo 2, M4).
            try:
                prvy = await asyncio.wait_for(reader.read(1), 10)
            except (asyncio.TimeoutError, OSError):
                prvy = None
            if prvy == b"":
                return
        if brana or uid is None or (uid not in VLASTNIK_UID and not konzola):
            UL.audit("riadenie", {"op": OPERACIA.get(), "ok": False, "kod": "nepovolene-uid", "subjekt": subjekt})
            odp = {"ok": False, "chyba": "nepovolene-uid"}
        else:
            try:
                riadok = await asyncio.wait_for(reader.readline(), 10)
                if len(riadok) > 16384:
                    raise ValueError
                p = json.loads(riadok.decode("utf-8"))
                if not isinstance(p, dict):
                    raise ValueError
            except Exception:
                odp = {"ok": False, "chyba": "zla-poziadavka"}
            else:
                # Konzola kona len za vlastnika, ktoreho overila z relacie (za_uid); iny ucet pole za_uid poslat nesmie.
                za = p.get("za_uid")
                za_ok = not isinstance(za, bool) and isinstance(za, int) and 0 < za < 2 ** 32
                if (konzola and not za_ok) or (not konzola and "za_uid" in p):
                    UL.audit("riadenie", {"op": OPERACIA.get(), "ok": False, "kod": "nepovolene-uid", "subjekt": subjekt})
                    odp = {"ok": False, "chyba": "nepovolene-uid"}
                else:
                    if konzola:
                        subjekt = {"uid": za, "cez": "konzola", "sluzba_uid": uid, "gid": gid, "pid": pid}
                    try:
                        odp = await riadenie_op(p, subjekt)
                    except Exception as e:
                        UL.audit("riadenie", {"op": OPERACIA.get(), "ok": False, "kod": "vnutorna-chyba", "trieda": e.__class__.__name__, "subjekt": subjekt})
                        odp = {"ok": False, "chyba": "vnutorna-chyba"}
        writer.write(json.dumps(u8(odp), ensure_ascii=False).encode("utf-8") + b"\n")
        await writer.drain()
    except Exception:
        pass
    finally:
        OPERACIA.reset(znacka)
        try:
            writer.close()
        except Exception:
            pass


async def vlastnik_server():
    sukromny = os.path.dirname(VLASTNIK_SOCK)
    os.makedirs(sukromny, exist_ok=True)
    try:
        os.unlink(VLASTNIK_SOCK)
    except FileNotFoundError:
        pass
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stara = os.umask(0o117)
    try:
        s.bind(VLASTNIK_SOCK)
    finally:
        os.umask(stara)
    os.chmod(VLASTNIK_SOCK, 0o660)
    return await asyncio.start_unix_server(vlastnik_spojenie, sock=s)


# ---------- B1: socket spustaca botov grok-nexus ----------
# Bot grok-nexus nema verejnu adresu ani token OAuth. Jeho vnutorne pripojenie (con_, generacia) zaklada a obnovuje
# konzola cez riadiaci socket; grant na pripojenie vydava brana len spustacu B1 (SO_PEERCRED) a drzi ho len spustac.
# Proces bota grant nikdy nedostane: jeho volania nastrojov idu cez vlastnu ruru spustaca, ktory k nim prida grant
# prave toho bota. Grant je viazany na pripojenie aj generaciu (v stave len sha256); odvolanie alebo obnova ho zrusi.
def _b1_riadok(db, pid):
    """Vnutorne pripojenie B1 (riadok pripojenia) alebo None."""
    return db.execute("SELECT p.* FROM pripojenia p JOIN b1_pripojenia b ON b.pripojenie = p.id WHERE p.id = ?", (pid,)).fetchone()


def _b1_kontext(r):
    return {"pripojenie": r["id"], "generacia": r["generacia"], "identita": r["identita"], "identita_id": r["identita_id"],
            "uroven": r["uroven"], "uroven_id": r["uroven_id"], "seria": "b1", "klient": "nexus-b1"}


async def b1_zverejni(r):
    """Oznami jadru zive vnutorne pripojenie (k7_bot_context presence), aby mu vlastnik mohol pisat. True = jadro prijalo."""
    if r is None or r["stav"] != "spojene":
        return False
    k = {key: r[key] for key in ("identita", "identita_id", "uroven", "uroven_id", "generacia")}
    k["pripojenie"] = r["id"]
    try:
        await _poziadavka_mosta("GET", "/api/state", _hlavicky_mosta(k), timeout=5)
        return True
    except (MostOdmietol, ChybaBrany):
        return False


def _b1_nastroje():
    return {"hub_inbox": hub_inbox, "hub_reply": hub_reply, "hub_ack": hub_ack, "bot_register": bot_register,
            "brana_navod": brana_navod}


async def b1_op(p, subjekt):
    """Operacie spustaca B1. zoznam: zive vnutorne pripojenia. zverejni: oznamit jadru. grant: novy grant pripojenia
    (viazany na pripojenie a generaciu, v stave len sha256; predosly grant toho pripojenia prestane platit).
    nastroj: jedno volanie nastroja botom; grant musi patrit presne tomuto pripojeniu a jeho aktualnej generacii."""
    op = p.get("op")
    z = {"op": OPERACIA.get(), "operacia": op if op in ("zoznam", "zverejni", "grant", "nastroj") else "?", "subjekt": subjekt}

    def zle(kod, pid=None, **kw):
        UL.audit("b1", dict(z, ok=False, kod=kod, **kw), pid)
        return {"ok": False, "chyba": kod}

    if op == "zoznam":
        with UL.citaj() as db:
            riadky = list(db.execute("SELECT p.* FROM pripojenia p JOIN b1_pripojenia b ON b.pripojenie = p.id "
                                     "WHERE p.stav = 'spojene' AND p.nahradene_cim IS NULL ORDER BY p.identita"))
        return {"ok": True, "pripojenia": [{"pripojenie": r["id"], "generacia": r["generacia"], "identita": r["identita"],
                                            "identita_id": r["identita_id"]} for r in riadky]}
    if op not in ("zverejni", "grant", "nastroj"):
        return zle("neznama-operacia")
    pid = p.get("pripojenie")
    if not isinstance(pid, str) or not re.fullmatch(r"con_[0-9a-f]{16}", pid):
        return zle("zle-pripojenie")
    try:
        gen = _generacia(p.get("generacia"))
    except ChybaBrany:
        return zle("zla-generacia", pid)
    with UL.citaj() as db:
        r = _b1_riadok(db, pid)
    if r is None or r["stav"] != "spojene" or r["nahradene_cim"] or (gen is not None and r["generacia"] != gen):
        return zle("grant-neplati", pid)
    if op == "zverejni":
        return {"ok": await b1_zverejni(r)}
    if op == "grant":
        if gen is None:
            return zle("zla-generacia", pid)
        token = secrets.token_urlsafe(32)
        with UL.transakcia() as db:
            x = _b1_riadok(db, pid)
            platne = x is not None and x["stav"] == "spojene" and x["generacia"] == gen and not x["nahradene_cim"]
            if platne:
                db.execute("INSERT OR REPLACE INTO b1_granty (pripojenie, generacia, token_hash, vydane) VALUES (?, ?, ?, ?)",
                           (pid, gen, _sha(token), time.time()))
                UL.audit_v(db, "b1", dict(z, ok=True, pripojenie=pid, generacia=gen, identita_id=x["identita_id"]), pid)
        if not platne:
            return zle("grant-neplati", pid)
        return {"ok": True, "token": token}
    token, nazov, args = p.get("token"), p.get("nazov"), p.get("args")
    if not isinstance(token, str) or not 20 <= len(token) <= 200:
        return zle("cudzi-grant", pid)
    with UL.citaj() as db:
        g = db.execute("SELECT * FROM b1_granty WHERE token_hash = ?", (_sha(token),)).fetchone()
    # grant patri presne tomuto pripojeniu a jeho aktualnej generacii; cudzi alebo stary grant nikdy neplati
    if g is None or g["pripojenie"] != pid:
        return zle("cudzi-grant", pid)
    if g["generacia"] != r["generacia"]:
        return zle("grant-neplati", pid)
    if nazov not in B1_NASTROJE:
        return zle("nepovoleny-nastroj", pid, nastroj=nazov if isinstance(nazov, str) and len(nazov) <= 40 else None)
    if not isinstance(args, dict) or not all(isinstance(k, str) and re.fullmatch(r"[a-z_]{1,40}", k) for k in args):
        return zle("zle-argumenty", pid)
    tk, tp = VNUTORNY.set(_b1_kontext(r)), PRIPOJENIE.set({"id": r["id"], "ip": "b1", "kanon": None})
    try:
        vysledok = await _b1_nastroje()[nazov](**args)
        return {"ok": True, "vysledok": vysledok}
    except (ChybaBrany, MostOdmietol) as e:
        return {"ok": False, "chyba": e.kod}
    except TypeError:
        return zle("zle-argumenty", pid)
    finally:
        VNUTORNY.reset(tk)
        PRIPOJENIE.reset(tp)


async def b1_spojenie(reader, writer):
    """Socket B1: len spustac (SO_PEERCRED uid == B1_SPUSTAC_UID); jeden riadok JSON poziadavka, jeden riadok odpoved."""
    znacka = OPERACIA.set(str(uuid.uuid4()))
    try:
        try:
            s = writer.get_extra_info("socket")
            pid, uid, gid = struct.unpack("3i", s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
        except Exception:
            pid = uid = gid = None
        subjekt = {"uid": uid, "gid": gid, "pid": pid, "cez": "spustac-b1"}
        if uid is None or B1_SPUSTAC_UID is None or uid != B1_SPUSTAC_UID:
            UL.audit("b1", {"op": OPERACIA.get(), "ok": False, "kod": "nepovolene-uid", "subjekt": subjekt})
            odp = {"ok": False, "chyba": "nepovolene-uid"}
        else:
            try:
                riadok = await asyncio.wait_for(reader.readline(), 10)
                if len(riadok) > B1_MAX_RIADOK or not riadok.endswith(b"\n"):
                    raise ValueError
                p = json.loads(riadok.decode("utf-8"))
                if not isinstance(p, dict):
                    raise ValueError
            except Exception:
                odp = {"ok": False, "chyba": "zla-poziadavka"}
            else:
                try:
                    odp = await b1_op(p, subjekt)
                except Exception as e:
                    UL.audit("b1", {"op": OPERACIA.get(), "ok": False, "kod": "vnutorna-chyba", "trieda": e.__class__.__name__,
                                    "subjekt": subjekt})
                    odp = {"ok": False, "chyba": "vnutorna-chyba"}
        writer.write(json.dumps(u8(odp), ensure_ascii=False).encode("utf-8") + b"\n")
        await writer.drain()
    except Exception:
        pass
    finally:
        OPERACIA.reset(znacka)
        try:
            writer.close()
        except Exception:
            pass


async def b1_server():
    try:
        os.unlink(B1_SOCK)
    except FileNotFoundError:
        pass
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stara = os.umask(0o177)
    try:
        s.bind(B1_SOCK)
    finally:
        os.umask(stara)
    # 0600: spustac dostane pristup len cez ACL (grokbot-console-socket.py); nikto iny, ani UID drzitela
    os.chmod(B1_SOCK, 0o600)
    return await asyncio.start_unix_server(b1_spojenie, sock=s, limit=B1_MAX_RIADOK + 1)


# ---------- nastroje ----------
# ---------- audit nastrojov: porucha auditu neprepise vysledok (v6, R13) ----------
AUDIT_ODLOZENY = deque()
AUDIT_ODLOZENY_MAX = 10000
AUDIT_STRATENE = [0]


def audit_alebo_odloz(udalost, zaznam, pripojenie):
    """Zapise auditnu udalost. Ked ulozisko zlyha, udalost ide do frontu na doplnenie (cistic ju zapise neskor),
    porucha sa ohlasi na stderr a vrati sa False; vysledok hlavneho zapisu sa tym nemeni (R13)."""
    try:
        UL.audit(udalost, zaznam, pripojenie)
        return True
    except Exception:
        if len(AUDIT_ODLOZENY) >= AUDIT_ODLOZENY_MAX:
            AUDIT_ODLOZENY.popleft()
            AUDIT_STRATENE[0] += 1
        AUDIT_ODLOZENY.append((udalost, zaznam, pripojenie, time.time()))
        print("nexus-brana: audit odlozeny (vo fronte %d)" % len(AUDIT_ODLOZENY), file=sys.stderr, flush=True)
        return False


def dopln_audit():
    """Doplni odlozene auditne udalosti v povodnom poradi (s polom odlozene_s); pri dalsej poruche skonci a zvysok
    ostava. Strata pri plnom fronte sa zapise ako udalost audit-strata. Vrati pocet doplnenych."""
    n = 0
    while AUDIT_ODLOZENY:
        udalost, zaznam, pid, ts = AUDIT_ODLOZENY[0]
        try:
            UL.audit(udalost, dict(zaznam, odlozene_s=int(time.time() - ts)), pid)
        except Exception:
            return n
        AUDIT_ODLOZENY.popleft()
        n += 1
    if AUDIT_STRATENE[0]:
        try:
            UL.audit("audit-strata", {"udalost": "audit-strata", "ok": False, "stratene": AUDIT_STRATENE[0]}, None)
            AUDIT_STRATENE[0] = 0
        except Exception:
            pass
    return n


def nastroj(fn):
    """Obal: id operacie, overenie pripojenia, audit (len id a pevne kody) v ulozisku. Porucha auditu neprepise
    vysledok nastroja: udalost sa odlozi a doplni, vysledok dostane audit = odlozeny (R13)."""
    import functools

    @functools.wraps(fn)
    async def obal(*a, **kw):
        t0 = time.monotonic()
        znacka = OPERACIA.set(str(uuid.uuid4()))
        akt = PRIPOJENIE.get() or {}
        z = {"op": OPERACIA.get(), "nastroj": fn.__name__, "ip": akt.get("ip"), "bot": kw.get("bot") if ZNACKA_RE.match(str(kw.get("bot") or "")) else None,
             "args": args_audit(kw)}
        vysledok = [None]
        try:
            k = over_pripojenie()
            z.update(identita=k["identita"], identita_id=k["identita_id"], uroven_id=k["uroven_id"], generacia=k["generacia"], klient=k.get("klient"))
            r = await fn(*a, **kw)
            z.update(ok=True)
            if isinstance(r, dict):
                for kluc in ("vratene_ids", "odoslane", "uloha", "opakovane", "evidencia", "ack_povodnej", "ack_chyba"):
                    if kluc in r:
                        z[kluc] = r[kluc]
                r.pop("vratene_ids", None)
            vysledok[0] = r
            return r
        except MostOdmietol as e:
            z.pop("args", None)
            z.update(ok=False, kod=e.kod, http=e.http, dovod=e.dovod or None)
            raise
        except ChybaBrany as e:
            z.update(ok=False, kod=e.kod)
            raise
        except Exception as e:
            z.update(ok=False, kod="vnutorna_chyba", trieda=e.__class__.__name__)
            raise ChybaBrany("vnutorna_chyba") from None
        finally:
            z["ms"] = int((time.monotonic() - t0) * 1000)
            try:
                if not audit_alebo_odloz("nastroj", z, akt.get("id")) and isinstance(vysledok[0], dict):
                    vysledok[0]["audit"] = "odlozeny"
            finally:
                OPERACIA.reset(znacka)
    return mcp.tool()(obal)


@nastroj
async def brana_navod() -> str:
    """Navod: co brana vie a ako ju pouzivat (zacni tu). Obsahuje postup v kazdom behu a zoznam nastrojov podla skupin."""
    reg, k = boti(), kontext()
    return _t("navod.text", identita=k["identita"], uroven=k["uroven"],
              dispecer=(k["identita"] + ":" + reg["dispecer"]) if reg.get("dispecer") else _t("navod.dispecer_nenastaveny"),
              boti=", ".join(sorted(reg.get("boti", {}))) or "-")


@nastroj
async def hub_inbox(bot: str = "", limit: int = 20, len_priame: bool = True, cursor: str = "") -> dict:
    """Neprecitane spravy tvojej identity (stranka; dalsiu ziskas s cursor = dalsia_strana). Pri kazdej je 'pre_bota'
    (prazdne = dispecer). Pole dalsia_kontrola_s = o kolko sekund sa mas pytat znova (skor nie)."""
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
        raise ChybaBrany("zly_limit")
    if cursor and not KURZOR_RE.match(cursor):
        raise ChybaBrany("zly_kurzor")
    q = "/api/agents/%s/inbox?unread=true&limit=%d" % (quote(ja(), safe=""), limit)
    if cursor:
        q += "&after=" + quote(cursor, safe="")
    odp = await hub("GET", q)
    ms = _spravy(odp)
    dalsia = _kurzor_odpovede(odp, "nextCursor")
    if isinstance(odp.get("nextCheckSeconds"), bool) or not isinstance(odp.get("nextCheckSeconds"), int):
        raise _neplatna()
    disp = boti().get("dispecer", "")
    vys = []
    for m in sorted(ms, key=lambda m: cas_utc(m.get("createdAt"))):
        if len_priame and not pre_mna(m):
            continue
        c = ciel_spravy(m)
        if bot and not (c == bot or (not c and bot == disp)):
            continue
        vys.append({"id": zakl_id(m["id"]), "pre_bota": (ja() + ":" + c) if c else "nepriradena->dispecer", "od": m.get("agentId"),
                    "sessionId": m.get("sessionId"), "projekt": m.get("projectId"), "vlakno": m.get("threadId"),
                    "typ": m.get("type"), "cas": m.get("createdAt"), "predmet": m.get("subject"), "text": m.get("text")})
    return {"pocet": len(vys), "spravy": vys, "dalsia_strana": dalsia or "", "dalsia_kontrola_s": _kontrola(odp.get("nextCheckSeconds")),
            "vratene_ids": [x["id"] for x in vys]}


@nastroj
async def hub_thread(thread: str, project: str, limit: int = 30, cursor: str = "") -> dict:
    """Spravy jedneho vlakna v projekte (vlakno = dvojica projekt + vlakno; najnovsie na konci). Starsie spravy ziskas
    s cursor = starsia_strana (prazdne = ziadne starsie)."""
    if not project:
        raise ChybaBrany("chyba_projekt")
    if not thread:
        raise ChybaBrany("chyba_vlakno")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
        raise ChybaBrany("zly_limit")
    if cursor and not KURZOR_RE.match(cursor):
        raise ChybaBrany("zly_kurzor")
    q = "/api/messages?thread=%s&project=%s&limit=%d" % (quote(thread, safe=""), quote(project, safe=""), limit)
    if cursor:
        q += "&before=" + quote(cursor, safe="")
    odp = await hub("GET", q)
    ms = _spravy(odp)
    starsia = _kurzor_odpovede(odp, "olderCursor")
    return {"starsia_strana": starsia, "spravy": [{"id": zakl_id(m["id"]), "od": m.get("agentId"), "sessionId": m.get("sessionId"), "to": m.get("to"), "cas": m.get("createdAt"),
                        "typ": m.get("type"), "replyTo": m.get("replyToMessageId"), "text": m.get("text")}
                       for m in sorted(ms, key=lambda m: cas_utc(m.get("createdAt")))],
            "vratene_ids": [zakl_id(m["id"]) for m in ms]}


def _idem(kluc):
    if not kluc:
        return None
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{8,80}", kluc):
        raise ChybaBrany("zly_kluc_idempotencie")
    return kluc


@nastroj
async def hub_send(bot: str, to: list[str], project: str, text: str, thread: str = "", subject: str = "", type: str = "update",
                   reply_to: str = "", idempotency_key: str = "") -> dict:
    """Posle spravu pod znackou bota do vlakna (projekt + thread). Adresat moze byt aj 'identita:znacka'.
    Odpoved na spravu: reply_to = id povodnej spravy (vlakno a projekt sa vezmu z nej, ina hodnota je chyba) a po odoslani
    sa povodna potvrdi. Pri opakovani toho isteho zapisu pouzi ten isty idempotency_key (vrati povodne id)."""
    zn, idem = over_bot(bot), _idem(idempotency_key)
    orig = None
    if reply_to.strip():
        orig = await nacitaj_spravu(reply_to)
        if project and project != orig.get("projectId"):
            raise ChybaBrany("iny_projekt")
        if thread and thread != orig.get("threadId"):
            raise ChybaBrany("ine_vlakno")
        project, thread = orig.get("projectId"), orig.get("threadId")
    if not thread:
        raise ChybaBrany("chyba_vlakno")
    telo = {"agentId": ja(), "sessionId": zn, "projectId": project, "type": type, "threadId": thread, "to": to, "text": oznac(text, zn)}
    if subject:
        telo["subject"] = subject
    if orig:
        telo["replyToMessageId"] = zakl_id(orig["id"])
    r = await hub("POST", "/api/messages", telo, idem)
    mid, opak = _zapis_ok(r, "messageId", "msg_")
    vys = {"odoslane": mid, "znacka": zn, "opakovane": opak}
    _evidencia(vys, mid, bot, project, thread)
    if orig:
        return await potvrd_po_odoslani(vys, zakl_id(orig["id"]))
    return vys


@nastroj
async def hub_reply(bot: str, message_id: str, text: str, to: list[str] | None = None, subject: str = "", idempotency_key: str = "") -> dict:
    """Odpoved na spravu (ide do vlakna a projektu povodnej spravy, adresat = odosielatel) a ACK povodnej spravy.
    Ziadny dalsi hub_ack netreba. message_id staci aj skratene msg_xxxxxxxx."""
    zn, idem = over_bot(bot), _idem(idempotency_key)
    orig = await nacitaj_spravu(message_id)
    message_id = zakl_id(orig["id"])
    telo = {"agentId": ja(), "sessionId": zn, "projectId": orig.get("projectId"), "type": "reply", "replyToMessageId": message_id,
            "threadId": orig.get("threadId"), "to": to or [orig.get("agentId")], "text": oznac(text, zn)}
    if subject:
        telo["subject"] = subject
    r = await hub("POST", "/api/messages", telo, idem)
    mid, opak = _zapis_ok(r, "messageId", "msg_")
    vys = {"odoslane": mid, "znacka": zn, "opakovane": opak}
    _evidencia(vys, mid, bot, orig.get("projectId"), orig.get("threadId"))
    return await potvrd_po_odoslani(vys, message_id)


@nastroj
async def hub_ack(bot: str, message_id: str) -> dict:
    """Potvrdi precitanie spravy (len po spracovani; ACK je spolocny pre celu identitu). Id staci aj skratene msg_xxxxxxxx."""
    over_bot(bot)
    m = await nacitaj_spravu(message_id)
    plne = zakl_id(m["id"])
    a = await hub("POST", "/api/messages/%s/ack" % quote(plne, safe=""), {"agentId": ja()})
    return {"ack": _potvrdene(a), "id": plne}


@nastroj
async def hub_agents() -> dict:
    """Ucastnici (id, stav, posledny kontakt, rola)."""
    ag = pole(await hub("GET", "/api/state"), "agents", list)
    if not all(isinstance(a, dict) and _text_ok(a.get("id"), False) and _text_alebo_null(a, "status", "lastSeen", "role") for a in ag):
        raise _neplatna()
    return {"pocet": len(ag), "agenti": [{"id": a.get("id"), "stav": a.get("status"), "lastSeen": a.get("lastSeen"), "rola": str(a.get("role") or "")[:120]}
                                         for a in ag if isinstance(a, dict)]}


@nastroj
async def hub_projects() -> dict:
    """Projekty tvojej urovne (id, nazov, clenovia)."""
    pr = pole(await hub("GET", "/api/state"), "projects", list)
    if not all(isinstance(p, dict) and _text_ok(p.get("id"), False) and _text_alebo_null(p, "name")
               and isinstance(p.get("agents", []), list) and all(isinstance(x, str) for x in p.get("agents", [])) for p in pr):
        raise _neplatna()
    return {"pocet": len(pr), "projekty": [{"id": p.get("id"), "nazov": p.get("name"), "clenov": len(p.get("agents") or [])} for p in pr if isinstance(p, dict)]}


@nastroj
async def tasks_list(owner: str = "ja", project: str = "", only_open: bool = True, limit: int = 100, cursor: str = "") -> dict:
    """Ulohy (predvolene owner='ja' = ulohy tvojej identity; prazdne = vsetky). only_open vynecha done/cancelled.
    Dalsiu stranu ziskas s cursor = dalsia_strana (prazdne = koniec)."""
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
        raise ChybaBrany("zly_limit")
    if cursor and not KURZOR_RE.match(cursor):
        raise ChybaBrany("zly_kurzor")
    if owner == "ja":
        owner = ja()
    q = "/api/tasks?limit=%d" % limit
    if owner:
        q += "&owner=" + quote(owner, safe="")
    if project:
        q += "&project=" + quote(project, safe="")
    if cursor:
        q += "&after=" + quote(cursor, safe="")
    odp = await hub("GET", q)
    ts = [_uloha_ok(t) for t in pole(odp, "tasks", list)]
    dalsia = _kurzor_odpovede(odp, "nextCursor")
    if only_open:
        ts = [t for t in ts if t.get("status") not in ("done", "cancelled")]
    ts.sort(key=lambda t: cas_utc(t.get("updatedAt")), reverse=True)
    _koncove = ("done", "completed", "rejected", "submitted-for-review")
    _ja = ja()
    nepr = [t.get("id") for t in ts if t.get("ownerAgentId") == _ja and not t.get("acceptedAt")
            and str(t.get("status") or "").lower() not in _koncove
            and not str(t.get("status") or "").lower().startswith(("superseded", "cancelled", "canceled", "archived"))]
    vys = {"pocet": len(ts), "neprevzate": len(nepr), "dalsia_strana": dalsia, "ulohy": [{"id": t.get("id"), "projekt": t.get("projectId"), "stav": t.get("status"),
                                                                 "vlastnik": t.get("ownerAgentId"), "nazov": t.get("title"), "prevzata": t.get("acceptedAt"),
                                                                 "zmenena": t.get("updatedAt")} for t in ts]}
    if nepr:
        vys["pokyn"] = _t("ulohy.pokyn", pocet=len(nepr))
    return vys


@nastroj
async def task_get(task_id: str) -> dict:
    """Detail ulohy vratane historie (podla id; uloha mimo tvojej urovne = nenajdene)."""
    if not ID_OBJEKTU_RE.match(task_id or "") or not task_id.startswith("task_"):
        raise ChybaBrany("nenajdene")
    return _uloha_ok(pole(await hub("GET", "/api/tasks/" + quote(task_id, safe="")), "task", dict))


@nastroj
async def task_create(bot: str, project: str, title: str, description: str, owner: str = "ja", idempotency_key: str = "") -> dict:
    """Zalozi ulohu (vlastnik predvolene 'ja' = tvoja identita). Pri opakovani pouzi ten isty idempotency_key."""
    zn, idem = over_bot(bot), _idem(idempotency_key)
    if owner == "ja":
        owner = ja()
    r = await hub("POST", "/api/tasks", {"agentId": ja(), "projectId": project, "ownerAgentId": owner, "title": "[%s] %s" % (zn, title),
                                         "description": oznac(description, zn)}, idem)
    tid, opak = _zapis_ok(r, "taskId", "task_")
    return {"uloha": tid, "znacka": zn, "opakovane": opak}


@nastroj
async def task_action(bot: str, task_id: str, action: str, note: str = "") -> dict:
    """Akcia nad ulohou: accept, start, report, submit, return, approve (a dalsie, ktore most pozna). Pri report/submit daj dokaz v note."""
    zn = over_bot(bot)
    if action in ("report", "submit") and not note.strip():
        raise ChybaBrany("chyba_poznamka")
    r = await hub("PATCH", "/api/tasks/" + quote(task_id, safe=""), {"agentId": ja(), "action": action, "note": "[od: %s] %s" % (zn, note or action)})
    _potvrdene(r)
    return {"uloha": task_id, "akcia": action, "stav": _uloha_ok(pole(r, "task", dict))["status"], "znacka": zn}


@nastroj
async def bots_list() -> dict:
    """Register botov (znacka -> meno, id v aplikacii) a dispecer."""
    return boti()


@nastroj
async def bot_register(tag: str, name: str, app_bot_id: str = "", dispatcher: bool = False) -> dict:
    """Zaregistruje (alebo potvrdi) bota: znacka <identita>:<tag>."""
    if not ZNACKA_RE.match(tag or ""):
        raise ChybaBrany("zla_znacka")
    if len(name) > 120 or len(app_bot_id) > 120:
        raise ChybaBrany("privelke_pole")
    k = kontext()
    with UL.transakcia() as db:
        if db.execute("SELECT COUNT(*) FROM boti WHERE identita_id = ?", (k["identita_id"],)).fetchone()[0] >= 50 and \
                not db.execute("SELECT 1 FROM boti WHERE identita_id = ? AND tag = ?", (k["identita_id"], tag)).fetchone():
            raise ChybaBrany("strop_botov")
        stary = db.execute("SELECT data FROM boti WHERE identita_id = ? AND tag = ?", (k["identita_id"], tag)).fetchone()
        stary = json.loads(stary["data"]) if stary else {}
        db.execute("INSERT OR REPLACE INTO boti (identita_id, tag, data) VALUES (?, ?, ?)",
                   (k["identita_id"], tag, json.dumps(u8({"nazov": name, "appBotId": app_bot_id or stary.get("appBotId", ""),
                                                          "stav": "potvrdeny botom (brana)", "zmenene": teraz()}), ensure_ascii=False)))
        if dispatcher:
            db.execute("INSERT OR REPLACE INTO dispecer (identita_id, tag) VALUES (?, ?)", (k["identita_id"], tag))
    return {"registrovany": k["identita"] + ":" + tag, "dispecer": boti().get("dispecer")}


# ---------- straz (ASGI obal): Host, Origin, cesta, telo, adresa klienta, limity ----------
def _ip(text):
    try:
        a = ipaddress.ip_address(text.strip().strip("[]"))
    except ValueError:
        return None
    if a.version == 6 and a.ipv4_mapped:
        a = a.ipv4_mapped
    return a


def _doveryhodna(a):
    return a is not None and any(a in n for n in PROXY)


def formular(hl, telo):
    """Telo /token a /revoke: len application/x-www-form-urlencoded v UTF-8 a kazdy parameter najviac raz (RFC 6749 3.2).
    Vrati slovnik, inak None (iny typ tela vratane multipart, zle kodovanie, zly tvar alebo duplicita). Ta ista overena
    reprezentacia sluzi kontrole resource aj rozpoznaniu identity; SDK potom cita to iste telo bez duplicit (N3)."""
    if hl.get("content-type", "").split(";")[0].strip().lower() != "application/x-www-form-urlencoded":
        return None
    try:
        pary = parse_qsl(telo.decode("utf-8"), keep_blank_values=True, strict_parsing=bool(telo))
    except (UnicodeDecodeError, ValueError):
        return None
    if len({k for k, _ in pary}) != len(pary):
        return None
    return dict(pary)


def _bez_duplicit(pary):
    d = {}
    for k, v in pary:
        if k in d:
            raise ValueError("duplicitny kluc")
        d[k] = v
    return d


def surove_redirect(cesta, metoda, query, hl, telo, povolene, typy_obsahu=None):
    """Presna zhoda POVODNYCH hodnot pred SDK (SDK ich normalizuje cez AnyUrl): redirect_uri z dotazu alebo formulara
    /authorize a kazda polozka redirect_uris z tela /register musi byt bez upravy v zjednoteni env ∪ sprievodca.
    None = v poriadku (alebo poziadavku odmietne SDK samo), inak kod pre audit."""
    if cesta == "/authorize":
        # Brana kontroluje presne ten vstup, ktory cita SDK (AuthorizationHandler, mcp 1.30): pri GET dotaz, pri kazdej inej
        # metode telo cez request.form() Starlette (urlencoded aj multipart). R7 kolo 2, H1: pri POST len jedna hlavicka
        # Content-Type application/x-www-form-urlencoded (Starlette cita prvu hlavicku, slovnik hl poslednu), multipart,
        # iny alebo chybajuci typ a viac hlaviciek sa odmietnu pred SDK; HEAD a ine metody tiez (SDK by citalo telo).
        if metoda == "GET":
            text = query.decode("latin-1")
        elif metoda == "POST":
            typy = typy_obsahu if typy_obsahu is not None else ([hl["content-type"]] if "content-type" in hl else [])
            if len(typy) != 1 or typy[0].split(";")[0].strip().lower() != "application/x-www-form-urlencoded":
                return "redirect_typ_obsahu"
            if not telo.isascii():
                return "redirect_tvar"
            text = telo.decode("ascii")
        else:
            return "redirect_metoda"
        hodnoty = [v for k, v in parse_qsl(text, keep_blank_values=True) if k == "redirect_uri"]
        if len(hodnoty) > 1:
            return "redirect_duplicitny"
        if hodnoty and not povolene:
            return "redirect_nenastaveny"
        if hodnoty and hodnoty[0] not in povolene:
            return "redirect_presna_zhoda"
        return None
    if cesta == "/register" and metoda == "POST":
        try:
            d = json.loads(telo.decode("utf-8"), object_pairs_hook=_bez_duplicit)
        except ValueError:
            return "redirect_tvar"
        uri = d.get("redirect_uris") if isinstance(d, dict) else None
        if isinstance(uri, list) and uri and not povolene:
            return "redirect_nenastaveny"
        if isinstance(uri, list) and any(not isinstance(u, str) or u not in povolene for u in uri):
            return "redirect_presna_zhoda"
    return None


def adresa_klienta(scope, hl):
    """Priame spojenie; z hlavicky LEN ak priame spojenie je doveryhodna proxy: najpravejsia adresa, ktora nie je proxy."""
    priama = _ip(str((scope.get("client") or ["?"])[0]))
    if ADRESA_HLAVICKA and _doveryhodna(priama):
        for x in reversed([x for x in hl.get(ADRESA_HLAVICKA, "").split(",") if x.strip()]):
            a = _ip(x)
            if a is None:
                break
            if not _doveryhodna(a):
                return str(a)
    return str(priama) if priama else "?"


def _klient_basic(a):
    if not a.lower().startswith("basic "):
        return ""
    try:
        return unquote(base64.b64decode(a[6:].strip()).decode("utf-8").split(":", 1)[0])
    except Exception:
        return ""


class Okna:
    """Pocty udalosti v posuvnom okne (monotonicky cas). Pri plnom strope sa aktivne pocitadla nemazu: novy kluc sa
    nezaradi, udalost ide do suhrnneho pocitadla a vrati sa False (volajuci ho povazuje za obmedzeny).
    Pamat je ohranicena: najviac strop klucov a pod kazdym klucom (aj v suhrne) najviac `udalosti` casov (N2)."""

    def __init__(self, sekund, strop=MAX_KLUCOV, udalosti=1024):
        self.sekund, self.strop, self.udalosti = sekund, strop, max(1, udalosti)
        self.d = OrderedDict()
        self.suhrn = deque(maxlen=self.udalosti)

    def pocet_suhrn(self, t):
        while self.suhrn and t - self.suhrn[0] > self.sekund:
            self.suhrn.popleft()
        return len(self.suhrn)

    def pocet(self, kluc, t):
        q = self.d.get(kluc)
        if not q:
            return 0
        while q and t - q[0] > self.sekund:
            q.popleft()
        if not q:
            self.d.pop(kluc, None)
        return len(q)

    def pridaj(self, kluc, t):
        if kluc not in self.d and len(self.d) >= self.strop:
            for k in [k for k, q in self.d.items() if not q or t - q[-1] > self.sekund]:
                self.d.pop(k, None)
            if len(self.d) >= self.strop:
                self.suhrn.append(t)
                return False
        self.d.setdefault(kluc, deque(maxlen=self.udalosti)).append(t)
        return True


WK_AS, WK_PR = "/.well-known/oauth-authorization-server", "/.well-known/oauth-protected-resource"
VNUTORNE = ("/mcp", "/authorize", "/token", "/register", "/revoke")
KOD_ADRESY_RE = re.compile(r"^[A-Za-z0-9_-]{43,86}$")
BEZPECNE_HLAVICKY = [(b"cache-control", b"no-store"), (b"pragma", b"no-cache"), (b"referrer-policy", b"no-referrer"),
                     (b"x-content-type-options", b"nosniff")]


def rozloz(cesta):
    """Presny tvar cesty (bez normalizacie: ziadne koncove ani zdvojene lomky, ziadne kodovanie) -> (tvar, kod, vnutorna).
      /p/<kod>/mcp | /authorize | /token | /register | /revoke
      /.well-known/oauth-protected-resource/p/<kod>/mcp
      /.well-known/oauth-authorization-server/p/<kod>
    Ina cesta: (False, "", ""); tvar adresy s nepripustnym kodom alebo cestou: (True, "", "")."""
    if cesta.startswith(WK_AS + "/p/"):
        kod, vn = cesta[len(WK_AS) + 3:], WK_AS
    elif cesta.startswith(WK_PR + "/p/"):
        kod, _, zvysok = cesta[len(WK_PR) + 3:].partition("/")
        vn = WK_PR if zvysok == "mcp" else ""
    elif cesta.startswith("/p/"):
        kod, _, zvysok = cesta[3:].partition("/")
        vn = "/" + zvysok if "/" + zvysok in VNUTORNE else ""
    else:
        return False, "", ""
    return (True, kod, vn) if vn and KOD_ADRESY_RE.match(kod) else (True, "", "")


def metadata_as(kod):
    z = "%s/p/%s" % (VEREJNA, kod)
    return {"issuer": z, "authorization_endpoint": z + "/authorize", "token_endpoint": z + "/token", "registration_endpoint": z + "/register",
            "revocation_endpoint": z + "/revoke", "scopes_supported": ["mcp"], "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"], "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["client_secret_post", "client_secret_basic", "none"],
            "revocation_endpoint_auth_methods_supported": ["client_secret_post", "client_secret_basic", "none"]}


def metadata_pr(kod):
    return {"resource": kanon(kod), "authorization_servers": ["%s/p/%s" % (VEREJNA, kod)], "scopes_supported": ["mcp"],
            "bearer_methods_supported": ["header"]}


def vyzva(kod):
    return ('Bearer error="invalid_token", error_description="Authentication required", resource_metadata="%s/p/%s/mcp"'
            % (VEREJNA + WK_PR, kod)).encode("ascii")


class Straz:
    def __init__(self, app):
        self.app = app
        # okna su saturovane: pod klucom netreba drzat viac casov, nez je najvacsi limit, s ktorym sa porovnava (N2)
        self.okno = Okna(60, udalosti=LIMIT_ZA_MIN + 1)     # poziadavky: "id:<identita_id>" po overeni, "pip:<pripojenie>|<ip>" pred nim
        self.zle = Okna(600, udalosti=max(ZLE_LIMIT, ZLE_PRIPOJENIE) + 1)  # neuspechy: "pip:..|<ip>[|<client_id>]" a "p:<pripojenie>"
        self.nezname = Okna(600, udalosti=6)  # pokusy mimo platnej predpony (len na obmedzenie auditu; odpoved je vzdy 404)
        self.aktivne, self.aktivne_p = 0, {}  # sucasne poziadavky spolu a po pripojeniach (jedna slucka udalosti)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        if scope["type"] != "http":
            return
        hl = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        ip = adresa_klienta(scope, hl)
        t = time.monotonic()
        surova = scope.get("raw_path") or scope.get("path", "").encode("latin-1")
        cesta = surova.decode("latin-1").split("?", 1)[0]
        if cesta == "/zdravie" and scope.get("method") == "GET":
            return await self._odpoved(send, 200, {"ok": True, "brana": "nexus-brana-boti"}, bezpecne=False)
        tvar, kod, vn = rozloz(cesta) if "%" not in cesta and "//" not in cesta else (True, "", "")
        r = OAUTH.podla_kodu(kod) if kod and hl.get("host", "").lower() in HOSTY else None
        if not r:
            return await self._mimo(send, tvar, ip, t)
        # strop subeznosti pred citanim tela aj pred aplikaciou (N2): nad stropom 503 bez citania tela
        if not self._vstup(r["id"]):
            return await self._odpoved(send, 503, {"chyba": "pretazene"})
        try:
            return await self._v_adrese(scope, receive, send, hl, ip, t, kod, vn, r)
        finally:
            self._vystup(r["id"])

    def _vstup(self, pid):
        if self.aktivne >= SUBEZNE or self.aktivne_p.get(pid, 0) >= SUBEZNE_PRIPOJENIE:
            return False
        self.aktivne += 1
        self.aktivne_p[pid] = self.aktivne_p.get(pid, 0) + 1
        return True

    def _vystup(self, pid):
        self.aktivne = max(0, self.aktivne - 1)
        n = self.aktivne_p.get(pid, 1) - 1
        if n > 0:
            self.aktivne_p[pid] = n
        else:
            self.aktivne_p.pop(pid, None)

    async def _v_adrese(self, scope, receive, send, hl, ip, t, kod, vn, r):
        akt = {"id": r["id"], "kod": kod, "ip": ip, "kanon": kanon(kod)}
        send = self._bezpecne(send, vn, kod)
        orig = hl.get("origin")
        if orig is not None and orig.rstrip("/").lower() not in ORIGINY and not (vn == "/authorize" and scope.get("method") == "GET"):
            UL.audit("straz", {"ok": False, "kod": "zly_origin", "ip": ip, "pripojenie": r["id"]}, r["id"])
            return await self._odpoved(send, 403, {"chyba": "origin"})
        if vn in (WK_AS, WK_PR):
            if scope.get("method") not in ("GET", "HEAD"):
                return await self._odpoved(send, 405, {"chyba": "metoda"})
            if not self._limit("pip:%s|%s" % (r["id"], ip), t):
                return await self._odpoved(send, 429, {"chyba": "limit"})
            return await self._odpoved(send, 200, metadata_as(kod) if vn == WK_AS else metadata_pr(kod))
        # prijimaci limit pred citanim tela (N2) pre poziadavky bez hlavicky Authorization mimo /token: vycerpane
        # neuspechy pripojenia alebo povodcu a minutovy limit povodcu odmietnu hned, telo sa necita. Drzitel platneho
        # pristupoveho tokenu (hlavicka) a obnovovacieho tokenu (/token, identita az z tela) ma limit podla identity
        # po overeni ako doteraz; ich pamat ohranicuje strop subeznosti.
        pk = "pip:%s|%s" % (r["id"], ip)
        if vn != "/token" and not hl.get("authorization") and (
                self.zle.pocet("p:" + r["id"], t) >= ZLE_PRIPOJENIE or self.zle.pocet(pk, t) >= ZLE_LIMIT
                or self.okno.pocet(pk, t) >= LIMIT_ZA_MIN):
            return await self._odpoved(send, 429, {"chyba": "limit"})
        telo = b""
        if scope.get("method") in ("POST", "PUT", "PATCH", "DELETE"):
            telo = await self._telo(receive, hl, MAX_TELO_MCP if vn == "/mcp" else MAX_TELO_OAUTH)
            if isinstance(telo, int):
                return await self._odpoved(send, telo, {"chyba": "telo"})
        receive = self._znova(telo, receive)
        scope = dict(scope, path=vn, raw_path=vn.encode("ascii"), query_string=scope.get("query_string", b""))
        zn_p, zn_f = PRIPOJENIE.set(akt), FORMULAR.set(None)
        try:
            return await self._v_pripojeni(scope, receive, send, hl, ip, t, vn, r, telo)
        finally:
            PRIPOJENIE.reset(zn_p)
            FORMULAR.reset(zn_f)

    def _limit(self, kluc, t):
        if self.okno.pocet(kluc, t) >= LIMIT_ZA_MIN:
            return False
        return self.okno.pridaj(kluc, t)

    async def _mimo(self, send, tvar, ip, t):
        """Mimo platnej adresy pripojenia: vzdy 404 (aj pri preplneni). Pokusy v tvare adresy sa auditu zapisuju len
        po prvych 5 z adresy za 10 min (bez cesty - mohla by niest kod)."""
        if tvar:
            # pri plnej mape sa pokus zarata do suhrnneho pocitadla a audituje sa len prvych 5 v okne (N2)
            n = (self.nezname.pocet(ip, t) if self.nezname.pridaj(ip, t) else self.nezname.pocet_suhrn(t)) - 1
            if n < 5:
                UL.audit("straz", {"ok": False, "kod": "neplatna_adresa", "ip": ip})
        return await self._odpoved(send, 404, {"chyba": "nenajdene"})

    async def _telo(self, receive, hl, strop):
        """Telo sa precita cele pred aplikaciou: Content-Length nad strop -> 413 hned, pocas citania nad strop -> 413,
        pomale telo -> 408."""
        try:
            dlzka = int(hl.get("content-length", "0") or 0)
        except ValueError:
            return 400
        if dlzka > strop:
            return 413
        telo, viac, koniec = b"", True, time.monotonic() + CAS_NA_TELO
        while viac:
            try:
                m = await asyncio.wait_for(receive(), max(0.01, koniec - time.monotonic()))
            except asyncio.TimeoutError:
                return 408
            if m["type"] != "http.request":
                return 400
            telo += m.get("body", b"")
            if len(telo) > strop:
                return 413
            viac = m.get("more_body", False)
        return telo

    @staticmethod
    def _znova(telo, receive):
        vydane = False

        async def znova():
            nonlocal vydane
            if not vydane:
                vydane = True
                return {"type": "http.request", "body": telo, "more_body": False}
            return await receive()
        return znova

    async def _v_pripojeni(self, scope, receive, send, hl, ip, t, cesta, r, telo):
        a = hl.get("authorization", "")
        tok = a[7:].strip() if a.lower().startswith("bearer ") else ""
        at = (await OAUTH.load_access_token(tok)) if tok else None
        identita_id = (at.claims or {}).get("identita_id", "") if at else ""
        klient, f = "", {}
        if cesta in ("/token", "/revoke") and scope.get("method") == "POST":
            f = formular(hl, telo)
            if f is None:
                return await self._odpoved(send, 400, {"error": "invalid_request", "error_description": "invalid form body"})
            FORMULAR.set(f)
            if cesta == "/token":
                klient = f.get("client_id") or _klient_basic(a)
                if not identita_id:
                    identita_id = OAUTH.identita_obnovovacieho(f.get("refresh_token"), klient)
        if cesta in ("/authorize", "/register"):
            typy_obsahu = [v.decode("latin-1") for k, v in scope.get("headers", []) if k.lower() == b"content-type"]
            kod_r = surove_redirect(cesta, scope.get("method"), scope.get("query_string", b""), hl, telo, redirect_povolene(), typy_obsahu)
            if kod_r:
                udalost = "oauth-registracia" if cesta == "/register" else "oauth-autorizacia"
                UL.audit(udalost, {"udalost": udalost, "ok": False, "kod": kod_r, "ip": ip, "pripojenie": r["id"]}, r["id"])
                self._zly("pip:%s|%s" % (r["id"], ip), ip, r["id"], kod_r, t)
                return await self._odpoved(send, 400, {"error": "invalid_redirect_uri" if cesta == "/register" else "invalid_request",
                                                       "error_description": "unsupported authorization request"
                                                       if kod_r in ("redirect_typ_obsahu", "redirect_metoda") else "redirect_uri not allowed"})
        if identita_id:
            if not self._limit("id:" + identita_id, t):
                return await self._odpoved(send, 429, {"chyba": "limit"})
            return await self.app(scope, receive, send)
        # neprihlaseny: limity len v ramci tohto pripojenia (neplatne pozvanky ich nemozu naplnit)
        with UL.citaj() as db:
            znamy = bool(klient) and bool(db.execute("SELECT 1 FROM klienti WHERE client_id = ? AND pripojenie = ?", (klient, r["id"])).fetchone())
        povodca = "pip:%s|%s" % (r["id"], ip) + ("|" + klient if znamy else "")
        if self.zle.pocet(povodca, t) >= ZLE_LIMIT or self.zle.pocet("p:" + r["id"], t) >= ZLE_PRIPOJENIE:
            return await self._odpoved(send, 429, {"chyba": "neuspechy"})
        if not self._limit("pip:%s|%s" % (r["id"], ip), t):
            return await self._odpoved(send, 429, {"chyba": "limit"})
        if cesta == "/mcp":
            self._zly(povodca, ip, r["id"], "chyba_token", t)
            return await self.app(scope, receive, send)
        if cesta == "/token":
            async def posli(m):
                if m["type"] == "http.response.start" and m["status"] in (400, 401):
                    self._zly(povodca, ip, r["id"], "odmietnuta_vymena", t)
                await send(m)
            return await self.app(scope, receive, posli)
        return await self.app(scope, receive, send)

    def _bezpecne(self, send, vn, kod):
        """Kazda odpoved pod predponou: no-store, no-referrer, nosniff; vyzva 401/403 zostavena z explicitnych poli."""
        async def posli(m):
            if m["type"] == "http.response.start":
                h = [(k, v) for k, v in m.get("headers", []) if k.lower() not in (b"cache-control", b"pragma", b"referrer-policy",
                                                                                   b"x-content-type-options", b"www-authenticate")]
                if vn == "/mcp" and m["status"] in (401, 403):
                    h.append((b"www-authenticate", vyzva(kod)))
                m = dict(m, headers=h + BEZPECNE_HLAVICKY)
            await send(m)
        return posli

    def _zly(self, povodca, ip, pid, kod, t):
        sledovany = self.zle.pridaj(povodca, t)
        self.zle.pridaj("p:" + pid, t)
        if (self.zle.pocet(povodca, t) if sledovany else self.zle.pocet_suhrn(t)) <= 5:
            UL.audit("straz", {"ok": False, "kod": kod, "ip": ip, "pripojenie": pid}, pid)

    async def _odpoved(self, send, kod, telo, bezpecne=True):
        b = json.dumps(telo).encode()
        h = [(b"content-type", b"application/json"), (b"content-length", str(len(b)).encode())]
        await send({"type": "http.response.start", "status": kod, "headers": h + (BEZPECNE_HLAVICKY if bezpecne else [])})
        await send({"type": "http.response.body", "body": b})


async def hlavna():
    import uvicorn
    global UL
    sukromny_adresar(STAV)
    UL = Ulozisko(os.path.join(STAV, "brana.sqlite"))
    UL.vycisti(sila=True)
    try:
        from mcp.server.transport_security import TransportSecuritySettings
        # Host a Origin vynucuje Straz (pred aplikaciou, na verejnych hodnotach); vnutorna kontrola SDK by videla len localhost
        mcp.settings.transport_security = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    except Exception:
        pass
    vlastnik = await vlastnik_server()
    b1 = await b1_server() if JADRO_NEXUS and B1_SPUSTAC_UID is not None else None

    async def cistic():
        # kazdych 30 s dorucovanie cakajucich odvolani jadru (aj tych spred restartu), kazdych 300 s cistenie
        kolo = 0
        while True:
            try:
                await dorucuj_odvolania()
            except Exception:
                pass
            try:
                dopln_audit()
            except Exception:
                pass
            await asyncio.sleep(ODVOLANIA_KOLO_S)
            kolo += 1
            if kolo * ODVOLANIA_KOLO_S >= 300:
                kolo = 0
                try:
                    UL.vycisti(sila=True)
                except Exception:
                    pass
    uloha = asyncio.create_task(cistic())
    # pristupovy log Uvicornu je vypnuty: cesta pod /p/ nesie kod adresy, query a Location nesu kody OAuth
    server = uvicorn.Server(uvicorn.Config(Straz(mcp.streamable_http_app()), host="127.0.0.1", port=PORT, log_level="warning",
                                           access_log=False, proxy_headers=False, server_header=False))
    try:
        if BEZ_ADRESY:
            await asyncio.Event().wait()   # bez verejnej adresy: len sockety (riadiaci a B1), ziadne HTTP
        else:
            await server.serve()
    finally:
        uloha.cancel()
        vlastnik.close()
        if b1 is not None:
            b1.close()
        for cesta in (VLASTNIK_SOCK,) + ((B1_SOCK,) if b1 is not None else ()):
            try:
                os.unlink(cesta)
            except OSError:
                pass


if __name__ == "__main__":
    asyncio.run(hlavna())
