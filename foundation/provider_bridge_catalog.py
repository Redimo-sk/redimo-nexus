# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Native application descriptions keyed by the Nexus provider catalog."""
from functools import partial
import json
from pathlib import Path
import os
import tempfile

import deepseek_native
import grok_native
from provider_application import LoginMethod, Provider, ProviderFailure, _write_private
import provider_prepare
import qwen_native

GROK_MODEL = "grok-build"
QWEN_MODEL = "qwen3.8-max"


def _grok_environment(profile: Path) -> dict[str, str]:
    return {**grok_native.environment(profile), "GROK_SESSION_SUMMARY_MODEL": GROK_MODEL}


def _grok_prepare_turn(profile: Path) -> None:
    config_dir = profile / ".grok"
    config = config_dir / "config.toml"
    # Keep the CLI's settings on this profile across turns and restarts.
    if not config.exists():
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=config_dir) as stream:
            stream.write(f'[models]\nsession_summary="{GROK_MODEL}"\n')
            stream.flush()
            os.fsync(stream.fileno())
            try:
                os.link(stream.name, config)
            except FileExistsError:
                pass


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
PROVIDERS = {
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
        login_methods={
            "subscription": LoginMethod(
                command=("login", "--device-auth"),
                probe=("Reply only with the word OK.", "OK"),
            ),
            "api": LoginMethod(
                api_key_env="XAI_API_KEY",
                environment={"GROK_XAI_API_BASE_URL": grok_native.ENDPOINT},
            ),
        },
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
