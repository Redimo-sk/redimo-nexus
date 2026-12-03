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
from maria_owner import OwnerStore
from onboarding import Onboarding
from owner_setup import OwnerSetup, SetupConflict
from agent_dispatch import Session


def main():
    owner = OwnerStore(sys.argv[1])
    service, setup = Onboarding(owner), OwnerSetup(owner)
    with patch("codex_adapter.available",return_value=False), patch("claude_native.installed",return_value=False):
        slots = owner.state()["l0_providers"]
        assert {slot["provider_key"] for slot in slots} == {
            "codex","claude","qwen","grok","meta","mistral","deepseek","kimi","groq","cerebras"}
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

    # Two Kimi membership methods share a billing type but never share account state.
    with ExitStack() as stack:
        stack.enter_context(patch('kimi_native.available',return_value=True))
        stack.enter_context(patch('kimi_native.ready',return_value=True))
        connect=stack.enter_context(patch('kimi_native.connect'))
        login=stack.enter_context(patch('kimi_native.begin',return_value={"code":"fixture"}))
        for mode,method in [('api','moonshot_api'),('subscription','kimi_membership_key')]:
            data=dict(action='connect',provider='kimi',mode=mode,access_method=method,
                      api_consent=True,credential='synthetic',model='fixture')
            assert service.invoke(data)['ready']
            connect.assert_called_with('synthetic','fixture',method)
        assert service.invoke(dict(provider='kimi',action='login',mode='subscription',access_method='kimi_device'))=={'code':'fixture'}
        login.assert_called_once()
        for data in [dict(action='login',mode='subscription'),dict(action='connect',mode='subscription',
                access_method='moonshot_api',api_consent=True),dict(action='login',mode='api',access_method='moonshot_api')]:
            try:
                service.invoke(dict(provider='kimi',**data))
            except ValueError:
                pass
            else:
                raise AssertionError('Ambiguous or cross-account request was accepted')
        assert connect.call_count==2 and login.call_count==1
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
    print("PASS official-application gate: catalogue preserved, no fallback, no dispatch or recorded attempts")


if __name__=="__main__":
    main()
