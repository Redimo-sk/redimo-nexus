# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""An explicitly bound, key-backed Kimi Code 2.8.1 connection for ProviderLink."""
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import select
import subprocess
import time

import kimi_native as native
from provider_application import Connection, LoginMethod, Provider, ProviderApplication, ProviderFailure

_ENDPOINT = {"moonshot_api": native.API}
_PROVIDER = Provider("kimi", native.BINARY, (), native._environment,
                     {name: LoginMethod() for name in _ENDPOINT})
# In 2.8.1 --agent-file alone does not restrict ACP. The denylist is applied
# AFTER the allowlist. No tool (including new tools) survives the intersection.
_CONFIG = ('default_model="nexus"\nauto_session_title=false\nbuiltin_product_skills=false\n'
           + native.BASE_CONFIG + '\n[tools]\nenabled=["Read"]\ndisabled=["Read"]\n')
_MANAGED = Path("/etc/kimi/code")


@dataclass(frozen=True)
class Selection:
    connection: Connection
    generation: int
    model: str


@dataclass(frozen=True)
class KeyGrant:
    selection: Selection
    key: str = field(repr=False)


class _Wire:
    def __init__(self, process, timeout):
        self.reader = process.stdout.fileno()
        self.writer = process.stdin.fileno()
        os.set_blocking(self.writer, False)
        self.end = time.monotonic() + timeout
        self.buffer = bytearray()
        self.received = 0

    def left(self):
        left = self.end - time.monotonic()
        if left <= 0:
            raise ProviderFailure("provider_timeout")
        return left

    def request(self, number, method, params, session=None, chunks=None):
        data = memoryview((json.dumps(dict(jsonrpc="2.0", id=number, method=method, params=params),
                                      ensure_ascii=False) + "\n").encode())
        while data:
            if not select.select([], [self.writer], [], self.left())[1]:
                raise ProviderFailure("provider_timeout")
            data = data[os.write(self.writer, data):]
        while True:
            while b"\n" not in self.buffer:
                if not select.select([self.reader], [], [], self.left())[0]:
                    raise ProviderFailure("provider_timeout")
                chunk = os.read(self.reader, 16384)
                self.received += len(chunk)
                if not chunk or self.received > 256 * 1024:
                    raise ProviderFailure("provider_invalid_output")
                self.buffer.extend(chunk)
            at = self.buffer.index(10)
            msg = json.loads(bytes(self.buffer[:at]))
            del self.buffer[:at + 1]
            if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
                raise ProviderFailure("provider_invalid_output")
            if "id" in msg:
                if ("method" in msg or type(msg["id"]) is not int or msg["id"] != number
                        or "error" in msg or not isinstance(msg.get("result"), dict)):
                    raise ProviderFailure("provider_protocol_rejected")
                return msg["result"]
            if msg.get("method") != "session/update" or not session or msg["params"]["sessionId"] != session:
                raise ProviderFailure("provider_protocol_rejected")
            update = msg["params"]["update"]
            kind = update["sessionUpdate"]
            if kind in ("available_commands_update", "session_info_update", "usage_update", "agent_thought_chunk"):
                continue
            if (chunks is None or kind != "agent_message_chunk" or update["content"].get("type") != "text"
                    or not isinstance(update["content"].get("text"), str)):
                raise ProviderFailure("provider_protocol_rejected")
            chunks.append(update["content"]["text"])


class KimiAcpApplication(ProviderApplication):
    """Call only from an already authorized ProviderLink. No default account, method or model.

    resolve(selection) returns a KeyGrant from the authorized key service.
    is_current(selection) must verify the live connection binding, generation and grant.
    Neither callback is a way to create a connection or change its billing.
    """
    def __init__(self, selection, owner_state, *, resolve, is_current, runtime_root=None):
        if (type(selection.generation) is not int or selection.generation < 1
                or not isinstance(selection.model, str)
                or not re.fullmatch(r"(?:kimi-|moonshot-|k[23])[a-zA-Z0-9._-]{0,90}", selection.model)):
            raise ValueError("invalid_kimi_selection")
        super().__init__(_PROVIDER, selection.connection, owner_state)
        self.selection = selection
        self.resolve = resolve
        self.is_current = is_current
        self.runtime_root = runtime_root

    def _current(self):
        if self.is_current(self.selection) is not True:
            raise ProviderFailure("provider_connection_changed")

    def _turn(self, prompt, provider_session_id, on_started=None):
        if provider_session_id is not None:
            raise ProviderFailure("provider_resume_unavailable")
        if (not isinstance(prompt, str) or not prompt.strip() or len(prompt.encode("utf-8")) > 32768
                or "\x00" in prompt or prompt.lstrip().startswith("/")):
            raise ProviderFailure("provider_invalid_input")
        # A managed deployment can override model routes, hooks and tools. Leave its
        # policies in effect; it requires separate qualification before using this adapter.
        try:
            _MANAGED.lstat()
        except FileNotFoundError:
            pass
        else:
            raise ProviderFailure("provider_managed_policy_unverified")
        self._current()
        account = native.Account(runtime_root=self.runtime_root)  # private tmpfs HOME/work
        try:
            grant = self.resolve(self.selection)
            if (not isinstance(grant, KeyGrant) or grant.selection != self.selection
                    or not isinstance(grant.key, str) or not re.fullmatch(r"sk-[a-zA-Z0-9_-]{12,500}", grant.key)):
                raise ProviderFailure("provider_key_unavailable")
            url = _ENDPOINT[self.connection.login]
            (account.home / "config.toml").write_text(
                _CONFIG + '\n[providers.nexus]\ntype="kimi"\nbase_url=' + json.dumps(url)
                + '\napi_key_env="NEXUS_KIMI_KEY"\n[models.nexus]\nprovider="nexus"\nmodel='
                + json.dumps(self.selection.model) + '\nmax_context_size=32768\n', encoding="utf-8")
            env = native._environment(account.home)
            env["NEXUS_KIMI_KEY"] = grant.key
            with subprocess.Popen([str(native.BINARY), "acp"], cwd=account.work, env=env, bufsize=0,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  start_new_session=True, umask=0o077) as proc:
                try:
                    wire = _Wire(proc, 90)
                    init = wire.request(1, "initialize", {"protocolVersion": 1, "clientCapabilities": {}})
                    if (init.get("protocolVersion") != 1
                            or init.get("agentInfo") != {"name": "Kimi Code CLI", "version": "2.8.1"}):
                        raise ProviderFailure("provider_version_mismatch")
                    new = wire.request(2, "session/new", {"cwd": str(account.work), "mcpServers": []})
                    sid = new["sessionId"]
                    if not isinstance(sid, str) or not 1 <= len(sid) <= 128:
                        raise ProviderFailure("provider_invalid_output")
                    models = [v for v in new.get("configOptions", []) if v.get("id") == "model"]
                    if (len(models) != 1 or models[0].get("currentValue") != "nexus"
                            or not any(m.get("value") == "nexus" and m.get("name") == self.selection.model
                                       for m in models[0].get("options", []))):
                        raise ProviderFailure("provider_model_changed")
                    self._current()
                    if on_started is not None:
                        on_started()  # the prompt is about to reach the provider; outcome unknown from here
                    chunks = []
                    done = wire.request(3, "session/prompt", {
                        "sessionId": sid, "prompt": [{"type": "text", "text": prompt}]}, sid, chunks)
                    answer = "".join(chunks)
                    if (done.get("stopReason") != "end_turn" or not answer.strip()
                            or len(answer) > 24000 or grant.key in answer):
                        raise ProviderFailure("provider_invalid_output")
                    self._current()
                    return answer
                finally:
                    native._stop(proc)
        finally:
            account.close()
