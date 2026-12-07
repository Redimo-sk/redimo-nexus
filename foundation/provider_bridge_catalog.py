# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Native application descriptions keyed by the Nexus provider catalog."""
from functools import partial
from pathlib import Path
import os
import tempfile

import grok_native
from provider_application import LoginMethod, Provider
import provider_prepare

GROK_MODEL = "grok-build"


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
}
