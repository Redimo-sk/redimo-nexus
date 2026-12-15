# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Native application descriptions keyed by the Nexus provider catalog."""
from functools import partial
import json
from pathlib import Path
import os
import tempfile
import time

import codex_adapter
import deepseek_native
import grok_acp
import grok_native
import meta_api_native
from provider_application import LoginMethod, Provider, ProviderFailure, _write_private, private_directory
import provider_prepare
import qwen_native

GROK_MODEL = "grok-build"  # headless command of the native application only (pilot envelope), unchanged
# TEMPORARY (10. 12. 2026): the Grok CLI 1.0.98 subscription catalog has no grok-build (grok-4.7 is the
# account default; grok-build in the profile was ignored and the session summary failed with 404). The ACP
# bridge path pins grok-4.7 until it reads the account's current model (current_model_id) at run time,
# with this value as the fallback.
GROK_ACP_MODEL = "grok-4.7"
QWEN_MODEL = "qwen3.8-max"


def _grok_environment(profile: Path) -> dict[str, str]:
    return {**grok_native.environment(profile), "GROK_SESSION_SUMMARY_MODEL": GROK_ACP_MODEL}


def _grok_prepare_turn(profile: Path) -> None:
    config_dir = profile / ".grok"
    config = config_dir / "config.toml"
    # Keep the CLI's settings on this profile across turns and restarts.
    if not config.exists():
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=config_dir) as stream:
            stream.write(f'[models]\nsession_summary="{GROK_ACP_MODEL}"\n')
            stream.flush()
            os.fsync(stream.fileno())
            try:
                os.link(stream.name, config)
            except FileExistsError:
                pass


def _grok_acp_turn(binary: Path, profile: Path, env: dict[str, str], prompt: str, conversation: str,
                   timeout: float, on_started) -> str:
    """Grok over ACP with one Grok session per bridge connection (grok_acp, ported Grok Bot client)."""
    state = private_directory(profile / ".grok-acp")
    work = private_directory(state / "work")      # stable cwd: Grok files sessions by working directory
    definition = state / "nexus-answer.md"
    text = grok_acp.agent_profile(GROK_ACP_MODEL, grok_native.DENIED).encode("utf-8")
    try:
        current = definition.read_bytes() if not definition.is_symlink() else None
    except FileNotFoundError:
        current = None
    if current != text:
        temp = state / ("nexus-answer.%d.tmp" % os.getpid())
        _write_private(temp, text)
        temp.replace(definition)
    env = {**env, "GROK_SUBAGENTS": "0", "GROK_WEB_FETCH": "0"}
    argv = [str(binary), "agent", "--no-leader", "--agent-profile", str(definition), "stdio"]
    try:
        answer, _session, _result = grok_acp.turn(
            argv, env, work, prompt, deadline=time.monotonic() + timeout,
            session_file=grok_acp.session_path(state, conversation), on_started=on_started)
    except grok_acp.AcpFailure as failure:
        problem = ProviderFailure(str(failure))
        problem.acp_step = failure.step    # fixed step name only, for the launcher log
        raise problem from None
    return answer


# Codex for the manager bridge (R6a): the pinned official client of codex_adapter, subscription only,
# text only. The profile is the holder's persistent one (er 121), not the console's tmpfs home.
CODEX_ROUTE = tuple(value for setting in codex_adapter._route_settings("chatgpt") for value in ("-c", setting))
CODEX_DISABLED = ("goals", "shell_tool", "unified_exec", "apply_patch_freeform", "view_image", "image_generation",
                  "apps", "plugins", "multi_agent", "multi_agent_v2", "js_repl", "computer_use", "code_mode")
CODEX_TURN = (*CODEX_ROUTE,
              *(value for setting in ('mcp_servers={}', 'approval_policy="never"', 'web_search="disabled"',
                                      'tools.experimental_request_user_input.enabled=false',
                                      'history.persistence="none"',
                                      'hooks.PreToolUse=[{hooks=[{type="command",command="exit 2",onFailure="block"}]}]')
                # ProviderApplication formats each argument ({prompt_file}, {profile}): keep TOML braces literal.
                for value in ("-c", setting.replace("{", "{{").replace("}", "}}"))),
              *(value for feature in CODEX_DISABLED for value in ("--disable", feature)),
              "exec", "--ignore-user-config", "--ignore-rules", "--ephemeral", "--skip-git-repo-check",
              "--sandbox", "read-only", "--json", "-")


def _codex_environment(profile: Path) -> dict[str, str]:
    return {"HOME": str(profile), "CODEX_HOME": str(profile / ".codex"), "PATH": "/usr/bin:/bin",
            "LANG": "C.UTF-8", "RUST_LOG": "off"}


def _codex_reply(output: bytes) -> str:
    """Return the last distinct completion of one finished text-only turn."""
    answer, started, completed = None, False, False
    completed_messages = {}
    for line in output.splitlines():
        event = json.loads(line)
        if not isinstance(event, dict) or completed:
            raise ValueError()
        kind = event.get("type")
        if kind == "turn.started":
            if started:
                raise ValueError()
            started = True
        elif kind == "thread.started":
            if started:
                raise ValueError()
        elif not started:
            raise ValueError()
        item = event.get("item", {})
        if not isinstance(item, dict):
            raise ValueError()
        if event.get("type") in ("turn.failed", "error"):
            raise ValueError()
        # A diagnostic item is not a failed turn. It never supplies answer text.
        if item.get("type") == "error":
            if kind not in {"item.started", "item.updated", "item.completed"}:
                raise ValueError()
            continue
        if item and item.get("type") not in {"agent_message", "reasoning"}:
            raise ValueError()
        if event.get("type") == "item.completed" and item.get("type") == "agent_message":
            text, item_id = item.get("text"), item.get("id")
            if not isinstance(text, str):
                raise ValueError()
            if item_id is None:
                # A legacy single result has no ID; it cannot be correlated with another result.
                if "id" in item or completed_messages:
                    raise ValueError()
            elif not isinstance(item_id, str) or not item_id.strip() or None in completed_messages:
                raise ValueError()
            # Repeated completion events must not move an older answer to the end.
            if item_id in completed_messages:
                if completed_messages[item_id] != text:
                    raise ValueError()
                continue
            completed_messages[item_id] = text
            answer = text
        if event.get("type") == "turn.completed":
            completed = True
    if not completed or answer is None or not answer.strip() or len(answer) > 16000:
        raise ValueError()
    return answer.strip()


def _qwen_environment(profile: Path) -> dict[str, str]:
    return qwen_native._environment(profile, profile)


def _qwen_reply(output: bytes) -> str:
    events = json.loads(output)
    answer = qwen_native._answer(events)
    messages = events[1:-1]
    if (any(event.get("type") not in {"user", "assistant"} for event in messages)
            or sum(event["type"] == "assistant" for event in messages) > 1):
        raise ValueError()
    for event in events:
        message = event.get("message", {})
        content = message.get("content", [])
        if (event.get("parent_tool_use_id") or event.get("tool_calls") or message.get("tool_calls")
                or message.get("role") == "tool" or "tool_use" in (event.get("stop_reason"), message.get("stop_reason"))
                or not isinstance(content, (str, list))
                or (isinstance(content, list) and any(
                    block.get("type") not in {"text", "thinking"}
                    or (block["type"] == "text" and not isinstance(block.get("text"), str))
                    for block in content))):
            raise ValueError()
    return answer


def _deepseek_prepare_turn(profile: Path) -> None:
    # Keep the native full-tree check before the API key is fetched.
    if not deepseek_native.tree_matches(deepseek_native.ROOT):
        raise ProviderFailure("provider_unavailable")
    with tempfile.TemporaryDirectory(dir=profile) as directory:
        patch = Path(directory) / "headless.yml"
        _write_private(patch, deepseek_native.policy(2048).encode("utf-8"))
        patch.replace(profile / patch.name)


# Kimi has a separate, explicitly selected connection adapter in kimi_acp.py.
# Do not convert a generic "api" or "subscription" choice into a Kimi account.
# Vibe 3.2.0 accepts stdin, but even its restricted agent advertised seven
# tools. Verify an empty outbound tool inventory and no tool execution first.
def _meta_link(bridge, selection, owner_state, store):
    from meta_bridge import MetaLink, OwnerScope
    return MetaLink(bridge, selection, owner_state, OwnerScope(store))


PROVIDERS = {
    "meta": Provider(
        key="meta", binary=meta_api_native.meta_native.BINARY, available=meta_api_native.available,
        command=(), environment=lambda _: {}, login_methods={}, addressed_link=_meta_link,
    ),
    "grok": Provider(
        key="grok",
        binary=Path(provider_prepare.APPS["grok"][1]),
        available=grok_native.available,
        command=(
            "--verbatim", "--model", GROK_MODEL, "--tools", "", "--disallowed-tools", grok_native.DENIED,
            "--no-memory", "--no-plan", "--no-subagents", "--disable-web-search", "--max-turns", "1",
            "--permission-mode", "dontAsk", "--system-prompt", "Answer in plain text.",
            "--output-format", "streaming-messages-json", "--prompt-file", "{prompt_file}",
        ),
        environment=_grok_environment,
        profile_directories=(".grok",),
        prepare_turn=_grok_prepare_turn,
        decode_reply=partial(grok_native._answer, model=GROK_MODEL),
        run_turn=_grok_acp_turn,
        login_methods={
            "subscription": LoginMethod(
                command=("login", "--device-auth"),
                probe=("Reply only with the word OK.", "OK"),
                status=(("models",), b"You are not authenticated."),
            ),
            "api": LoginMethod(
                api_key_env="XAI_API_KEY",
                environment={"GROK_XAI_API_BASE_URL": grok_native.ENDPOINT},
            ),
        },
    ),
    "codex": Provider(
        key="codex",
        binary=Path(codex_adapter.BINARY),
        available=codex_adapter.available,
        command=CODEX_TURN,
        environment=_codex_environment,
        profile_directories=(".codex",),
        decode_reply=_codex_reply,
        login_methods={
            # Subscription only (ChatGPT login); an API route for Nexus users stays with the K9 broker.
            "subscription": LoginMethod(
                command=(*CODEX_ROUTE, "login", "--device-auth"),
                probe=("Reply only with the word OK.", "OK"),
                status=((*CODEX_ROUTE, "login", "status"), b"Not logged in"),
            ),
        },
        prompt_stdin=True,
    ),
    "qwen": Provider(
        key="qwen",
        binary=qwen_native.ROOT / "node/bin/node",
        available=qwen_native.available,
        command=tuple(qwen_native._command(QWEN_MODEL)[1:]),
        environment=_qwen_environment,
        profile_directories=(".qwen",),
        decode_reply=_qwen_reply,
        login_methods={"api": LoginMethod(api_key_env="OPENAI_API_KEY")},
        prompt_stdin=True,
    ),
    "deepseek": Provider(
        key="deepseek",
        binary=deepseek_native.NODE,
        available=deepseek_native.available,
        command=(str(deepseek_native.CLI), "--profile", "headless", "--patch",
                 "{profile}/headless.yml", "--json", "-"),
        environment=deepseek_native._environment,
        profile_directories=(".dsh",),
        prepare_turn=_deepseek_prepare_turn,
        decode_reply=partial(deepseek_native._result, code=0),
        login_methods={"api": LoginMethod(api_key_env="DEEPSEEK_API_KEY")},
        prompt_stdin=True,
    ),
}
