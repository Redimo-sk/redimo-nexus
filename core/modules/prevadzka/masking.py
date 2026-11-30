# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Screen display labels and codes, and expose only approved owner categories."""
import ipaddress
import re
import unicodedata

IPV4 = re.compile(r"(?<![0-9.])(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?![0-9])")
IPV6 = re.compile(r"(?i)(?<![0-9a-f:])[0-9a-f:.]*:[0-9a-f:.]+(?![0-9a-f:])")
HOST = re.compile(r"(?i)(?<!\w)(?:[a-z0-9-]+\.)+[a-z]{2,63}(?!\w)")
CODE = re.compile(r"[A-Za-z][A-Za-z0-9_.:-]{0,63}")
LABEL_PUNCTUATION = frozenset(" .,_-():'’+–")
OWNER_ROLES = frozenset(("ops", "security", "support"))


class MaskedData(ValueError):
    """The source field resembles an address, contact or secret."""


def _address(value):
    for pattern in (IPV4, IPV6):
        for match in pattern.finditer(value):
            try:
                ipaddress.ip_address(match.group().strip("."))
            except ValueError:
                continue
            return True
    return False


def _text(api, raw):
    if not isinstance(raw, str):
        raise ValueError("expected text")
    value = unicodedata.normalize("NFC", raw).strip()
    if not value or len(value) > 120 or not value.isprintable():
        raise ValueError("invalid text length or characters")
    if (api.mask(value) != value or _address(value) or HOST.search(value)
            or any(marker in value for marker in ("@", "/", "\\"))):
        raise MaskedData()
    return value


def label(api, raw):
    """Accept only plain display labels; source views supply non-personal labels."""
    value = _text(api, raw)
    if not all(ch.isalnum() or ch in LABEL_PUNCTUATION for ch in value):
        raise ValueError("invalid display label")
    return value


def code(api, raw):
    """Preserve safe codes for the console catalogue and its unknown-code tooltip."""
    value = _text(api, raw)
    if CODE.fullmatch(value) is None:
        raise ValueError("invalid source code")
    return value


def owner(raw):
    """Reduce personal names and out-of-catalogue owner data to a masked category."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("invalid owner")
    value = raw.strip()
    return value if value in OWNER_ROLES else "owner_masked"
