#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Exercise the local owner role against a disposable, freshly initialized MariaDB."""
from contextlib import ExitStack
from pathlib import Path
import sys
import uuid
from unittest.mock import patch
from urllib.parse import urlsplit

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"foundation"))
from l0_catalog import access_catalogue
from maria_owner import OwnerStore
from onboarding import Onboarding
from owner_setup import OwnerSetup, SetupConflict
from agent_dispatch import Session


def check_vault_api_choice(service):
    from l0_catalog import retired_api, unavailable_manager_api
    from unittest.mock import Mock, patch
    for provider,method,old in (("codex","openai_vault_api","openai_api"),("claude","anthropic_vault_api","anthropic_api")):
        slot=service.invoke({"action":"access","provider":provider})
        row=next(m for m in slot["access"]["methods"] if m["id"]==method)
        assert row["flow"]=="vault_worker_api" and row["billing"]=="api" and row["nexus_mode"] is None
        assert row["prepare_state"]=="vault_worker_unavailable" and not row["prepare_allowed"]
        assert row["app_installed"] is False and row["install_flag"] is None and "api" not in slot["modes"]
        assert not retired_api(provider,"api",method) and retired_api(provider,"api",old)
        assert unavailable_manager_api(provider,"api",old) and unavailable_manager_api(provider,"api",method)
        data=dict(provider=provider,mode="api",access_method=method)
        assert service.invoke(dict(data,action="status"))==dict(provider=provider,mode="api",ready=False,
                   login_state="unavailable",reason="vault_worker_unavailable")
        assert not service.ready(provider,"api",method)
        with ExitStack() as stack:
            forbidden=[stack.enter_context(patch(target,side_effect=AssertionError(target))) for target in (
                "codex_adapter.connect_api","claude_native.finish","provider_prepare.request_install",
                "local_vault.read_lease")]
            forbidden.extend(stack.enter_context(patch.object(service.dispatch,target,side_effect=AssertionError(target)))
                             for target in ("begin_action","revoke_local"))
            for payload in (dict(data,action="connect",api_consent=True,credential="fixture",model="fake"),
                            dict(data,action="connect",grant_id=str(uuid.uuid4())),dict(data,action="login"),
                            dict(data,action="assign",send_brief=True),dict(data,action="prepare",install_consent=True),
                            dict(data,action="disconnect",connection_id=str(uuid.uuid4())),
                            dict(data,action="status",credential="fixture"), dict(data,action="status",mode="subscription"),
                            dict(provider=provider,action="status",access_method=method),
                            dict(data,action="status",provider="claude" if provider=="codex" else "codex")):
                try: service.invoke(payload)
                except ValueError as exc: assert str(exc)=="unsupported_mode",(provider,method,str(exc))
                else: raise AssertionError((provider,method,payload["action"]))
            ready=Mock(side_effect=AssertionError("unexpected readiness probe"))
            try: service.dispatch.require(1,provider,"api",method,ready)
            except SetupConflict: pass
            else: raise AssertionError("unavailable worker admitted work")
            ready.assert_not_called()
            for guard in forbidden: guard.assert_not_called()
    print("PASS two explicit vault API catalogue choices, legacy IDs distinct, no secret input, no lease, no login, no generation, no send")


def check_provider_updates(service):
    providers = access_catalogue()
    for provider, method, model in (
        ("groq", "groq_mcp_api", "llama-3.3-70b-versatile"),
        ("mistral", "mistral_agents_api", "mistral-large-4-0"),
        ("grok", "xai_api", "grok-4.7"),
    ):
        entry = next(m for m in providers[provider]["methods"] if m["id"] == method)
        assert entry["model_example"] == model

    with ExitStack() as stack:
        for adapter in ("kimi_native", "qwen_native"):
            stack.enter_context(patch(f"{adapter}.available", return_value=True))
            stack.enter_context(patch(f"{adapter}.connect", side_effect=AssertionError(adapter)))
        kimi = service.invoke(dict(provider="kimi", action="access"))["access"]
        assert {m["id"] for m in kimi["methods"]} == {"kimi_device", "moonshot_api", "kimi_vault_api"}
        assert "not verified in the provider documentation as of 2026-12-08" in kimi["note_en"]
        qwen = service.invoke(dict(provider="qwen", action="access"))["access"]
        assert {m["id"] for m in qwen["methods"]} == {
            "qwen_account", "qwen_cloud_intl_standard", "qwen_cloud_cn_standard", "qwen_qianwen_cn_standard",
            "qwen_cloud_intl_token", "qwen_vault_api",
        }
        for provider, method in (("kimi", "kimi_membership_key"), ("qwen", "qwen_cloud_cn_token")):
            assert not service.ready(provider, "subscription", method)
            for action in ("status", "connect"):
                try:
                    service.invoke(dict(provider=provider, mode="subscription", access_method=method,
                                        action=action, api_consent=True, credential="fixture", model="fixture"))
                except ValueError as exc:
                    assert str(exc) == "select_access_method"
                else:
                    raise AssertionError((provider, method, action))


def check_retired_cleanup(service, setup):
    from agent_readiness import transition
    store = service.store
    setup.change(dict(step="managers", value=2, expected_revision=0, request_id=str(uuid.uuid4()),
                      manager_providers=["codex","claude"]))
    def bind(provider, mode, method):
        generation = str(uuid.uuid4())
        with store.cursor() as cur:
            assert transition(cur, provider, mode, method, generation)
        return generation
    def remove(provider, method, generation):
        return service.invoke(dict(provider=provider, mode="api", access_method=method,
                                   connection_id=generation, action="disconnect"))["removed"]
    with ExitStack() as stack:
        for target in ("codex_adapter.disconnect", "claude_native.disconnect", "codex_adapter.begin",
                       "codex_adapter.connect_api", "claude_native.finish"):
            stack.enter_context(patch(target, side_effect=AssertionError(target)))
        first = bind("codex", "api", "openai_api")
        other = bind("claude", "api", "anthropic_api")
        slot = service.invoke(dict(action="access",provider="codex"))
        assert slot["retired_connection"]["connection_id"] == first
        assert remove("codex","openai_api",other) is False
        assert remove("codex","openai_api",first) is True
        assert remove("codex","openai_api",first) is False
        assert "retired_connection" not in service.invoke(dict(action="access",provider="codex"))
        assert service.invoke(dict(action="access",provider="claude"))["retired_connection"]["connection_id"] == other
        old = bind("codex","api","openai_api")
        # A separate app finishes its new login after restart took its snapshot and
        # before it acquires the provider lock. Exercise both branches on real SQL.
        revoke = service.dispatch.revoke_local
        new = []
        def rotate(provider, mode, method, generation, *, on_restart=False):
            if provider == "codex":
                new.append(bind("codex", "subscription", "chatgpt_device"))
            return revoke(provider, mode, method, generation, on_restart=on_restart)
        with patch.object(service.dispatch, "revoke_local", rotate):
            service.dispatch.restart()
        assert len(new) == 1
        assert not remove("codex","openai_api",old)
        with store.cursor() as cur:
            from l0_catalog import selected_local_connections
            active = selected_local_connections(cur)
        assert set(active) == {"codex"} and active["codex"]["connection_id"] == new[0]
    print("PASS local owner cleanup, no vendor call, retry, wrong provider generation, startup vs newer login")

def main():
    owner = OwnerStore(sys.argv[1])
    service, setup = Onboarding(owner), OwnerSetup(owner)
    check_provider_updates(service)
    with patch("codex_adapter.available",return_value=False), patch("claude_native.installed",return_value=False):
        slots = owner.state()["l0_providers"]
        assert {slot["provider_key"] for slot in slots} == {
            "codex","claude","qwen","grok","meta","mistral","deepseek","kimi","groq","cerebras","gemini","antigravity"}
        agy = next(slot for slot in slots if slot["provider_key"] == "antigravity")
        assert agy["subscription_mode"] and not agy["modes"]
        method, = agy["access"]["methods"]
        assert method["flow"] == "official_terminal" and method["id"] == "antigravity_personal"
        assert method["nexus_mode"] is None
        gemini = next(slot for slot in slots if slot["provider_key"] == "gemini")
        assert gemini["provider_key"] == "gemini" and gemini["subscription_mode"]
        assert gemini["display_name"] == "Gemini" and gemini["console_url"] == "https://aistudio.google.com/apikey"
        assert {m["billing"] for m in gemini["access"]["methods"]} == {"subscription", "api"}
        for slot in slots:
            if slot["app_installed"]:
                # An optional official application can be installed on a developer machine.
                continue
            assert not slot["modes"]
            name = slot["provider_key"]
            assert not service.invoke({"provider":name,"action":"status"})["ready"]
            for mode in ("api","subscription"):
                for action in ("assign","connect","login","disconnect"):
                    request = dict(provider=name,mode=mode,action=action,api_consent=True,send_brief=True,
                                   request_id=str(uuid.uuid4()),credential="fixture",model="fixture")
                    try:
                        service.invoke(request)
                    except ValueError as exc:
                        assert str(exc) in ("official_application_unavailable", "unsupported_mode", "only_fixed_migration_brief_supported")
                    else:
                        raise AssertionError((name,mode,action))
        assert not service.status()["attempts"]
        assert not setup.snapshot()["ready_providers"]
    # The complete published methods remain visible even before an app is installed.
    for slot in slots:
        current=service.invoke({"provider":slot["provider_key"],"action":"access"})
        assert current["access"]==slot["access"]
        methods=current["access"]["methods"]
        assert methods and len({m["id"] for m in methods})==len(methods)
        assert all(m["label_sk"] and m["guide_sk"] and urlsplit(m["guide_url"]).scheme=="https" for m in methods)
    vault = {slot["provider_key"]: [m for m in slot["access"]["methods"] if m["flow"] == "vault_worker_api"]
             for slot in slots}
    assert {key for key, found in vault.items() if found} == {
        "kimi", "qwen", "grok", "meta", "mistral", "deepseek", "groq", "cerebras", "gemini", "codex", "claude"}, vault
    for key, found in vault.items():
        for method in found:
            if method["id"] in ("openai_vault_api", "anthropic_vault_api"):
                # ec750f0: the explicit vault API choices of Codex and Claude have no vault worker yet
                assert key in ("codex", "claude") and method["nexus_mode"] is None and method["billing"] == "api"
                assert method["prepare_state"] == "vault_worker_unavailable"
            else:
                assert method["id"].endswith("_vault_api") and method["nexus_mode"] == "api" and method["billing"] == "api"
            try:
                service.invoke(dict(provider=key, action="connect", mode="api", access_method=method["id"],
                                    credential="fixture-never-used", model="fixture", api_consent=True))
            except ValueError as exc:
                assert str(exc) in ("unsupported_connection_action", "official_application_unavailable",
                                    "unsupported_mode"), exc
            else:
                raise AssertionError("raw key accepted for " + method["id"])
    print("PASS vault_worker_api methods for K9 listed, the raw-key path refuses them")
    # Hosted documentation has no corresponding local install. Preparing the provider's
    # other method here would request a different application's privileges and billing.
    with patch('provider_prepare.request_install') as install:
        hosted = set()
        for slot in slots:
            for method in slot["access"]["methods"]:
                if method["flow"] not in ("hosted_app", "hosted_service"):
                    continue
                hosted.add(method["id"])
                assert method["nexus_mode"] is None and method["prepare_allowed"] is False
                assert not method["app_installed"] and method["install_flag"] is None
                try:
                    service.invoke(dict(provider=slot["provider_key"], action="prepare",
                                        access_method=method["id"], install_consent=True))
                except ValueError as exc:
                    assert str(exc) == "unsupported_method_preparation"
                else:
                    raise AssertionError(method["id"])
        assert hosted == {"groqcloud_info", "grok_cloud", "cerebras_code_info"}
        install.assert_not_called()
    with patch('provider_prepare.request_install',return_value='pending') as install, patch('qwen_native.available',return_value=False):
        for consent in (None,False,1,'yes'):
            try:
                service.invoke({"provider":"qwen","action":"prepare","install_consent":consent})
            except ValueError:
                pass
            else:
                raise AssertionError('Accepted an unconfirmed installation')
        assert not install.called
        assert service.invoke({"provider":"qwen","action":"prepare","install_consent":True})["prepare_state"]=="pending"
        install.assert_called_once_with("qwen")

    # Even a ready legacy official API client cannot become a new Nexus manager.
    with ExitStack() as stack:
        stack.enter_context(patch("claude_native.installed", return_value=True))
        stack.enter_context(patch("codex_adapter.available", return_value=True))
        blocked = [stack.enter_context(patch(target, side_effect=AssertionError(target))) for target in
                   ("claude_native.ready", "claude_native.finish", "claude_native.plan",
                    "codex_adapter.connect_api", "codex_adapter.plan", "provider_prepare.request_install")]
        for provider, removed in (("codex", "openai_api"), ("claude", "anthropic_api")):
            slot = service.invoke(dict(provider=provider, action="access"))
            assert removed not in [method["id"] for method in slot["access"]["methods"]]
            if provider == "claude":
                assert {m["id"]: m["billing"] for m in slot["access"]["methods"]} == {
                    "claude_subscription": "subscription", "claude_manager_terminal": "subscription",
                    "claude_personal": "subscription", "anthropic_vault_api": "api"}
            assert "api" not in slot["modes"] and not slot.get("console_url")
            generation = str(uuid.uuid4())
            session = Session("api", removed, generation, True)
            session.confirmed_action = True
            service.dispatch.sessions[provider] = session
            try:
                service.dispatch.require(1, provider, "api", removed, lambda *args: True, expected=generation)
            except SetupConflict as exc:
                assert str(exc) == "unsupported_mode"
            else:
                raise AssertionError("Retired healthy seat admitted new work")
            assert service.ready(provider, "api", removed) is False
            request = dict(provider=provider, mode="api", access_method=removed)
            assert not service.invoke(dict(request, action="status"))["ready"]
            for payload in [dict(request, action=action) for action in ("login", "finish", "assign")] + [
                    dict(request, action="connect", credential="fixture", model="fixture", api_consent=True),
                    dict(provider=provider, action="prepare", access_method=removed, install_consent=True),
                    dict(provider=provider, action="connect", mode="api", api_consent=True),
                    dict(request, action="connect", mode="subscription", api_consent=True)]:
                try:
                    service.invoke(payload)
                except ValueError as exc:
                    assert str(exc) == "unsupported_mode", str(exc)
                else:
                    raise AssertionError((provider, payload["action"]))
        for adapter in blocked:
            adapter.assert_not_called()

    # Kimi device sign-in and Moonshot API keys keep separate billing routes.
    with ExitStack() as stack:
        stack.enter_context(patch('kimi_native.available',return_value=True))
        stack.enter_context(patch('kimi_native.ready',return_value=True))
        connect=stack.enter_context(patch('kimi_native.connect'))
        login=stack.enter_context(patch('kimi_native.begin',return_value={"code":"fixture"}))
        data=dict(action='connect',provider='kimi',mode='api',access_method='moonshot_api',
                  api_consent=True,credential='synthetic',model='fixture')
        assert service.invoke(data)['ready']
        connect.assert_called_once_with('synthetic','fixture','moonshot_api')
        for selection in ({'access_method':'kimi_device'}, {}):
            assert service.invoke(dict(provider='kimi',action='login',mode='subscription',**selection))=={'code':'fixture'}
        for data in [dict(action='connect',mode='subscription',
                access_method='moonshot_api',api_consent=True),dict(action='login',mode='api',access_method='moonshot_api')]:
            try:
                service.invoke(dict(provider='kimi',**data))
            except ValueError:
                pass
            else:
                raise AssertionError('Cross-account request was accepted')
        assert connect.call_count==1 and login.call_count==2
    # Verify the same method travels from the real owner route through DB
    # selection to the native client. Missing method retains the legacy route.
    import qwen_native
    with patch('qwen_native.available',return_value=True), patch('qwen_native.connect') as connect, \
            patch('qwen_native.ready',return_value=False), patch('qwen_subscription.status') as personal:
        for method in qwen_native.CLOUD_ENDPOINTS:
            mode = qwen_native.cloud_mode(method)
            request = dict(provider='qwen', mode=mode, access_method=method)
            assert not service.invoke(dict(request,action='status'))['ready']
            assert not service.invoke(dict(request, action='connect', api_consent=True,
                                           credential='fixture', model='qwen-test'))['ready']
            connect.assert_called_with('fixture','qwen-test',method)
            for wrong in (dict(request,action='login'),dict(request,action='connect',api_consent=False),
                          dict(request,action='status',mode='api' if mode=='subscription' else 'subscription')):
                try:
                    service.invoke(wrong)
                except ValueError:
                    pass
                else:
                    raise AssertionError('Cross-billing, missing consent, or wrong login admitted')
        assert not personal.called
        service.invoke(dict(provider='qwen', mode='api', action='connect', api_consent=True,
                            credential='fixture', model='qwen-test'))
        connect.assert_called_with('fixture','qwen-test',qwen_native.DEFAULT_METHOD)
    assert not service.status()['attempts']
    check_vault_api_choice(service)
    check_retired_cleanup(service, setup)
    print("PASS official-application gate: catalogue preserved, no fallback, no dispatch or recorded attempts")


if __name__=="__main__":
    main()
