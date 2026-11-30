# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Masking of business data before it leaves the core.

Two lines of defence. Adapters choose the columns they read (nothing outside an allow list is selected), and the core scrubs
every answer once more: forbidden keys are dropped, every text goes through the masks of the core (e-mail addresses,
secret-like strings, account numbers, phone numbers), long texts are cut. The core stores none of this data.
"""
import re

from .base import Keep

MAX_TEXT = 400
MAX_KEY = 80
IPV6 = re.compile(r"(?i)(?<![0-9a-f:])(?:[0-9a-f]{1,4}:){1,7}:(?:[0-9a-f]{1,4}(?::[0-9a-f]{1,4}){0,6})?(?![0-9a-f:])|(?<![0-9a-f:])(?:[0-9a-f]{1,4}:){7}[0-9a-f]{1,4}(?![0-9a-f:])")
IPV4 = re.compile(r"(?<![0-9.])(?:(?:25[0-5]|2[0-4][0-9]|1?[0-9]{1,2})\.){3}(?:25[0-5]|2[0-4][0-9]|1?[0-9]{1,2})(?![0-9])")
MAX_DEPTH = 8

# keys that must never appear in an answer, whatever an adapter returns
FORBIDDEN_KEYS = frozenset((
    "body", "body_text", "body_html", "to_json", "cc_json", "bcc_json", "to_email", "from_email", "cc_emails_json", "recipients",
    "password", "passwd", "secret", "token", "api_key", "apikey", "private_key", "smtp_secret_ref", "key_sha256",
    "iban", "account", "account_number", "card_number", "author_ip", "source_ip", "client_ip", "recorded_ip",
    "message_id", "thread_id", "provider_message_id", "message_id_header", "tax_id", "counterparty_tax_id", "counterparty_peppol_id",
    "xml_path", "pdf_path", "mls_path", "attachment_name", "archive_id", "mailbox_secret",
))


def tail(value, n=4):
    """Last n characters of an account-like value, for display (never the whole value)."""
    if value is None:
        return None
    s = "".join(ch for ch in str(value) if ch.isalnum())
    return ("…" + s[-n:]) if s else None


def short_label(value, n=3):
    """First characters of a name, for lists (the full name is shown only in the detail of one record)."""
    if value is None:
        return None
    s = str(value).strip()
    return (s[:n] + "…") if len(s) > n else s


def _text(core, s, st):
    m = core.mask(s, MAX_TEXT)
    m = IPV6.sub("[ip]", IPV4.sub("[ip]", m))
    if m != s:
        st["masked_values"] += 1
    return m


def scrub(core, obj, stats=None, depth=0):
    """Returns a copy of obj that is safe to send. stats counts what was removed or masked."""
    st = stats if stats is not None else {"dropped_keys": 0, "masked_values": 0}
    if depth > MAX_DEPTH:
        raise ValueError("answer is nested too deeply")
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if str(k).lower() in FORBIDDEN_KEYS:
                st["dropped_keys"] += 1
                continue
            # keys are data too (a map keyed by a value): they pass the same masks and are cut
            key = _text(core, str(k), st)[:MAX_KEY] if isinstance(k, str) else k
            if key in out:  # two keys that look alike after masking must not overwrite each other
                n = 2
                while "%s#%d" % (key[:MAX_KEY - 6], n) in out:
                    n += 1
                key = "%s#%d" % (key[:MAX_KEY - 6], n)
            out[key] = scrub(core, v, st, depth + 1)
        return out
    if isinstance(obj, (list, tuple)):
        return [scrub(core, v, st, depth + 1) for v in obj]
    if isinstance(obj, Keep):
        s = str(obj)
        return s if len(s) <= MAX_TEXT else s[:MAX_TEXT] + "…"
    if isinstance(obj, str):
        return _text(core, obj, st)
    return obj
