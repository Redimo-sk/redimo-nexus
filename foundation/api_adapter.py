# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Single-owner, process-local OpenAI, Grok and Qwen API connections."""
import http.client
import json
import re
import threading
from dataclasses import dataclass, field


class ProviderError(RuntimeError):
    pass


class CredentialRejected(ProviderError):
    pass


@dataclass(frozen=True)
class Connection:
    provider: str
    host: str
    model: str
    credential: str = field(repr=False)


_sessions = {}
_locks = {provider: threading.Lock() for provider in ("openai", "grok", "qwen")}
_max_bytes = 512 * 1024


def _lock(provider):
    if not isinstance(provider, str) or provider not in _locks:
        raise ProviderError("Vyber podporovaného poskytovateľa.")
    return _locks[provider]


def _invoke(session, prompt, limit):
    message = [{"role": "user", "content": prompt}]
    if session.provider in ("openai", "grok"):
        path = "/v1/responses"
        payload = {"model": session.model, "input": message, "store": False,
                   "max_output_tokens": limit, "tools": []}
    else:
        path = "/compatible-mode/v1/chat/completions"
        payload = {"model": session.model, "messages": message, "max_tokens": limit}

    conn = http.client.HTTPSConnection(session.host, timeout=60)
    try:
        conn.request("POST", path, body=json.dumps(payload).encode(),
                     headers={"Authorization": "Bearer " + session.credential,
                              "Content-Type": "application/json", "Accept": "application/json"})
        response = conn.getresponse()
        if response.status in (401, 403):
            raise CredentialRejected("Poskytovateľ odmietol kľúč alebo prístup k modelu.")
        if response.status in (402, 429):
            raise ProviderError("Skontroluj fakturáciu, kredit a limity poskytovateľa.")
        if response.status != 200:
            raise ProviderError(f"Poskytovateľ vrátil HTTP {response.status}. Skontroluj model a stav služby.")
        data = response.read(_max_bytes + 1)
        if len(data) > _max_bytes:
            raise ProviderError("Odpoveď prekročila veľkostný limit.")
        result = json.loads(data)
        if session.provider in ("openai", "grok"):
            if result["status"] != "completed":
                raise ProviderError("Poskytovateľ nedokončil odpoveď.")
            answer = "\n".join(
                block["text"] for item in result["output"] if item["type"] == "message"
                and item["role"] == "assistant" for block in item["content"]
                if block["type"] == "output_text"
            )
        else:
            choice = result["choices"][0]
            if choice["finish_reason"] != "stop":
                raise ProviderError("Poskytovateľ nedokončil odpoveď.")
            answer = choice["message"]["content"]
        if not isinstance(answer, str) or not answer.strip():
            raise ProviderError("Poskytovateľ nevrátil text odpovede.")
        return answer.strip()
    except (http.client.HTTPException, OSError):
        raise ProviderError("Spojenie s poskytovateľom sa nepodarilo dokončiť.") from None
    except (TypeError, KeyError, IndexError, ValueError, RecursionError):
        raise ProviderError("Odpoveď poskytovateľa má neočakávaný formát.") from None
    finally:
        conn.close()


def connect(provider, credential, model, workspace=""):
    """Perform one small, billable synthetic inference before accepting a key."""
    with _lock(provider):
        # A failed account switch must never silently use the previous owner key.
        _sessions.pop(provider, None)
        if not isinstance(credential, str) or not re.fullmatch(r"[!-~]{1,2048}", credential):
            raise ProviderError("Skontroluj formát API kľúča.")
        if not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}", model):
            raise ProviderError("Zadaj identifikátor textového modelu.")
        if provider == "qwen":
            if not isinstance(workspace, str) or not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", workspace):
                raise ProviderError("Zadaj ID pracovného priestoru Alibaba Cloud v regióne Singapur.")
            host = workspace + ".ap-southeast-1.maas.aliyuncs.com"
        else:
            host = "api.openai.com" if provider == "openai" else "api.x.ai"
        session = Connection(provider, host, model, credential)
        _invoke(session, "Connection check. Respond with the word OK.", 256)
        _sessions[provider] = session


def ready(provider):
    with _lock(provider):
        return provider in _sessions


def plan(provider, prompt):
    """Send only the owner-approved planning prompt supplied by the caller."""
    if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 12000:
        raise ProviderError("Neplatná dĺžka zadania.")
    with _lock(provider):
        session = _sessions.get(provider)
        if session is None:
            raise ProviderError("Najprv pripoj poskytovateľa.")
    try:
        return _invoke(session, prompt, 2048)
    except CredentialRejected:
        with _lock(provider):
            if _sessions.get(provider) is session:
                del _sessions[provider]
        raise


def disconnect(provider):
    with _lock(provider):
        _sessions.pop(provider, None)
