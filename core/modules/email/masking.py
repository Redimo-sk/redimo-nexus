# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Local defence in depth for already masked archive text."""
import ipaddress
import re


HIDDEN = "•••"
CONTACT_MARKERS = re.compile(r"\[(?:email|secret|account|phone)\]")
LINK = re.compile(r"(?i)\b(?:https?://|www\.)[^\s<>]+")
IPV6_LIKE = re.compile(r"(?<![\w:.])[0-9A-Fa-f:.]{2,46}(?![\w:])")
IPV4_LIKE = re.compile(r"(?<![\w.])[0-9]{1,3}(?:\.[0-9]{1,3}){3}(?!\w|\.[0-9])")
ASSIGNMENT = re.compile(
    r"(?i)\b(?:authorization|x-agent-key|api[-_ ]?key|password|passwd|token|secret|totp)\s*[:=]\s*"
    r"(?:bearer\s+)?(?:\"[^\"\n]*\"|'[^'\n]*'|[^\s,;]+)"
)
PEM_BLOCK = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)")
UNSAFE_CONTROLS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\ud800-\udfff]")


def hide_ip(match):
    value = match.group()
    address = value.rstrip(".")
    if "." not in address and ":" not in address:
        return value
    try:
        ipaddress.ip_address(address)
    except ValueError:
        return value
    return HIDDEN + value[len(address):]


def text(api, value, credential, max_chars=None):
    if not isinstance(value, str):
        return None
    value = value.replace(credential, HIDDEN).replace("\r\n", "\n").replace("\r", "\n")
    value = UNSAFE_CONTROLS.sub("", value)
    value = PEM_BLOCK.sub(HIDDEN, value)
    value = ASSIGNMENT.sub(HIDDEN, value)
    value = LINK.sub(HIDDEN, value)
    value = IPV4_LIKE.sub(hide_ip, IPV6_LIKE.sub(hide_ip, value))
    value = CONTACT_MARKERS.sub(HIDDEN, api.mask(value))
    if max_chars and len(value) > max_chars:
        return value[:max_chars].rstrip() + "…"
    return value
