#!/usr/bin/python3 -I
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""One explicitly selected xAI API account per K9 invocation."""
import http.client
import json
import os
from pathlib import Path
import re
import stat
import sys
from uuid import UUID

HOST = "api.x.ai"
KEY_INFO = "/v1/api-key"
LANGUAGE_MODEL = "/v1/language-models/"
CHAT = "/v1/chat/completions"
MODEL_LIST = "/v1/models"  # alive: the documented model list, no tokens (decision A of 2001367)
MODEL = re.compile(r"grok-[A-Za-z0-9][A-Za-z0-9._-]{0,113}")
KEY = re.compile(r"xai-[A-Za-z0-9_-]{12,500}")
WORKDIR = Path("/run/redimo-nexus-k9/work-grok")
MAX_REQUEST = 8 * 1024 * 1024
MAX_RESPONSE = 1024 * 1024
MAX_OUTPUT = 262144


class Refused(Exception):
    pass


def read_request(path):
    if path.parent != WORKDIR or not path.name.startswith("request-"):
        raise Refused("provider_failed")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as request:
        info = os.fstat(request.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > MAX_REQUEST):
            raise Refused("provider_failed")
        raw = request.read(MAX_REQUEST + 1)
    if len(raw) > MAX_REQUEST:
        raise Refused("provider_failed")
    return json.loads(raw)


def exchange(method, path, key, payload=None, timeout=None):
    """Use only the fixed xAI origin with TLS. No proxy, redirects or retries."""
    connection = http.client.HTTPSConnection(HOST, timeout=timeout or (20 if method == "GET" else 240))
    try:
        headers = {"Authorization": "Bearer " + key, "Accept": "application/json"}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        status = response.status
        if status == 401:
            raise Refused("provider_rejected_key")
        if status == 403:
            raise Refused("provider_failed")
        if status == 404 and path != KEY_INFO:
            raise Refused("model_unavailable")
        if status in (408, 504):
            raise Refused("provider_timeout")
        if status != 200:
            raise Refused("provider_unreachable" if status == 429 or status >= 500 else "provider_failed")
        raw = response.read(MAX_RESPONSE + 1)
    except TimeoutError:
        raise Refused("provider_timeout") from None
    except (OSError, http.client.HTTPException):
        raise Refused("provider_unreachable") from None
    finally:
        connection.close()
    if len(raw) > MAX_RESPONSE:
        raise Refused("provider_invalid_output")
    try:
        result = json.loads(raw)
    except (ValueError, RecursionError):
        raise Refused("provider_invalid_output") from None
    if not isinstance(result, dict):
        raise Refused("provider_invalid_output")
    return result


def verify_key(model, key, send):
    result = send("GET", KEY_INFO, key)
    if "error" in result:
        raise Refused("provider_invalid_output")
    flags = [result.get(name) for name in ("api_key_blocked", "api_key_disabled", "team_blocked")]
    if any(flag is True for flag in flags):
        raise Refused("provider_rejected_key")
    if not all(flag is False for flag in flags) or not isinstance(result.get("api_key_id"), str) or not result["api_key_id"]:
        raise Refused("provider_invalid_output")
    acls = result.get("acls")
    if not isinstance(acls, list) or not all(isinstance(acl, str) for acl in acls):
        raise Refused("provider_failed")
    endpoint_grants = {"api-key:endpoint:chat", "api-key:endpoint:*"}
    model_grants = {"api-key:model:" + model, "api-key:model:*"}
    if endpoint_grants.isdisjoint(acls) or model_grants.isdisjoint(acls):
        raise Refused("provider_failed")


def verify_model(model, key, send):
    result = send("GET", LANGUAGE_MODEL + model, key)
    canonical = result.get("id")
    aliases = result.get("aliases", [])
    inputs, outputs = result.get("input_modalities"), result.get("output_modalities")
    if ("error" in result or result.get("object") != "model" or result.get("owned_by") != "xai"
            or not isinstance(canonical, str) or not canonical
            or not isinstance(aliases, list) or not isinstance(inputs, list) or not isinstance(outputs, list)):
        raise Refused("provider_invalid_output")
    if (model != canonical and model not in aliases) or "text" not in inputs or "text" not in outputs:
        raise Refused("model_unavailable")
    return canonical


def canonical_connection(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except ValueError:
        return False


def alive(model, request, key, send):
    """K9 alive (decision A of 2001367): one GET of the documented model list. It proves the key and the service,
    spends no tokens, reads no balance and returns nothing of the list. The runtime allows 20 s; the GET 15 s."""
    if (model != "" or not isinstance(request, dict) or set(request) != {"prompt", "model", "connection_id"}
            or request["model"] != "" or request["prompt"] != "" or not canonical_connection(request["connection_id"])):
        raise Refused("provider_failed")
    try:
        result = send("GET", MODEL_LIST, key, timeout=15)
    except Refused as exc:
        # The list names no model, so its 404 is no model verdict.
        raise Refused("provider_failed" if str(exc) == "model_unavailable" else str(exc)) from None
    if "error" in result or not isinstance(result.get("data"), list):
        raise Refused("provider_invalid_output")
    return "OK"


def run(action, model, key, request, send=exchange):
    if not isinstance(key, str) or not KEY.fullmatch(key):
        raise Refused("provider_rejected_key")
    if action == "alive":
        return alive(model, request, key, send)
    if action not in ("probe", "work"):
        raise Refused("provider_failed")
    if not isinstance(model, str) or not MODEL.fullmatch(model):
        raise Refused("model_unavailable")
    if not isinstance(request, dict) or set(request) != {"prompt", "model", "connection_id"} or request["model"] != model:
        raise Refused("provider_failed")
    prompt, connection = request["prompt"], request["connection_id"]
    if action == "probe":
        if connection != "" or prompt != "Reply with the single word OK.":
            raise Refused("provider_failed")
        verify_key(model, key, send)
        verify_model(model, key, send)
        return ""
    if (not isinstance(connection, str) or str(UUID(connection)) != connection
            or not isinstance(prompt, str) or not 1 <= len(prompt) <= 600000 or key in prompt):
        raise Refused("provider_failed")

    canonical = verify_model(model, key, send)
    payload = json.dumps({"model": model, "messages": [{"role": "user", "content": prompt}],
                          "stream": False, "max_completion_tokens": 1800}).encode()
    result = send("POST", CHAT, key, payload)
    completion_id, choices = result.get("id"), result.get("choices")
    if ("error" in result or result.get("object") != "chat.completion"
            or not isinstance(completion_id, str) or not completion_id.strip()
            or result.get("model") not in (model, canonical)
            or not isinstance(choices, list) or len(choices) != 1):
        raise Refused("provider_invalid_output")
    choice = choices[0]
    if not isinstance(choice, dict) or choice.get("finish_reason") != "stop":
        raise Refused("provider_invalid_output")
    message = choice.get("message")
    if (not isinstance(message, dict) or message.get("role") != "assistant"
            or message.get("refusal") is not None
            or message.get("tool_calls") or message.get("function_call")):
        raise Refused("provider_invalid_output")
    text = message.get("content")
    if not isinstance(text, str) or not text.strip() or key in text:
        raise Refused("provider_invalid_output")
    return text


def main():
    try:
        action, model = sys.argv[1:]
        key = os.environ.pop("XAI_API_KEY", "")
        request = read_request(Path(os.environ["NEXUS_K9_REQUEST_FILE"]))
        text = run(action, model, key, request)
        output = json.dumps({"text": text})
        if len(output) + 1 > MAX_OUTPUT:
            raise Refused("provider_invalid_output")
    except Refused as exc:
        print(json.dumps({"error": str(exc)}))
        return 3
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        print('{"error":"provider_failed"}')
        return 3
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
