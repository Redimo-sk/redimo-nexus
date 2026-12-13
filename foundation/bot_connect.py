# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Bots the owner connects in the console: one route, /bot-connect (API v1, fixture bot-connect-fixture-v1.json).

GET lists the bots and their connection state. POST {action: create | refresh | disconnect} creates a bot with its
first connection, issues a new one-time address, or revokes the selected connection.

OAuth return addresses (2001291, contract of the gateway 2001161 with the zdroj extension, me 419399): GET adds
"redirect" {entries: [{uri, source: env | wizard}], revision} or null when the gateway is off or does not know the
operation. POST {action: redirect, uris, revision} replaces the wizard's part (0 to 5 exact https addresses; the
node configuration's part is never changed here). The gateway tries every new address (register, authorize S256,
token) before it stores anything; only "skuska": "ok" counts as a passed test. A grok-bot create or refresh without
any address answers 409 bot_redirect_missing; a gateway without its owner account (vlastnik-nenastaveny)
answers 409 gateway_owner_missing.

B1 "Grok v Nexuse" (type grok-nexus) runs inside this Nexus on the holder's Grok subscription: no public address, no
texts, its connection is live at once. For these bots GET adds the limit state (a catalog sentence with the reset time
and one step) and the profile versions; POST limits | weight | profile | profile_read | profile_restore change the
bots' share of the subscription, a bot's weight and its profile. Only the owner of this console can do that (core
procedures owner_b1_*, uid checked again by the core). Managers have no path here.

nexus.py calls handle() only for the owner of a verified console session (same guard as /setup: session, Origin and
Host, risk consent). This module talks to the bot gateway over its control socket as the console service; the
gateway accepts the owner uid (za_uid) only from that service, and the Nexus core checks it again against the owner
bound to this console. The one-time address and the texts for the bot exist only in the single response body
(no-store): this module never logs, stores, audits or repeats them. A repeated create returns no texts.
"""
import json
import os
import re
import socket
import threading
import time
from urllib.parse import parse_qs, urlparse

from maria_owner import DatabaseUnavailable, InactiveOwner, require_active_owner

SOCKET = os.environ.get("NEXUS_BRANA_VLASTNIK_SOCK", "/run/redimo-nexus-brana-boti/vlastnik.sock")
MAX_BODY = 4096
MAX_BODY_PROFILE = 16384     # action profile only: up to 4000 characters of instructions
B1_TYPE = "grok-nexus"
MAX_ANSWER = 1024 * 1024
LIMIT_PER_MIN = 20
REQUEST_RE = re.compile(r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
LEVEL_RE = re.compile(r"^lvl_[0-9a-f]{16}$")
CONNECTION_RE = re.compile(r"^con_[0-9a-f]{16}$")
LANGS = ("sk", "cs", "en")
TYPES = {
    "sk": [{"id": "grok-bot", "label": "Grok Bot", "needs_texts": True}, {"id": "mcp", "label": "Iný bot s MCP", "needs_texts": True},
           {"id": B1_TYPE, "label": "Grok v Nexuse", "needs_texts": False, "needs_public_address": False}],
    "cs": [{"id": "grok-bot", "label": "Grok Bot", "needs_texts": True}, {"id": "mcp", "label": "Jiný bot s MCP", "needs_texts": True},
           {"id": B1_TYPE, "label": "Grok v Nexusu", "needs_texts": False, "needs_public_address": False}],
    "en": [{"id": "grok-bot", "label": "Grok Bot", "needs_texts": True}, {"id": "mcp", "label": "Other MCP bot", "needs_texts": True},
           {"id": B1_TYPE, "label": "Grok in Nexus", "needs_texts": False, "needs_public_address": False}],
}
# B1 limit catalog (SK, CS, EN): one sentence with the reset time and one step. {reset} is UTC, {share} the bots' share.
B1_LIMIT = {
    "sk": {
        "len_priame": ("Predplatné Groka je využité nad 80 %. Bot do {reset} odpovedá len na tvoje priame správy.",
                       "Ak má bot odpovedať aj ostatným, počkaj na obnovu limitu."),
        "zastavene": ("Predplatné Groka je využité nad 95 %. Boti sú zastavení do {reset}, zvyšok patrí manažérovi.",
                      "Počkaj na obnovu limitu."),
        "vypnute": ("Podiel botov na predplatnom Groka je 0 %, bot sa nespustí.",
                    "Nastav podiel botov vyšší ako 0 %."),
        "strop_botov": ("Boti spolu vyčerpali svoj podiel {share} % do {reset}.",
                        "Zvýš podiel botov (najviac 80 %) alebo počkaj na obnovu."),
        "strop_bota": ("Tento bot vyčerpal svoju časť podielu botov do {reset}.",
                       "Zvýš jeho váhu alebo podiel botov, alebo počkaj na obnovu."),
        "bez_merania": ("Nexus nemá čerstvé meranie čerpania Groka, preto sa bot nespustí.",
                        "Otvor limity poskytovateľov a obnov meranie Groka."),
        "nedostupne": ("Stav limitu botov nie je dostupný, preto sa bot nespustí.",
                       "Skús to o chvíľu znova."),
        "stara_verzia": ("Bot beží s pokynmi verzie {loaded}; verzia {version} sa načíta pri ďalšej správe.", ""),
    },
    "cs": {
        "len_priame": ("Předplatné Groku je využité nad 80 %. Bot do {reset} odpovídá jen na tvé přímé zprávy.",
                       "Pokud má bot odpovídat i ostatním, počkej na obnovu limitu."),
        "zastavene": ("Předplatné Groku je využité nad 95 %. Boti jsou zastaveni do {reset}, zbytek patří manažerovi.",
                      "Počkej na obnovu limitu."),
        "vypnute": ("Podíl botů na předplatném Groku je 0 %, bot se nespustí.",
                    "Nastav podíl botů vyšší než 0 %."),
        "strop_botov": ("Boti společně vyčerpali svůj podíl {share} % do {reset}.",
                        "Zvyš podíl botů (nejvýše 80 %) nebo počkej na obnovu."),
        "strop_bota": ("Tento bot vyčerpal svou část podílu botů do {reset}.",
                       "Zvyš jeho váhu nebo podíl botů, nebo počkej na obnovu."),
        "bez_merania": ("Nexus nemá čerstvé měření čerpání Groku, proto se bot nespustí.",
                        "Otevři limity poskytovatelů a obnov měření Groku."),
        "nedostupne": ("Stav limitu botů není dostupný, proto se bot nespustí.",
                       "Zkus to za chvíli znovu."),
        "stara_verzia": ("Bot běží s pokyny verze {loaded}; verze {version} se načte při další zprávě.", ""),
    },
    "en": {
        "len_priame": ("The Grok subscription is over 80 % used. Until {reset} the bot answers only your direct messages.",
                       "Wait for the limit reset if the bot should answer others too."),
        "zastavene": ("The Grok subscription is over 95 % used. Bots are stopped until {reset}; the rest is the manager's.",
                      "Wait for the limit reset."),
        "vypnute": ("The bots' share of the Grok subscription is 0 %, so the bot does not start.",
                    "Set the bots' share above 0 %."),
        "strop_botov": ("The bots together used their {share} % share until {reset}.",
                        "Raise the bots' share (at most 80 %) or wait for the reset."),
        "strop_bota": ("This bot used its part of the bots' share until {reset}.",
                       "Raise its weight or the bots' share, or wait for the reset."),
        "bez_merania": ("Nexus has no fresh measurement of Grok usage, so the bot does not start.",
                        "Open the provider limits and refresh the Grok measurement."),
        "nedostupne": ("The bots' limit state is unavailable, so the bot does not start.",
                       "Try again in a moment."),
        "stara_verzia": ("The bot runs with instructions version {loaded}; version {version} loads with the next message.", ""),
    },
}
B1_ERRORS = {"nepovolene_uid": (403, None), "zly_limit": (422, "invalid_limit"), "zla_vaha": (422, "invalid_weight"),
             "neznamy_bot": (422, "invalid_name"), "stara_verzia": (409, "stale_version"), "zly_profil": (422, "invalid_profile"),
             "neznama_verzia": (422, "invalid_version"), "b1_nedostupne": (503, "database_unavailable")}
STATE = {"nove": "waiting", "spojene": "connected", "odvolane": "revoked", "vyprsane": "expired"}
# gateway error -> (HTTP status, API error); anything else is 503 gateway_unavailable
ERRORS = {
    "nepovolene-uid": (403, None),
    "ina-poziadavka": (409, "request_mismatch"),
    "meno-obsadene": (409, "name_taken"),
    "stara-generacia": (409, "stale_generation"),
    "zmenene-pripojenie": (409, "stale_generation"),
    "nezname-pripojenie": (409, "stale_generation"),
    "zle-meno": (422, "invalid_name"),
    "neznama-identita": (422, "invalid_name"),
    "zly-typ": (422, "invalid_type"),
    "neznama-uroven": (422, "invalid_level"),
    "zla-uroven": (422, "invalid_level"),
    "cudzia-uroven": (403, None),
    "nepovolena-operacia": (403, None),
    "bez-adresy": (409, "no_public_address"),
    "bot_redirect_missing": (409, "bot_redirect_missing"),
    "zmena-medzitym": (409, "stale_revision"),
    "vela-redirect": (400, "too_many_redirects"),
    # the gateway has no owner account recorded (NEXUS_BRANA_VLASTNIK_UID): not a refused owner, so no 403
    "vlastnik-nenastaveny": (409, "gateway_owner_missing"),
}
# gateway errors of redirect_nastav that name the address (index into the sent list)
INDEXED = {"zly-redirect": (400, "invalid_redirect"), "skuska-neprela": (422, "redirect_test_failed")}
REDIRECT_MAX, REDIRECT_LEN = 5, 2048
REVISION_RE = re.compile(r"^[0-9a-f]{16}$")
SOURCES = {"env": "env", "sprievodca": "wizard"}


class GatewayOff(Exception):
    """The gateway is not running (no control socket): it has no public address yet."""


class GatewayUnavailable(Exception):
    pass


class _B1Error(Exception):
    """A refusal of an owner_b1_* core procedure (SIGNAL text) or the unit 0083 missing."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _b1_call(store, sql, args):
    """One owner_b1_* procedure for the owner of this console; rows of its first result set."""
    driver = getattr(store, "driver", None)
    errors = driver.MySQLError if driver is not None else ()
    with store.cursor() as cur:
        require_active_owner(cur)
        try:
            cur.execute(sql, args)
            rows = list(cur.fetchall() or ())
            while cur.nextset():
                pass
        except errors as err:
            if len(err.args) > 1 and err.args[0] == 1644:
                raise _B1Error(str(err.args[1])) from None
            if err.args and err.args[0] in (1142, 1305, 1370):    # unit 0083 not installed or no grant
                raise _B1Error("b1_nedostupne") from None
            raise
    return rows


def _b1_time(value, lang):
    if value is None:
        return ""
    from datetime import datetime
    if not isinstance(value, datetime):
        try:
            value = datetime.fromisoformat(str(value))
        except ValueError:
            return ""
    return value.strftime("%Y-%m-%d %H:%M UTC") if lang == "en" else value.strftime("%-d. %-m. %Y %H:%M UTC")


def _b1_num(value):
    """DECIMAL from the driver (MariaDB types the UNION columns of owner_b1_status) as a JSON number."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    number = float(value)
    return int(number) if number.is_integer() else number


def b1_status(store, uid, lang):
    """{name: {limit, profile}} and the setting for grok-nexus bots; an unavailable state blocks every bot (safe side)."""
    try:
        rows = _b1_call(store, "CALL owner_b1_status(%s)", (uid,))
    except _B1Error:
        rows = None
    if rows is None:
        text, step = B1_LIMIT[lang]["nedostupne"]
        return None, {"code": "nedostupne", "allowed": False, "message": text, "step": step}
    setting = next((r for r in rows if r.get("name") is None), {})
    out = {}
    for r in rows:
        if r.get("name") is None:
            continue
        code = r.get("code") or "nedostupne"
        limit = {"code": code, "allowed": bool(r.get("allowed")), "direct_only": bool(r.get("direct_only"))}
        if r.get("resets_at") is not None:
            limit["resets_at"] = _utc(r["resets_at"].isoformat() + "+00:00") if hasattr(r["resets_at"], "isoformat") else None
        if code in B1_LIMIT[lang]:
            text, step = B1_LIMIT[lang][code]
            limit["message"] = text.format(reset=_b1_time(r.get("resets_at"), lang), share=_b1_num(setting.get("share_pct")) if setting.get("share_pct") is not None else "")
            limit["step"] = step
        profile = {"version": _b1_num(r.get("profile_version")), "loaded_version": _b1_num(r.get("loaded_version")),
                   "weight": _b1_num(r.get("weight"))}
        if r.get("loaded_version") is not None and r.get("loaded_sha256") != r.get("profile_sha256"):
            profile["message"] = B1_LIMIT[lang]["stara_verzia"][0].format(loaded=r["loaded_version"], version=r["profile_version"])
        out[r["name"]] = {"limit": limit, "profile": profile}
    b1 = {"share_pct": _b1_num(setting.get("share_pct")), "split_mode": setting.get("split_mode"),
          "used_pct": float(setting["used_pct"]) if setting.get("used_pct") is not None else None,
          "bots_used_pct": float(setting["bots_used"]) if setting.get("bots_used") is not None else None}
    return b1, out


def b1_post(store, uid, data):
    """POST actions of grok-nexus bots (owner only; the core checks the uid again)."""
    action = data["action"]
    fields = {"limits": {"share_pct", "split_mode"}, "weight": {"name", "weight"},
              "profile": {"name", "version", "role", "instructions"}, "profile_read": {"name"},
              "profile_restore": {"name", "version", "restore_version"}}[action]
    if set(data) - {"action", "request_id", "lang"} - fields or fields - set(data):
        return 400, {}
    def whole(value, low, high):
        return not isinstance(value, bool) and isinstance(value, int) and low <= value <= high
    if "name" in fields and not (isinstance(data["name"], str) and NAME_RE.match(data["name"])):
        return 422, {"error": "invalid_name"}
    try:
        if action == "limits":
            if not whole(data["share_pct"], 0, 80) or data["split_mode"] not in ("equal", "weight"):
                return 422, {"error": "invalid_limit"}
            _b1_call(store, "CALL owner_b1_set_limit(%s,%s,%s)", (uid, data["share_pct"], data["split_mode"]))
            return 200, {"share_pct": data["share_pct"], "split_mode": data["split_mode"]}
        if action == "weight":
            if not whole(data["weight"], 1, 100):
                return 422, {"error": "invalid_weight"}
            _b1_call(store, "CALL owner_b1_set_weight(%s,%s,%s)", (uid, data["name"], data["weight"]))
            return 200, {"name": data["name"], "weight": data["weight"]}
        if action == "profile_read":
            rows = _b1_call(store, "CALL owner_b1_profile(%s,%s)", (uid, data["name"]))
            return 200, {"name": data["name"], "versions": [
                {"version": r["version"], "role": r["role_text"], "instructions": r["instructions"], "sha256": r["sha256"],
                 "changed_by": r["changed_by"], "restored_from": r["restored_from"], "current": bool(r["current"])} for r in rows]}
        if not whole(data["version"], 1, 999999999):
            return 422, {"error": "invalid_version"}
        if action == "profile":
            role, text = data["role"], data["instructions"]
            if (not isinstance(role, str) or not 1 <= len(role.strip()) <= 400 or not isinstance(text, str) or len(text) > 4000
                    or "\x00" in role + text):
                return 422, {"error": "invalid_profile"}
            rows = _b1_call(store, "CALL owner_b1_profile_set(%s,%s,%s,%s,%s,NULL)", (uid, data["name"], data["version"], role, text))
        else:
            if not whole(data["restore_version"], 1, 999999999):
                return 422, {"error": "invalid_version"}
            rows = _b1_call(store, "CALL owner_b1_profile_set(%s,%s,%s,NULL,NULL,%s)",
                            (uid, data["name"], data["version"], data["restore_version"]))
        return 200, {"name": data["name"], "version": rows[0]["version"], "sha256": rows[0]["sha256"]}
    except _B1Error as err:
        status, error = B1_ERRORS.get(err.code, (400, None))
        return status, ({"error": error} if error else {})


class _Limiter:
    def __init__(self):
        self.lock, self.seen = threading.Lock(), {}

    def allow(self, uid):
        now = time.monotonic()
        with self.lock:
            recent = [t for t in self.seen.get(uid, ()) if now - t < 60]
            if len(recent) >= LIMIT_PER_MIN:
                self.seen[uid] = recent
                return False
            recent.append(now)
            self.seen[uid] = recent
            return True


LIMITER = _Limiter()


def gateway(request, timeout=40):
    """One JSON line to the gateway control socket, one JSON line back."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            try:
                sock.connect(SOCKET)
            except (FileNotFoundError, ConnectionRefusedError):
                raise GatewayOff() from None
            sock.sendall(json.dumps(request, ensure_ascii=False).encode("utf-8") + b"\n")
            data = bytearray()
            while not data.endswith(b"\n"):
                chunk = sock.recv(65536)
                if not chunk:
                    break
                data += chunk
                if len(data) > MAX_ANSWER:
                    raise GatewayUnavailable()
    except GatewayOff:
        raise
    except (OSError, ValueError):
        raise GatewayUnavailable() from None
    try:
        answer = json.loads(bytes(data).decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise GatewayUnavailable() from None
    if not isinstance(answer, dict) or not isinstance(answer.get("ok"), bool):
        raise GatewayUnavailable()
    return answer


def is_public(address):
    try:
        url = urlparse(address or "")
    except ValueError:
        return False
    host = (url.hostname or "").lower()
    return url.scheme == "https" and bool(host) and host not in ("localhost", "127.0.0.1", "::1", "example.org", "www.example.org")


def directory(store):
    """(level of the bot conversation or None, {name: bot type}) from the core."""
    with store.cursor() as cur:
        require_active_owner(cur)
        cur.execute("SELECT level_id,level_name FROM owner_console_bot_scope")
        scope = cur.fetchall()
        cur.execute("SELECT name,bot_type FROM owner_console_bot_directory ORDER BY name")
        bots = {row["name"]: row["bot_type"] for row in cur.fetchall()}
    return (scope[0] if len(scope) == 1 else None), bots


def _connection(row, kind, level_id):
    state = STATE.get(row.get("stav"), "revoked")
    out = {"connection_id": row["pripojenie"], "generation": row["generacia"], "name": row["identita"], "type": kind,
           "level_id": level_id, "state": state}
    if state in ("waiting", "expired") and row.get("plati_do"):
        out["expires_at"] = _utc(row["plati_do"])
    last = (row.get("posledne_volanie") or {}).get("ts") or row.get("spojene")
    if state == "connected" and last:
        out["last_seen"] = _utc(last)
    return out


def _utc(value):
    """Gateway time (ISO 8601 with offset) as ...Z, whole seconds."""
    from datetime import datetime, timezone
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None


def _status(uid):
    """Gateway state for the owner: (public, rows). GatewayOff -> (False, [])."""
    try:
        answer = gateway({"op": "stav", "za_uid": uid})
    except GatewayOff:
        return False, []
    if not answer["ok"]:
        raise _Refused(answer.get("chyba"))
    rows = answer.get("pripojenia")
    if not isinstance(rows, list):
        raise GatewayUnavailable()
    return is_public(answer.get("verejna")), rows


class _Refused(Exception):
    def __init__(self, code):
        super().__init__("gateway refused")
        self.code = code if isinstance(code, str) else ""


def _error(code):
    status, error = ERRORS.get(code, (503, "gateway_unavailable"))
    return status, ({"error": error} if error else {})


def redirect_ok(uri):
    """The gateway's rule for one return address: absolute https with a host, no userinfo, fragment, '*', blank or
    control character, at most 2048 characters. Compared exactly later, so nothing is normalised here."""
    if not isinstance(uri, str) or not 0 < len(uri) <= REDIRECT_LEN or "*" in uri or "#" in uri:
        return False
    if any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in uri) or not uri.startswith("https://"):
        return False
    try:
        url = urlparse(uri)
        url.port
    except ValueError:
        return False
    return url.scheme == "https" and bool(url.hostname) and "@" not in url.netloc


def _redirect(answer):
    """{entries, revision} from a redirect_stav / redirect_nastav answer; anything else is GatewayUnavailable."""
    rows, revision = answer.get("redirect"), answer.get("revizia")
    if not isinstance(rows, list) or len(rows) > 2 * REDIRECT_MAX or not isinstance(revision, str) \
            or not REVISION_RE.match(revision):
        raise GatewayUnavailable()
    entries = []
    for row in rows:
        if not (isinstance(row, dict) and set(row) == {"adresa", "zdroj"} and row["zdroj"] in SOURCES
                and redirect_ok(row["adresa"])):
            raise GatewayUnavailable()
        entries.append({"uri": row["adresa"], "source": SOURCES[row["zdroj"]]})
    if len({e["uri"] for e in entries}) != len(entries):
        raise GatewayUnavailable()
    return {"entries": entries, "revision": revision}


def _redirect_state(uid):
    """The gateway's return addresses, or None when the gateway is off, older than the operation (neznama-operacia)
    or answers out of contract: the bot list still loads, the wizard part stays hidden (nothing can be changed)."""
    try:
        answer = gateway({"op": "redirect_stav", "za_uid": uid})
    except (GatewayOff, GatewayUnavailable):
        return None
    if not answer["ok"]:
        if answer.get("chyba") in ("nepovolene-uid", "cudzia-uroven"):
            raise _Refused(answer.get("chyba"))
        return None
    try:
        return _redirect(answer)
    except GatewayUnavailable:
        return None


def _redirect_post(uid, data):
    if set(data) != {"action", "request_id", "uris", "revision"}:
        return 400, {}
    uris, revision = data["uris"], data["revision"]
    if not isinstance(uris, list) or not isinstance(revision, str) or not REVISION_RE.match(revision):
        return 400, {}
    if len(uris) > REDIRECT_MAX:
        return 400, {"error": "too_many_redirects"}
    for index, uri in enumerate(uris):
        if not redirect_ok(uri) or uris.index(uri) != index:
            return 400, {"error": "invalid_redirect", "index": index}
    answer = gateway({"op": "redirect_nastav", "za_uid": uid, "redirect": uris, "revizia": revision})
    if not answer["ok"]:
        code = answer.get("chyba")
        if code in INDEXED:
            index = answer.get("index")
            status, error = INDEXED[code]
            if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(uris):
                raise GatewayUnavailable()
            body = {"error": error, "index": index}
            # 2001344: the gateway's canonical form of a refused address (field navrh, 2001161) goes to the wizard
            # only as an address that passes the same rule and differs from the one sent; the wizard only offers it.
            navrh = answer.get("navrh")
            if code == "zly-redirect" and isinstance(navrh, str) and navrh != uris[index] and redirect_ok(navrh):
                body["navrh"] = navrh
            return status, body
        return _error(code)
    state = _redirect(answer)
    # Only a passed test of the gateway counts, and the wizard part must be exactly what was sent.
    if answer.get("skuska") != "ok" or sorted(e["uri"] for e in state["entries"] if e["source"] == "wizard") \
            != sorted(u for u in uris if u not in {e["uri"] for e in state["entries"] if e["source"] == "env"}):
        raise GatewayUnavailable()
    return 200, {"redirect": state, "test": "passed"}


def _texts(value):
    if not isinstance(value, list) or not value:
        raise GatewayUnavailable()
    out = []
    for item in value:
        if not (isinstance(item, dict) and isinstance(item.get("n"), int) and isinstance(item.get("label"), str)
                and isinstance(item.get("secret"), bool) and isinstance(item.get("value"), str)):
            raise GatewayUnavailable()
        out.append({"n": item["n"], "label": item["label"], "secret": item["secret"], "value": item["value"]})
    return out


def _read(handler):
    sizes = handler.headers.get_all("Content-Length", [])
    if len(sizes) != 1 or not sizes[0].isdecimal() or not 1 <= int(sizes[0]) <= MAX_BODY_PROFILE:
        raise ValueError("size")
    if handler.headers.get_content_type() != "application/json" or "Transfer-Encoding" in handler.headers:
        raise ValueError("type")
    data = json.loads(handler.rfile.read(int(sizes[0])))
    if not isinstance(data, dict):
        raise ValueError("body")
    # the larger body is only for a bot profile; every other request keeps the 4096 B limit
    if int(sizes[0]) > MAX_BODY and data.get("action") != "profile":
        raise ValueError("size")
    return data


def _lang(value, default="sk"):
    if value is None:
        return default
    if value not in LANGS:
        raise ValueError("lang")
    return value


def get(store, uid, query=""):
    lang = (parse_qs(query).get("lang") or ["sk"])[0]
    lang = lang if lang in LANGS else "sk"
    level, kinds = directory(store)
    if level is None:
        return 404, {}
    public, rows = _status(uid)
    latest = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("identita") not in kinds or not CONNECTION_RE.match(str(row.get("pripojenie") or "")):
            continue
        if row.get("nahradene_cim"):
            continue
        prior = latest.get(row["identita"])
        if prior is None or str(row.get("zalozene") or "") > str(prior.get("zalozene") or ""):
            latest[row["identita"]] = row
    bots = [_connection(latest[name], kinds[name], level["level_id"]) for name in sorted(latest)]
    body = {"version": 1, "gateway": {"public": public}, "types": TYPES[lang],
            "levels": [{"level_id": level["level_id"], "name": level["level_name"], "default": True}], "bots": bots,
            "redirect": _redirect_state(uid)}
    if any(kind == B1_TYPE for kind in kinds.values()):
        b1, states = b1_status(store, uid, lang)
        body["b1"] = b1 if b1 is not None else {"share_pct": None, "split_mode": None, "used_pct": None, "bots_used_pct": None}
        for bot in bots:
            if bot["type"] == B1_TYPE:
                bot.update(states.get(bot["name"], {}) if b1 is not None else {"limit": states})
    return 200, body


def post(store, uid, data):
    action = data.get("action")
    if action not in ("create", "refresh", "disconnect", "limits", "weight", "profile", "profile_read", "profile_restore",
                      "redirect"):
        return 400, {}
    if not isinstance(data.get("request_id"), str) or not REQUEST_RE.match(data["request_id"]):
        return 400, {}
    lang = _lang(data.get("lang"))
    level, kinds = directory(store)
    if level is None:
        return 404, {}
    if action == "redirect":
        return _redirect_post(uid, data)
    if action in ("limits", "weight", "profile", "profile_read", "profile_restore"):
        if "name" in data and kinds.get(data["name"]) != B1_TYPE:
            return 422, {"error": "invalid_name"}
        return b1_post(store, uid, data)
    if action == "create":
        if set(data) - {"action", "request_id", "type", "name", "level_id", "lang"}:
            return 400, {}
        if data.get("type") not in ("grok-bot", "mcp", B1_TYPE):
            return 422, {"error": "invalid_type"}
        if not isinstance(data.get("name"), str) or not NAME_RE.match(data["name"]):
            return 422, {"error": "invalid_name"}
        if not isinstance(data.get("level_id"), str) or not LEVEL_RE.match(data["level_id"]):
            return 422, {"error": "invalid_level"}
        inside = data["type"] == B1_TYPE
        if not inside:
            # a bot in Nexus needs no public address (no_public_address applies only to bots that connect from outside)
            public, _ = _status(uid)
            if not public:
                return 409, {"error": "no_public_address"}
        answer = gateway({"op": "zaloz", "za_uid": uid, "poziadavka": data["request_id"], "meno": data["name"],
                          "typ": data["type"], "uroven_id": data["level_id"], "texty": None if inside else lang,
                          "verejny_klient": data["type"] == "grok-bot"})
        if not answer["ok"]:
            return _error(answer.get("chyba"))
        base = {"connection_id": answer.get("pripojenie"), "generation": answer.get("generacia"), "name": answer.get("identita"),
                "type": data["type"]}
        if not CONNECTION_RE.match(str(base["connection_id"] or "")) or not isinstance(base["generation"], int) \
                or base["name"] != data["name"]:
            raise GatewayUnavailable()
        if answer.get("uz_vydane") is True:
            base["state"] = STATE.get(answer.get("stav"), "revoked")
            if base["state"] in ("waiting", "expired"):
                base["expires_at"] = _utc(answer.get("plati_do"))
            if not inside:
                base["texts_already_issued"] = True
            return 200, base
        if inside:
            if answer.get("stav") != "spojene" or answer.get("vnutorne") is not True:
                raise GatewayUnavailable()
            base.update(state="connected")
            return 201, base
        base.update(state="waiting", expires_at=_utc(answer.get("plati_do")), texts=_texts(answer.get("texty")))
        return 201, base

    if set(data) - {"action", "request_id", "connection_id", "generation", "lang"}:
        return 400, {}
    cid, gen = data.get("connection_id"), data.get("generation")
    if not isinstance(cid, str) or not CONNECTION_RE.match(cid) or isinstance(gen, bool) or not isinstance(gen, int) \
            or not 1 <= gen <= 999999999:
        return 400, {}
    public, rows = _status(uid)
    row = next((r for r in rows if isinstance(r, dict) and r.get("pripojenie") == cid and r.get("identita") in kinds), None)
    if row is None:
        return 409, {"error": "stale_generation"}
    kind = kinds[row["identita"]]
    if action == "refresh" and not public and kind != B1_TYPE:
        return 409, {"error": "no_public_address"}
    request = {"za_uid": uid, "uroven": row.get("uroven"), "identita": row["identita"], "pripojenie": cid, "generacia": gen}
    if action == "disconnect":
        answer = gateway(dict(request, op="odvolaj"))
        if not answer["ok"]:
            return _error(answer.get("chyba"))
        return 200, {"connection_id": cid, "state": "revoked", "core": "notified" if answer.get("jadro") == "oznamene" else "pending"}
    answer = gateway(dict(request, op="obnov", texty=None if kind == B1_TYPE else lang, typ=kind,
                          verejny_klient=kind == "grok-bot"))
    if not answer["ok"]:
        return _error(answer.get("chyba"))
    new = answer.get("nove")
    if not isinstance(new, list) or len(new) != 1 or not isinstance(new[0], dict):
        raise GatewayUnavailable()
    n = new[0]
    if not CONNECTION_RE.match(str(n.get("pripojenie") or "")) or not isinstance(n.get("generacia"), int):
        raise GatewayUnavailable()
    if kind == B1_TYPE:
        if n.get("vnutorne") is not True:
            raise GatewayUnavailable()
        return 201, {"connection_id": n["pripojenie"], "generation": n["generacia"], "replaces": cid, "name": row["identita"],
                     "type": kind, "state": "connected"}
    return 201, {"connection_id": n["pripojenie"], "generation": n["generacia"], "replaces": cid, "name": row["identita"],
                 "type": kind, "state": "waiting", "expires_at": _utc(n.get("plati_do")), "texts": _texts(n.get("texty"))}


def handle(handler, store, uid, method):
    """Route /bot-connect for a verified owner uid. Answers through handler.respond (no-store, nosniff)."""
    status, body = 500, {}
    try:
        if method == "POST":
            if not LIMITER.allow(uid):
                status, body = 429, {"error": "rate_limited"}
            else:
                try:
                    data = _read(handler)
                except (ValueError, RecursionError, UnicodeError):
                    data = None
                status, body = (400, {}) if data is None else post(store, uid, data)
        else:
            status, body = get(store, uid, handler.path.partition("?")[2])
    except (InactiveOwner, _Refused) as err:
        status, body = (403, {}) if isinstance(err, InactiveOwner) or err.code in ("nepovolene-uid", "cudzia-uroven") \
            else (503, {"error": "gateway_unavailable"})
    except ValueError:
        status, body = 400, {}
    except (GatewayOff, GatewayUnavailable):
        status, body = 503, {"error": "gateway_unavailable"}
    except DatabaseUnavailable:
        status, body = 503, {"error": "database_unavailable"}
    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
    body = None
    handler.respond(status, payload)
