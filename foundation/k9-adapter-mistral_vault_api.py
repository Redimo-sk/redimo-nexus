#!/usr/bin/python3 -I
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Instance K9 worker adapter for an explicitly selected Mistral Chat API model."""
import http.client
import json
import os
import re
import sys

HOST = "api.mistral.ai"
PATH = "/v1/chat/completions"
MAX_BODY = 1048576
MODEL = re.compile(r"[A-Za-z0-9._:/@-]{1,120}")
CONNECTION = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def call(action, model, doc, key, *, transport=http.client.HTTPSConnection):
    if action not in ("probe", "work") or not isinstance(doc, dict):
        return {"error": "provider_invalid_output"}
    if not model or not MODEL.fullmatch(model) or doc.get("model") != model:
        return {"error": "model_unavailable"}
    if not isinstance(key, str) or not re.fullmatch(r"[!-~]{1,512}", key):
        return {"error": "provider_rejected_key"}
    prompt, connection = doc.get("prompt"), doc.get("connection_id")
    if (not isinstance(prompt, str) or not 1 <= len(prompt) <= 600000
            or (action == "probe" and (connection != "" or prompt != "Reply with the single word OK."))
            or (action == "work" and (not isinstance(connection, str) or not CONNECTION.fullmatch(connection)))):
        return {"error": "provider_invalid_output"}
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": prompt}],
                       "stream": False, "max_tokens": 16 if action == "probe" else 4096})
    client = transport(HOST, timeout=50 if action == "probe" else 280)
    try:
        client.request("POST", PATH, body=body, headers={"Authorization": "Bearer " + key,
                                                       "Content-Type": "application/json"})
        response = client.getresponse()
        if response.status != 200:
            return {"error": {401: "provider_rejected_key", 403: "provider_rejected_key",
                              404: "model_unavailable"}.get(response.status, "provider_failed")}
        raw = response.read(MAX_BODY + 1)
        if len(raw) > MAX_BODY:
            return {"error": "provider_invalid_output"}
        choices = json.loads(raw)["choices"]
        if not isinstance(choices, list) or len(choices) != 1 or choices[0]["finish_reason"] != "stop":
            return {"error": "provider_invalid_output"}
        message = choices[0]["message"]
        if message.get("role") != "assistant" or message.get("tool_calls"):
            return {"error": "provider_invalid_output"}
        answer = message["content"]
        if isinstance(answer, list):
            if not all(isinstance(part, dict) and part.get("type") == "text"
                       and isinstance(part.get("text"), str) for part in answer):
                return {"error": "provider_invalid_output"}
            answer = "".join(part["text"] for part in answer)
        if not isinstance(answer, str) or not answer.strip() or key in answer or len(answer) > 32000:
            return {"error": "provider_invalid_output"}
        if action == "probe":
            return {"text": "OK"} if answer.strip().upper() == "OK" else {"error": "provider_invalid_output"}
        return {"text": answer}
    except TimeoutError:
        return {"error": "provider_timeout"}
    except (OSError, http.client.HTTPException):
        return {"error": "provider_unreachable"}
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, RecursionError):
        return {"error": "provider_invalid_output"}
    finally:
        client.close()


if __name__ == "__main__":
    try:
        with open(os.environ["NEXUS_K9_REQUEST_FILE"], encoding="utf-8") as handle:
            result = call(sys.argv[1], sys.argv[2], json.load(handle), os.environ.pop("MISTRAL_API_KEY", None))
    except Exception:
        result = {"error": "provider_failed"}
    print(json.dumps(result, ensure_ascii=True))
    sys.exit(0 if "text" in result else 3)
