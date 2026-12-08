# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Contract v1. Project-level API quota is not a measurement for an individual K9 key."""
from collections import Counter
from uuid import UUID


def _uuid(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except ValueError:
        return False


def from_owner_list(accounts):
    """Use only the current authenticated K9 owner's list. No cache or secondary credentials."""
    snapshot = {"version": 1, "services": []}
    if not isinstance(accounts, list):
        return snapshot
    rows = [r for r in accounts if isinstance(r, dict) and r.get("state") not in ("removed", "storing")]
    connections = Counter(r["connection_id"] for r in rows if _uuid(r.get("connection_id")))
    identities = Counter(r["account_id"] for r in rows if _uuid(r.get("account_id")))
    for r in rows:
        cid, aid, gen = r.get("connection_id"), r.get("account_id"), r.get("generation")
        if (r.get("provider"), r.get("access_method")) != ("gemini", "gemini_vault_api"):
            continue
        if not _uuid(cid) or not _uuid(aid) or connections[cid] != 1 or identities[aid] != 1 or type(gen) is not int or gen < 1:
            continue
        snapshot["services"].append({"provider_id": "gemini", "connection_id": cid,
            "connection_label": "Gemini " + cid, "service_id": "gemini-developer-api",
            "service_label": "Gemini Developer API", "access_mode": "api",
            "windows": [{"window_id": "service", "label": "Kvóta projektu Google",
                         "status": "unavailable", "reason": ("not_reported" if r.get("state") == "ready" else
                             "not_connected" if r.get("state") in ("key_saved", "failed") else "source_unavailable")}]})
    return snapshot
