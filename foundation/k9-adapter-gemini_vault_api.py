#!/usr/bin/python3 -I
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Google Gemini Developer API via the existing instance-local K9 worker."""
import http.client
import json
import os
import re
import sys
import uuid

HOST = "generativelanguage.googleapis.com"
PREFIX = "/v1beta/models"
MODEL = re.compile(r"gemini-[a-zA-Z0-9][a-zA-Z0-9._-]{0,110}")
MAX = 2 * 1024 * 1024


class Failure(Exception):
    pass


def exchange(method, path, key, payload):
    conn = http.client.HTTPSConnection(HOST, timeout=40)
    try:
        # Fixed origin, system TLS verification, no redirects, retries, or proxy credentials.
        conn.request(method, path, body=payload, headers={"x-goog-api-key": key,
                     "Content-Type": "application/json", "Accept": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise Failure({401: "provider_rejected_key", 404: "model_unavailable"}.get(
                response.status, "provider_failed"))
        body = response.read(MAX + 1)
        if len(body) > MAX:
            raise Failure("provider_invalid_output")
        return json.loads(body)
    finally:
        conn.close()


def run_with_usage(action, model, key, req, send=exchange):
    """Return one response and its optional request-local counters. Never persist them here."""
    if not isinstance(key, str) or not re.fullmatch(r"[!-~]{1,2048}", key):
        raise Failure("provider_rejected_key")
    if not isinstance(req, dict) or req.get("model") != model or (model and not MODEL.fullmatch(model)):
        raise Failure("model_unavailable")
    if action == "alive":
        # K9 alive (decision A of 2001367): the documented model list, one entry, no tokens, nothing returned.
        cid = req.get("connection_id")
        if (model or req.get("prompt") != "" or not isinstance(cid, str)
                or not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", cid)):
            raise Failure("provider_failed")
        result = send("GET", PREFIX + "?pageSize=1", key, None)
        if not isinstance(result, dict) or not isinstance(result.get("models"), list):
            raise Failure("provider_invalid_output")
        return "OK", None
    if action == "probe":
        # The K9 probe can carry an internal prompt. It is never transmitted.
        if req.get("connection_id") != "":
            raise Failure("provider_failed")
        result = send("GET", PREFIX + ("/" + model if model else "?pageSize=1"), key, None)
        if not isinstance(result, dict):
            raise Failure("provider_invalid_output")
        if model:
            if result.get("name") != "models/" + model or "generateContent" not in (result.get("supportedGenerationMethods") or []):
                raise Failure("model_unavailable")
        else:
            models = result.get("models")
            if not isinstance(models, list) or not models or not isinstance(models[0], dict) or not str(models[0].get("name", "")).startswith("models/"):
                raise Failure("model_unavailable")
        return "", None
    if action != "work" or not model:
        raise Failure("model_unavailable")
    cid, prompt = req.get("connection_id"), req.get("prompt")
    if not isinstance(cid, str) or str(uuid.UUID(cid)) != cid or not isinstance(prompt, str) or not 1 <= len(prompt) <= 600000:
        raise Failure("provider_failed")
    payload = json.dumps({"contents": [{"role": "user", "parts": [{"text": prompt}]}]}).encode()
    result = send("POST", PREFIX + "/" + model + ":generateContent", key, payload)
    candidates = result.get("candidates") if isinstance(result, dict) else None
    if not isinstance(candidates, list) or len(candidates) != 1 or candidates[0].get("finishReason") != "STOP":
        raise Failure("provider_failed")
    parts = candidates[0].get("content", {}).get("parts", [])
    text = "".join(p["text"] for p in parts if isinstance(p, dict) and isinstance(p.get("text"), str) and not p.get("thought"))
    if not text.strip() or key in text:
        raise Failure("provider_invalid_output")
    metadata = result.get("usageMetadata")
    # Google defines integer token counters. Missing fields are not measured zeroes.
    # cachedContentTokenCount is part of promptTokenCount. Never sum these fields.
    fields = ("promptTokenCount", "cachedContentTokenCount", "candidatesTokenCount",
              "toolUsePromptTokenCount", "thoughtsTokenCount", "totalTokenCount")
    counts = {k: metadata[k] for k in fields if k in metadata and
              type(metadata[k]) is int and 0 <= metadata[k] <= 2147483647} if isinstance(metadata, dict) else {}
    return text, ({"connection_id": cid, "requested_model": model, "unit": "tokens",
                   "scope": "single_response", "counts": counts} if counts else None)


def run(action, model, key, req, send=exchange):
    # Released K9 accepts only {"text": ...}. The broker owns the account/generation
    # lease and must attest it before any future usage publication for a viewer.
    return run_with_usage(action, model, key, req, send)[0]


def main():
    try:
        action, model = sys.argv[1:]
        with open(os.environ["NEXUS_K9_REQUEST_FILE"], "rb") as f:
            raw = f.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise Failure("provider_failed")
        text = run(action, model, os.environ.get("GEMINI_API_KEY"), json.loads(raw))
        result = json.dumps({"text": text}, ensure_ascii=False)
        if len(result.encode()) + 1 > 262144:
            raise Failure("provider_invalid_output")
        print(result)
        return 0
    except Failure as exc:
        code = str(exc)
    except TimeoutError:
        code = "provider_timeout"
    except (OSError, http.client.HTTPException):
        code = "provider_unreachable"
    except Exception:
        code = "provider_invalid_output"
    print(json.dumps({"error": code}))
    return 1


if __name__ == "__main__":
    sys.exit(main())
