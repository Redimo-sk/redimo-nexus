# -*- coding: utf-8 -*-
"""
brana_boti - MCP brana cloudovych botov pre REDIMO Nexus.

Cloudovy bot (bezi v cloude poskytovatela) sa pripoji LEN adresou pripojenia <verejna adresa>/p/<kod>/mcp, ktoru mu vyda
manazerska uroven (prikaz nexus-bot pripoj cez miestny riadiaci socket). Clovek nic nepotvrdzuje: prva autorizacia OAuth 2.1
(dynamicka registracia klienta + PKCE) na platnej adrese prejde sama a pripojenie sa tym spoji; dalsia nova autorizacia
na tej istej adrese sa odmietne. Kod adresy je v stave ulozeny len ako sha256. Vsetky cesty OAuth aj MCP ziju pod predponou
pripojenia; mimo platnej predpony brana vracia 404 (okrem /zdravie).
Token nesie identitu bota aj uroven (subjekt tokenu = "<uroven>|<identita>") a plati len na adrese svojho pripojenia.
Kazda identita ma vlastny register botov (boti-<identita>.json) a evidenciu odoslanych. Nastroje hub_* a tasks_* volaju
most Nexusu (HTTP API v tvare, ktory brana pozna) s hlavickami X-Nexus-Identity, X-Nexus-Uroven a X-Nexus-Most-Token;
opravnenie (projekty urovne) vynucuje most. Ziadny staticky kluc, ziadne tajomstvo v konfiguracii.
Kazde volanie ide do auditu (audit.jsonl, s identitou, urovnou a pripojenim). Pocuva len 127.0.0.1 (verejna adresa/tunel -> localhost).
Povod kodu a zoznam zmien: POVOD.md.
"""
import asyncio, base64, contextvars, hashlib, json, os, re, socket, struct, sys, time
from collections import deque
from datetime import datetime, timezone
from urllib.parse import parse_qs, quote, unquote, urlparse

import httpx
from pydantic import AnyHttpUrl
from mcp.server.fastmcp import FastMCP

from texty import t as _t

# ---------- konfiguracia: len z prostredia (predpona NEXUS_BRANA_) ----------
PORT = int(os.environ.get("NEXUS_BRANA_PORT", "8766"))
VEREJNA = os.environ.get("NEXUS_BRANA_URL", "").strip().rstrip("/")
if not VEREJNA:
    sys.exit("NEXUS_BRANA_URL (verejna adresa brany) je povinna.")
try:
    VEREJNA = str(AnyHttpUrl(VEREJNA)).rstrip("/")   # jednotny tvar - v tom istom tvare ju uvadzaju metadata OAuth
except Exception:
    sys.exit("NEXUS_BRANA_URL nie je platna adresa http(s).")
if urlparse(VEREJNA).path not in ("", "/") or urlparse(VEREJNA).query:
    sys.exit("NEXUS_BRANA_URL musi byt bez cesty (adresy pripojeni su <verejna adresa>/p/<kod>/mcp).")
IDENTITA_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
UROVEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+._-]{0,39}$")   # id manazerskej urovne (napr. L0+, L0, L1)
# Volitelne obmedzenie: neprazdny zoznam = pripojit sa daju len tieto identity. Prazdny = identitu urcuje uroven pri pripojeni.
IDENTITY = sorted({x.strip() for x in os.environ.get("NEXUS_BRANA_IDENTITY", "").split(",") if x.strip()})
_zle_identity = [x for x in IDENTITY if not IDENTITA_RE.match(x)]
if _zle_identity:
    sys.exit("NEXUS_BRANA_IDENTITY: zla identita %s (male pismena, cislice, pomlcka; 2-64 znakov)." % ", ".join(_zle_identity))
HUB_URL = os.environ.get("NEXUS_BRANA_MOST", "http://127.0.0.1:8770").rstrip("/")
LIMIT_ZA_MIN = int(os.environ.get("NEXUS_BRANA_LIMIT", "240"))
STAV = os.environ.get("NEXUS_BRANA_STAV", "/var/lib/redimo-nexus-brana-boti").rstrip("/")
LOG = os.environ.get("NEXUS_BRANA_LOG", "/var/log/redimo-nexus-brana-boti").rstrip("/") + "/audit.jsonl"
VLASTNIK_SOCK = os.environ.get("NEXUS_BRANA_VLASTNIK_SOCK", "/run/redimo-nexus-brana-boti/vlastnik.sock")
VLASTNIK_UID = ({int(x) for x in os.environ.get("NEXUS_BRANA_VLASTNIK_UID", "").replace(" ", "").split(",") if x}
                or {os.getuid(), 0})
MOST_TOKEN_SUBOR = os.environ.get("NEXUS_BRANA_MOST_TOKEN_SUBOR", "/run/redimo-nexus-brana-boti/most.token")
# adresa klienta sa z hlavicky berie LEN ak je jej nazov vyslovne nastaveny (brana za proxy/tunelom); inak z priameho spojenia
ADRESA_HLAVICKA = os.environ.get("NEXUS_BRANA_ADRESA_HLAVICKA", "").strip().lower()
ZLE_LIMIT = int(os.environ.get("NEXUS_BRANA_ZLE_LIMIT", "30"))      # neuspesne prihlasenia jedneho povodcu za 10 minut
ZLE_SPOLU = int(os.environ.get("NEXUS_BRANA_ZLE_SPOLU", "3000"))    # spolocna poistka: vsetci povodcovia spolu za 10 minut
ZDROJ = VEREJNA + "/mcp"   # adresa servera MCP (resource, RFC 8707), na ktoru sa viazu vydane tokeny
DALSIA_KONTROLA_S = 900   # ak most nepovie inak: bot sa ma na spravy pytat znova az o 15 minut
ZNACKA_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")


def u8(v):
    """Kazda hodnota pred zapisom (most, audit, stav) musi byt preukazatelne platne UTF-8 - osamotene surrogates -> U+FFFD,
    NUL prec; rekurzivne pre dict/list."""
    if isinstance(v, str):
        s = re.sub(r"[\ud800-\udfff]", "�", v).replace("\x00", "")
        s.encode("utf-8")   # dokaz platnosti - pri chybe vynimka = zapis odmietnuty
        return s
    if isinstance(v, dict):
        return {u8(k): u8(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [u8(x) for x in v]
    return v


# pripojenie, pod ktoreho predponou bezi prave spracuvana poziadavka: {"pid": sha256 kodu adresy, "kod": kod adresy, "ip": adresa klienta}
PRIPOJENIE = contextvars.ContextVar("nexus_pripojenie", default=None)


def povolena(identita):
    """Identita ma spravny tvar a (ak je nastavene NEXUS_BRANA_IDENTITY) je v zozname."""
    return bool(IDENTITA_RE.match(identita or "")) and (not IDENTITY or identita in IDENTITY)


def _token():
    from mcp.server.auth.middleware.auth_context import get_access_token
    return get_access_token()


def _subjekt():
    """(uroven, identita) z tokenu volajuceho; bez tokenu ('', '')."""
    t = _token()
    u, _, i = ((t.subject or "") if t else "").partition("|")
    return u, i


def ja():
    """Identita volajuceho = identita pripojenia, na ktore je viazany OAuth token (pripojenie zalozila manazerska uroven).
    Bez platnej identity a urovne chyba (fail-closed)."""
    u, i = _subjekt()
    if not povolena(i) or not UROVEN_RE.match(u):
        raise ValueError("Token nie je viazany na pripojenie brany - treba novu adresu pripojenia od manazerskej urovne (nexus-bot pripoj).")
    return i


def uroven():
    """Manazerska uroven, pod ktorou bot bezi (z tokenu). Opravnenie bota je opravnenie tejto urovne."""
    ja()
    return _subjekt()[0]


def _ja_audit():
    try:
        return ja()
    except Exception:
        return "-"


def _uroven_audit():
    try:
        return uroven()
    except Exception:
        return "-"


def _pripojenie_audit():
    t = _token()
    return ((t.claims or {}).get("pripojenie") if t else None) or "-"


def token_mosta():
    """Token mosta: cita sa pri KAZDOM volani zo suboru (vytvara ho most pri starte, 0600). Chybajuci alebo prazdny = fail-closed."""
    try:
        with open(MOST_TOKEN_SUBOR, encoding="utf-8") as f:
            k = f.read().strip()
    except OSError:
        k = ""
    if not k:
        raise ValueError("Token mosta nie je dostupny (most nebezi alebo jeho subor s tokenom chyba) - fail-closed.")
    return k


def kluc():
    ja()
    return token_mosta()


def teraz():
    return datetime.now(timezone.utc).isoformat()


def audit(zaznam):
    zaznam["ts"] = teraz()
    with open(LOG, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(u8(zaznam), ensure_ascii=False) + "\n")


def skrat(v, n=300):
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    s = re.sub(r"(?<![A-Za-z0-9_\-+/=])(?!(?:msg|task)_[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?![A-Za-z0-9_\-+/=]))"
               r"[A-Za-z0-9_\-+/=]{32,}", "<token>", s)
    return s[:n]


# Do auditu idu len smerovacie udaje volania. Volny text (sprava, predmet, nazov, popis, poznamka) sa zapisuje len ako dlzka.
AUDIT_HODNOTY = frozenset(("project", "thread", "message_id", "reply_to", "to", "type", "task_id", "action", "owner", "limit",
                           "only_open", "len_priame", "tag", "dispatcher"))


def args_audit(kw):
    out = {}
    for k, v in kw.items():
        if k == "bot":
            continue
        if k in AUDIT_HODNOTY:
            out[k] = skrat(v, 80)
        else:
            out[k] = "<%d zn>" % len(v if isinstance(v, str) else json.dumps(v, ensure_ascii=False))
    return out


# ---------- register botov ----------
def boti():
    try:
        with open(STAV + "/boti-%s.json" % ja(), encoding="utf-8-sig") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"dispecer": "", "boti": {}}


def over_bot(bot):
    if not bot or not ZNACKA_RE.match(bot):
        raise ValueError("Chyba alebo zla znacka bota (male pismena, cislice, pomlcka; 2-40 znakov).")
    reg = boti()
    if bot not in reg.get("boti", {}):
        raise ValueError("Bot '%s' nie je v registri. Registrovani: %s. Novy bot: nastroj bot_register." % (bot, ", ".join(sorted(reg.get("boti", {})))))
    return "%s:%s" % (ja(), bot)


def oznac(text, znacka):
    h = "[od: %s]" % znacka
    return text if text.startswith(h) else h + "\n" + text


def zakl_id(x):
    return (x or "").split("#")[0]


def zapis_odoslane(msg_id, bot, thread):
    if msg_id:
        with open(STAV + "/odoslane-%s.jsonl" % ja(), "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({"msg": zakl_id(msg_id), "bot": bot, "thread": thread, "ts": teraz()}) + "\n")


def odoslane():
    po_msg, po_vlakne = {}, {}
    try:
        for l in open(STAV + "/odoslane-%s.jsonl" % ja(), encoding="utf-8-sig"):
            try:
                r = json.loads(l)
            except Exception:
                continue
            po_msg[str(r.get("msg"))] = str(r.get("bot"))
            if r.get("thread"):
                po_vlakne.setdefault(str(r["thread"]), set()).add(str(r.get("bot")))
    except FileNotFoundError:
        pass
    return po_msg, po_vlakne


def ciel_spravy(m, ods):
    po_msg, po_vlakne = ods
    t = m.get("text") or ""
    x = re.search(r"\[pre:\s*" + re.escape(ja()) + r":([a-z0-9][a-z0-9-]{1,39})(?=[\],;\s])[^\]]*\]", t)
    if x:
        return x.group(1)
    r = zakl_id(m.get("replyToMessageId"))
    if r and r in po_msg:
        return po_msg[r]
    v = m.get("threadId") or m.get("thread")
    if v and v != "general" and len(po_vlakne.get(v, ())) == 1:
        return next(iter(po_vlakne[v]))
    return ""


# ---------- hub (most Nexusu v tvare, ktory brana pozna) ----------
KOD_RE = re.compile(r"^[a-z0-9_]{1,40}$")


class MostOdmietol(ValueError):
    """Most poziadavku odmietol. Nesie LEN kratky kod dovodu (pole "code" odpovede mosta, inak http_<kod>) - ziadny obsah
    spravy. Ten isty kod dostane bot aj audit."""

    def __init__(self, kod, http):
        super().__init__("Most odmietol poziadavku: %s (HTTP %d)." % (kod, http))
        self.kod, self.http = kod, http


async def hub(metoda, cesta, telo=None):
    async with httpx.AsyncClient(timeout=40) as c:
        obsah = None if telo is None else json.dumps(u8(telo), ensure_ascii=False).encode("utf-8")
        r = await c.request(metoda, HUB_URL + cesta, content=obsah,
                            headers={"X-Nexus-Identity": ja(), "X-Nexus-Uroven": uroven(), "X-Nexus-Most-Token": kluc(),
                                     "Content-Type": "application/json; charset=utf-8"})
        if r.status_code >= 400:
            try:
                kod = str(r.json().get("code") or "")
            except Exception:
                kod = ""
            raise MostOdmietol(kod if KOD_RE.match(kod) else "http_%d" % r.status_code, r.status_code)
        return r.json()


def _kontrola(v):
    """Pocet sekund do dalsej kontroly z odpovede mosta; chybajuca alebo nezmyselna hodnota = predvolena."""
    try:
        v = int(v)
    except (TypeError, ValueError):
        return DALSIA_KONTROLA_S
    return v if 60 <= v <= 86400 else DALSIA_KONTROLA_S


async def neprecitane(info=None):
    po_id = {}
    odp = await hub("GET", "/api/agents/%s/inbox?unread=true&limit=500" % ja())
    zaklad = odp.get("messages", [])
    if info is not None:
        info["dalsia_kontrola_s"] = _kontrola(odp.get("nextCheckSeconds"))
    for m in zaklad:
        po_id[m["id"]] = m
    # projekty si brana zisti z mosta (GET /api/state), nie z pevneho zoznamu
    zname = [p.get("id") for p in ((await hub("GET", "/api/state")).get("projects") or []) if p.get("id")]
    projekty = sorted(set(zname + [m.get("projectId") for m in zaklad if m.get("projectId")]))
    for p in projekty:
        for m in (await hub("GET", "/api/agents/%s/inbox?unread=true&limit=500&project=%s" % (ja(), quote(p, safe="")))).get("messages", []):
            po_id.setdefault(m["id"], m)
    return sorted(po_id.values(), key=lambda m: m.get("createdAt", ""))


ID_SPRAVY_RE = re.compile(r"^msg_[0-9a-f]{8}[0-9a-f-]*$")
# odkaz na povodnu spravu NA ZACIATKU textu (po znackach [..]): "replyTo msg_..", "re: msg_..", "(re msg_..)", "k msg_.."
ODPOVED_NA_RE = re.compile(r"^\s*(?:\[[^\]\n]{0,120}\]\s*)*\(?\s*(?:reply[ _-]?to|re|k)\s*:?\s*"
                           r"(msg_[0-9a-f]{8}(?:-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})?)(?![0-9a-z-])", re.I)


async def najdi_neprecitanu(message_id):
    """Neprecitana sprava identity podla plneho id alebo jeho jednoznacneho zaciatku (boti casto pisu msg_xxxxxxxx)."""
    hl = zakl_id(message_id).strip()
    ms = await neprecitane()
    for m in ms:
        if zakl_id(m["id"]) == hl:
            return m
    hl = hl.lower()
    if not ID_SPRAVY_RE.match(hl):
        return None
    zhody = [m for m in ms if zakl_id(m["id"]).lower().startswith(hl)]
    if len(zhody) > 1:
        raise ValueError("Skratene id %s je viacznacne (%s). Pouzi plne id z hub_inbox." % (hl, ", ".join(zakl_id(m["id"]) for m in zhody[:5])))
    return zhody[0] if zhody else None


async def potvrd_po_odoslani(vys, msg_id):
    """ACK povodnej spravy az po odoslani odpovede; chyba ACK nezhodi volanie (sprava uz odisla, nesmie sa poslat znova)."""
    vys["povodna"] = msg_id
    try:
        a = await hub("POST", "/api/messages/%s/ack" % msg_id, {"agentId": ja()})
        vys["ack_povodnej"] = a.get("ok")
    except Exception as e:
        vys["ack_chyba"] = "ACK zlyhal (%s). Odpoved je ODOSLANA - neposielaj ju znova, povodnu potvrd cez hub_ack." % getattr(e, "kod", e.__class__.__name__)
    return vys


class BranaMCP(FastMCP):
    async def list_tools(self):
        # niektore aplikacie botov odmietaju konektor s popismi nad 1024 znakov - popisy sa skracuju na 1000 znakov
        vlastne = await super().list_tools()
        return [x.model_copy(update={"description": x.description[:1000]}) if x.description and len(x.description) > 1000 else x
                for x in vlastne]


# ---------- OAuth 2.1 (DCR + PKCE) pod predponou pripojenia: bot sa pripoji LEN adresou, bez cloveka ----------
# Pripojenie zaklada manazerska uroven (riadiaci socket, nexus-bot pripoj): identita bota, uroven, platnost, stav "nove".
# Prva autorizacia na platnej adrese prejde sama; prvou uspesnou vymenou kodu za token sa pripojenie spoji (stav "spojene")
# a dalsia nova autorizacia na tej istej adrese sa odmietne. Kod adresy aj tokeny su v stave len ako sha256.
import secrets
from mcp.server.auth.provider import (OAuthAuthorizationServerProvider, AuthorizationCode, RefreshToken, AccessToken,
                                      construct_redirect_uri, RegistrationError, AuthorizeError, TokenError)
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

OAUTH_SUBOR = STAV + "/oauth.json"
AT_TTL, RT_TTL, KOD_TTL = 3600, 90 * 86400, 300
PLATNOST_S = int(os.environ.get("NEXUS_BRANA_PLATNOST", "1800"))       # ako dlho caka nova adresa na prve pripojenie (ak uroven neurci inak)
MAX_KLIENTOV = int(os.environ.get("NEXUS_BRANA_MAX_KLIENTOV", "10"))   # registrovani klienti OAuth na JEDNO pripojenie
MAX_KODOV = 5                                                           # nevymenene kody na jedno pripojenie
# DCR len s povolenou navratovou adresou (allowlist); iny klient sa nezaregistruje
REDIRECT_POVOLENE = {x.strip() for x in os.environ.get("NEXUS_BRANA_REDIRECT",
                     "https://www.cursor.com/agents/mcp/oauth/callback").split(",") if x.strip()}


def _sha(t):
    return hashlib.sha256(t.encode("utf-8")).hexdigest()


def _subjekt_casti(subject):
    """Subjekt tokenu "<uroven>|<identita>" -> (uroven, identita)."""
    u, _, i = (subject or "").partition("|")
    return u, i


def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def _url(x):
    """Adresa v jednotnom tvare (porovnava sa ako URL, koncova lomka nezavazi); neplatna = ''."""
    try:
        return str(AnyHttpUrl(str(x or ""))).removesuffix("/")
    except Exception:
        return ""


def _zdroj(resource):
    """Adresa servera, pre ktory klient ziada token. Bez udaja = toto pripojenie. Prijme sa len adresa TOHTO pripojenia
    (<verejna adresa>/p/<kod>/mcp, pripadne bez /mcp); adresa ineho servera alebo ineho pripojenia -> None.
    Token sa uklada s vnutornou adresou ZDROJ a s pripojenim (pole "pripojenie") - plati len pod predponou svojho pripojenia."""
    if not resource:
        return ZDROJ
    akt = PRIPOJENIE.get()
    if not akt:
        return None
    zaklad = "%s/p/%s" % (VEREJNA, akt["kod"])
    return ZDROJ if _url(resource) and _url(resource) in (_url(zaklad + "/mcp"), _url(zaklad)) else None


class BranaOAuth(OAuthAuthorizationServerProvider):
    def __init__(self):
        self.zamok = asyncio.Lock()
        try:
            with open(OAUTH_SUBOR, encoding="utf-8-sig") as f:
                self.s = json.load(f)
        except FileNotFoundError:
            self.s = {}
        for k in ("pripojenia", "klienti", "klienti_meta", "kody", "at", "rt"):
            self.s.setdefault(k, {})
        self.s.pop("cakajuce", None)   # stav zo starsej verzie (potvrdzovanie vlastnikom) sa nepouziva

    # ----- pripojenia (zaklada, odvolava a obnovuje ich manazerska uroven cez riadiaci socket) -----
    @staticmethod
    def stav_pripojenia(p, t=None):
        """nove | spojene | odvolane | vyprsane (nove pripojenie po lehote bez spojenia)."""
        if p.get("stav") == "nove" and p.get("plati_do", 0) < (t or time.time()):
            return "vyprsane"
        return p.get("stav") if p.get("stav") in ("nove", "spojene") else "odvolane"

    def platne(self, pid):
        """Pripojenie, ktoreho adresa plati (nove v lehote alebo spojene), inak None."""
        p = self.s["pripojenia"].get(pid)
        return p if p and self.stav_pripojenia(p) in ("nove", "spojene") else None

    def _aktualne(self, stavy=("nove", "spojene")):
        """(pid, pripojenie) poziadavky, ktora prave bezi pod predponou; mimo predpony alebo v inom stave (None, None)."""
        akt = PRIPOJENIE.get()
        p = self.s["pripojenia"].get(akt["pid"]) if akt else None
        if not p or self.stav_pripojenia(p) not in stavy:
            return None, None
        return akt["pid"], p

    def _zahod(self, pid, okrem_klienta=None):
        """Zahodi kody, tokeny a klientov pripojenia (okrem jedneho klienta a jeho tokenov). Vrati pocet zahodenych tokenov."""
        n = 0
        for k in ("kody", "at", "rt"):
            prec = [i for i, v in self.s[k].items() if v.get("pripojenie") == pid and (k == "kody" or v.get("client_id") != okrem_klienta)]
            for i in prec:
                self.s[k].pop(i, None)
            if k != "kody":
                n += len(prec)
        for cid in [c for c, m in self.s["klienti_meta"].items() if m.get("pripojenie") == pid and c != okrem_klienta]:
            self.s["klienti"].pop(cid, None)
            self.s["klienti_meta"].pop(cid, None)
        return n

    def _uloz(self):
        t = time.time()
        for k in ("kody", "at", "rt"):
            self.s[k] = {i: v for i, v in self.s[k].items() if not v.get("exp") or v["exp"] > t}
        for pid, p in list(self.s["pripojenia"].items()):
            if self.stav_pripojenia(p, t) == "vyprsane":
                self._zahod(pid)                       # adresa po lehote bez spojenia uz neplati - jej klienti a kody idu prec
                if t - p.get("plati_do", 0) > 86400:   # zaznam sa este den ukazuje v nexus-bot stav, potom sa vymaze
                    self.s["pripojenia"].pop(pid, None)
        # klienti, kody a tokeny bez pripojenia (aj stav zo starsej verzie) neplatia
        for cid in [c for c in self.s["klienti"] if (self.s["klienti_meta"].get(c) or {}).get("pripojenie") not in self.s["pripojenia"]]:
            self.s["klienti"].pop(cid, None)
        self.s["klienti_meta"] = {c: m for c, m in self.s["klienti_meta"].items() if c in self.s["klienti"]}
        for k in ("kody", "at", "rt"):
            self.s[k] = {i: v for i, v in self.s[k].items() if v.get("pripojenie") in self.s["pripojenia"]}
        tmp = OAUTH_SUBOR + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(u8(self.s), f, ensure_ascii=False)
        os.chmod(tmp, 0o600)
        os.replace(tmp, OAUTH_SUBOR)

    async def zaloz(self, uroven_id, identita, platnost, uid):
        """Nove pripojenie bota pod urovnou. Vrati (kod chyby, None) alebo ("", {"kod", "pripojenie", "plati_do"}).
        Kod adresy (32 nahodnych bajtov) sa vracia len tu; v stave ostava len jeho sha256 (= id pripojenia)."""
        if not povolena(identita):
            return "neznama-identita", None
        async with self.zamok:
            for p in self.s["pripojenia"].values():
                # identita patri urovni, ktora ju pripojila prva; ina uroven si ju privlastnit nemoze
                if p["identita"] == identita and p["uroven"] != uroven_id and self.stav_pripojenia(p) != "vyprsane":
                    return "identita-inej-urovne", None
            kod = secrets.token_urlsafe(32)
            pid = _sha(kod)
            plati_do = time.time() + platnost
            self.s["pripojenia"][pid] = {"identita": identita, "uroven": uroven_id, "stav": "nove", "zalozene": teraz(), "uid": uid,
                                         "plati_do": plati_do}
            self._uloz()
        return "", {"kod": kod, "pripojenie": pid, "plati_do": _iso(plati_do)}

    def pripojenia_identity(self, identita, stavy):
        return [(pid, p) for pid, p in self.s["pripojenia"].items() if p["identita"] == identita and self.stav_pripojenia(p) in stavy]

    async def odvolaj(self, pidy, uroven_id):
        """Odvola pripojenia: adresa prestane platit; tokeny, kody a klienti sa zahodia. Vrati pocet zahodenych tokenov."""
        n = 0
        async with self.zamok:
            for pid in pidy:
                p = self.s["pripojenia"].get(pid)
                if p:
                    p.update(stav="odvolane", odvolane=teraz(), odvolala=uroven_id)
                    n += self._zahod(pid)
            self._uloz()
        return n

    async def obnov(self, pidy, uroven_id, platnost):
        """Odvolane pripojenie sa vrati do stavu nove: na povodnej adrese prejde (v lehote) jedna nova autorizacia.
        Stare tokeny ostavaju neplatne."""
        async with self.zamok:
            for pid in pidy:
                p = self.s["pripojenia"].get(pid)
                if p and self.stav_pripojenia(p) == "odvolane":
                    p.update(stav="nove", plati_do=time.time() + platnost, obnovene=teraz(), obnovila=uroven_id)
                    for k in ("spojene", "klient", "klient_meno", "ip"):
                        p.pop(k, None)
            self._uloz()

    def prehlad(self):
        """Pripojenia pre nexus-bot stav (bez kodu adresy; id pripojenia skratene)."""
        t = time.time()
        tok = {}
        for k, meno in (("at", "pristupove"), ("rt", "obnovovacie")):
            for v in self.s[k].values():
                if not v.get("exp") or v["exp"] > t:
                    tok.setdefault(v.get("pripojenie"), {"pristupove": 0, "obnovovacie": 0})[meno] += 1
        vys = []
        for pid, p in self.s["pripojenia"].items():
            st = self.stav_pripojenia(p, t)
            vys.append({"pripojenie": pid[:12], "identita": p["identita"], "uroven": p["uroven"], "stav": st, "zalozene": p.get("zalozene"),
                        "plati_do": _iso(p["plati_do"]) if st in ("nove", "vyprsane") else None, "spojene": p.get("spojene"),
                        "klient": p.get("klient_meno"), "ip": p.get("ip"), "odvolala": p.get("odvolala"), "obnovila": p.get("obnovila"),
                        "tokeny": tok.get(pid) or {"pristupove": 0, "obnovovacie": 0}})
        return sorted(vys, key=lambda x: (x["uroven"], x["identita"], x["zalozene"] or ""))

    # ----- OAuth: vsetko sa viaze na pripojenie, pod ktoreho predponou poziadavka prisla -----
    async def get_client(self, client_id):
        pid, _p = self._aktualne()
        d = self.s["klienti"].get(client_id)
        if not d or not pid or (self.s["klienti_meta"].get(client_id) or {}).get("pripojenie") != pid:
            return None   # klient plati len na adrese pripojenia, na ktorej sa zaregistroval
        return OAuthClientInformationFull.model_validate(d)

    async def register_client(self, client_info):
        pid, _p = self._aktualne(("nove",))
        if not pid:
            audit({"nastroj": "oauth-registracia", "ok": False, "chyba": "pripojenie nie je v stave nove"})
            raise RegistrationError(error="invalid_client_metadata",
                                    error_description="pripojenie je uz spojene - novu adresu pripojenia vyda manazerska uroven")
        zle = [str(u) for u in (client_info.redirect_uris or []) if str(u) not in REDIRECT_POVOLENE]
        if not client_info.redirect_uris or zle:
            audit({"nastroj": "oauth-registracia", "ok": False, "chyba": "redirect mimo allowlistu", "redirect": skrat(zle, 200), "pripojenie": pid[:12]})
            raise RegistrationError(error="invalid_redirect_uri", error_description="redirect_uri mimo allowlistu brany")
        async with self.zamok:
            meta = self.s["klienti_meta"]
            moji = sorted((c for c, m in meta.items() if m.get("pripojenie") == pid), key=lambda c: meta[c].get("ts", 0))
            for cid in moji[:max(0, len(moji) + 1 - MAX_KLIENTOV)]:   # plny strop pripojenia: najstarsi klienti vypadnu
                self.s["klienti"].pop(cid, None)
                meta.pop(cid, None)
                for h in [h for h, v in self.s["kody"].items() if v.get("client_id") == cid]:
                    self.s["kody"].pop(h, None)
            self.s["klienti"][client_info.client_id] = client_info.model_dump(mode="json")
            meta[client_info.client_id] = {"ts": time.time(), "pripojenie": pid}
            self._uloz()
        audit({"nastroj": "oauth-registracia", "ok": True, "klient": client_info.client_id, "meno": client_info.client_name, "pripojenie": pid[:12],
               "redirect": skrat([str(u) for u in (client_info.redirect_uris or [])], 200)})

    async def authorize(self, client, params):
        """Prijatie bez cloveka: na adrese v stave nove a v lehote sa hned vyda jednorazovy kod a klient sa vrati na svoju
        (povolenu) navratovu adresu. PKCE ostava: kod bez code_verifier klienta je nepouzitelny. Po spojeni sa odmieta."""
        ip = (PRIPOJENIE.get() or {}).get("ip", "")
        async with self.zamok:
            pid, p = self._aktualne(("nove",))
            if not pid:
                audit({"nastroj": "oauth-autorizacia", "ok": False, "chyba": "pripojenie je uz spojene", "klient": client.client_id, "ip": ip})
                raise AuthorizeError(error="access_denied",
                                     error_description="pripojenie je uz spojene - novu adresu pripojenia vyda manazerska uroven")
            if not _zdroj(params.resource):
                audit({"nastroj": "oauth-autorizacia", "ok": False, "chyba": "resource je adresa ineho servera alebo pripojenia",
                       "klient": client.client_id, "pripojenie": pid[:12], "ip": ip})
                raise AuthorizeError(error="invalid_request", error_description="resource nie je adresa tohto pripojenia")
            stare = sorted((h for h, v in self.s["kody"].items() if v.get("pripojenie") == pid), key=lambda h: self.s["kody"][h]["exp"])
            for h in stare[:max(0, len(stare) + 1 - MAX_KODOV)]:
                self.s["kody"].pop(h, None)
            kod = secrets.token_urlsafe(32)
            self.s["kody"][_sha(kod)] = {"client_id": client.client_id, "scopes": params.scopes or ["mcp"], "code_challenge": params.code_challenge,
                                         "redirect_uri": str(params.redirect_uri), "explicit": params.redirect_uri_provided_explicitly,
                                         "resource": ZDROJ, "pripojenie": pid, "subject": "%s|%s" % (p["uroven"], p["identita"]),
                                         "exp": time.time() + KOD_TTL}
            self._uloz()
        audit({"nastroj": "oauth-autorizacia", "ok": True, "klient": client.client_id, "identita": p["identita"], "uroven": p["uroven"],
               "pripojenie": pid[:12], "ip": ip})
        return construct_redirect_uri(str(params.redirect_uri), code=kod, state=params.state)

    async def load_authorization_code(self, client, authorization_code):
        # Kod sa spotrebuje uz pri PRVOM predlozeni svojim klientom na svojom pripojeni. Verifier PKCE kontroluje kniznica az
        # po tomto volani a pri nespravnom verifieri poskytovatela nezavola - preto sa kod zneplatni tu, nie az pri vymene.
        async with self.zamok:
            pid, _p = self._aktualne(("nove",))
            d = self.s["kody"].get(_sha(authorization_code))
            if not d or not pid or d.get("pripojenie") != pid or d["client_id"] != client.client_id or d["exp"] < time.time():
                return None
            self.s["kody"].pop(_sha(authorization_code), None)
            self._uloz()
        return AuthorizationCode(code=authorization_code, scopes=d["scopes"], expires_at=d["exp"], client_id=d["client_id"],
                                 code_challenge=d["code_challenge"], redirect_uri=d["redirect_uri"],
                                 redirect_uri_provided_explicitly=d["explicit"], resource=d.get("resource"), subject=d.get("subject"))

    async def _vydaj(self, client_id, scopes, subject, resource, pid):
        at, rt = secrets.token_urlsafe(32), secrets.token_urlsafe(40)
        spolocne = {"client_id": client_id, "scopes": scopes, "subject": subject, "resource": resource, "pripojenie": pid}
        self.s["at"][_sha(at)] = dict(spolocne, exp=time.time() + AT_TTL)
        self.s["rt"][_sha(rt)] = dict(spolocne, exp=time.time() + RT_TTL)
        self._uloz()
        return OAuthToken(access_token=at, token_type="Bearer", expires_in=AT_TTL, refresh_token=rt, scope=" ".join(scopes))

    async def exchange_authorization_code(self, client, authorization_code):
        """Prva uspesna vymena kodu pripojenie SPOJI: ostatne kody a klienti pripojenia prestanu platit a dalsia nova
        autorizacia na tej istej adrese sa odmietne (treba novu adresu od urovne). Obnovovaci token funguje dalej."""
        u, i = _subjekt_casti(authorization_code.subject)
        ip = (PRIPOJENIE.get() or {}).get("ip", "")
        async with self.zamok:
            pid, p = self._aktualne(("nove",))
            if not pid or (p["uroven"], p["identita"]) != (u, i) or not povolena(i):
                raise TokenError(error="invalid_grant", error_description="pripojenie je uz spojene alebo neplati")
            p.update(stav="spojene", spojene=teraz(), klient=client.client_id, klient_meno=(client.client_name or "")[:80], ip=ip[:64])
            self._zahod(pid, okrem_klienta=client.client_id)
            tok = await self._vydaj(client.client_id, authorization_code.scopes, authorization_code.subject, authorization_code.resource, pid)
        audit({"nastroj": "oauth-token", "ok": True, "klient": client.client_id, "identita": i, "uroven": u, "pripojenie": pid[:12], "ip": ip})
        return tok

    def _token_plati(self, d, client_id=None):
        """Zaznam tokenu plati: nevyprsal, patri k pripojeniu, pod ktoreho predponou poziadavka prisla, pripojenie je spojene,
        nesie jeho identitu a uroven, identita je povolena a adresa servera sedi."""
        if not d or d["exp"] < time.time() or (client_id is not None and d["client_id"] != client_id):
            return False
        pid, p = self._aktualne(("spojene",))
        if not pid or d.get("pripojenie") != pid:
            return False
        u, i = _subjekt_casti(d.get("subject"))
        if (u, i) != (p["uroven"], p["identita"]) or not povolena(i):
            return False
        return bool(d.get("resource")) and _url(d["resource"]) == _url(ZDROJ)

    def identita_obnovovacieho(self, refresh_token, client_id):
        """Identita platneho obnovovacieho tokenu (pre straz: opravnena identita sa nepocita medzi neprihlasenych), inak ''."""
        d = self.s["rt"].get(_sha(refresh_token)) if refresh_token else None
        return _subjekt_casti(d.get("subject"))[1] if self._token_plati(d, client_id) else ""

    async def load_refresh_token(self, client, refresh_token):
        d = self.s["rt"].get(_sha(refresh_token))
        if not self._token_plati(d, client.client_id):
            return None
        return RefreshToken(token=refresh_token, client_id=d["client_id"], scopes=d["scopes"], expires_at=int(d["exp"]),
                            resource=d.get("resource"), subject=d.get("subject"))

    async def exchange_refresh_token(self, client, refresh_token, scopes):
        async with self.zamok:
            d = self.s["rt"].pop(_sha(refresh_token.token), None)
            if not self._token_plati(d, client.client_id):
                raise TokenError(error="invalid_grant", error_description="obnovovaci token neplati")
            return await self._vydaj(client.client_id, scopes or d["scopes"], d.get("subject"), d.get("resource"), d["pripojenie"])

    async def load_access_token(self, token):
        d = self.s["at"].get(_sha(token))
        if not self._token_plati(d):
            return None   # 401: neznamy alebo vyprsany token, token ineho pripojenia, odvolane pripojenie, ina adresa servera
        return AccessToken(token=token, client_id=d["client_id"], scopes=d["scopes"], expires_at=int(d["exp"]), resource=d.get("resource"),
                           subject=d.get("subject"), claims={"uroven": _subjekt_casti(d.get("subject"))[0], "pripojenie": d["pripojenie"][:12]})

    async def revoke_token(self, token):
        async with self.zamok:
            self.s["at"].pop(_sha(token.token), None)
            self.s["rt"].pop(_sha(token.token), None)
            self._uloz()


os.makedirs(STAV, exist_ok=True)
os.makedirs(os.path.dirname(LOG), exist_ok=True)
OAUTH = BranaOAuth()


# ---------- MCP server ----------
mcp = BranaMCP("nexus-brana-boti", auth_server_provider=OAUTH,
    auth=AuthSettings(issuer_url=VEREJNA, resource_server_url=ZDROJ, validate_token_resource=True, required_scopes=["mcp"],
                      client_registration_options=ClientRegistrationOptions(enabled=True, valid_scopes=["mcp"], default_scopes=["mcp"]),
                      revocation_options=RevocationOptions(enabled=True)),
    instructions=_t("mcp.pokyny"),
    host="127.0.0.1", port=PORT, stateless_http=True, json_response=True)


# ---------- riadiaci socket: jeden riadok JSON poziadavka, jeden riadok JSON odpoved ----------
# Volajuceho (UID) overuje jadro systemu. Volajuci uvadza manazersku uroven, za ktoru kona; ci uroven existuje a kto je jej
# nadradeny, vie most (ulozisko jadra Nexusu) - brana si to pri kazdej operacii overi tam.
def posledne_volania():
    """Posledne volanie nastroja na kazdom pripojeni z auditu (cita sa koniec suboru, najviac 4 MiB)."""
    vys = {}
    try:
        with open(LOG, "rb") as f:
            f.seek(0, os.SEEK_END)
            velkost = f.tell()
            f.seek(max(0, velkost - 4 * 1024 * 1024))
            riadky = f.read().decode("utf-8", "replace").splitlines()
    except FileNotFoundError:
        return vys
    for l in riadky:
        try:
            r = json.loads(l)
        except Exception:
            continue
        pr, n = r.get("pripojenie"), str(r.get("nastroj") or "")
        if isinstance(pr, str) and pr != "-" and r.get("identita") and n and n != "-" and not n.startswith(("oauth-", "uroven-", "vlastnik-")):
            vys[pr] = {"ts": r.get("ts"), "nastroj": n, "ok": r.get("ok")}
    return vys


async def most_uroven(uroven_id):
    """Uroven z mosta: {"id", "parent", "ancestors", "projects"}; None = uroven neexistuje.
    Most nedostupny alebo bez tokenu = vynimka (fail-closed)."""
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.get(HUB_URL + "/api/levels/" + quote(uroven_id, safe=""), headers={"X-Nexus-Most-Token": token_mosta()})
    if r.status_code == 404:
        return None
    if r.status_code != 200:
        raise ValueError("most odmietol overenie urovne (HTTP %d)" % r.status_code)
    u = r.json().get("level") or {}
    return u if u.get("id") == uroven_id else None


async def smie_riadit(volajuca, zakladajuca):
    """Pripojenie smie odvolat a obnovit uroven, ktora ho zalozila, alebo ktorakolvek jej nadradena."""
    if volajuca == zakladajuca:
        return True
    u = await most_uroven(zakladajuca)
    return bool(u) and volajuca in (u.get("ancestors") or [])


async def riadenie_op(p, uid):
    op = p.get("op")
    if op == "stav":
        posl, filt = posledne_volania(), str(p.get("uroven") or "")
        pr = [x for x in OAUTH.prehlad() if not filt or x["uroven"] == filt]
        for x in pr:
            x["posledne_volanie"] = posl.get(x["pripojenie"])
        return {"ok": True, "verejna": VEREJNA, "pripojenia": pr}
    if op not in ("pripoj", "odvolaj", "obnov"):
        return {"ok": False, "chyba": "neznama-operacia"}
    ur, identita = str(p.get("uroven") or ""), str(p.get("identita") or "")
    z = {"nastroj": "uroven-" + op, "uroven": ur if UROVEN_RE.match(ur) else "?", "identita": identita if IDENTITA_RE.match(identita) else "?",
         "uid": uid}

    def zle(chyba):
        audit(dict(z, ok=False, chyba=chyba))
        return {"ok": False, "chyba": chyba}

    if not UROVEN_RE.match(ur):
        return zle("zla-uroven")
    if not IDENTITA_RE.match(identita):
        return zle("neznama-identita")
    try:
        platnost = int(p.get("platnost") or PLATNOST_S)
    except (TypeError, ValueError):
        return zle("zla-platnost")
    if not 1 <= platnost <= 86400:
        return zle("zla-platnost")
    try:
        znama = await most_uroven(ur)
    except Exception:
        return zle("most-nedostupny")
    if not znama:
        return zle("neznama-uroven")
    if op == "pripoj":
        chyba, v = await OAUTH.zaloz(ur, identita, platnost, uid)
        if chyba:
            return zle(chyba)
        audit(dict(z, ok=True, pripojenie=v["pripojenie"][:12], platnost_s=platnost))
        return {"ok": True, "adresa": "%s/p/%s/mcp" % (VEREJNA, v["kod"]), "identita": identita, "uroven": ur,
                "pripojenie": v["pripojenie"][:12], "plati_do": v["plati_do"], "platnost_s": platnost}
    vsetky = OAUTH.pripojenia_identity(identita, ("nove", "spojene") if op == "odvolaj" else ("odvolane",))
    if not vsetky:
        return zle("nezname-pripojenie")
    try:
        moje = [(pid, x) for pid, x in vsetky if await smie_riadit(ur, x["uroven"])]
    except Exception:
        return zle("most-nedostupny")
    if not moje:
        return zle("cudzia-uroven")   # pripojenie zalozila ina uroven a volajuca nie je jej nadradena
    z.update(pripojenia=[pid[:12] for pid, _x in moje], zalozila=sorted({x["uroven"] for _pid, x in moje}))
    if op == "odvolaj":
        n = await OAUTH.odvolaj([pid for pid, _x in moje], ur)
        audit(dict(z, ok=True, tokenov=n))
        return {"ok": True, "identita": identita, "pripojeni": len(moje), "zneplatnenych": n}
    await OAUTH.obnov([pid for pid, _x in moje], ur, platnost)
    audit(dict(z, ok=True, platnost_s=platnost))
    return {"ok": True, "identita": identita, "pripojeni": len(moje), "platnost_s": platnost}


async def vlastnik_spojenie(reader, writer):
    """Volajuceho overuje jadro systemu (SO_PEERCRED): povolene su len UID z NEXUS_BRANA_VLASTNIK_UID."""
    try:
        try:
            s = writer.get_extra_info("socket")
            _pid, uid, _gid = struct.unpack("3i", s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
        except Exception:
            uid = None
        if uid is None or uid not in VLASTNIK_UID:
            audit({"nastroj": "vlastnik-socket", "ok": False, "chyba": "nepovolene uid", "uid": uid})
            odp = {"ok": False, "chyba": "nepovolene-uid"}
        else:
            try:
                p = json.loads((await asyncio.wait_for(reader.readline(), 10)).decode("utf-8"))
                if not isinstance(p, dict):
                    raise ValueError("zly tvar")
            except Exception:
                odp = {"ok": False, "chyba": "zla-poziadavka"}
            else:
                try:
                    odp = await riadenie_op(p, uid)
                except Exception as e:
                    audit({"nastroj": "vlastnik-socket", "ok": False, "chyba": skrat(str(e), 300), "uid": uid, "op": skrat(str(p.get("op")), 40)})
                    odp = {"ok": False, "chyba": e.__class__.__name__}
        writer.write(json.dumps(u8(odp), ensure_ascii=False).encode("utf-8") + b"\n")
        await writer.drain()
    except Exception:
        pass
    finally:
        try:
            writer.close()
        except Exception:
            pass


async def vlastnik_server():
    os.makedirs(os.path.dirname(VLASTNIK_SOCK), exist_ok=True)
    try:
        os.unlink(VLASTNIK_SOCK)
    except FileNotFoundError:
        pass
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stara = os.umask(0o117)   # socket vznikne rovno s pravami 0660
    try:
        s.bind(VLASTNIK_SOCK)
    finally:
        os.umask(stara)
    os.chmod(VLASTNIK_SOCK, 0o660)
    return await asyncio.start_unix_server(vlastnik_spojenie, sock=s)


def nastroj(fn):
    """Obal: audit kazdeho volania + limit."""
    import functools

    @functools.wraps(fn)
    async def obal(*a, **kw):
        t0 = time.time()
        ja()   # kazdy nastroj len s tokenom viazanym na pripojenie (aj tie, co identitu inak nepotrebuju)
        z = {"nastroj": fn.__name__, "identita": _ja_audit(), "uroven": _uroven_audit(), "pripojenie": _pripojenie_audit(),
             "bot": kw.get("bot"), "args": args_audit(kw)}
        try:
            r = await fn(*a, **kw)
            z.update(ok=True, ms=int((time.time() - t0) * 1000))
            return r
        except MostOdmietol as e:
            # most zapis odmietol: do auditu ide len kod dovodu - bez argumentov, teda aj bez obsahu spravy
            z.pop("args", None)
            z.update(ok=False, kod=e.kod, http=e.http, chyba="most odmietol", ms=int((time.time() - t0) * 1000))
            raise
        except Exception as e:
            z.update(ok=False, chyba=skrat(str(e), 300), ms=int((time.time() - t0) * 1000))
            raise
        finally:
            audit(z)
    return mcp.tool()(obal)


@nastroj
async def brana_navod() -> str:
    """Navod: co brana vie a ako ju pouzivat (zacni tu). Obsahuje postup v kazdom behu a zoznam nastrojov podla skupin."""
    reg = boti()
    return _t("navod.text", identita=ja(), uroven=uroven(),
              dispecer=(ja() + ":" + reg["dispecer"]) if reg.get("dispecer") else _t("navod.dispecer_nenastaveny"),
              boti=", ".join(sorted(reg.get("boti", {}))) or "-")


@nastroj
async def hub_inbox(bot: str = "", limit: int = 20, len_priame: bool = True) -> dict:
    """Neprecitane spravy tvojej identity. Pri kazdej je 'pre_bota' (komu z botov patri; prazdne = dispecer). Parameter bot filtruje na jedneho bota.
    Pole dalsia_kontrola_s = o kolko sekund sa mas pytat znova (skor nie)."""
    ods = odoslane()
    disp = boti().get("dispecer", "")
    info = {}
    vys = []
    for m in await neprecitane(info):
        if len_priame and ja() not in (m.get("to") or []):
            continue
        c = ciel_spravy(m, ods)
        if bot and not (c == bot or (not c and bot == disp)):
            continue
        vys.append({"id": zakl_id(m["id"]), "pre_bota": (ja() + ":" + c) if c else "nepriradena->dispecer", "od": m.get("agentId"),
                    "sessionId": m.get("sessionId"), "projekt": m.get("projectId"), "vlakno": m.get("threadId") or "general",
                    "typ": m.get("type"), "cas": m.get("createdAt"), "predmet": m.get("subject"), "text": m.get("text")})
    return {"pocet": len(vys), "spravy": vys[:max(1, min(100, limit))], "dalsia_kontrola_s": info.get("dalsia_kontrola_s", DALSIA_KONTROLA_S)}


@nastroj
async def hub_thread(thread: str, project: str = "", limit: int = 30) -> dict:
    """Spravy jedneho vlakna (najnovsie na konci)."""
    q = "/api/messages?thread=%s&limit=%d" % (quote(thread, safe=""), max(1, min(200, limit)))
    if project:
        q += "&project=" + quote(project, safe="")
    ms = (await hub("GET", q)).get("messages", [])
    return {"spravy": [{"id": zakl_id(m["id"]), "od": m.get("agentId"), "sessionId": m.get("sessionId"), "to": m.get("to"), "cas": m.get("createdAt"),
                        "typ": m.get("type"), "replyTo": m.get("replyToMessageId"), "text": m.get("text")} for m in sorted(ms, key=lambda m: m.get("createdAt", ""))]}


@nastroj
async def hub_send(bot: str, to: list[str], project: str, text: str, thread: str = "general", subject: str = "", type: str = "update",
                   reply_to: str = "") -> dict:
    """Posle spravu pod znackou bota. Adresat moze byt aj konkretne vlakno: 'identita:znacka'.
    ODPOVED na spravu posielaj cez hub_reply, alebo tu s reply_to = id povodnej spravy (staci skratene msg_xxxxxxxx):
    nastavi replyTo a vlakno povodnej spravy a po odoslani ju potvrdi (ACK). Bez toho ostane neprecitana."""
    zn = over_bot(bot)
    orig, pozn = None, ""
    if reply_to.strip():
        orig = await najdi_neprecitanu(reply_to)
        if not orig:
            pozn = "%s nie je medzi neprecitanymi (uz potvrdena alebo nie je pre %s) - bez ACK" % (reply_to.strip(), ja())
    else:
        x = ODPOVED_NA_RE.match(text)
        if x:
            try:
                kand = await najdi_neprecitanu(x.group(1))
            except ValueError:
                kand = None
            if kand and ja() in (kand.get("to") or []) and ciel_spravy(kand, odoslane()) in ("", bot):
                orig = kand
            else:
                pozn = ("odkaz %s na zaciatku textu - bez ACK (nie je neprecitana, nie je pre %s alebo patri inemu botovi); "
                        "na potvrdenie pouzi reply_to alebo hub_ack" % (x.group(1), ja()))
    vlakno = thread or "general"
    if orig and vlakno == "general":
        vlakno = orig.get("threadId") or "general"
    telo = {"agentId": ja(), "sessionId": zn, "projectId": project, "type": type, "threadId": vlakno, "to": to, "text": oznac(text, zn)}
    if subject:
        telo["subject"] = subject
    if orig:
        telo["replyToMessageId"] = zakl_id(orig["id"])
    r = await hub("POST", "/api/messages", telo)
    zapis_odoslane(r.get("messageId"), bot, telo["threadId"])
    vys = {"odoslane": r.get("messageId"), "znacka": zn}
    if orig:
        return await potvrd_po_odoslani(vys, zakl_id(orig["id"]))
    if pozn:
        vys["povodna"] = pozn
    return vys


@nastroj
async def hub_reply(bot: str, message_id: str, text: str, to: list[str] | None = None, subject: str = "") -> dict:
    """Odpoved na spravu (ide do vlakna povodnej spravy, adresat = odosielatel) a ACK povodnej spravy. message_id staci aj skratene msg_xxxxxxxx."""
    zn = over_bot(bot)
    orig = await najdi_neprecitanu(message_id)
    if not orig:
        raise ValueError("Sprava %s nie je medzi neprecitanymi pre %s (uz ACK alebo nie je pre teba). Id ber z hub_inbox." % (message_id, ja()))
    message_id = zakl_id(orig["id"])
    telo = {"agentId": ja(), "sessionId": zn, "projectId": orig.get("projectId"), "type": "reply", "replyToMessageId": message_id,
            "threadId": orig.get("threadId") or "general", "to": to or [orig.get("agentId")], "text": oznac(text, zn)}
    if subject:
        telo["subject"] = subject
    r = await hub("POST", "/api/messages", telo)
    zapis_odoslane(r.get("messageId"), bot, telo["threadId"])
    return await potvrd_po_odoslani({"odoslane": r.get("messageId"), "znacka": zn}, message_id)


@nastroj
async def hub_ack(bot: str, message_id: str) -> dict:
    """Potvrdi precitanie spravy (len po spracovani; ACK je spolocny pre celu identitu). Id staci aj skratene msg_xxxxxxxx."""
    over_bot(bot)
    m = await najdi_neprecitanu(message_id)
    plne = zakl_id(m["id"]) if m else zakl_id(message_id)
    try:
        a = await hub("POST", "/api/messages/%s/ack" % quote(plne, safe=""), {"agentId": ja()})
    except MostOdmietol as e:
        if e.http == 404:
            raise ValueError("Sprava %s neexistuje (alebo nie je pre %s). Id ber z hub_inbox." % (message_id, ja())) from None
        raise
    return {"ack": a.get("ok"), "id": plne}


@nastroj
async def hub_agents() -> dict:
    """Ucastnici (id, stav, posledny kontakt, rola)."""
    st = await hub("GET", "/api/state")
    ag = st.get("agents") or []
    return {"pocet": len(ag), "agenti": [{"id": a.get("id"), "stav": a.get("status"), "lastSeen": a.get("lastSeen"), "rola": skrat(a.get("role") or "", 120)} for a in ag]}


@nastroj
async def hub_projects() -> dict:
    """Projekty (id, nazov, clenovia)."""
    st = await hub("GET", "/api/state")
    pr = st.get("projects") or []
    return {"pocet": len(pr), "projekty": [{"id": p.get("id"), "nazov": p.get("name"), "clenov": len(p.get("agents") or [])} for p in pr]}


@nastroj
async def tasks_list(owner: str = "ja", project: str = "", only_open: bool = True, limit: int = 100) -> dict:
    """Ulohy (predvolene owner='ja' = ulohy tvojej identity; prazdne = vsetky). only_open vynecha done/cancelled."""
    if owner == "ja":
        owner = ja()
    q = "/api/tasks?limit=500"
    if owner:
        q += "&owner=" + quote(owner, safe="")
    if project:
        q += "&project=" + quote(project, safe="")
    ts = (await hub("GET", q)).get("tasks", [])
    if only_open:
        ts = [t for t in ts if t.get("status") not in ("done", "cancelled")]
    ts.sort(key=lambda t: t.get("updatedAt", ""), reverse=True)
    # bot ulohy cital, ale nepreberal - odpoved zoznamu preto vyslovne hovori, co ma urobit
    _koncove = ("done", "completed", "rejected", "submitted-for-review")
    _ja = ja()
    nepr = [t.get("id") for t in ts if isinstance(t, dict) and t.get("ownerAgentId") == _ja and not t.get("acceptedAt")
            and str(t.get("status") or "").lower() not in _koncove
            and not str(t.get("status") or "").lower().startswith(("superseded", "cancelled", "canceled", "archived"))]
    vys = {"pocet": len(ts), "neprevzate": len(nepr), "ulohy": [{"id": t.get("id"), "projekt": t.get("projectId"), "stav": t.get("status"), "vlastnik": t.get("ownerAgentId"),
                                          "nazov": t.get("title"), "prevzata": t.get("acceptedAt"), "zmenena": t.get("updatedAt")} for t in ts[:max(1, min(500, limit))]]}
    if nepr:
        vys["pokyn"] = "Mas %d neprevzatych uloh svojej identity. Prevezmi ich HNED: task_action accept, potom start, a pracuj na nich v tomto behu (dispecer ich rozdeli botom podla znacky v nazve alebo odbornosti). Ak ulohu nevies splnit, zapis presny dovod cez task_action note a napis zadavatelovi. Len precitana uloha je nesplnena povinnost." % len(nepr)
    return vys


@nastroj
async def task_get(task_id: str) -> dict:
    """Detail ulohy vratane historie."""
    ts = (await hub("GET", "/api/tasks?limit=1000")).get("tasks", [])
    t = next((x for x in ts if x.get("id") == task_id), None)
    if not t:
        raise ValueError("Uloha %s nenajdena" % task_id)
    return t


@nastroj
async def task_create(bot: str, project: str, title: str, description: str, owner: str = "ja") -> dict:
    """Zalozi ulohu (vlastnik predvolene 'ja' = tvoja identita)."""
    zn = over_bot(bot)
    if owner == "ja":
        owner = ja()
    r = await hub("POST", "/api/tasks", {"agentId": ja(), "projectId": project, "ownerAgentId": owner, "title": "[%s] %s" % (zn, title), "description": oznac(description, zn)})
    return {"uloha": r.get("taskId") or (r.get("task") or {}).get("id") or r.get("id"), "znacka": zn}


@nastroj
async def task_action(bot: str, task_id: str, action: str, note: str = "") -> dict:
    """Akcia nad ulohou: accept, start, report, submit, return, approve (a dalsie, ktore most pozna). Pri report/submit daj dokaz v note."""
    zn = over_bot(bot)
    if action in ("report", "submit") and not note.strip():
        raise ValueError("Pri %s je note povinna (co je hotove + dokaz)." % action)
    r = await hub("PATCH", "/api/tasks/" + quote(task_id, safe=""), {"agentId": ja(), "action": action, "note": "[od: %s] %s" % (zn, note or action)})
    st = (r.get("task") or {}).get("status") or ((r.get("tasks") or [{}])[0].get("status"))
    return {"uloha": task_id, "akcia": action, "stav": st, "znacka": zn}


@nastroj
async def bots_list() -> dict:
    """Register botov (znacka -> meno, id v aplikacii) a dispecer."""
    return boti()


@nastroj
async def bot_register(tag: str, name: str, app_bot_id: str = "", dispatcher: bool = False) -> dict:
    """Zaregistruje (alebo potvrdi) bota: znacka <identita>:<tag>. Zapise register brany."""
    if not ZNACKA_RE.match(tag):
        raise ValueError("Zla znacka (male pismena, cislice, pomlcka; 2-40 znakov)")
    reg = boti()
    stary = reg.setdefault("boti", {}).get(tag, {})
    reg["boti"][tag] = {"nazov": name, "appBotId": app_bot_id or stary.get("appBotId", ""), "stav": "potvrdeny botom (brana)", "zmenene": teraz()}
    if dispatcher:
        reg["dispecer"] = tag
    tmp = STAV + "/boti-%s.json.tmp" % ja()
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(u8(reg), f, ensure_ascii=False, indent=2)
    os.replace(tmp, STAV + "/boti-%s.json" % ja())
    return {"registrovany": ja() + ":" + tag, "dispecer": reg.get("dispecer")}


# ---------- straz (ASGI obal okolo MCP aplikacie): adresa klienta, predpona pripojenia, neuspesne prihlasenia, limit ----------
def adresa_klienta(scope, hl):
    """Adresa klienta. Z hlavicky sa berie LEN ak je jej nazov vyslovne nastaveny (NEXUS_BRANA_ADRESA_HLAVICKA) - vtedy
    posledna adresa v zozname, teda ta, ktoru pridala proxy tesne pred branou. Inak (aj ked hlavicka chyba) z priameho spojenia."""
    if ADRESA_HLAVICKA:
        casti = [x.strip() for x in hl.get(ADRESA_HLAVICKA, "").split(",") if x.strip()]
        if casti:
            return casti[-1][:64]
    return str((scope.get("client") or ["?"])[0])


def _klient_basic(a):
    """client_id z hlavicky Authorization: Basic (klient sa moze na /token hlasit aj takto)."""
    if not a.lower().startswith("basic "):
        return ""
    try:
        return unquote(base64.b64decode(a[6:].strip()).decode("utf-8").split(":", 1)[0])
    except Exception:
        return ""


class Okna:
    """Pocty udalosti v posuvnom okne podla kluca (identita, adresa, povodca)."""

    def __init__(self, sekund):
        self.sekund = sekund
        self.d = {}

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
        if len(self.d) > 20000:   # pamat: najprv prec vyprsane kluce; ak ich je stale privela, zacne sa odznova
            for k in [k for k, q in self.d.items() if not q or t - q[-1] > self.sekund]:
                self.d.pop(k, None)
            if len(self.d) > 20000:
                self.d.clear()
        self.d.setdefault(kluc, deque()).append(t)


# ---------- predpona pripojenia: /p/<kod>/... (vsetky cesty OAuth aj MCP ziju pod nou) ----------
WK_AS, WK_PR = "/.well-known/oauth-authorization-server", "/.well-known/oauth-protected-resource"
VNUTORNE = ("/mcp", "/authorize", "/token", "/register", "/revoke")
KOD_ADRESY_RE = re.compile(r"^[A-Za-z0-9_-]{43,86}$")


def rozloz(cesta):
    """Cesta poziadavky -> (ma tvar adresy pripojenia, kod pripojenia, vnutorna cesta aplikacie). Tvary:
      /p/<kod>/mcp | /authorize | /token | /register | /revoke
      /.well-known/oauth-protected-resource/p/<kod>/mcp     (RFC 9728: well-known pred cestou zdroja)
      /.well-known/oauth-authorization-server/p/<kod>       (RFC 8414: well-known pred cestou vydavatela)
    Ina cesta: (False, "", ""). Tvar adresy s nepripustnym kodom alebo cestou: (True, "", "")."""
    c = cesta.rstrip("/")
    if c.startswith(WK_AS + "/p/"):
        kod, vn = c[len(WK_AS) + 3:], WK_AS
    elif c.startswith(WK_PR + "/p/"):
        kod, _, zvysok = c[len(WK_PR) + 3:].partition("/")
        vn = WK_PR + "/mcp" if zvysok == "mcp" else ""
    elif c.startswith("/p/"):
        kod, _, zvysok = c[3:].partition("/")
        vn = "/" + zvysok if "/" + zvysok in VNUTORNE else ""
    else:
        return False, "", ""
    return (True, kod, vn) if vn and KOD_ADRESY_RE.match(kod) else (True, "", "")


def prepis_adresy(v, kod):
    """V metadatach OAuth nahradi adresy brany adresami pod predponou pripojenia (vydavatel, koncove body, adresa zdroja).
    Vnutorna aplikacia o predpone nevie: vydavatel je pre nu <verejna adresa>, zdroj <verejna adresa>/mcp."""
    pred = "%s/p/%s" % (VEREJNA, kod)
    if isinstance(v, str):
        if v.rstrip("/") == VEREJNA:
            return pred
        return pred + v[len(VEREJNA):] if v.startswith(VEREJNA + "/") else v
    if isinstance(v, dict):
        return {k: prepis_adresy(x, kod) for k, x in v.items()}
    if isinstance(v, list):
        return [prepis_adresy(x, kod) for x in v]
    return v


class Straz:
    def __init__(self, app):
        self.app = app
        self.okno = Okna(60)    # limit poziadaviek: "identita:<i>" po overeni tokenu, "adresa:<a>" pred nim
        self.zle = Okna(600)    # neuspesne prihlasenia: povodca = adresa, pri znamom klientovi "adresa|client_id"; "*" = vsetci spolu

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        if scope["type"] != "http":
            return   # ine spojenia (websocket) brana neobsluhuje
        hl = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        ip = adresa_klienta(scope, hl)
        t = time.time()
        if scope.get("path", "") == "/zdravie":
            return await self._odpoved(send, 200, {"ok": True, "brana": "nexus-brana-boti"})
        # 0. adresa pripojenia: predpona sa overi (sha256 kodu v stave, pripojenie nove v lehote alebo spojene) a odstrani
        tvar, kod, vn = rozloz(scope.get("path", ""))
        pid = _sha(kod) if kod else ""
        if not pid or not OAUTH.platne(pid):
            return await self._mimo(send, tvar, ip, t)
        scope = dict(scope, path=vn, raw_path=vn.encode("ascii"), nexus_adresa=ip, nexus_pripojenie=pid)
        znacka = PRIPOJENIE.set({"pid": pid, "kod": kod, "ip": ip})
        try:
            return await self._v_pripojeni(scope, receive, self._prepis(send, vn, kod), hl, ip, t, vn, pid)
        finally:
            PRIPOJENIE.reset(znacka)

    async def _mimo(self, send, tvar, ip, t):
        """Mimo platnej adresy pripojenia: 404 na vsetko. Pokus v tvare adresy pripojenia (neplatny, vyprsany alebo odvolany
        kod) sa povodcovi pocita ako neuspesne prihlasenie. Cesta sa do auditu nezapisuje - mohla by niest kod."""
        if self.okno.pocet("adresa:" + ip, t) >= LIMIT_ZA_MIN:
            return await self._odpoved(send, 429, {"chyba": "limit %d poziadaviek za minutu" % LIMIT_ZA_MIN})
        self.okno.pridaj("adresa:" + ip, t)
        if tvar:
            if self.zle.pocet(ip, t) >= ZLE_LIMIT:
                return await self._odpoved(send, 429, {"chyba": "prilis vela neuspesnych prihlaseni z tohto zdroja - skus o 10 min"})
            self._zly(ip, ip, "/p/<kod>", "neplatna, vyprsana alebo odvolana adresa pripojenia")
        return await self._odpoved(send, 404, {"chyba": "nenajdene"})

    async def _v_pripojeni(self, scope, receive, send, hl, ip, t, cesta, pid):
        # 1. kto vola: platny pristupovy token (pri /token platny obnovovaci token) = opravnena identita.
        #    Overenie tokenu robi aj FastMCP (BranaOAuth.load_access_token); tu sa podla neho len voli limit a pocitaju neuspechy.
        a = hl.get("authorization", "")
        tok = a[7:].strip() if a.lower().startswith("bearer ") else ""
        at = (await OAUTH.load_access_token(tok)) if tok else None
        identita = _subjekt_casti(at.subject)[1] if at else ""
        klient = ""
        if not identita and cesta == "/token" and scope.get("method") == "POST":
            f, receive = await self._formular(receive)
            if f is None:
                return await self._odpoved(send, 413, {"chyba": "telo poziadavky je privelke"})
            klient = f.get("client_id") or _klient_basic(a)
            identita = OAUTH.identita_obnovovacieho(f.get("refresh_token"), klient)
        if identita:
            kluc = "identita:" + identita   # neuspesne prihlasenia inych ani spolocna poistka opravnenu identitu neblokuju
        else:
            kluc = "adresa:" + ip
            # 2. neuspesne prihlasenia sa pocitaju na povodcu, nie spolocne; spolocny strop je len vysoka poistka
            znamy = klient and (OAUTH.s["klienti_meta"].get(klient) or {}).get("pripojenie") == pid
            povodca = (ip + "|" + klient) if znamy else ip
            if self.zle.pocet(povodca, t) >= ZLE_LIMIT:
                return await self._odpoved(send, 429, {"chyba": "prilis vela neuspesnych prihlaseni z tohto zdroja - skus o 10 min"})
            if self.zle.pocet("*", t) >= ZLE_SPOLU:
                return await self._odpoved(send, 429, {"chyba": "prilis vela neuspesnych prihlaseni (spolocna poistka) - skus o 10 min"})
        # 3. limit poziadaviek: po overeni tokenu na identitu, pred nim na adresu klienta
        if self.okno.pocet(kluc, t) >= LIMIT_ZA_MIN:
            return await self._odpoved(send, 429, {"chyba": "limit %d poziadaviek za minutu" % LIMIT_ZA_MIN})
        self.okno.pridaj(kluc, t)
        if identita:
            return await self.app(scope, receive, send)
        if cesta == "/mcp":
            self._zly(povodca, ip, cesta, "chyba alebo neplatny token", pid)
            return await self.app(scope, receive, send)
        if cesta == "/token":
            async def posli(m):   # neuspech = odmietnuta vymena kodu alebo obnovovacieho tokenu
                if m["type"] == "http.response.start" and m["status"] in (400, 401):
                    self._zly(povodca, ip, cesta, "odmietnuta vymena tokenu", pid)
                await send(m)
            return await self.app(scope, receive, posli)
        return await self.app(scope, receive, send)

    def _prepis(self, send, vn, kod):
        """Odpovede vnutornej aplikacie o predpone nevedia. Metadata OAuth sa prepisu na adresy pod predponou pripojenia
        a neukladaju sa do medzipamate (adresa nesie kod); v hlavicke WWW-Authenticate sa prepise adresa metadat zdroja."""
        if vn in (WK_AS, WK_PR + "/mcp"):
            stav = {"start": None, "telo": b""}

            async def posli_metadata(m):
                if m["type"] == "http.response.start":
                    stav["start"] = m
                    return
                if m["type"] != "http.response.body" or stav["start"] is None:
                    return await send(m)
                stav["telo"] += m.get("body", b"")
                if m.get("more_body"):
                    return
                start, telo = stav["start"], stav["telo"]
                if start["status"] == 200:
                    try:
                        telo = json.dumps(prepis_adresy(json.loads(telo.decode("utf-8")), kod)).encode("utf-8")
                    except ValueError:
                        pass
                hlavicky = [(k, v) for k, v in start.get("headers", []) if k.lower() not in (b"content-length", b"cache-control")]
                hlavicky += [(b"content-length", str(len(telo)).encode()), (b"cache-control", b"no-store")]
                await send(dict(start, headers=hlavicky))
                await send({"type": "http.response.body", "body": telo})
            return posli_metadata

        stare, nove = (WK_PR + "/mcp").encode(), ("%s/p/%s/mcp" % (WK_PR, kod)).encode()

        async def posli(m):
            if m["type"] == "http.response.start" and m["status"] in (401, 403):
                m = dict(m, headers=[(k, v.replace(stare, nove) if k.lower() == b"www-authenticate" else v) for k, v in m.get("headers", [])])
            await send(m)
        return posli

    def _zly(self, povodca, ip, cesta, chyba, pid=""):
        t = time.time()
        self.zle.pridaj(povodca, t)
        self.zle.pridaj("*", t)
        audit({"nastroj": "-", "ok": False, "chyba": chyba, "ip": ip, "cesta": cesta, "pripojenie": pid[:12] or None})

    async def _formular(self, receive):
        """Male telo formulara /token sa precita (kvoli client_id a obnovovaciemu tokenu) a vrati aplikacii nezmenene.
        Vrati (polia, novy receive); pri privelkom tele (None, receive)."""
        telo, viac = b"", True
        while viac:
            m = await receive()
            if m["type"] != "http.request":
                break
            telo += m.get("body", b"")
            viac = m.get("more_body", False)
            if len(telo) > 65536:
                return None, receive
        vydane = False

        async def znova():
            nonlocal vydane
            if not vydane:
                vydane = True
                return {"type": "http.request", "body": telo, "more_body": False}
            return await receive()
        try:
            f = {k: v[0] for k, v in parse_qs(telo.decode("utf-8", "replace")).items()}
        except Exception:
            f = {}
        return f, znova

    async def _odpoved(self, send, kod, telo):
        b = json.dumps(telo).encode()
        await send({"type": "http.response.start", "status": kod, "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(b)).encode())]})
        await send({"type": "http.response.body", "body": b})


async def hlavna():
    import uvicorn
    try:
        from mcp.server.transport_security import TransportSecuritySettings
        mcp.settings.transport_security = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    except Exception:
        pass
    vlastnik = await vlastnik_server()
    server = uvicorn.Server(uvicorn.Config(Straz(mcp.streamable_http_app()), host="127.0.0.1", port=PORT, log_level="warning",
                                           proxy_headers=False))
    try:
        await server.serve()
    finally:
        vlastnik.close()
        try:
            os.unlink(VLASTNIK_SOCK)
        except OSError:
            pass


if __name__ == "__main__":
    asyncio.run(hlavna())
