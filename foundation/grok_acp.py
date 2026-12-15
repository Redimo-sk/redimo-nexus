# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""One Grok Build turn over ACP v1 (`grok agent --no-leader stdio`) with conversation memory.

Ported from the ecosystem client grok-acp-client.py (.230), which carries the Grok Bot lanes:
- P21: one conversation = one Grok session. The session id is stored before the prompt and the
  next turn resumes it with session/load; a failed load falls back to session/new.
- P22: every read is bounded by the turn deadline and the whole process group is killed at the end,
  so a silent agent can never hang the bridge.
- The final session/prompt result (stopReason, usage) is returned for metering.

Nexus keeps the answer path tool-free, as with the headless route:
- the agent profile written next to the session allows no tool, removes the listed built-ins, keeps
  MCP, subagents and plan mode off and pins the model; Grok CLI 1.0.98 rejects `memory: false` and
  `mcpServers: {}` in a profile (the agent then exits at session/new), so the profile lists no MCP
  server (`mcpServers: []`) and cross-session memory is switched off with GROK_MEMORY=0 instead;
- the client advertises no file system or terminal capability;
- every permission request is refused, any other agent request gets -32601;
- a tool call in the turn makes the answer invalid, so it is never returned.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import signal
import subprocess
import time

SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
FRAME_LIMIT = 1 << 20            # one JSON-RPC line
STREAM_LIMIT = 16 << 20          # whole turn, including the history replay of session/load
ANSWER_LIMIT = 12000             # same bound as the headless decoder and the bridge reply
TOOL_UPDATES = {"tool_call", "tool_call_update", "subagent_update"}  # ACP v1 session/update kinds
REJECT_KINDS = ("reject_once", "reject_always")


class AcpFailure(Exception):
    """A fixed failure code; never carries provider text. step names the ACP request in progress."""
    step = None


STEPS = {"initialize": "initialize", "session/load": "session_load", "session/new": "session_new",
         "session/prompt": "prompt"}


def agent_profile(model: str, denied: str) -> str:
    """Agent definition (YAML frontmatter) for a plain-text answer without any tool."""
    if not re.fullmatch(r"grok-[A-Za-z0-9._-]{1,100}", model):
        raise ValueError("invalid_grok_model")
    names = [name for name in denied.split(",") if name]
    if not all(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) for name in names):
        raise ValueError("invalid_grok_tool")
    lines = ["---", "name: nexus-answer", "description: Plain-text answer for the Nexus bridge.",
             "model: " + model, "permissionMode: dontAsk", "injectDefaultTools: false",
             "discoverSkills: false", "inheritSkills: false", "tools: []",
             "disallowedTools:"]
    lines += ["  - " + name for name in names]
    lines += ["mcpServers: []", "---", "Answer in plain text.", ""]
    return "\n".join(lines)


def session_path(state: Path, conversation: str) -> Path:
    return state / (hashlib.sha256(conversation.encode("utf-8")).hexdigest()[:32] + ".session")


def _load_session(path: Path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        value = stream.read(256).decode("ascii", "strict").strip()
    return value if SESSION_ID.fullmatch(value) else None


def _store_session(path: Path, value: str) -> None:
    temp = path.with_name(path.name + ".%d.tmp" % os.getpid())
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as stream:
        stream.write(value + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, path)


class _Agent:
    def __init__(self, process, deadline):
        self.process = process
        self.deadline = deadline
        self.buffer = bytearray()
        self.total = 0
        self.selector = selectors.DefaultSelector()
        self.selector.register(process.stdout, selectors.EVENT_READ)
        self.collect = False
        self.chunks = []
        self.tool_seen = False
        self.next_id = 0

    def send(self, frame):
        try:
            self.process.stdin.write(json.dumps(frame).encode("utf-8") + b"\n")
            self.process.stdin.flush()
        except (BrokenPipeError, OSError):
            raise AcpFailure("provider_failed") from None

    def frame(self):
        while b"\n" not in self.buffer:
            left = self.deadline - time.monotonic()
            if left <= 0 or not self.selector.select(left):
                raise AcpFailure("provider_timeout")
            chunk = os.read(self.process.stdout.fileno(), 65536)
            if not chunk:
                raise AcpFailure("provider_failed")
            self.total += len(chunk)
            if self.total > STREAM_LIMIT:
                raise AcpFailure("provider_output_too_large")
            self.buffer.extend(chunk)
            if b"\n" not in self.buffer and len(self.buffer) > FRAME_LIMIT:
                raise AcpFailure("provider_output_too_large")
        end = self.buffer.index(b"\n")
        line = bytes(self.buffer[:end])
        del self.buffer[:end + 1]
        if len(line) > FRAME_LIMIT:
            raise AcpFailure("provider_output_too_large")
        try:
            message = json.loads(line)
        except ValueError:
            return None
        return message if isinstance(message, dict) else None

    def _agent_request(self, message):
        rid = message["id"]
        if message.get("method") == "session/request_permission":
            self.tool_seen = True
            options = (message.get("params") or {}).get("options") or []
            choice = next((option.get("optionId") for kind in REJECT_KINDS for option in options
                           if isinstance(option, dict) and option.get("kind") == kind), None)
            outcome = ({"outcome": "selected", "optionId": choice} if isinstance(choice, str)
                       else {"outcome": "cancelled"})
            self.send({"jsonrpc": "2.0", "id": rid, "result": {"outcome": outcome}})
        else:
            self.send({"jsonrpc": "2.0", "id": rid,
                       "error": {"code": -32601, "message": "method not available"}})

    def _update(self, message, session):
        # Only the prompt session can supply text. A tool event anywhere
        # in this prompt's process invalidates the turn, including child sessions.
        params = message.get("params")
        if not isinstance(params, dict):
            return
        update = params.get("update")
        kind = update.get("sessionUpdate") if isinstance(update, dict) else None
        if isinstance(kind, str) and kind in TOOL_UPDATES:
            self.tool_seen = True
            return
        if params.get("sessionId") != session:
            return
        if not isinstance(kind, str):
            raise AcpFailure("provider_invalid_output")
        if kind == "agent_message_chunk" and self.collect:
            content = update.get("content")
            if not isinstance(content, dict):
                raise AcpFailure("provider_invalid_output")
            if content.get("type") == "text" and isinstance(content.get("text"), str):
                self.chunks.append(content["text"])
                if sum(map(len, self.chunks)) > 4 * ANSWER_LIMIT:
                    raise AcpFailure("provider_output_too_large")

    def call(self, method, params):
        self.step = STEPS[method]
        self.next_id += 1
        number = self.next_id
        self.send({"jsonrpc": "2.0", "id": number, "method": method, "params": params})
        while True:
            message = self.frame()
            if message is None:
                continue
            if "method" in message and "id" in message:
                self._agent_request(message)
            elif message.get("method") == "session/update" and method == "session/prompt":
                self._update(message, params["sessionId"])
            elif type(message.get("id")) is int and message["id"] == number and "method" not in message:
                return message
            # other notifications (_x.ai/..., session setup phases) carry nothing for the answer


def turn(argv, env, cwd, prompt, *, deadline, session_file=None, on_started=None):
    """Run one prompt. Returns (answer, session_id, final_result). Raises AcpFailure(code)."""
    env = {**env, "GROK_MEMORY": "0"}   # the profile cannot carry memory off for Grok CLI 1.0.98
    with subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, start_new_session=True, umask=0o077) as process:
        agent = None
        try:
            if on_started is not None:
                on_started()
            agent = _Agent(process, deadline)
            hello = agent.call("initialize", {"protocolVersion": 1,
                                              "clientCapabilities": {"fs": {"readTextFile": False,
                                                                            "writeTextFile": False},
                                                                     "terminal": False},
                                              "clientInfo": {"name": "redimo-nexus", "version": "1"}})
            if (hello.get("result") or {}).get("protocolVersion") != 1:
                raise AcpFailure("provider_failed")
            session = _load_session(session_file) if session_file is not None else None
            if session is not None:
                loaded = agent.call("session/load", {"sessionId": session, "cwd": str(cwd), "mcpServers": []})
                if "error" in loaded or not isinstance(loaded.get("result"), (dict, type(None))):
                    session = None
            if session is None:
                created = agent.call("session/new", {"cwd": str(cwd), "mcpServers": []})
                session = (created.get("result") or {}).get("sessionId")
                if not isinstance(session, str) or not SESSION_ID.fullmatch(session):
                    raise AcpFailure("provider_failed")
            if session_file is not None:
                _store_session(session_file, session)  # before the prompt: a lost turn keeps the history
            agent.chunks.clear()
            agent.tool_seen = False
            agent.collect = True
            final = agent.call("session/prompt", {"sessionId": session,
                                                  "prompt": [{"type": "text", "text": prompt}]})
            result = final.get("result")
            if "error" in final or not isinstance(result, dict):
                raise AcpFailure("provider_failed")
            if agent.tool_seen or result.get("stopReason") != "end_turn":
                raise AcpFailure("provider_invalid_output")
            answer = "".join(agent.chunks).strip()
            if not 1 <= len(answer) <= ANSWER_LIMIT:
                raise AcpFailure("provider_invalid_output")
            return answer, session, result
        except AcpFailure as failure:
            failure.step = agent.step if agent is not None and hasattr(agent, "step") else "initialize"
            raise
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
