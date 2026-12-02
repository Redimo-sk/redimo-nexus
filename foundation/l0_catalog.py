# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""DB-first catalogue. Execution requires the provider's pinned first-party application."""
import codex_adapter
import claude_native


def application(name):
    if name == "codex":
        return "OpenAI Codex", codex_adapter.available(), ["subscription", "api"]
    if name == "claude":
        return "Claude Code", claude_native.available(), ["api"]
    return None, False, []


def catalogue(cur):
    cur.execute("""SELECT provider_key,display_name,selector_label,console_url,subscription_mode
                   FROM owner_console_l0_catalog ORDER BY position,provider_key""")
    slots = []
    for record in cur.fetchall():
        row = dict(record)
        name, installed, modes = application(row["provider_key"])
        modes = [mode for mode in modes if mode != "subscription" or row["subscription_mode"]]
        row.update(application=name, app_installed=installed, modes=modes if installed else [])
        slots.append(row)
    return slots
