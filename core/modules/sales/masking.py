# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Masking of business data (the sales module) before it leaves the core.

Three lines of defence. Adapters choose the columns they read (nothing outside an allow list is selected). The core scrubs every answer once
more: forbidden keys and keys that are not plain identifiers are dropped (a key is never masked and kept, so two different keys can never
fold into one), every text is masked first and cut afterwards, and the size of the answer is bounded. The route then keeps only the keys of
its contract (shapes.py) with scalar values. The core stores none of this data.
"""
import datetime as dt
import decimal
import ipaddress
import math
import re

from .base import Keep

MAX_TEXT = 400
MAX_KEY = 80
MAX_DEPTH = 8
MAX_ITEMS = 250      # elements of one list, keys of one object
MAX_NODES = 50000    # values of one answer in all
PRE_CUT = MAX_TEXT * 10  # a longer text is first cut here (far beyond what is shown), then masked, and only then cut to MAX_TEXT
KEY_RX = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:\-]{0,%d}" % (MAX_KEY - 1))
# A candidate for an IPv6 address: a run of hex digits, colons and dots that holds a colon and starts a word. Only what the standard library accepts as
# an IPv6 address is masked: :: ::1 1:: fe80::1 2001:db8::7 ::ffff:192.0.2.1 and the full form. A time (12:30:00), a MAC address, a version or a
# text with a double colon (std::string) is not. A full stop after an address and the text after it (2001:db8::7.example, fe80::1.local) stay outside
# the address: the longest start of the candidate that is an address is masked (an address is 45 characters at most, so the work is bounded).
V6_CANDIDATE = re.compile(r"(?<![0-9A-Za-z_:.])[0-9A-Fa-f:.]*:[0-9A-Fa-f:.]*")
IPV4 = re.compile(r"(?<![0-9.])(?:(?:25[0-5]|2[0-4][0-9]|1?[0-9]{1,2})\.){3}(?:25[0-5]|2[0-4][0-9]|1?[0-9]{1,2})(?![0-9])")

# keys that must never appear in an answer, whatever an adapter returns
FORBIDDEN_KEYS = frozenset((
    "body", "body_text", "body_html", "to_json", "cc_json", "bcc_json", "to_email", "from_email", "cc_emails_json", "recipients",
    "password", "passwd", "secret", "token", "api_key", "apikey", "private_key", "smtp_secret_ref", "key_sha256",
    "iban", "account", "account_number", "card_number", "author_ip", "source_ip", "client_ip", "recorded_ip",
    "message_id", "thread_id", "provider_message_id", "message_id_header", "tax_id", "counterparty_tax_id", "counterparty_peppol_id",
    "xml_path", "pdf_path", "mls_path", "attachment_name", "archive_id", "mailbox_secret",
    # people and companies of the business agenda: the module shows the state of the agenda, never contact data
    "email", "contact_email", "phone", "mobile", "contact_phone", "address", "street", "postal_code", "company_id", "ico", "dic", "ic_dph", "vat_id",
    "birth_date", "personal_id", "contact_name", "raw_payload", "raw_text", "notes_private", "summary", "external_id",
))


class Refused(Exception):
    """The answer of an adapter has a shape the module does not pass on (too deep, too large, a row that is not an object, a value of a wrong type)."""


def _v6(m):
    cand = m.group(0)
    # the whole candidate first, then every start of it that ends before a full stop (the stop of a sentence, a domain after the address, a version)
    ends = ([len(cand)] if len(cand) <= 45 else []) + [i for i in range(min(len(cand) - 1, 45), 0, -1) if cand[i] == "."]
    for end in ends:
        body = cand[:end]
        if ":" not in body:
            continue
        try:
            ipaddress.IPv6Address(body)
        except ValueError:
            continue
        return "[ip]" + cand[end:]
    return cand


def mask_addresses(s):
    """Network addresses of a text replaced by [ip]: IPv6 first (so that a form with an IPv4 tail goes whole), then IPv4."""
    return IPV4.sub("[ip]", V6_CANDIDATE.sub(_v6, s))


def has_address(s):
    """True when a text carries an IPv4 or IPv6 address."""
    return IPV4.search(s) is not None or V6_CANDIDATE.sub(_v6, s) != s


def tail(value, n=4):
    """Last n characters of an account-like value, for display (never the whole value; a value of n characters or fewer gives nothing)."""
    if value is None:
        return None
    s = "".join(ch for ch in str(value) if ch.isalnum())
    return ("…" + s[-n:]) if len(s) > n else None


def short_label(value, n=3):
    """First characters of a name, for lists (the full name is shown only in the detail of one record)."""
    if value is None:
        return None
    s = str(value).strip()
    return (s[:n] + "…") if len(s) > n else s


def text(core, s, st=None):
    """A text for the answer: network addresses and the masks of the core first, the cut afterwards (a value that crosses the cut is gone, never a fragment)."""
    s = str(s)[:PRE_CUT]
    m = core.mask(mask_addresses(s), MAX_TEXT)
    if st is not None and m != s:
        st["masked_values"] += 1
    return m


def key_ok(k):
    return (isinstance(k, str) and k.lower() not in FORBIDDEN_KEYS and KEY_RX.fullmatch(k) is not None and not has_address(k))


def scrub(core, obj, stats=None):
    """Returns a copy of obj that is safe to send. stats counts what was removed or masked. Raises Refused for an answer the module does not pass on."""
    st = stats if stats is not None else {"dropped_keys": 0, "masked_values": 0}
    return _scrub(core, obj, st, 0, [MAX_NODES])


def _scrub(core, obj, st, depth, left):
    left[0] -= 1
    if left[0] < 0:
        raise Refused("answer is too large")
    if depth > MAX_DEPTH:
        raise Refused("answer is nested too deeply")
    if isinstance(obj, dict):
        if len(obj) > MAX_ITEMS:
            raise Refused("an object of the answer has too many keys")
        out = {}
        for k, v in obj.items():
            if not key_ok(k):
                st["dropped_keys"] += 1
                continue
            out[k] = _scrub(core, v, st, depth + 1, left)
        return out
    if isinstance(obj, (list, tuple)):
        if len(obj) > MAX_ITEMS:
            raise Refused("a list of the answer has too many elements")
        return [_scrub(core, v, st, depth + 1, left) for v in obj]
    if isinstance(obj, str):  # Keep is a str: its verified text is masked like any other (the sales module shows no address of ours)
        return text(core, obj, st)
    if obj is None or isinstance(obj, (bool, int, dt.datetime, dt.date)):
        return obj
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, decimal.Decimal):
        return obj if obj.is_finite() else None
    raise Refused("a value of the type %s cannot be passed on" % type(obj).__name__)


def conform(row, allowed, st):
    """One row of a flat contract: only the keys of the contract and only scalar values stay (the rest is dropped and counted)."""
    if not isinstance(row, dict):
        raise Refused("a row of the answer is not an object")
    out = {}
    for k, v in row.items():
        if k in allowed and not isinstance(v, (dict, list)):
            out[k] = v
        else:
            st["dropped_keys"] += 1
    return out


__all__ = ["Keep", "Refused", "scrub", "conform", "text", "key_ok", "has_address", "mask_addresses", "tail", "short_label"]
