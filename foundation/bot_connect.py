# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Bots the owner connects in the console: one route, /bot-connect (API v1, fixture bot-connect-fixture-v1.json).

GET lists the bots and their connection state. POST {action: create | refresh | disconnect} creates a bot with its
first connection, issues a new one-time address, or revokes the selected connection.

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
MAX_ANSWER = 1024 * 1024
LIMIT_PER_MIN = 20
REQUEST_RE = re.compile(r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
LEVEL_RE = re.compile(r"^lvl_[0-9a-f]{16}$")
CONNECTION_RE = re.compile(r"^con_[0-9a-f]{16}$")
LANGS = ("sk", "cs", "en")
TYPES = {
    "sk": [{"id": "grok-bot", "label": "Grok Bot", "needs_texts": True}, {"id": "mcp", "label": "Iný bot s MCP", "needs_texts": True}],
    "cs": [{"id": "grok-bot", "label": "Grok Bot", "needs_texts": True}, {"id": "mcp", "label": "Jiný bot s MCP", "needs_texts": True}],
    "en": [{"id": "grok-bot", "label": "Grok Bot", "needs_texts": True}, {"id": "mcp", "label": "Other MCP bot", "needs_texts": True}],
}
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
}


class GatewayOff(Exception):
    """The gateway is not running (no control socket): it has no public address yet."""


class GatewayUnavailable(Exception):
    pass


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
    if len(sizes) != 1 or not sizes[0].isdecimal() or not 1 <= int(sizes[0]) <= MAX_BODY:
        raise ValueError("size")
    if handler.headers.get_content_type() != "application/json" or "Transfer-Encoding" in handler.headers:
        raise ValueError("type")
    data = json.loads(handler.rfile.read(int(sizes[0])))
    if not isinstance(data, dict):
        raise ValueError("body")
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
    return 200, {"version": 1, "gateway": {"public": public}, "types": TYPES[lang],
                 "levels": [{"level_id": level["level_id"], "name": level["level_name"], "default": True}], "bots": bots}


def post(store, uid, data):
    action = data.get("action")
    if action not in ("create", "refresh", "disconnect"):
        return 400, {}
    if not isinstance(data.get("request_id"), str) or not REQUEST_RE.match(data["request_id"]):
        return 400, {}
    lang = _lang(data.get("lang"))
    level, kinds = directory(store)
    if level is None:
        return 404, {}
    if action == "create":
        if set(data) - {"action", "request_id", "type", "name", "level_id", "lang"}:
            return 400, {}
        if data.get("type") not in ("grok-bot", "mcp"):
            return 422, {"error": "invalid_type"}
        if not isinstance(data.get("name"), str) or not NAME_RE.match(data["name"]):
            return 422, {"error": "invalid_name"}
        if not isinstance(data.get("level_id"), str) or not LEVEL_RE.match(data["level_id"]):
            return 422, {"error": "invalid_level"}
        public, _ = _status(uid)
        if not public:
            return 409, {"error": "no_public_address"}
        answer = gateway({"op": "zaloz", "za_uid": uid, "poziadavka": data["request_id"], "meno": data["name"],
                          "typ": data["type"], "uroven_id": data["level_id"], "texty": lang,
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
            base["texts_already_issued"] = True
            return 200, base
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
    if action == "refresh" and not public:
        return 409, {"error": "no_public_address"}
    kind = kinds[row["identita"]]
    request = {"za_uid": uid, "uroven": row.get("uroven"), "identita": row["identita"], "pripojenie": cid, "generacia": gen}
    if action == "disconnect":
        answer = gateway(dict(request, op="odvolaj"))
        if not answer["ok"]:
            return _error(answer.get("chyba"))
        return 200, {"connection_id": cid, "state": "revoked", "core": "notified" if answer.get("jadro") == "oznamene" else "pending"}
    answer = gateway(dict(request, op="obnov", texty=lang, typ=kind, verejny_klient=kind == "grok-bot"))
    if not answer["ok"]:
        return _error(answer.get("chyba"))
    new = answer.get("nove")
    if not isinstance(new, list) or len(new) != 1 or not isinstance(new[0], dict):
        raise GatewayUnavailable()
    n = new[0]
    if not CONNECTION_RE.match(str(n.get("pripojenie") or "")) or not isinstance(n.get("generacia"), int):
        raise GatewayUnavailable()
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
