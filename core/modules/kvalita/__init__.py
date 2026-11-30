# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Live and synthetic read views of the quality and compliance register."""
from .routes import make_routes
from .source import validate_sources


def validate_config(section):
    if not isinstance(section, dict):
        return ["the section must be an object"]
    if set(section) - {"adapter", "sources"}:
        return ["the section accepts only adapter and sources"]
    adapter = section.get("adapter", "waiting")
    if adapter == "sql":
        return validate_sources(section.get("sources"))
    if adapter not in ("synthetic", "waiting"):
        return ["adapter must be sql, synthetic or waiting"]
    if "sources" in section:
        return ["only the sql adapter accepts sources"]
    return []


def routes(api):
    return make_routes(api)
