# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""DB-first catalogue. Execution requires the provider's pinned first-party application."""
import json
import importlib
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
import gemini_native


# Only first-party integrations exercised by this release may receive an account or brief.
API_APPS = {"qwen": qwen_native, "grok": grok_native, "deepseek": deepseek_native, "cerebras": cerebras_sdk}
SUBSCRIPTION_APPS = {"qwen": qwen_subscription, "grok": grok_account, "meta": meta_subscription}
# Only packaged, individually qualified first-party agents can enable these routes.
METHOD_APPS = {
    "groq_mcp_api": ("groq", "groq_chat", "groq-chat", "Groq MCP"),
    "mistral_agents_api": ("mistral", "mistral_chat", "mistral-chat", "Mistral Agents CLI"),
}
for owner, module, target, _ in METHOD_APPS.values():
    if provider_prepare.packaged(target):
        API_APPS[owner] = importlib.import_module(module)


@lru_cache(maxsize=1)
def access_catalogue():
    release = json.loads(Path(__file__).with_name("provider-access.json").read_text(encoding="utf-8"))
    if release["schema_version"] != 1:
        raise RuntimeError("unsupported_access_catalogue")
    return release["providers"]


# These methods advertise an explicit new choice. Until the dedicated vault
# worker exists, neither selection nor status creates a connection or grant.
VAULT_API_METHODS = {"codex": "openai_vault_api", "claude": "anthropic_vault_api"}


def vault_api_choice(provider, method):
    return provider in VAULT_API_METHODS and method == VAULT_API_METHODS[provider]


def retired_api(provider, mode, method=None):
    removed = {"codex": "openai_api", "claude": "anthropic_api"}
    return provider in removed and not vault_api_choice(provider, method) and (mode == "api" or method == removed[provider])


def unavailable_manager_api(provider, mode, method=None):
    return retired_api(provider, mode, method) or vault_api_choice(provider, method)


def selected_local_connections(cur):
    cur.execute("""SELECT s.provider_key,s.access_mode,s.access_method,s.connection_id
                   FROM owner_readiness_scope s JOIN owner_console_threads t ON t.id=s.thread_id
                   WHERE t.thread_key='first' AND s.local_manager AND s.connection_id IS NOT NULL""")
    return {row['provider_key']: row for row in cur.fetchall()}


def _agy_stamp():
    import antigravity_native as native
    st = native.BIN.lstat()
    return (native.BIN, st.st_dev, st.st_ino, st.st_uid, st.st_gid, st.st_mode,
            st.st_size, st.st_mtime_ns, st.st_ctime_ns, native.PIN["elf_sha256"])


@lru_cache(maxsize=1)
def _agy_digest(generation):
    # Cache only successful hints. The sandbox re-verifies the binary at launch.
    import antigravity_native as native
    if not native.installed() or generation != _agy_stamp():
        raise ValueError("unverified_antigravity")
    return True


def _agy_ready():
    import antigravity_native as native
    try:
        native.trusted_parents(native.BIN)
        version = _agy_stamp()
        return _agy_digest(version) and _agy_stamp() == version
    except (OSError, ValueError):
        return False


def application(name, method=None):
    if vault_api_choice(name, method):
        return None, False, []
    detail = METHOD_APPS.get(method)
    if detail and detail[0] == name and name in API_APPS:
        return detail[3], API_APPS[name].available(), ["api"]
    if name == "codex":
        return "OpenAI Codex", codex_adapter.available(), ["subscription"]
    if name == "claude":
        return "Claude Code", claude_native.installed(), []
    if name == "kimi":
        return "Kimi Code CLI", kimi_native.available(), ["subscription", "api"]
    if name == "groq":
        return "Groq Code CLI", groq_native.installed(), []
    if name == "mistral":
        return "Mistral Vibe", mistral_native.installed(), []
    if name == "antigravity":
        return "Antigravity CLI", _agy_ready(), []
    if name == "gemini":
        return "Gemini CLI", gemini_native.installed(), []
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
    records = cur.fetchall()
    connections = selected_local_connections(cur) if any(r["provider_key"] in ("claude", "codex") for r in records) else {}
    for record in records:
        row = dict(record)
        name, installed, modes = application(row["provider_key"])
        modes = [mode for mode in modes if mode != "subscription" or row["subscription_mode"]]
        provider = row["provider_key"]
        access = dict(access_catalogue().get(provider, {}))
        if provider in ("codex", "claude"):
            row["console_url"] = None
        old = connections.get(provider)
        if old and retired_api(provider, old["access_mode"], old["access_method"]):
            row["retired_connection"] = {k: old[k] for k in ("access_mode","access_method","connection_id")}
        methods = []
        for entry in access.get("methods", []):
            method = dict(entry)
            if vault_api_choice(provider, method["id"]):
                method.update(nexus_mode=None, application=None, app_installed=False, prepare_allowed=False,
                              prepare_state="vault_worker_unavailable", install_flag=None)
                methods.append(method)
                continue
            if method["flow"] in ("hosted_app", "hosted_service") and method["nexus_mode"] is None:
                method.update(application=None, app_installed=False, prepare_allowed=False,
                              prepare_state="unavailable", install_flag=None)
                methods.append(method)
                continue
            detail = METHOD_APPS.get(method["id"])
            if detail:
                if detail[0] != provider or provider not in API_APPS:
                    continue
                title, prepared, supported = application(provider, method["id"])
                target = detail[2]
                if prepared:
                    modes = list(dict.fromkeys([*modes, *supported]))
            else:
                title, prepared, target = name, installed, provider
            method.update(application=title, app_installed=prepared,
                          prepare_state=None if prepared else provider_prepare.status(target),
                          install_flag="--with-" + target if detail else access.get("install_flag"))
            methods.append(method)
        access["methods"] = methods
        active = next((m for m in methods if m["app_installed"] and m["nexus_mode"]), None)
        if active:
            name, installed = active["application"], True
        runnable = {method["nexus_mode"] for method in access.get("methods", [])}
        row.update(application=name, app_installed=installed, access=access,
                   modes=[mode for mode in modes if installed and mode in runnable],
                   prepare_state=provider_prepare.status(row["provider_key"]) if not installed else None)
        slots.append(row)
    return slots
