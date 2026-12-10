# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Fixed checks shared by the console card and the holder's Grok profile helper.

challenge(): the only part of the official CLI device-login output that may leave the process reading it.
verdict(): the v3.2 grok-profil.py stav decision; PRIHLASENY there is OVERENE here.
"""
import re
from urllib.parse import parse_qs, urlsplit

MAX_OUTPUT = 8192
CHALLENGE_SECONDS = 18
ATTEMPT_SECONDS = 600

DEFAULT = b"Default model:"
AVAILABLE = b"\nAvailable models:"
SIGNED_OUT = b"You are not authenticated."


def challenge(raw):
    """Return {url, code} for exactly https://accounts.x.ai/oauth2/device?user_code=XXXX-XXXX, else None."""
    for match in re.finditer(rb'https://[^\s<>"\x1b]+', raw):
        try:
            url = match.group().decode('ascii', 'strict')
            address = urlsplit(url)
            if (address.scheme != 'https' or address.netloc != 'accounts.x.ai' or
                    address.path != '/oauth2/device' or address.fragment):
                continue
            params = parse_qs(address.query, strict_parsing=True)
        except ValueError:
            continue
        codes = params.get('user_code', [])
        if set(params) == {'user_code'} and len(codes) == 1 and re.fullmatch(r'[A-Z0-9]{4}-[A-Z0-9]{4}', codes[0]):
            return {'url': url, 'code': codes[0]}
    return None


def provider_seconds(raw):
    """A shorter validity announced by the provider wins over ATTEMPT_SECONDS; nothing else is read."""
    match = re.search(rb'expires? in (\d{1,4}) ?(seconds?|secs?|s|minutes?|mins?|m)\b', raw, re.I)
    if not match:
        return ATTEMPT_SECONDS
    value = int(match.group(1)) * (60 if match.group(2)[:1].lower() == b'm' else 1)
    return max(1, min(ATTEMPT_SECONDS, value))


def verdict(rc, out):
    """(verified, reason): rc 0, 'Default model:' then '\\nAvailable models:', no signed-out text."""
    if out is None:
        return False, 'cli_nespustena'
    if SIGNED_OUT in out:
        return False, 'odhlaseny'
    if rc != 0:
        return False, 'rc_nenulove'
    first = out.find(DEFAULT)
    if first < 0 or out.find(AVAILABLE, first + 1) < 0:
        return False, 'neznamy_vystup'
    return True, 'ok'
