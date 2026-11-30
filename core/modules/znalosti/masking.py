# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Defence in depth for the installation's pre-sanitized knowledge projection."""
import ipaddress
import re
import unicodedata


REDACTED = "[…]"
CODE = re.compile(r"[a-z][a-z0-9_-]{0,63}")
CODE_CREDENTIAL = re.compile(
    r"(?:sk-[a-z0-9_-]{16,}|xai-[a-z0-9]{20,}|gh[pousr]_[a-z0-9_]{20,}|github_pat_[a-z0-9_]{20,}|xox[abprs]-[a-z0-9-]{10,})",
    re.I,
)
CREDENTIAL = re.compile(
    r"""-----BEGIN[ ][^\n-]*PRIVATE[ ]KEY-----|
        \b(?:bearer|basic)[ \t]+[A-Za-z0-9._~+/=-]{8,}|
        \b(?:authorization|password|passwd|passphrase|heslo|(?:access[ _-]+|refresh[ _-]+)?token|
            (?:api|private|ssh)[ _-]*key|credentials|secret|tajomstvo|tajemství)["']?[^\S\n]*[:=]""",
    re.IGNORECASE | re.VERBOSE,
)
PERSONAL = re.compile(
    r"""["']?\b(?:full[ _-]+name|first[ _-]+name|last[ _-]+name|surname|name|meno|priezvisko|jméno|příjmení|
        address|adresa|(?:date[ _-]+of[ _-]+birth)|(?:dátum|datum)[ _-]+narodenia|datum[ _-]+narození|
        (?:rodné|rodne)[ _-]+(?:číslo|cislo)|ssn|phone|telef[oó]n|e[ _-]?mail|iban)["']?
        [^\S\n]*[:=](?:[^\S\n]*\n)?[^\n]*""",
    re.IGNORECASE | re.VERBOSE,
)
LINK = re.compile(r"""\b(?:https?|ftps?|file)://[^\s<>"']+""", re.I)
EMAIL = re.compile(r"(?<![\w.!#$%&'*+/=?^`{|}~\-])[\w.!#$%&'*+/=?^`{|}~\-]+@(?:[\w-]+\.)+[\w-]+")
IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?!\d|\.\d)(?::\d+)?")
IPV6 = re.compile(r"(?<![\w:])(?:[0-9a-f]{0,4}:){2,8}[0-9a-f.]{0,16}(?:%[\w.-]{1,64})?(?![\w:])", re.I)
PHONE = re.compile(r"(?<!\w)(?:\+\d{1,3}[^\S\n]*)?\(\d{2,4}\)[ .-]*\d{2,4}[ .-]*\d{3,4}(?!\w)")


def safe_code(value):
    """Keep the opaque identifier format for catalogued tags and agent roles."""
    if not isinstance(value, str) or CODE.fullmatch(value) is None:
        return None
    if CODE_CREDENTIAL.search(value):
        return None
    return value


def _mask_ipv6(match):
    candidate = match.group()
    address = candidate.rstrip(".")
    try:
        ipaddress.IPv6Address(address)
    except ValueError:
        return candidate
    return REDACTED + candidate[len(address):]


def mask_text(value, core_mask):
    """Mask recognizable personal data and withhold fields showing credentials.

    The source projection must already have removed sensitive information, including
    free-form names and secrets whose format does not identify them.
    """
    if not isinstance(value, str):
        return None
    value = unicodedata.normalize("NFC", value.replace("\r\n", "\n").replace("\r", "\n"))
    text = "".join(char for char in value if char in "\n\t" or unicodedata.category(char) not in {"Cc", "Cf"}).strip()
    if not text or CREDENTIAL.search(text) or CODE_CREDENTIAL.search(text):
        return None
    text = PERSONAL.sub(REDACTED, text)
    text = LINK.sub(REDACTED, text)
    text = EMAIL.sub(REDACTED, text)
    text = IPV6.sub(_mask_ipv6, text)
    text = IPV4.sub(REDACTED, text)
    text = core_mask(PHONE.sub(REDACTED, text))
    if "[secret]" in text:
        return None
    for marker in ("[email]", "[phone]", "[account]"):
        text = text.replace(marker, REDACTED)
    return text
