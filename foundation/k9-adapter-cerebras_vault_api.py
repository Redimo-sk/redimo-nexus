#!/usr/bin/python3 -IBS
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""One K9 call with one leased Cerebras API key, selected model and verified SDK."""
import http.client
import json
import os
from pathlib import Path
import re
import stat
import sys

HOST = "api.cerebras.ai"  # origin of cerebras_sdk.ENDPOINT; alive needs no SDK
CONNECTION = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def error(code):
    return {"error": code}


def alive(key):
    """K9 alive (decision A of 2001367): GET the documented model list of the SDK's own origin, without the SDK. Proves the key and the service,
    spends no tokens and returns nothing of the list."""
    conn = http.client.HTTPSConnection(HOST, timeout=15)
    try:
        conn.request("GET", "/v1/models", headers={"Authorization": "Bearer " + key, "Accept": "application/json"})
        reply = conn.getresponse()
        status = reply.status
        raw = reply.read(1048577) if status == 200 else b""
    except TimeoutError:
        return error("provider_timeout")
    except (OSError, http.client.HTTPException):
        return error("provider_unreachable")
    finally:
        conn.close()
    if status in (401, 403):
        return error("provider_rejected_key")
    if status != 200:
        return error("provider_unreachable" if status >= 500 else "provider_failed")
    try:
        data = json.loads(raw) if len(raw) <= 1048576 else None
        if not isinstance(data, dict) or not isinstance(data["data"], list):
            raise ValueError
    except (ValueError, KeyError, TypeError, RecursionError):
        return error("provider_invalid_output")
    return {"text": "OK"}


def invoke(action, model, key):
    if action not in ("probe", "work", "alive"):
        return error("provider_failed")
    if action == "alive":
        if model != "":
            return error("model_unavailable")
    elif not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9/._-]{0,119}", model):
        return error("model_unavailable")
    if not re.fullmatch(r"[!-~]{12,512}", key):
        return error("provider_rejected_key")
    # K9 creates and unlinks the request. Never read a profile, default model or key file.
    fd = os.open(os.environ["NEXUS_K9_REQUEST_FILE"], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, encoding="utf-8") as stream:
        meta = os.fstat(fd)
        if (not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid()
                or stat.S_IMODE(meta.st_mode) != 0o600 or meta.st_size > 7_201_024):
            return error("provider_failed")
        req = json.load(stream)
    if not isinstance(req, dict) or set(req) != {"model", "prompt", "connection_id"} or req["model"] != model:
        return error("provider_failed")
    prompt, connection = req["prompt"], req["connection_id"]
    if action == "alive":
        if prompt != "" or not isinstance(connection, str) or not CONNECTION.fullmatch(connection):
            return error("provider_failed")
        return alive(key)
    if not isinstance(prompt, str) or not 1 <= len(prompt) <= 600000:
        return error("provider_failed")

    # Use only the active release's existing, root-controlled SDK integrity check and origin.
    sys.path.insert(0, str(Path("/opt/redimo-nexus/current").resolve(strict=True)))
    import cerebras_sdk as pin
    import k9_protocol as wire
    if action == "work":
        wire.identifier(connection)
    elif connection != "" or prompt != "Reply with the single word OK.":
        return error("provider_failed")
    if not pin.available():
        return error("provider_failed")
    sys.path.insert(0, str(pin.ROOT))
    from cerebras.cloud import sdk

    try:
        with sdk.Cerebras(api_key=key, base_url=pin.ENDPOINT, max_retries=0,
                          timeout=40.0 if action == "probe" else 65.0, warm_tcp_connection=False,
                          http_client=sdk.DefaultHttpxClient(trust_env=False, follow_redirects=False)) as client:
            response = client.chat.completions.create(
                model=model, max_completion_tokens=64 if action == "probe" else 2048,
                stream=False, messages=[{"role": "user", "content": prompt}])
    except sdk.APITimeoutError:
        return error("provider_timeout")
    except sdk.APIConnectionError:
        return error("provider_unreachable")
    except sdk.APIStatusError as exc:
        # Never forward an SDK exception, response body, headers or request.
        if exc.status_code == 401:
            return error("provider_rejected_key")
        if exc.status_code == 404:
            return error("model_unavailable")
        return error("provider_failed")

    if not response.choices:
        return error("provider_invalid_output")
    choice = response.choices[0]
    message = choice.message
    text = getattr(message, "content", None)
    if (choice.finish_reason != "stop" or getattr(message, "tool_calls", None)
            or not isinstance(text, str) or not 1 <= len(text.strip()) <= 12000 or key in text):
        return error("provider_invalid_output")
    if action == "probe" and text.strip().rstrip(".").upper() != "OK":
        return error("provider_invalid_output")
    return {"text": text.strip()}


if __name__ == "__main__":
    try:
        answer = invoke(*sys.argv[1:], key=os.environ.pop("CEREBRAS_API_KEY", ""))
    except Exception:
        answer = error("provider_failed")
    print(json.dumps(answer, ensure_ascii=True))
    sys.exit(1 if "error" in answer else 0)
