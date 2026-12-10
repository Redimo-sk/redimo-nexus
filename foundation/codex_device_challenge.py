# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Fixed checks of the holder's Codex profile helper and the bridge login socket (R6a-CX).

challenge(): the only part of `codex login --device-auth` output that may leave the process reading it: the fixed
verification address of codex_adapter and the one-time code printed on its own line after "one-time code".
verdict(): `codex login status` of the holder's persistent profile; only a ChatGPT sign-in is OVERENE.
Checked without an account on the official client (0.145.0, 10. 12. 2026): link line, then
"Enter this one-time code (expires in 15 minutes)" and the code alone on the next line.
"""
import re

VERIFY_URL = "https://auth.openai.com/codex/device"
CODE = re.compile(r"[A-Za-z0-9-]{4,24}")
MAX_OUTPUT = 8192
CHALLENGE_SECONDS = 18
ATTEMPT_SECONDS = 900

SIGNED_IN = b"Logged in using ChatGPT"
SIGNED_OUT = b"Not logged in"
API_KEY = b"API key"
_ANSI = re.compile(rb"\x1b\[[0-9;?]*[A-Za-z]")


def _lines(raw):
    return [line.strip() for line in _ANSI.sub(b"", raw).replace(b"\r", b"\n").split(b"\n")]


def challenge(raw):
    """Return {url, code} when the output holds exactly the fixed link and one code after the code prompt."""
    lines = _lines(raw)
    if lines.count(VERIFY_URL.encode()) != 1:
        return None
    for index, line in enumerate(lines):
        if b"one-time code" not in line:
            continue
        rest = [item for item in lines[index + 1:] if item]
        if not rest:
            return None  # the code may still be on its way
        try:
            code = rest[0].decode("ascii", "strict")
        except UnicodeError:
            return None
        if not CODE.fullmatch(code):
            return None
        return {"url": VERIFY_URL, "code": code}
    return None


def valid(event):
    """The launcher's check of the helper's challenge line (the console accepts the same shape)."""
    seconds = event.get("seconds") if isinstance(event, dict) else None
    return (isinstance(event, dict) and set(event) == {"url", "code", "seconds"} and event["url"] == VERIFY_URL
            and isinstance(event["code"], str) and CODE.fullmatch(event["code"]) is not None
            and type(seconds) is int and 1 <= seconds <= ATTEMPT_SECONDS)


def provider_seconds(raw):
    """A shorter validity announced by the client wins over ATTEMPT_SECONDS; nothing else is read."""
    match = re.search(rb"expires? in (\d{1,4}) ?(seconds?|secs?|s|minutes?|mins?|m)\b", _ANSI.sub(b"", raw), re.I)
    if not match:
        return ATTEMPT_SECONDS
    value = int(match.group(1)) * (60 if match.group(2)[:1].lower() == b"m" else 1)
    return max(1, min(ATTEMPT_SECONDS, value))


def verdict(rc, out):
    """(verified, reason) of `codex login status`: rc 0 and a ChatGPT sign-in; an API key never counts."""
    if out is None:
        return False, "cli_nespustena"
    if SIGNED_OUT in out:
        return False, "odhlaseny"
    if API_KEY in out:
        return False, "api_kluc"
    if rc != 0:
        return False, "rc_nenulove"
    if SIGNED_IN not in out:
        return False, "neznamy_vystup"
    return True, "ok"
