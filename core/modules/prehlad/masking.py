# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Allow only catalogue codes and non-personal record links in public overview values."""
import re


_SEGMENT = r"[a-z][a-z0-9_]{1,31}"
_RECORD_ID = r"(?:[1-9][0-9]{0,17}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})"
_PREFIX = re.compile(rf"#/{_SEGMENT}/{_SEGMENT}")
_TARGET = re.compile(rf"(?P<prefix>{_PREFIX.pattern})/{_RECORD_ID}")
_OPAQUE_KIND = re.compile(r"kind_[0-9]{1,6}")


def safe_kind(value, allowed):
    """Keep an opaque unknown code for the tooltip and suppress unscreened text."""
    return value if isinstance(value, str) and (value in allowed or _OPAQUE_KIND.fullmatch(value)) else "other"


def safe_prefix(value):
    """Validate the module and view portion of a console hash route."""
    return isinstance(value, str) and _PREFIX.fullmatch(value) is not None


def safe_target(value, prefixes=None):
    """Pass only a canonical hash route with an opaque numeric or UUID record key."""
    match = _TARGET.fullmatch(value) if isinstance(value, str) else None
    if match and (prefixes is None or match["prefix"] in prefixes):
        return value
    return None
