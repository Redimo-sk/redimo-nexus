#!/usr/bin/python3 -I
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Groq's explicit, billed K9 method. One worker invocation, one account, one request."""
import http.client
import json
import os
from pathlib import Path
import re
import stat
import sys

HOST = "api.groq.com"
ROUTE = "/openai/v1/chat/completions"
MODELS_ROUTE = "/openai/v1/models"  # alive: documented model list
GPT_OSS = "openai/gpt-oss-120b"
MODELS = (GPT_OSS, "llama-3.3-70b-versatile")
WORKDIR = Path("/run/redimo-nexus-k9/work-groq")
PROBE = "Reply with the single word OK."
MAX_FILE = 8 * 1024 * 1024  # 600k JSON-escaped non-BMP prompt characters fit.
MAX_RESPONSE = 1024 * 1024


class Refused(Exception):
    pass


def read_request(path, action, model):
    if path.parent != WORKDIR or not path.name.startswith("request-"):
        raise Refused("provider_failed")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        st = os.fstat(f.fileno())
        if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid()
                or stat.S_IMODE(st.st_mode) != 0o600 or st.st_size > MAX_FILE):
            raise Refused("provider_failed")
        raw = f.read(MAX_FILE + 1)
    if len(raw) > MAX_FILE:
        raise Refused("provider_failed")
    req = json.loads(raw)
    if not isinstance(req, dict) or set(req) != {"prompt", "model", "connection_id"} or req["model"] != model:
        raise Refused("provider_failed")
    prompt, conn = req["prompt"], req["connection_id"]
    if action == "alive":
        # Key and service liveness only: no prompt, no model, no tokens.
        if prompt != "" or not isinstance(conn, str) or not re.fullmatch(
                r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", conn):
            raise Refused("provider_failed")
        return ""
    if not isinstance(prompt, str) or not 1 <= len(prompt) <= 600000:
        raise Refused("provider_failed")
    if action == "probe":
        if conn != "" or prompt != PROBE:
            raise Refused("provider_failed")
    elif not isinstance(conn, str) or not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", conn):
        raise Refused("provider_failed")
    return prompt


def call(action, model, prompt, key):
    # The worker owns deadlines and per-account cancellation. No SDK retries,
    # env proxy, redirect following, secondary endpoint or credential discovery.
    if model not in MODELS:
        raise Refused("model_unavailable")
    connection = http.client.HTTPSConnection(HOST, timeout=45 if action == "probe" else 240)
    params = {"model": model, "messages": [{"role": "user", "content": prompt}],
              "max_completion_tokens": 16 if action == "probe" else 1800, "stream": False}
    if model == GPT_OSS:
        params.update(reasoning_effort="low", include_reasoning=False)
        if action == "probe":
            params["max_completion_tokens"] = 256
    body = json.dumps(params)
    try:
        connection.request("POST", ROUTE, body=body, headers={"Authorization": "Bearer " + key,
                                                             "Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status in (401, 403):
            raise Refused("provider_rejected_key")
        if response.status == 404:
            raise Refused("model_unavailable")
        if response.status != 200:
            raise Refused("provider_unreachable" if response.status >= 500 else "provider_failed")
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
        data = json.loads(raw)
        choices = data["choices"]
        if data["model"] != model or not isinstance(choices, list) or len(choices) != 1:
            raise ValueError
        choice = choices[0]
        msg = choice["message"]
        answer = msg["content"]
        if (choice["finish_reason"] != "stop" or msg["role"] != "assistant" or msg.get("tool_calls")
                or not isinstance(answer, str) or not answer.strip() or key in answer):
            raise ValueError
        if action == "probe" and answer.strip().upper() != "OK":
            raise ValueError
        result = json.dumps({"text": answer}, ensure_ascii=True)
        if len(result) + 1 > 262144:
            raise ValueError
        return result
    except (ValueError, KeyError, TypeError, RecursionError):
        raise Refused("provider_invalid_output") from None


def alive(key):
    """K9 alive (decision A of 2001367): GET the documented model list. Proves the key and the service,
    spends no tokens and returns nothing of the list."""
    connection = http.client.HTTPSConnection(HOST, timeout=15)
    try:
        connection.request("GET", MODELS_ROUTE, headers={"Authorization": "Bearer " + key,
                                                         "Accept": "application/json"})
        response = connection.getresponse()
        status = response.status
        raw = response.read(MAX_RESPONSE + 1) if status == 200 else b""
    except TimeoutError:
        raise Refused("provider_timeout") from None
    except (OSError, http.client.HTTPException):
        raise Refused("provider_unreachable") from None
    finally:
        connection.close()
    if status in (401, 403):
        raise Refused("provider_rejected_key")
    if status != 200:
        raise Refused("provider_unreachable" if status >= 500 else "provider_failed")
    if len(raw) > MAX_RESPONSE:
        raise Refused("provider_invalid_output")
    try:
        data = json.loads(raw)
        if not isinstance(data, dict) or not isinstance(data["data"], list):
            raise ValueError
    except (ValueError, KeyError, TypeError, RecursionError):
        raise Refused("provider_invalid_output") from None
    return json.dumps({"text": "OK"})


def main():
    try:
        if len(sys.argv) != 3 or sys.argv[1] not in ("probe", "work", "alive"):
            raise Refused("provider_failed")
        action, model = sys.argv[1:]
        if model not in (("",) if action == "alive" else MODELS):
            raise Refused("model_unavailable")
        key = os.environ.pop("GROQ_API_KEY", "")
        if not re.fullmatch(r"gsk_[A-Za-z0-9]{12,256}", key):
            raise Refused("provider_rejected_key")
        prompt = read_request(Path(os.environ["NEXUS_K9_REQUEST_FILE"]), action, model)
        print(alive(key) if action == "alive" else call(action, model, prompt, key))
        return 0
    except Refused as e:
        print(json.dumps({"error": e.args[0]}))
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        print('{"error":"provider_failed"}')
    return 3


if __name__ == "__main__":
    sys.exit(main())
