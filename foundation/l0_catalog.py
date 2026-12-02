# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""DB-first catalogue. Execution requires the provider's pinned first-party application."""
import json
from functools import lru_cache
from pathlib import Path

import provider_prepare
import kimi_native
import cerebras_sdk
import mistral_native
import deepseek_native
import qwen_native
import qwen_subscription
import grok_native
import groq_native
import grok_account
import meta_subscription
import meta_api_native
import codex_adapter
import claude_native


# Only first-party integrations exercised by this release may receive an account or brief.
API_APPS = {"qwen": qwen_native, "grok": grok_native, "deepseek": deepseek_native, "cerebras": cerebras_sdk}
SUBSCRIPTION_APPS = {"qwen": qwen_subscription, "grok": grok_account, "meta": meta_subscription}


@lru_cache(maxsize=1)
def access_catalogue():
    release = json.loads(Path(__file__).with_name("provider-access.json").read_text(encoding="utf-8"))
    if release["schema_version"] != 1:
        raise RuntimeError("unsupported_access_catalogue")
    return release["providers"]


def application(name):
    if name == "codex":
        return "OpenAI Codex", codex_adapter.available(), ["subscription", "api"]
    if name == "claude":
        return "Claude Code", claude_native.available(), ["api"]
    if name == "kimi":
        return "Kimi Code CLI", kimi_native.available(), ["subscription", "api"]
    if name == "groq":
        return "Groq Code CLI", groq_native.installed(), []
    if name == "mistral":
        return "Mistral Vibe", mistral_native.installed(), []
    if name == "meta":
        return "Muse Code", meta_api_native.available(), ["subscription", "api"]
    app = API_APPS.get(name)
    title = access_catalogue().get(name, {}).get("application")
    if app is not None:
        return title, app.available(), (["subscription", "api"] if name in SUBSCRIPTION_APPS else ["api"])
    return title, False, []


def catalogue(cur, key=None):
    query = """SELECT provider_key,display_name,selector_label,console_url,subscription_mode
               FROM owner_console_l0_catalog"""
    if key is None:
        cur.execute(query + " ORDER BY position,provider_key")
    else:
        cur.execute(query + " WHERE provider_key=%s", (key,))
    slots = []
    for record in cur.fetchall():
        row = dict(record)
        name, installed, modes = application(row["provider_key"])
        modes = [mode for mode in modes if mode != "subscription" or row["subscription_mode"]]
        access = access_catalogue().get(row["provider_key"], {})
        runnable = {method["nexus_mode"] for method in access.get("methods", [])}
        row.update(application=name, app_installed=installed, access=access,
                   modes=[mode for mode in modes if installed and mode in runnable],
                   prepare_state=provider_prepare.status(row["provider_key"]) if not installed else None)
        slots.append(row)
    return slots
