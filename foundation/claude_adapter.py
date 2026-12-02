# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Single-owner Claude API adapter. The credential lives for one service run."""
import http.client
import json
import re
import threading
from urllib.parse import quote


_lock = threading.Lock()
_session = None


class ProviderError(RuntimeError):
    """A redacted, user-visible provider error."""


class _AccessDenied(ProviderError):
    pass


def _api(path, key, payload=None):
    conn = http.client.HTTPSConnection("api.anthropic.com", timeout=35)
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
    body = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    try:
        conn.request("GET" if body is None else "POST", path, body=body, headers=headers)
        response = conn.getresponse()
        if response.status in (401, 403):
            raise _AccessDenied("Claude odmietol prístup. Over kľúč a oprávnenia pracovného priestoru.")
        if response.status == 404:
            raise ProviderError("Claude uvedený model v tomto pracovnom priestore nenašiel.")
        if response.status == 429:
            raise ProviderError("Claude ohlásil vyčerpaný limit. Skontroluj limit účtu.")
        if response.status != 200:
            raise ProviderError(f"Claude API vrátilo HTTP {response.status}.")
        raw = response.read(262145)
        if len(raw) > 262144:
            raise ProviderError("Odpoveď Claude presahuje povolenú veľkosť.")
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise ValueError()
        return result
    except (OSError, http.client.HTTPException, ValueError):
        raise ProviderError("Spojenie s Claude API zlyhalo alebo prišla nečitateľná odpoveď.") from None
    finally:
        conn.close()


def begin():
    return {"url": "https://platform.claude.com/settings/keys", "credential": "api_key"}


def finish(key, model):
    global _session
    disconnect()
    if not isinstance(key, str) or not re.fullmatch(r"[!-~]{12,512}", key):
        raise ProviderError("Zadaj platný API kľúč pre pracovný priestor Claude.")
    if not isinstance(model, str) or not re.fullmatch(r"claude-[a-zA-Z0-9._-]{1,120}", model):
        raise ProviderError("Zadaj identifikátor modelu Claude z pracovného priestoru.")
    info = _api("/v1/models/" + quote(model, safe=""), key)
    model_id = info.get("id")
    if info.get("type") != "model" or not isinstance(model_id, str) or not re.fullmatch(r"claude-[a-zA-Z0-9._-]{1,120}", model_id):
        raise ProviderError("Claude nepotvrdil identitu zvoleného modelu.")
    with _lock:
        _session = (key, model_id)
    return {"model": model_id}


def ready():
    with _lock:
        return _session is not None


def disconnect():
    global _session
    with _lock:
        _session = None


def plan(prompt):
    global _session
    if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 12000:
        raise ProviderError("Neplatné zadanie pre Claude.")
    with _lock:
        session = _session
    if session is None:
        raise ProviderError("Pripoj účet Claude API.")
    key, model = session
    try:
        result = _api("/v1/messages", key, {
            "model": model, "max_tokens": 2000,
            "messages": [{"role": "user", "content": prompt}],
        })
    except _AccessDenied:
        with _lock:
            if _session is session:
                _session = None
        raise
    if result.get("type") != "message" or result.get("stop_reason") != "end_turn":
        raise ProviderError("Claude nedokončil plán v povolenom rozsahu.")
    blocks = result.get("content")
    if not isinstance(blocks, list):
        raise ProviderError("V odpovedi Claude chýba text plánu.")
    text = "\n".join(b["text"] for b in blocks if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)).strip()
    if not 1 <= len(text) <= 12000:
        raise ProviderError("Claude vrátil prázdny alebo príliš dlhý plán.")
    return text
