# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""DB-backed visible slots intersected with installed, reviewed transport drivers."""
from api_adapter import DIRECT_CHAT


def catalogue(cur):
    cur.execute("""SELECT provider_key,display_name,selector_label,console_url,subscription_mode
                   FROM owner_console_l0_catalog ORDER BY position,provider_key""")
    drivers = {"codex", "claude", "grok", "qwen", *DIRECT_CHAT}
    return [dict(row) for row in cur.fetchall() if row["provider_key"] in drivers]
