# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Field-specific masks for the quality registry."""
import hashlib
import re


KEY = re.compile(r"(?!\.$)(?!.*\.\.)[A-Za-z0-9._:\-]{1,160}")
CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:\-]{0,63}")
OWNER_FILTER = re.compile(r"[a-f0-9]{64}")
CONTACT = re.compile(
    r"(?i)\b(?:[a-z][a-z0-9+.-]*://|www\.)[^\s<>]+"
    r"|\b(?:[a-z0-9-]+\.)+(?:lan|internal|intranet|corp|home\.arpa)\b"
    r"|(?<!\w)[0-9]{1,3}(?:\.[0-9]{1,3}){3}(?!\w)"
    r"|(?<!\w)(?=[a-f0-9:]*::|(?:[a-f0-9]{0,4}:){3})[a-f0-9:]+(?!\w)"
    r"|(?<!\w)\+?\d(?:[ ()-]*\d){8,}(?!\w)"
)
SENSITIVE_PAIR = re.compile(
    r"(?i)\b(?:password|passwd|secret|token|api[_ -]?key|private[_ -]?key|heslo)"
    r"\s*[:=]\s*(?:\"[^\"\n]*\"|'[^'\n]*'|[^\s,;]+)"
)
PRIVATE_KEY_BLOCK = re.compile(r"(?s)-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)")


def as_text(value):
    """Decode a binary SQL comparison value, rejecting invalid Unicode."""
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError:
            return None
    if isinstance(value, str):
        return value
    if type(value) is int:
        return str(value)
    return None


def text(api, value, max_length=None):
    raw = as_text(value)
    if not raw or not raw.strip():
        return None
    scrubbed = PRIVATE_KEY_BLOCK.sub("•••", raw)
    scrubbed = api.mask(CONTACT.sub("•••", SENSITIVE_PAIR.sub("•••", scrubbed)))
    for placeholder in ("[email]", "[secret]", "[account]", "[phone]"):
        scrubbed = scrubbed.replace(placeholder, "•••")
    # Keep common text layout while blocking control and direction override characters.
    scrubbed = "".join(
        c for c in scrubbed if (c.isprintable() or c in "\n\t")
    ).strip()
    if max_length and len(scrubbed) > max_length:
        scrubbed = scrubbed[:max_length].rstrip() + "…"
    return scrubbed or None


def identifier(api, value, pattern):
    raw = as_text(value)
    if raw and pattern.fullmatch(raw) and api.mask(raw) == raw and not CONTACT.search(raw) and not SENSITIVE_PAIR.search(raw):
        return raw
    return None


def owner(value, salt):
    raw = as_text(value)
    if not raw or not raw.strip():
        return None
    token = hashlib.sha256((salt + raw).encode("utf-8")).hexdigest()
    # The name is completely masked. A decimal pseudonym distinguishes owners in the view.
    label = "••• · %08d" % (int(token[:12], 16) % 100_000_000)
    return {"label": label, "filter": token}
