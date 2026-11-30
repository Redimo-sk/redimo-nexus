# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Live read-only archive and outbox views for the Core API."""
import os
import re
from urllib.parse import urlsplit

from .routes import MAILBOX_KEY, make_routes


REQUIRED = {"gateway_url", "agent", "key_ref", "key_file"}
OPTIONAL = {"outbox_url", "approval_url", "timeout_s", "consent_required", "mailbox_settings"}
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
HOST = re.compile(r"[A-Za-z0-9.:-]+")


def valid_url(value, approval=False):
    if (not isinstance(value, str) or len(value) > 2048
            or any(ord(ch) <= 32 or ord(ch) >= 127 for ch in value)
            or any(ch in value for ch in "\\?#")):
        return False
    try:
        parts = urlsplit(value)
        host, port = parts.hostname, parts.port
    except ValueError:
        return False
    schemes = ("https",) if approval else ("http", "https")
    return (
        parts.scheme in schemes and bool(host and HOST.fullmatch(host))
        and parts.username is None and parts.password is None
        and (port is None or 1 <= port <= 65535)
        and (approval or parts.path in ("", "/"))
    )


def valid_mailbox_key(value):
    return isinstance(value, str) and MAILBOX_KEY.fullmatch(value) is not None


def validate_config(cfg):
    if not isinstance(cfg, dict):
        return ["the section must be an object"]
    if not cfg:
        return []  # Also used by the core OpenAPI command.
    problems = []
    if cfg.keys() - REQUIRED - OPTIONAL:
        problems.append("unsupported configuration field")
    for name in ("gateway_url", "outbox_url", "approval_url"):
        if (name == "gateway_url" or name in cfg) and not valid_url(cfg.get(name), name == "approval_url"):
            problems.append(name + " must be an approved URL without credentials, query or fragment")
    for name in ("agent", "key_ref"):
        value = cfg.get(name)
        if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
            problems.append(name + " must be a plain identifier")
    path = cfg.get("key_file")
    if (not isinstance(path, str) or not os.path.isabs(path)
            or any(ord(ch) < 32 for ch in path)):
        problems.append("key_file must be an absolute path")
    timeout = cfg.get("timeout_s", 5)
    if type(timeout) is not int or not 1 <= timeout <= 30:
        problems.append("timeout_s must be an integer from 1 to 30")
    required = cfg.get("consent_required", [])
    if not isinstance(required, list) or not all(valid_mailbox_key(key) for key in required):
        problems.append("consent_required must be a list of opaque mailbox keys")
    settings = cfg.get("mailbox_settings", {})
    if not isinstance(settings, dict) or any(
        not valid_mailbox_key(key) or not isinstance(entry, dict) or entry.keys() - {"consent"}
        or type(entry.get("consent", False)) is not bool
        for key, entry in settings.items()
    ):
        problems.append("mailbox_settings must map opaque mailbox keys to objects with optional boolean consent")
    return problems


def routes(api):
    return make_routes(api)
