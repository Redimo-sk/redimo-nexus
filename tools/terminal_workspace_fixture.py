# SPDX-License-Identifier: AGPL-3.0-only
"""Serve the shipped console in the isolated, synthetic Ubuntu terminal browser test."""
import json
from pathlib import Path
import re
from urllib.parse import urlsplit


def workspace_fixture(foundation):
    """Return a responder. Grant, PAM, TLS and process lifetime stay in the caller's real handlers."""
    site = Path(foundation)
    catalogue = json.loads((site / "provider-access.json").read_text(encoding="utf-8"))["providers"]
    providers = []
    for key, access in catalogue.items():
        methods = [dict(method, app_installed=True, prepare_state="available") for method in access["methods"]]
        providers.append(dict(provider_key=key, display_name=key, selector_label=key,
                              app_installed=True, prepare_state="available",
                              modes=sorted({m["nexus_mode"] for m in methods if m.get("nexus_mode")}),
                              access=dict(access, methods=methods)))
    state = {"mode": "owner-mariadb", "first": 1, "onboarding": True,
             "kind": [{"code": "chat", "label": "Rozhovory"}],
             "item": [{"id": 1, "kind": "chat", "name": "Prvý rozhovor", "detail": ""}],
             "l0_providers": providers, "message": [], "link": [], "subscription": []}
    responses = {
        "/consent": {"accepted": True, "version": "a" * 64, "sequence": 1, "text": "QA"},
        "/state": state,
        "/setup": {"revision": 1, "manager_draft": {"target": 1, "providers": []}, "managers_target": None,
                   "manager_providers": None, "nodes_target": None, "path": None, "verified_nodes": 1, "ready_providers": []},
        "/onboarding": {"guide_revision": 1, "guide": "QA", "attempts": []},
        "/goal": {"revision": 1, "phase": "direction", "text": "QA", "tasks": []},
        "/handbook": {"topics": []},
        "/notifications": {"totalCount": 0, "unreadCount": 0, "notifications": [], "nextCursor": None},
        "/vault/status": {"state": "awaiting_owner"},
        "/transcribe/status": {"available": False},
    }
    types = {".js": "text/javascript", ".css": "text/css", ".png": "image/png", ".webp": "image/webp",
             ".svg": "image/svg+xml", ".woff2": "font/woff2", ".mp3": "audio/mpeg", ".wav": "audio/wav"}
    def serve(handler, authenticated):
        path = urlsplit(handler.path).path
        if handler.command == "GET" and path in responses:
            if authenticated:
                handler.respond(200, json.dumps(responses[path]).encode(), "application/json")
            else:
                handler.respond(403, b"{}")
            return True
        if handler.command == "POST" and path == "/provider" and authenticated:
            handler.respond(200, b'{"ready":false,"login_state":"idle"}')
            return True
        if handler.command == "GET":
            if path == "/":
                handler.respond(200, (site / "index.html").read_bytes(), "text/html; charset=utf-8")
                return True
            name = path.removeprefix("/")
            if re.fullmatch(r"[a-zA-Z0-9._-]+", name):
                asset = site / name
                mime = types.get(asset.suffix)
                if re.fullmatch(r"console-[a-z]{2,8}[.]json", name):
                    mime = "application/json"
                if mime and asset.is_file():
                    handler.respond(200, asset.read_bytes(), mime)
                    return True
        return False

    return serve
